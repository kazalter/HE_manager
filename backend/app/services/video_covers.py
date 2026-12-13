"""Non-destructive video poster changes and library repair."""
import logging
import os
from pathlib import Path
import re
import shutil
import threading
from uuid import uuid4

import cv2
from fastapi import HTTPException

from .. import database, models
from ..scanners.cover_selection import CoverOptions, quality
from ..scanners.video import get_video_thumbnail
from . import job_lifecycle, thumbnails
from .media_operation_guard import guarded_mutation

logger = logging.getLogger(__name__)
AUTO_SOURCES = ("first_valid_frame", "fallback_10_percent", "fallback_initial", "smart", "fast")
FIXED_SOURCES = ("fixed_time", "fixed_percent")
REPAIR = "video_cover_repair"
_job_lock = threading.Lock()
_cancel = threading.Event()


def _copy_preview(old: Path, new: Path):
    """Player and cleanup derive the VTT/sheet names from the poster stem."""
    vtt = old.with_suffix(".vtt")
    if not vtt.is_file():
        return
    content = vtt.read_text(encoding="utf-8")
    names = re.findall(r"^(" + re.escape(old.stem) + r"_\d+\.jpg)#xywh=", content, re.M)
    for name in set(names):
        src = old.with_name(name)
        dest = new.with_name(name.replace(old.stem, new.stem, 1))
        if not src.is_file():
            continue
        try:
            os.link(src, dest)
        except OSError:
            shutil.copyfile(src, dest)
    new.with_suffix(".vtt").write_text(content.replace(old.stem + "_", new.stem + "_"), encoding="utf-8")


def _quality(path):
    if not path or not path.is_file():
        return None
    frame = cv2.imread(str(path), cv2.IMREAD_REDUCED_COLOR_2)
    return quality(frame) if frame is not None else None


def protected(source, name):
    return source not in AUTO_SOURCES + FIXED_SOURCES and (bool(name) or source is not None)


@guarded_mutation
def change_cover(media_id: int, *, manual_ms=None, repair=False):
    with database.SessionLocal() as db:
        item = db.get(models.Media, media_id)
        if not item or item.media_type != "video" or item.is_missing:
            return None
        source, name, video = item.cover_source, item.cover_path, item.absolute_path
    if manual_ms is None and protected(source, name):
        return None
    root = Path(thumbnails.THUMBNAIL_DIR)
    old = root / name if name and Path(name).name == name else None
    if repair:
        if source in FIXED_SOURCES or (name and old is None):
            return None
        before = _quality(old)
        if before and not before.weak:
            return None
    if not os.path.isfile(video):
        raise HTTPException(404, "原视频文件不可用")
    new = root / f"thumb_v_{media_id}_{uuid4().hex}.jpg"
    keep = False
    try:
        success, time_ms, selected = get_video_thumbnail(
            video, str(new), options=CoverOptions() if repair or manual_ms is not None else None,
            manual_ms=manual_ms,
        )
        if not success:
            raise HTTPException(422, "无法读取视频帧，已保留原封面")
        if repair:
            after = _quality(new)
            if not after or after.weak or (before and before.usable and after.score < before.score + 5):
                return None
        if old is not None:
            _copy_preview(old, new)
        result = dict(cover_path=new.name, cover_time_ms=time_ms, cover_source=selected)
        with database.SessionLocal() as db:
            # Do not overwrite a manual choice or a moved/discarded file during a slow decode.
            count = db.query(models.Media).filter_by(
                id=media_id, absolute_path=video, media_type="video", is_missing=False,
                cover_path=name, cover_source=source,
            ).update(result, synchronize_session=False)
            if count != 1:
                raise HTTPException(409, "视频或封面已变化，请刷新后重试")
            db.commit()
            keep = True
        # Existing orphan cleanup retires the old set after restart. Active players can
        # continue fetching their original VTT and sheets until then.
        return result
    finally:
        if not keep:
            thumbnails.remove_cover_thumbnails(new.name)


def repair_status():
    with database.SessionLocal() as db:
        job_id = db.query(models.BackgroundJob.job_id).filter_by(kind=REPAIR).order_by(
            models.BackgroundJob.created_at.desc()
        ).limit(1).scalar()
    return job_lifecycle.get_job_snapshot(REPAIR, job_id) if job_id else None


def begin_repair(background_tasks):
    if not _job_lock.acquire(blocking=False):
        raise HTTPException(409, "已有修复任务正在运行")
    try:
        _cancel.clear()
        job = dict(job_id=uuid4().hex, status="queued", total=0, checked=0, replaced=0, failed=0)
        job_lifecycle.record_job(REPAIR, job)
        background_tasks.add_task(_run_repair, job)
        return job.copy()
    except Exception:
        _job_lock.release()
        raise


def cancel_repair():
    _cancel.set()


def _run_repair(job):
    try:
        with database.SessionLocal() as db:
            ids = [row.id for row in db.query(models.Media.id).filter(
                models.Media.media_type == "video", models.Media.is_missing.is_(False),
                models.Media.cover_source.in_(AUTO_SOURCES) |
                (models.Media.cover_source.is_(None) & models.Media.cover_path.is_(None)),
            ).order_by(models.Media.id)]
        job.update(status="running", total=len(ids))
        job_lifecycle.record_job(REPAIR, job)
        for media_id in ids:
            if _cancel.is_set():
                break
            try:
                if change_cover(media_id, repair=True):
                    job["replaced"] += 1
            except Exception:
                job["failed"] += 1
                logger.warning("Video cover repair failed for media %s", media_id, exc_info=True)
            job["checked"] += 1
            if job["checked"] % 10 == 0:
                job_lifecycle.record_job(REPAIR, job)
        job["status"] = "canceled" if _cancel.is_set() else "completed"
    except Exception:
        job["status"] = "failed"
        logger.exception("Video cover repair failed")
    finally:
        try:
            job_lifecycle.record_job(REPAIR, job, finished=True)
        finally:
            _job_lock.release()
