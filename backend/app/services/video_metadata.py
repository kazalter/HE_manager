"""Repair missing video metadata after the response, without holding a connection during decode."""
from collections import OrderedDict
import logging
import os
import threading
import time

from .. import database, models, scanner
from .media_operation_guard import project_mutation

logger = logging.getLogger(__name__)
_worker = threading.Lock()
_recent = OrderedDict()


def schedule_repairs(tasks, items):
    candidates = [(m.id, m.absolute_path) for m in items
                  if m.media_type == "video" and not m.is_missing and m.absolute_path
                  and not (m.width and m.height and m.duration)]
    if candidates:
        tasks.add_task(_repair, candidates)


def _repair(candidates):
    if not _worker.acquire(blocking=False):
        return  # Best effort; the next browse or rescan can pick up remaining work.
    try:
        attempts = 0
        for mid, path in candidates:
            if _recent.get((mid, path), 0) > time.monotonic():
                continue
            attempts += 1
            if attempts > 8:
                break
            _recent[mid, path] = time.monotonic() + 900
            _recent.move_to_end((mid, path))
            if len(_recent) > 2048:
                _recent.popitem(last=False)
            try:
                if not os.path.isfile(path):
                    continue
                info = scanner.get_video_metadata(path)
                with project_mutation(), database.SessionLocal() as db:
                    row = db.get(models.Media, mid)
                    if not row or row.absolute_path != path or row.is_missing or row.media_type != "video":
                        continue
                    for key in ("width", "height", "duration"):
                        if not getattr(row, key) and info.get(key):
                            setattr(row, key, info[key])
                    db.commit()
            except Exception:
                logger.warning("Video metadata repair failed for id %s", mid, exc_info=True)
    finally:
        _worker.release()
