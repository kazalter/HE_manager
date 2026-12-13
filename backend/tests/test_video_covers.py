"""Read and write disposable videos only, without touching the library."""
import cv2
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import database, models
from app.routers.video_covers import router
from app.scanners.cover_selection import CoverOptions, quality, sample_times
from app.scanners.video import get_video_thumbnail
from app.services import thumbnails, video_covers


@pytest.fixture
def scene():
    frame = np.zeros((180, 320, 3), np.uint8)
    for y in range(0, 180, 20):
        for x in range(0, 320, 20):
            frame[y:y+20, x:x+20] = (x % 255, y, (x + y) % 255)
    return frame


@pytest.fixture
def clip(tmp_path, scene):
    video = str(tmp_path / 'fade.avi')
    writer = cv2.VideoWriter(video, cv2.VideoWriter_fourcc(*'MJPG'), 10, (320, 180))
    assert writer.isOpened()
    for i in range(80):
        alpha = np.clip((i - 20) / 20, 0, 1)
        writer.write((255 * (1 - alpha) + scene * alpha).astype(np.uint8))
    writer.release()
    return video


@pytest.fixture
def library(tmp_path, monkeypatch, clip):
    engine = create_engine(f'sqlite:///{tmp_path / "library.db"}')
    models.Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(database, 'SessionLocal', factory)
    monkeypatch.setattr(thumbnails, 'THUMBNAIL_DIR', str(tmp_path))
    monkeypatch.setattr('app.services.assistant_runtime_logs.emit_event', lambda *a: None)
    with factory() as db:
        db.add(models.Media(id=1, media_type='video', absolute_path=clip, cover_source='first_valid_frame',
                            cover_path='old.jpg', cover_time_ms=0))
        db.commit()
    cv2.imwrite(str(tmp_path / 'old.jpg'), np.full((120, 240, 3), 255, np.uint8))
    (tmp_path / 'old.vtt').write_text('WEBVTT\n\nold_0.jpg#xywh=0,0,100,100\n')
    (tmp_path / 'old_0.jpg').write_bytes(b'preview')
    app = FastAPI()
    app.include_router(router, prefix='/system')
    with TestClient(app, base_url='http://testserver/system/video-covers/') as client:
        yield client
    engine.dispose()


def test_quality_prefers_detail_and_handles_monochrome_and_letterbox(scene):
    gray = cv2.cvtColor(cv2.cvtColor(scene, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    assert not quality(gray).weak
    for color in (0, 120, 255):
        assert not quality(np.full_like(scene, color)).usable
    assert not quality(np.pad(np.full_like(scene, 255), ((50, 50), (0, 0), (0, 0)))).usable
    assert quality(scene).score > quality(cv2.GaussianBlur(scene, (21, 21), 5)).score
    assert quality((scene * .2 + 195).astype(np.uint8)).weak


@pytest.mark.parametrize('duration,count', [(5000, 6), (60000, 7), (200000, 8), (700000, 9)])
def test_sampling(duration, count):
    assert len(sample_times(duration, CoverOptions())) == count
    assert len(sample_times(duration, CoverOptions(mode='fast'))) == 3


@pytest.mark.parametrize('mode', ['fast', 'smart'])
def test_fade(clip, tmp_path, mode):
    out = str(tmp_path / 'chosen.jpg')
    ok, ms, source = get_video_thumbnail(clip, out, options=CoverOptions(mode=mode))
    assert ok and ms >= 4000 and source == mode
    assert cv2.imread(out).shape == (180, 320, 3)


def test_fixed_modes_are_persisted_and_clamp_to_last_frame(library, clip, tmp_path):
    assert library.get('').json()['options']['mode'] == 'smart'
    for mode, value, ms in [('percent', 25, 2000), ('time', 50, 7900)]:
        key = 'seconds' if mode == 'time' else 'percent'
        assert library.put('', json={'mode': mode, key: value}).is_success
        assert library.get('').json()['options']['mode'] == mode
        assert get_video_thumbnail(clip, str(tmp_path / 'fixed.jpg')) == (True, ms, 'fixed_' + mode)
    assert library.put('', json={'mode': 'percent', 'percent': 101}).status_code == 422


def test_manual_frame_keeps_preview_and_survives_repair(library, tmp_path):
    response = library.post('frame/1', json={'time_ms': 500})
    assert response.is_success
    data = response.json()
    assert data['cover_time_ms'] == 500 and data['cover_source'] == 'manual'
    new = tmp_path / data['cover_path']
    assert new.exists() and new.stem + '_0.jpg#' in new.with_suffix('.vtt').read_text()
    assert (tmp_path / (new.stem + '_0.jpg')).read_bytes() == b'preview'
    assert video_covers.change_cover(1) is None
    assert library.post('repair').is_success
    assert library.get('').json()['job']['total'] == 0


def test_repair_only_improves_weak_auto_covers(library):
    assert library.post('repair').is_success
    job = library.get('').json()['job']
    assert job['status'] == 'completed' and job['replaced'] == 1 and job['failed'] == 0
    assert library.post('repair').is_success
    assert library.get('').json()['job']['replaced'] == 0


def test_failed_encode_keeps_original(library, monkeypatch, tmp_path):
    monkeypatch.setattr(cv2, 'imwrite', lambda *a: False)
    assert library.post('frame/1', json={'time_ms': 1500}).status_code == 422
    with database.SessionLocal() as db:
        assert db.get(models.Media, 1).cover_path == 'old.jpg'
    assert (tmp_path / 'old.jpg').is_file()


@pytest.mark.parametrize('source', ['external_cover', 'fixed_time', 'fixed_percent', 'manual', None])
def test_protect_nonautomatic_and_unknown_sources(library, source):
    with database.SessionLocal() as db:
        db.get(models.Media, 1).cover_source = source
        db.commit()
    assert video_covers.change_cover(1, repair=True) is None
