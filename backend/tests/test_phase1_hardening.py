"""Regression tests for Phase 1 P0 hardening, bugfixes, and SQLite indexes."""
from io import BytesIO
import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import auth, database, main, migrations, models, schemas
from app.dedup import fingerprint, merge, worker as dedup_worker
from app.routers import dedup as dedup_routes
from app.services import bd2_runtime, storage_guard
from app.services.external.pawchive import downloader as pawchive_downloader
from tests.assistant_fixtures import assistant_fixture


class Phase1HardeningTest(unittest.TestCase):
    def test_assistant_internal_passes_main_middleware_and_cors_on_401(self):
        f = assistant_fixture(self)
        auth.invalidate_auth_cache()

        def override_get_db():
            with f.factory() as local:
                yield local

        main.app.dependency_overrides[database.get_db] = override_get_db
        self.addCleanup(main.app.dependency_overrides.pop, database.get_db, None)
        with patch.object(database, "SessionLocal", f.factory):
            client = TestClient(main.app)

            # 401 must include CORS + security headers now that CORSMiddleware is outermost.
            unauth = client.get("/media", headers={"Origin": "https://example.test"})
            self.assertEqual(unauth.status_code, 401)
            self.assertEqual(unauth.headers.get("access-control-allow-origin"), "*")
            self.assertEqual(unauth.headers.get("x-content-type-options"), "nosniff")
            self.assertEqual(unauth.headers.get("x-frame-options"), "DENY")

            # /assistant/internal/project-state accepts HE_TOOL_TOKEN through main.app middleware.
            resp = client.post(
                "/assistant/internal/project-state",
                json={"context": f.context.model_dump(mode="json")},
                headers={"Authorization": f"Bearer {f.token}"},
            )
            self.assertEqual(resp.status_code, 200, resp.text)

            # Invalid tool token is still rejected with 401 by the route itself.
            bad = client.post(
                "/assistant/internal/project-state",
                json={"context": f.context.model_dump(mode="json")},
                headers={"Authorization": "Bearer " + ("x" * 40)},
            )
            self.assertEqual(bad.status_code, 401)

            # /bd2/spine/download/status is no longer unauthenticated.
            bd2_unauth = client.get("/bd2/spine/download/status")
            self.assertEqual(bd2_unauth.status_code, 401)
            viewer_import_unauth = client.post("/bd2/spine/download/viewer")
            self.assertEqual(viewer_import_unauth.status_code, 401)

            # /api/ prefix is normalized in _admin_path.
            self.assertTrue(main._admin_path("PUT", "/api/ai/recommendations/config"))
            self.assertTrue(main._admin_path("GET", "/api/bd2/spine/download/status"))

    def test_storage_guard_rejects_unmounted_mnt_dir_even_when_directory_exists(self):
        if os.name == "nt":
            self.skipTest("POSIX /mnt guard test")
        with (
            patch.dict(os.environ, {"HE_REQUIRE_STORAGE_MOUNT": "0", "HE_STORAGE_SENTINEL": ""}, clear=False),
            patch("app.services.storage_guard.os.path.realpath", side_effect=lambda p: p),
            patch("app.services.storage_guard.os.path.exists", side_effect=lambda p: p in {"/mnt/hdd", "/mnt/hdd/manga"}),
            patch("app.services.storage_guard.os.path.ismount", return_value=False),
        ):
            ok, reason = storage_guard.ensure_folder_scannable("/mnt/hdd/manga")
            self.assertFalse(ok)
            self.assertIn("unmounted storage", reason)

    def test_fingerprint_manga_dir_preserves_content_size_and_hits_cache(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            manga_dir = os.path.join(tmpdir, "book")
            os.makedirs(manga_dir)
            total = 0
            for idx in range(3):
                p = os.path.join(manga_dir, f"{idx:03d}.png")
                Image.new("RGB", (40, 40), color=(idx * 50, 100, 150)).save(p)
                total += os.path.getsize(p)

            res = fingerprint.fingerprint_manga_dir(manga_dir)
            self.assertEqual(res.file_size, total)
            self.assertEqual(res.page_count, 3)

            media = models.Media(
                id=1,
                absolute_path=manga_dir,
                media_type="manga",
                extension=".dir",
                file_size=total,
            )
            fp_res = fingerprint.fingerprint_for_media(media)
            self.assertEqual(fp_res.file_size, total)
            record = models.MediaFingerprint(
                media_id=1,
                media_type="manga",
                file_size=fp_res.file_size,
                source_path=fp_res.source_path,
                source_mtime=fp_res.source_mtime,
                hash_first=fp_res.hash_first,
            )
            self.assertTrue(fingerprint.fingerprint_cache_is_fresh(record, media))

    def test_dedup_replace_path_avoids_self_pair_and_uq_collision_and_keep_both_refreshes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = create_engine(
                f"sqlite:///{os.path.join(tmpdir, 'dedup.db')}",
                connect_args={"check_same_thread": False},
            )
            event.listen(engine, "connect", database.set_sqlite_pragma)
            models.Base.metadata.create_all(bind=engine)
            Session = sessionmaker(bind=engine)
            db = Session()
            try:
                folder = models.Folder(path=tmpdir, scan_mode="image")
                db.add(folder)
                db.flush()

                p_b = os.path.join(tmpdir, "b.png")
                p_c = os.path.join(tmpdir, "c.png")
                Image.new("RGB", (16, 16), color="red").save(p_b)
                Image.new("RGB", (16, 16), color="blue").save(p_c)

                m_a = models.Media(
                    folder_id=folder.id, title="A", relative_path="a.png",
                    absolute_path=os.path.join(tmpdir, "missing_a.png"),
                    media_type="image", extension=".png", file_size=10, is_missing=True,
                    duplicate_status="unique",
                )
                m_b = models.Media(
                    folder_id=folder.id, title="B", relative_path="b.png",
                    absolute_path=p_b, media_type="image", extension=".png",
                    file_size=os.path.getsize(p_b), duplicate_status="strong_duplicate",
                )
                m_c = models.Media(
                    folder_id=folder.id, title="C", relative_path="c.png",
                    absolute_path=p_c, media_type="image", extension=".png",
                    file_size=os.path.getsize(p_c), duplicate_status="suspected_duplicate",
                )
                db.add_all([m_a, m_b, m_c])
                db.flush()

                # Existing pair (A, B), plus colliding third-party pairs (C, A) and (C, B).
                p_ab = models.DuplicateCandidate(
                    existing_media_id=m_a.id, candidate_media_id=m_b.id,
                    level="strong_duplicate", similarity=99, status="pending",
                )
                p_ca = models.DuplicateCandidate(
                    existing_media_id=m_c.id, candidate_media_id=m_a.id,
                    level="suspected_duplicate", similarity=75, status="pending",
                )
                p_cb = models.DuplicateCandidate(
                    existing_media_id=m_c.id, candidate_media_id=m_b.id,
                    level="suspected_duplicate", similarity=75, status="pending",
                )
                db.add_all([p_ab, p_ca, p_cb])
                db.commit()

                # Resolving (A, B) with replace_path must not raise IntegrityError or self-pair.
                resp = dedup_routes.resolve_duplicate_candidate(
                    p_ab.id,
                    schemas.DedupActionRequest(action=merge.ACTION_REPLACE_PATH),
                    db=db,
                )
                self.assertEqual(resp["status"], "replaced")
                self.assertEqual(resp["existing"]["id"], m_a.id)
                db.expire_all()
                reloaded = db.get(models.DuplicateCandidate, p_ab.id)
                self.assertIsNone(reloaded.candidate_media_id)
                self.assertNotEqual(reloaded.existing_media_id, reloaded.candidate_media_id)

                # Test keep_both preserves status when another pending pair remains for candidate.
                p_d = os.path.join(tmpdir, "d.png")
                Image.new("RGB", (16, 16), color="green").save(p_d)
                m_d = models.Media(
                    folder_id=folder.id, title="D", relative_path="d.png",
                    absolute_path=p_d, media_type="image", extension=".png",
                    file_size=os.path.getsize(p_d), duplicate_status="strong_duplicate",
                )
                db.add(m_d)
                db.flush()
                pair1 = models.DuplicateCandidate(
                    existing_media_id=m_a.id, candidate_media_id=m_d.id,
                    level="strong_duplicate", similarity=95, status="pending",
                )
                pair2 = models.DuplicateCandidate(
                    existing_media_id=m_c.id, candidate_media_id=m_d.id,
                    level="suspected_duplicate", similarity=75, status="pending",
                )
                db.add_all([pair1, pair2])
                db.commit()

                dedup_routes.resolve_duplicate_candidate(
                    pair1.id,
                    schemas.DedupActionRequest(action=merge.ACTION_KEEP_BOTH),
                    db=db,
                )
                db.expire_all()
                # pair2 (suspected_duplicate) is still pending, so m_d must NOT become "unique".
                self.assertEqual(db.get(models.Media, m_d.id).duplicate_status, "suspected_duplicate")
            finally:
                db.close()
                engine.dispose()

    def test_pawchive_video_thumbnail_failure_tuple_and_favorites_flag(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
            models.Base.metadata.create_all(bind=engine)
            Session = sessionmaker(bind=engine)
            db = Session()
            try:
                folder = models.Folder(path=tmpdir, scan_mode="auto")
                db.add(folder)
                db.flush()
                post = models.PawchivePost(
                    service="fanbox", creator_id="1", post_id="10",
                    title="vid", creator_name="c", source_url="https://pawchive.pw/fanbox/user/1/post/10",
                )
                db.add(post)
                db.flush()
                video_file = os.path.join(tmpdir, "clip.mp4")
                with open(video_file, "wb") as fp:
                    fp.write(b"fake")
                att = models.PawchiveAttachment(
                    post_id=post.id, attachment_key="k1", original_index=0,
                    filename="clip.mp4", media_type="video", status="downloading",
                )
                db.add(att)
                db.commit()

                with (
                    patch("app.services.external.pawchive.downloader.scanner.get_video_thumbnail", return_value=(False, 0, "failed")),
                    patch("app.services.external.pawchive.downloader.THUMBNAIL_DIR", tmpdir),
                ):
                    media_id = pawchive_downloader._admit_media(pawchive_downloader.Path(tmpdir), att, pawchive_downloader.Path(video_file), 4, "abc", db)
                self.assertIsNone(db.get(models.Media, media_id).cover_path)
            finally:
                db.close()
                engine.dispose()

        # Favorites endpoints enforce HE_PAWCHIVE_ENABLED.
        admin = models.User(id=1, username="admin", is_admin=True, is_active=True)
        with (
            patch.dict(os.environ, {"HE_PAWCHIVE_ENABLED": "0"}),
            patch("app.auth.authenticate_access_token", return_value=admin),
        ):
            client = TestClient(main.app)
            r = client.get("/external/pawchive/favorites", headers={"Authorization": "Bearer fake"})
            self.assertEqual(r.status_code, 503)

    def test_bd2_download_status_is_json_serializable_with_active_proc(self):
        fake_proc = MagicMock()
        with bd2_runtime._BD2_STATE_LOCK:
            bd2_runtime._BD2_DOWNLOAD_STATE.clear()
            bd2_runtime._BD2_DOWNLOAD_STATE.update({"status": "cloning", "pct": 42})
            bd2_runtime._BD2_ACTIVE_PROC = fake_proc
        try:
            snap = bd2_runtime._bd2_status_snapshot()
            encoded = json.dumps(snap)
            self.assertIn('"cloning"', encoded)
            self.assertNotIn("proc", snap)
        finally:
            with bd2_runtime._BD2_STATE_LOCK:
                bd2_runtime._BD2_ACTIVE_PROC = None
                bd2_runtime._BD2_DOWNLOAD_STATE.clear()

    def test_opds_and_webdav_do_not_trigger_n_plus_1_after_rollback(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = create_engine(
                "sqlite:///:memory:",
                connect_args={"check_same_thread": False},
                poolclass=StaticPool,
            )
            models.Base.metadata.create_all(bind=engine)
            Session = sessionmaker(bind=engine)
            db = Session()
            user = models.User(username="u", password_hash=auth.hash_password("pw"), is_admin=False, is_active=True)
            folder = models.Folder(path=tmpdir, scan_mode="auto")
            tag = models.Tag(name="T1", namespace="general")
            db.add_all([user, folder, tag])
            db.flush()
            for i in range(10):
                p = os.path.join(tmpdir, f"book_{i}.cbz")
                with open(p, "wb") as fp:
                    fp.write(b"PK\x05\x06" + b"\x00" * 18)
                m = models.Media(
                    folder_id=folder.id, title=f"Book {i}", relative_path=f"book_{i}.cbz",
                    absolute_path=p, media_type="manga", extension=".cbz", file_size=22,
                    page_count=1, duplicate_status="unique",
                )
                m.tags.append(tag)
                db.add(m)
            db.commit()
            token = auth.create_access_token(db, user)
            db.close()

            def override_get_db():
                s = Session()
                try:
                    yield s
                finally:
                    s.close()

            queries = []

            def count_sql(conn, cursor, statement, parameters, context, executemany):
                if statement.lstrip().upper().startswith("SELECT"):
                    queries.append(statement)

            event.listen(engine, "before_cursor_execute", count_sql)
            main.app.dependency_overrides[database.get_db] = override_get_db
            self.addCleanup(main.app.dependency_overrides.pop, database.get_db, None)
            self.addCleanup(engine.dispose)
            auth.invalidate_auth_cache()

            with patch.object(database, "SessionLocal", Session):
                client = TestClient(main.app)
                headers = {"Authorization": f"Bearer {token}"}
                # Warm auth cache
                client.get("/opds", headers=headers)
                queries.clear()
                r_opds = client.get("/opds/books?limit=30", headers=headers)
                self.assertEqual(r_opds.status_code, 200)
                # Expect <= 4 SELECTs (count + media + selectinload tags), NOT 22+!
                self.assertLessEqual(len(queries), 4, f"OPDS N+1 detected: {len(queries)} queries")

                queries.clear()
                r_dav = client.request("PROPFIND", "/webdav/Manga/", headers={**headers, "Depth": "1"})
                self.assertEqual(r_dav.status_code, 207)
                # Expect 1 SELECT for collection media, NOT 11+!
                self.assertLessEqual(len(queries), 2, f"WebDAV N+1 detected: {len(queries)} queries")

    def test_phase1_migration_indexes_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            engine = create_engine(f"sqlite:///{os.path.join(tmpdir, 'idx.db')}")
            models.Base.metadata.create_all(bind=engine)
            with engine.begin() as conn:
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_dup_candidates_status ON duplicate_candidates (status)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_id ON media (id)"))
            with patch.object(migrations, "engine", engine):
                migrations.run_schema_migrations()
            with engine.connect() as conn:
                indexes = {
                    r[0]
                    for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='index'")).fetchall()
                }
                self.assertIn("ix_media_tag_tag_media", indexes)
                self.assertIn("ix_media_artist", indexes)
                self.assertIn("ix_media_visible_type_id", indexes)
                self.assertNotIn("ix_dup_candidates_status", indexes)
                self.assertNotIn("ix_media_id", indexes)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
