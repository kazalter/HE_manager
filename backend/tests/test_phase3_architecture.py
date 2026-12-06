"""Phase 3 tests: media X-Accel-Redirect, shutdown hooks, guard drain, visibility, recommender perf."""
from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request

from app import manga_retrievers, models, recommendations
from app.assistant import operation_jobs, scan_jobs
from app.dedup import worker as dedup_worker
from app.services import media_operation_guard, range_response


def _fake_request(headers: dict[str, str] | None = None, method: str = "GET") -> Request:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    return Request(
        {
            "type": "http",
            "method": method,
            "path": "/stream/1",
            "headers": raw_headers,
            "query_string": b"",
        }
    )


class MediaAccelRedirectTests(unittest.TestCase):
    def test_accel_media_response_encodes_unicode_and_spaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            os.chmod(root, 0o755)
            sub = root / "视频 目录"
            sub.mkdir(mode=0o755)
            os.chmod(sub, 0o755)
            video = sub / "测试 #1 100%.mp4"
            video.write_bytes(b"fake-mp4-data")
            os.chmod(video, 0o644)

            req = _fake_request({"X-HE-Accel-Media": "1"})
            with mock.patch.dict(
                os.environ,
                {"HE_MEDIA_ACCEL_PREFIX": "/_internal_media", "HE_MEDIA_ACCEL_ROOT": str(root)},
            ):
                resp = range_response.accel_media_response(
                    req, str(video), cache_control="private, no-cache"
                )
            self.assertIsNotNone(resp)
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers["Cache-Control"], "private, no-cache")
            self.assertEqual(resp.headers["Accept-Ranges"], "bytes")
            redirect = resp.headers["X-Accel-Redirect"]
            self.assertTrue(redirect.startswith("/_internal_media/"))
            self.assertNotIn(" ", redirect)
            self.assertNotIn("#", redirect)
            self.assertIn("%231", redirect)
            self.assertIn("%25.mp4", redirect)

    def test_accel_media_response_falls_back_when_direct_or_unreadable_or_outside(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "hdd"
            outside = Path(tmp) / "other"
            root.mkdir(mode=0o755)
            outside.mkdir(mode=0o755)
            os.chmod(root, 0o755)
            os.chmod(outside, 0o755)

            good = root / "clip.mp4"
            good.write_bytes(b"abc")
            os.chmod(good, 0o644)

            private_file = root / "secret.mp4"
            private_file.write_bytes(b"abc")
            os.chmod(private_file, 0o600)

            private_dir = root / "priv"
            private_dir.mkdir(mode=0o700)
            os.chmod(private_dir, 0o700)
            in_priv = private_dir / "clip.mp4"
            in_priv.write_bytes(b"abc")
            os.chmod(in_priv, 0o644)

            ext_file = outside / "clip.mp4"
            ext_file.write_bytes(b"abc")
            os.chmod(ext_file, 0o644)

            with mock.patch.dict(
                os.environ,
                {"HE_MEDIA_ACCEL_PREFIX": "/_internal_media", "HE_MEDIA_ACCEL_ROOT": str(root)},
            ):
                # Direct request without Nginx header -> fallback
                self.assertIsNone(range_response.accel_media_response(_fake_request({}), str(good)))
                # Outside root -> fallback
                req = _fake_request({"X-HE-Accel-Media": "1"})
                self.assertIsNone(range_response.accel_media_response(req, str(ext_file)))
                if os.name != "nt":
                    # File missing o+r -> fallback
                    self.assertIsNone(range_response.accel_media_response(req, str(private_file)))
                    # Ancestor dir missing o+x -> fallback
                    self.assertIsNone(range_response.accel_media_response(req, str(in_priv)))


class MediaOperationGuardTests(unittest.TestCase):
    def test_same_thread_reader_fails_immediately_without_waiting(self):
        t0 = time.monotonic()
        with media_operation_guard.project_mutation():
            with self.assertRaises(HTTPException) as exc:
                with media_operation_guard.acquire_media_operation([], [], wait_seconds=2.0):
                    pass
        elapsed = time.monotonic() - t0
        self.assertEqual(exc.exception.status_code, 409)
        self.assertEqual(exc.exception.detail, "assistant_operation_busy")
        self.assertLess(elapsed, 0.5)

    def test_cross_thread_reader_drains_cleanly_within_wait_window(self):
        entered = threading.Event()

        def holder():
            with media_operation_guard.project_mutation():
                entered.set()
                time.sleep(0.12)

        t = threading.Thread(target=holder)
        t.start()
        try:
            self.assertTrue(entered.wait(timeout=1.0))
            t0 = time.monotonic()
            with media_operation_guard.acquire_media_operation([], [], wait_seconds=1.5):
                elapsed = time.monotonic() - t0
            self.assertGreaterEqual(elapsed, 0.08)
            self.assertLess(elapsed, 1.0)
        finally:
            t.join(timeout=2.0)


class GracefulShutdownTests(unittest.TestCase):
    def test_pool_and_worker_shutdown_are_idempotent_and_reusable(self):
        operation_jobs.shutdown_pool(wait=False)
        pool1 = operation_jobs._get_pool()
        self.assertIsNotNone(pool1)
        operation_jobs.shutdown_pool(wait=True)
        pool2 = operation_jobs._get_pool()
        self.assertIsNot(pool1, pool2)
        operation_jobs.shutdown_pool(wait=True)

        scan_jobs.shutdown_pool(wait=False)
        dedup_worker.stop(timeout=1.0)
        self.assertFalse(dedup_worker.is_running())


class RecommenderAndCleanlinessTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        models.Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()
        manga_retrievers.clear_corpus_cache()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def test_corpus_cache_hits_and_invalidates_on_change(self):
        folder = models.Folder(path="/tmp/m", scan_mode="manga")
        self.db.add(folder)
        self.db.flush()
        m1 = models.Media(
            folder_id=folder.id,
            title="魔法少女大冒险",
            extension=".cbz",
            absolute_path="/tmp/m/m1.cbz",
            media_type="manga",
            duplicate_status="unique",
            is_missing=False,
        )
        self.db.add(m1)
        self.db.commit()

        candidates = manga_retrievers.visible_manga(self.db)
        with mock.patch.object(
            manga_retrievers.manga_search,
            "build_field_tokens",
            wraps=manga_retrievers.manga_search.build_field_tokens,
        ) as build_spy:
            manga_retrievers.by_style(candidates, ["魔法"], [], db=self.db)
            self.assertEqual(build_spy.call_count, 1)
            # Second identical call hits corpus cache -> 0 new build_field_tokens calls
            manga_retrievers.by_style(candidates, ["冒险"], [], db=self.db)
            self.assertEqual(build_spy.call_count, 1)
            # Mutating title invalidates cache
            candidates[0].title = "机甲少女传说"
            manga_retrievers.by_style(candidates, ["机甲"], [], db=self.db)
            self.assertEqual(build_spy.call_count, 2)

    def test_visible_manga_defers_embedding_blob(self):
        from sqlalchemy import inspect as sa_inspect

        folder = models.Folder(path="/tmp/m2", scan_mode="manga")
        self.db.add(folder)
        self.db.flush()
        m1 = models.Media(
            folder_id=folder.id,
            title="Test Book",
            extension=".cbz",
            absolute_path="/tmp/m2/m1.cbz",
            media_type="manga",
            duplicate_status="unique",
            is_missing=False,
        )
        self.db.add(m1)
        self.db.flush()
        self.db.add(
            models.MangaAIProfile(
                media_id=m1.id,
                embedding=b"\x00\x00\x80\x3f" * 8,
            )
        )
        self.db.commit()
        self.db.expire_all()

        loaded = manga_retrievers.visible_manga(self.db)
        self.assertEqual(len(loaded), 1)
        self.assertIn("embedding", sa_inspect(loaded[0].ai_profile).unloaded)

    def test_no_inline_dunder_import_for_media_operation_guard(self):
        app_root = Path(__file__).resolve().parents[1] / "app"
        offenders = []
        for py in app_root.rglob("*.py"):
            text = py.read_text(encoding="utf-8")
            if '__import__("app.services.media_operation_guard"' in text:
                offenders.append(str(py))
        self.assertEqual(offenders, [])

    def test_recommend_manga_releases_db_before_deepseek_rerank(self):
        folder = models.Folder(path="/tmp/m3", scan_mode="manga")
        self.db.add(folder)
        self.db.flush()
        m1 = models.Media(
            folder_id=folder.id,
            title="纯爱校园喜剧",
            extension=".cbz",
            absolute_path="/tmp/m3/m1.cbz",
            media_type="manga",
            duplicate_status="unique",
            is_missing=False,
        )
        self.db.add(m1)
        self.db.commit()

        rollback_called = {"count": 0}
        orig_rollback = self.db.rollback

        def track_rollback():
            rollback_called["count"] += 1
            return orig_rollback()

        with (
            mock.patch.object(recommendations, "deepseek_configured", return_value=True),
            mock.patch.object(
                recommendations,
                "parse_preferences",
                return_value=(
                    {"intent": "by_style", "positive_terms": ["纯爱"], "avoid_terms": [], "slots": {}},
                    True,
                    None,
                ),
            ),
            mock.patch.object(recommendations, "ai_rank_and_explain", return_value=({m1.id: "好看"}, None)),
            mock.patch.object(self.db, "rollback", side_effect=track_rollback),
        ):
            res = recommendations.recommend_manga(self.db, "纯爱", 5, [], [])
        self.assertGreaterEqual(rollback_called["count"], 1)
        self.assertEqual(len(res["recommendations"]), 1)
        self.assertEqual(res["recommendations"][0]["media"].title, "纯爱校园喜剧")
