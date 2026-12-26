from datetime import datetime, timedelta
from queue import Full
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import BackgroundTasks, HTTPException, Response
from pydantic import ValidationError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app import database, models, schemas, scanner
from app.routers import media
from app.scanners import runner
from app.services import assistant_runtime_logs as logs, job_lifecycle, video_collections
from app.services.auto_sync import x_worker
from app.x_import import importer, sync


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", factory)
    monkeypatch.chdir(tmp_path)
    with factory() as session:
        session.add(models.Folder(id=1, path=str(tmp_path), scan_mode="auto"))
        session.commit()
        yield session
    engine.dispose()


def test_patch_validates_only_provided_nonnullable_fields():
    assert schemas.MediaUpdate().model_dump(exclude_unset=True) == {}
    assert schemas.MediaUpdate(progress=0, favorite=False, rating=0, source_url=None).model_dump(
        exclude_unset=True) == dict(progress=0, favorite=False, rating=0, source_url=None)
    for field in ("rating", "favorite", "title", "view_status", "progress"):
        with pytest.raises(ValidationError):
            schemas.MediaUpdate(**{field: None})


def test_stale_scan_recovery_and_conflicting_update(db, tmp_path):
    folder = db.get(models.Folder, 1)
    folder.status = "scanning"
    folder.last_scanned_at = datetime(2026, 1, 2)
    db.commit()
    assert job_lifecycle.recover_folder_scans(db) == 1
    assert job_lifecycle.recover_folder_scans(db) == 0
    assert folder.status == "error" and folder.last_scanned_at == datetime(2026, 1, 2)
    token = scanner.reserve_folder_scan(1)
    try:
        with pytest.raises(HTTPException) as conflict:
            media.create_folder(schemas.FolderCreate(path=str(tmp_path), scan_mode="video"), BackgroundTasks(), db)
        assert conflict.value.status_code == 409
        db.refresh(folder)
        assert folder.scan_mode == "auto"
    finally:
        scanner.release_folder_scan(1, token)


@pytest.mark.parametrize("state", ["unmounted", "denied", "empty"])
def test_incomplete_scan_preserves_index(db, tmp_path, monkeypatch, state):
    db.add(models.Media(id=2, folder_id=1, media_type="video", absolute_path=str(tmp_path / "missing.mp4")))
    db.commit()
    monkeypatch.setattr(logs, "emit_event", Mock())
    if state == "unmounted":
        monkeypatch.setattr(runner, "ensure_folder_scannable", Mock(side_effect=[(True, ""), (False, "offline")]))
    if state == "denied":
        monkeypatch.setattr(runner.os, "walk", lambda path, onerror: onerror(PermissionError()))
    assert runner.scan_folder(1) == (state == "empty")
    db.expire_all()
    assert db.get(models.Media, 2).is_missing == (state == "empty")
    assert db.get(models.Folder, 1).status == ("idle" if state == "empty" else "error")


@pytest.mark.parametrize("final", ["completed", "canceled"])
def test_pausing_does_not_cancel_or_misreport(db, tmp_path, monkeypatch, final):
    db.add(models.XImportSource(id=8, cookie="fixture", download_root_path=str(tmp_path),
                                auto_sync_enabled=True, auto_sync_interval_hours=24))
    db.commit()
    job = SimpleNamespace(status="paused", completed_posts=0, failed_posts=0, job_id="sample")
    monkeypatch.setattr(sync, "latest_sync_for_source", lambda _: None)
    monkeypatch.setattr(sync, "start_sync", lambda **kw: SimpleNamespace(status="completed", new_posts=2))
    monkeypatch.setattr(importer, "latest_job_for_source", lambda _: None)
    monkeypatch.setattr(importer, "select_pending_post_ids", lambda *_: [1, 2])
    monkeypatch.setattr(importer, "start_job", lambda **kw: job)
    cancel = Mock()
    monkeypatch.setattr(importer, "request_cancel", cancel)
    monkeypatch.setattr(x_worker.time, "sleep", lambda _: setattr(job, "status", final))
    x_worker._run_x(8)
    cancel.assert_not_called()
    source = db.get(models.XImportSource, 8)
    expected = "success" if final == "completed" else "canceled"
    assert source.auto_sync_last_status == db.query(models.AutoSyncLog).one().status == expected
    assert source.auto_sync_next_run_at - source.auto_sync_last_run_at >= timedelta(hours=24)


def test_video_list_query_budget_and_offset_past_end(db, monkeypatch):
    with db.bind.begin() as conn:
        video_collections.install_index(conn)
        video_collections.install_index(conn)
    for i in range(36):
        db.add(models.Media(id=i + 1, folder_id=1, title="Test", relative_path=f"{i}.mp4",
                            extension=".mp4", file_size=1, media_type="video", absolute_path=f"/{i}.mp4"))
    db.commit()
    queries = []
    event.listen(db.bind, "before_cursor_execute", lambda *args: queries.append(args[2]))
    probe = Mock()
    monkeypatch.setattr(scanner, "get_video_metadata", probe)
    tasks = BackgroundTasks()
    response = Response()
    rows = media.list_media(response, media_type="video", group_videos=True, db=db, background_tasks=tasks)
    assert len([schemas.Media.model_validate(row) for row in rows]) == 36
    assert len(queries) <= 5 and len(tasks.tasks) == 1
    probe.assert_not_called()
    assert not media.list_media(response, media_type="video", group_videos=True, db=db, offset=100)
    assert response.headers["x-video-count"] == response.headers["x-total-count"] == "36"


def test_log_loss_and_last_success_visible(tmp_path, monkeypatch):
    logs.flush_events()
    monkeypatch.setattr(logs, "_counts", dict(queue_dropped=0, write_failed=0, last_write_at=None))
    monkeypatch.setattr(logs._WRITE_QUEUE, "put_nowait", Mock(side_effect=Full))
    logs.emit_event("scan", "INFO", "scan_started")
    bad = tmp_path / "not-directory"
    bad.touch()
    logs._write_events_batch_sync(bad, [{}, {}])
    logs._write_events_batch_sync(tmp_path, [{}])
    status = logs.writer_status()
    assert status["queue_dropped"] == 1 and status["write_failed"] == 2
    assert status["last_write_at"]
