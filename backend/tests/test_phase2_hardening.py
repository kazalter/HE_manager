"""Regression tests for Phase 2 concurrency, FTS5 rowid, SSRF/security, and leak fixes."""
from io import BytesIO
import os
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import ai_config, auth, creators, database, main, models
from app.services import assistant_runtime_logs, backup, login_throttle, media_fts, url_guard
from app.services.auto_sync import locks as auto_sync_locks
from app.x_import import importer as x_importer, sync as x_sync


class Phase2HardeningTest(unittest.TestCase):
    def test_url_guard_blocks_file_scheme_and_private_ips(self):
        for bad in (
            "file:///etc/passwd",
            "ftp://example.com/a",
            "http://127.0.0.1:8642/api",
            "http://localhost:8010/healthz",
            "http://169.254.169.254/latest/meta-data",
            "http://192.168.0.101:8010/",
            "http://user:pass@api.deepseek.com",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad}"):
                url_guard.validate_outbound_http_url(bad, resolve_dns=False)

        self.assertEqual(
            url_guard.validate_outbound_http_url("https://api.deepseek.com", resolve_dns=False),
            "https://api.deepseek.com",
        )

    def test_recommend_config_rejects_ssrf_and_requires_admin(self):
        non_admin = models.User(id=2, username="guest", is_admin=False, is_active=True)
        admin = models.User(id=1, username="admin", is_admin=True, is_active=True)
        client = TestClient(main.app)

        with patch("app.auth.authenticate_access_token", return_value=non_admin):
            r = client.put(
                "/ai/recommendations/config",
                json={"base_url": "https://api.deepseek.com"},
                headers={"Authorization": "Bearer fake-guest"},
            )
            self.assertEqual(r.status_code, 403)

        with (
            patch("app.auth.authenticate_access_token", return_value=admin),
            patch.dict(os.environ, {"HE_ALLOW_PRIVATE_OUTBOUND": "0"}),
        ):
            r_ssrf = client.put(
                "/ai/recommendations/config",
                json={"base_url": "http://127.0.0.1:8642"},
                headers={"Authorization": "Bearer fake-admin"},
            )
            self.assertEqual(r_ssrf.status_code, 400)

    def test_media_fts_uses_native_rowid_lookup(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = create_engine(f"sqlite:///{os.path.join(tmpdir, 'fts.db')}")
            models.Base.metadata.create_all(bind=engine)
            media_fts.ensure_fts_table(engine)
            Session = sessionmaker(bind=engine)
            db = Session()
            try:
                folder = models.Folder(path=tmpdir, scan_mode="auto")
                db.add(folder)
                db.flush()
                m = models.Media(
                    id=42, folder_id=folder.id, title="魔法少女",
                    relative_path="a.cbz", absolute_path=os.path.join(tmpdir, "a.cbz"),
                    media_type="manga", extension=".cbz", file_size=10, duplicate_status="unique",
                )
                db.add(m)
                db.commit()
                media_fts.sync_media_fts(db, [42])
                db.commit()
                row = db.execute(text("SELECT rowid, media_id FROM media_fts WHERE rowid = 42")).fetchone()
                self.assertEqual(row, (42, 42))
                plan = str(db.execute(text("EXPLAIN QUERY PLAN DELETE FROM media_fts WHERE rowid = 42")).fetchall())
                self.assertIn("INDEX 0:=", plan)
            finally:
                db.close()
                engine.dispose()

    def test_auto_sync_release_source_respects_owner_token(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(auto_sync_locks, "get_lock_dir", return_value=tmpdir):
                self.assertTrue(auto_sync_locks._try_acquire_source("wnacg", 99))
                tok1 = auto_sync_locks._get_source_token("wnacg", 99)
                auto_sync_locks._release_source("wnacg", 99, owner_token=tok1)
                # Second worker acquires lock
                self.assertTrue(auto_sync_locks._try_acquire_source("wnacg", 99))
                tok2 = auto_sync_locks._get_source_token("wnacg", 99)
                # Stale first worker calling release with tok1 must NOT unlock tok2!
                auto_sync_locks._release_source("wnacg", 99, owner_token=tok1)
                self.assertIn("wnacg:99", auto_sync_locks._active)
                auto_sync_locks._release_source("wnacg", 99, owner_token=tok2)
                self.assertNotIn("wnacg:99", auto_sync_locks._active)

    def test_x_import_latest_job_prefers_queued_active_job_over_old_completed(self):
        old_done = x_importer.ImportJob(
            job_id="old", source_id=77, download_root="/tmp", thumbnail_dir="/tmp",
            status="completed", started_at="2026-12-01T00:00:00",
        )
        new_queued = x_importer.ImportJob(
            job_id="new", source_id=77, download_root="/tmp", thumbnail_dir="/tmp",
            status="queued", started_at=None,
        )
        with x_importer.JOB_LOCK:
            x_importer.JOBS["old"] = old_done
            x_importer.JOBS["new"] = new_queued
        try:
            self.assertEqual(x_importer.latest_job_for_source(77).job_id, "new")
        finally:
            with x_importer.JOB_LOCK:
                x_importer.JOBS.pop("old", None)
                x_importer.JOBS.pop("new", None)

    def test_login_throttle_bounded_and_rightmost_xff(self):
        login_throttle.LOGIN_FAILURES.clear()
        self.addCleanup(login_throttle.LOGIN_FAILURES.clear)

        class Req:
            headers = {"x-forwarded-for": "1.1.1.1, 2.2.2.2"}
            client = type("C", (), {"host": "127.0.0.1"})()

        with patch.object(login_throttle, "_TRUST_FORWARDED_FOR", True):
            self.assertEqual(login_throttle._client_ip(Req()), "2.2.2.2")

        with patch.object(login_throttle, "MAX_THROTTLE_KEYS", 10):
            for i in range(25):
                login_throttle._record_login_failure(f"10.0.0.{i}:u{i}")
            self.assertLessEqual(len(login_throttle.LOGIN_FAILURES), 10)

    def test_revoke_token_evicts_basic_auth_cache_and_password_reset_revokes_tokens(self):
        auth.invalidate_auth_cache()
        engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        models.Base.metadata.create_all(bind=engine)
        Session = sessionmaker(bind=engine)
        db = Session()
        try:
            u = models.User(username="alice", password_hash=auth.hash_password("pw1"), is_admin=True, is_active=True)
            db.add(u)
            db.commit()
            db.refresh(u)
            tok = auth.create_access_token(db, u)

            # Authenticate via Basic using token -> populates _basic_auth_cache
            snap = auth.authenticate_basic_credentials(db, "alice", tok)
            self.assertEqual(snap.id, u.id)
            self.assertIsNotNone(auth.get_cached_basic_user("alice", tok))

            # Revoking token must also evict _basic_auth_cache immediately
            self.assertTrue(auth.revoke_access_token(db, tok))
            self.assertIsNone(auth.get_cached_basic_user("alice", tok))

            # Creating a new token and revoking all user tokens revokes it in DB
            tok2 = auth.create_access_token(db, u)
            self.assertEqual(auth.revoke_user_tokens(db, u.id), 1)
            self.assertEqual(db.query(models.AccessToken).filter_by(user_id=u.id, revoked=False).count(), 0)
            self.assertIsNone(auth.get_cached_request_user(tok2))
        finally:
            db.close()
            engine.dispose()

    def test_assistant_runtime_logs_handles_empty_exc_info_and_flushes(self):
        import logging

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"HE_ASSISTANT_LOG_DIR": tmpdir}):
                handler = assistant_runtime_logs.SafeEventHandler()
                rec = logging.LogRecord("app.test", logging.ERROR, __file__, 1, "boom", (), (None, None, None))
                handler.emit(rec)
                page = assistant_runtime_logs.read_events("all", None, 10)
                self.assertGreaterEqual(len(page.items), 1)

    def test_backup_atomic_and_recognizes_cron_he_library_snapshots(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cron_file = os.path.join(tmpdir, "he-library-20261206T030000Z.db")
            with open(cron_file, "wb") as fp:
                fp.write(b"sqlite")
            items = backup.list_backups(tmpdir)
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["name"], "he-library-20261206T030000Z.db")

    def test_creators_detail_does_not_leak_absolute_path(self):
        engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        models.Base.metadata.create_all(bind=engine)
        Session = sessionmaker(bind=engine)
        db = Session()
        folder = models.Folder(path="/secret/host/dir", scan_mode="auto")
        db.add(folder)
        db.flush()
        db.add(models.Media(
            folder_id=folder.id, title="[Art] Work", artist="Art",
            relative_path="work.cbz", absolute_path="/secret/host/dir/work.cbz",
            media_type="manga", extension=".cbz", file_size=100, duplicate_status="unique",
        ))
        db.commit()
        db.close()

        def override_get_db():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        admin = models.User(id=1, username="admin", is_admin=True, is_active=True)
        main.app.dependency_overrides[database.get_db] = override_get_db
        self.addCleanup(main.app.dependency_overrides.pop, database.get_db, None)
        self.addCleanup(engine.dispose)
        with patch("app.auth.authenticate_access_token", return_value=admin):
            client = TestClient(main.app)
            r = client.get("/mobile/creators/detail?key=a:Art", headers={"Authorization": "Bearer fake"})
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertEqual(len(body["media"]), 1)
            self.assertNotIn("absolute_path", body["media"][0])


if __name__ == "__main__":
    unittest.main()
