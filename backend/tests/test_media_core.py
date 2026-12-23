import os
import tempfile
import unittest
import zipfile
from datetime import datetime
from unittest import mock

from PIL import Image
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from fastapi import HTTPException, Response
from fastapi.responses import FileResponse

from app import media_cleanup, models, scanner, schemas
from app.dedup import classify as dedup_classify
from app.dedup import fingerprint as dedup_fingerprint
from app.dedup import merge as dedup_merge
from app.routers import dedup as dedup_routes
from app.routers import media as media_routes
from app.services import thumbnails


class MediaCoreTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
        event.listen(self.engine, "connect", self._enable_foreign_keys)
        models.Base.metadata.create_all(bind=self.engine)
        self.Session = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)

    @staticmethod
    def _enable_foreign_keys(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    def test_media_metadata_and_tags_are_persisted(self):
        db = self.Session()
        try:
            folder = models.Folder(path="D:\\Library", scan_mode="auto")
            media = models.Media(
                folder=folder,
                title="chapter.cbz",
                relative_path="chapter.cbz",
                absolute_path="D:\\Library\\chapter.cbz",
                media_type="manga",
                extension=".cbz",
                file_size=1024,
                page_count=24,
                rating=4,
                favorite=True,
                view_status="viewing",
                progress=3,
                last_opened_at=datetime.utcnow(),
                source_site="example",
                source_url="https://example.test/item/1",
            )
            media.tags.append(models.Tag(name="作者A"))
            media.tags.append(models.Tag(name="已整理"))
            db.add(folder)
            db.commit()

            saved = db.query(models.Media).one()
            self.assertEqual(saved.page_count, 24)
            self.assertEqual(saved.rating, 4)
            self.assertTrue(saved.favorite)
            self.assertEqual(saved.view_status, "viewing")
            self.assertEqual(saved.progress, 3)
            self.assertEqual({tag.name for tag in saved.tags}, {"作者A", "已整理"})
        finally:
            db.close()

    def test_x_timeline_keeps_attachments_in_order_across_pages_and_shared_files(self):
        with self.Session() as db:
            for key, url, date in [(1, "old", 1), (2, "new", 2), (3, "shared", 3)]:
                db.add(models.XPost(id=key, tweet_id=str(key), url=url,
                                    posted_at=datetime(2025, 1, date), media_count=3))
            for key, url in enumerate(["new", "old", "new", "new", None], 1):
                db.add(models.Media(id=key, absolute_path=f"/{key}", source_url=url,
                                    source_site="x" if url else None, width=1, height=1,
                                    media_type="image", created_at=datetime(2025, 1, 4)))
            db.flush()
            for media, post, index in [(1, 3, 0), (1, 2, 1), (2, 1, 0), (3, 2, 2), (4, 2, 0)]:
                db.add(models.XMediaItem(library_media_id=media, post_id=post, media_index=index))
            db.commit()

            response = Response()
            items = [item for offset in (0, 2, 4) for item in media_routes.list_media(
                response=response, limit=2, offset=offset, db=db)]
            self.assertEqual(response.headers["x-total-count"], "5")
            self.assertEqual([item.id for item in items], [5, 4, 1, 3, 2])
            self.assertEqual([item.post_index for item in items[1:4]], [0, 1, 2])
            self.assertEqual(items[2].posted_at, datetime(2025, 1, 2))
            self.assertEqual(items[2].created_at, datetime(2025, 1, 4))
            added = media_routes.list_media(response=response, sort="added", db=db)
            self.assertEqual([item.id for item in added], [5, 4, 3, 2, 1])
            mobile = media_routes.list_mobile_media(response=response, _=None, db=db)
            self.assertEqual([item.id for item in mobile], [5, 4, 1, 3, 2])

    def test_media_list_exposes_filtered_total_before_pagination(self):
        db = self.Session()
        try:
            folder = models.Folder(path="D:\\Library", scan_mode="auto")
            db.add(folder)
            for index, media_type in enumerate(("video", "video", "manga"), start=1):
                db.add(models.Media(
                    folder=folder,
                    title=f"item-{index}",
                    relative_path=f"item-{index}",
                    absolute_path=f"D:\\Library\\item-{index}",
                    media_type=media_type,
                    extension=".mp4" if media_type == "video" else ".cbz",
                    file_size=100,
                ))
            db.commit()

            response = Response()
            items = media_routes.list_media(
                response=response,
                media_type="video",
                limit=1,
                offset=1,
                db=db,
            )

            self.assertEqual(len(items), 1)
            self.assertEqual(response.headers["x-total-count"], "2")
            self.assertIn("X-Total-Count", response.headers["access-control-expose-headers"])
            self.assertIn("X-Hidden-Duplicates-Count", response.headers["access-control-expose-headers"])
        finally:
            db.close()

    def test_video_collections_group_before_paging_and_keep_root_and_filter_scope(self):
        with self.Session() as db:
            roots = [models.Folder(path=path) for path in ("one", "two")]
            db.add_all(roots)
            db.flush()
            for index, path in enumerate([
                "Artist_%/vol.1/a.mp4", "one.mp4", r"Artist_%\vol.2\b.mp4",
                "Artist_%/c.mp4", "Artist_%/d.mp4", "two.mp4", "ArtistXX/other.mp4",
                "Artist_%/hidden.mp4", "Artist_%/clip.jpg",
            ], 1):
                db.add(models.Media(
                    id=index, title=f"clip{index}", relative_path=path, absolute_path=f"/{index}",
                    folder=roots[int(index in (4, 5))], media_type="image" if index == 9 else "video",
                    favorite=index in (1, 4, 5), cover_path=f"{index}.jpg", width=1, height=1, duration=1,
                    duplicate_status="dedup_excluded" if index == 8 else "unique",
                ))
            db.commit()
            response = Response()

            def browse(**kwargs):
                return media_routes.list_media(response=response, db=db, sort="title",
                                               media_type="video", **kwargs)

            cards = [row for offset in (0, 2, 4) for row in browse(group_videos=True, limit=2, offset=offset)]
            self.assertEqual(response.headers["X-Total-Count"], "5")
            self.assertEqual(response.headers["X-Video-Count"], "7")
            first, second = [f"{root.id}:Artist_%" for root in roots]
            self.assertEqual([row.id for row in cards], [first, 2, second, 6, 7])
            self.assertEqual(cards[0].covers, ["1.jpg", "3.jpg"])
            self.assertEqual(cards[0].count, 2)
            self.assertEqual([row.id for row in browse(video_collection=first)], [1, 3])
            self.assertEqual([row.id for row in browse(video_collection=first, favorite=True)], [1])
            self.assertEqual([row.id for row in browse(group_videos=True, favorite=True)], [1, second])
            self.assertEqual([row.id for row in browse()], list(range(1, 8)))
            self.assertEqual(browse(video_collection="invalid"), [])

    def test_pending_and_suspected_duplicates_remain_visible_while_excluded_stays_hidden(self):
        db = self.Session()
        try:
            folder = models.Folder(path="D:\\Library", scan_mode="image")
            db.add(folder)
            statuses = [
                "unique",
                "checking",
                "dedup_pending",
                "strong_duplicate",
                "suspected_duplicate",
                "weak_suspected",
                "dedup_excluded",
            ]
            for index, status in enumerate(statuses):
                db.add(models.Media(
                    folder=folder,
                    title=f"dup-{status}",
                    relative_path=f"dup-{index}.jpg",
                    absolute_path=f"D:\\Library\\dup-{index}.jpg",
                    media_type="image",
                    extension=".jpg",
                    file_size=100 + index,
                    is_missing=False,
                    duplicate_status=status,
                ))
            db.commit()

            response = Response()
            items = media_routes.list_media(response=response, db=db)
            returned_statuses = {item.duplicate_status for item in items}
            self.assertEqual(
                returned_statuses,
                {"unique", "checking", "dedup_pending", "strong_duplicate", "suspected_duplicate", "weak_suspected"},
            )
            self.assertEqual(response.headers["x-total-count"], "6")
            self.assertEqual(response.headers["x-hidden-duplicates-count"], "0")

            mobile_response = Response()
            mobile_items = media_routes.list_mobile_media(response=mobile_response, _=None, db=db)
            self.assertEqual(len(mobile_items), 6)
            self.assertNotIn("dedup_excluded", {item.duplicate_status for item in mobile_items})

            all_response = Response()
            all_items = media_routes.list_media(response=all_response, include_hidden_duplicates=True, db=db)
            self.assertEqual(len(all_items), 7)
        finally:
            db.close()

    def test_mobile_media_pagination_preserves_legacy_full_array(self):
        db = self.Session()
        try:
            folder = models.Folder(path="D:\\Mobile", scan_mode="manga")
            db.add(folder)
            for index in range(5):
                db.add(models.Media(
                    folder=folder,
                    title=f"mobile-{index}",
                    relative_path=f"mobile-{index}.cbz",
                    absolute_path=f"D:\\Mobile\\mobile-{index}.cbz",
                    media_type="manga",
                    extension=".cbz",
                    file_size=100,
                    is_missing=False,
                    duplicate_status="unique",
                ))
            db.commit()

            legacy_response = Response()
            legacy = media_routes.list_mobile_media(response=legacy_response, _=None, db=db)
            self.assertEqual(len(legacy), 5)
            self.assertEqual(legacy_response.headers["x-total-count"], "5")

            paged_response = Response()
            paged = media_routes.list_mobile_media(
                response=paged_response,
                limit=2,
                offset=2,
                _=None,
                db=db,
            )
            self.assertEqual(len(paged), 2)
            self.assertEqual(paged_response.headers["x-total-count"], "5")
            self.assertEqual([item.title for item in paged], ["mobile-2", "mobile-1"])
        finally:
            db.close()

    def test_image_metadata_reads_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            image_path = os.path.join(tmp, "cover.jpg")
            Image.new("RGB", (320, 480), color=(20, 40, 60)).save(image_path)

            metadata = scanner.get_image_metadata(image_path)

            self.assertEqual(metadata["width"], 320)
            self.assertEqual(metadata["height"], 480)

    def test_manga_page_count_supports_directory_and_cbz(self):
        with tempfile.TemporaryDirectory() as tmp:
            Image.new("RGB", (10, 10)).save(os.path.join(tmp, "001.jpg"))
            Image.new("RGB", (10, 10)).save(os.path.join(tmp, "002.png"))
            os.makedirs(os.path.join(tmp, ".he_cover"))
            Image.new("RGB", (10, 10)).save(os.path.join(tmp, ".he_cover", "cover.jpg"))
            with open(os.path.join(tmp, "notes.txt"), "w", encoding="utf-8") as f:
                f.write("not a page")

            self.assertEqual(scanner.count_manga_pages(tmp, ".dir"), 2)

            cbz_path = os.path.join(tmp, "book.cbz")
            with zipfile.ZipFile(cbz_path, "w") as archive:
                archive.write(os.path.join(tmp, "001.jpg"), "001.jpg")
                archive.write(os.path.join(tmp, "002.png"), "002.png")
                archive.write(os.path.join(tmp, "notes.txt"), "notes.txt")

            self.assertEqual(scanner.count_manga_pages(cbz_path, ".cbz"), 2)

    def test_video_progress_can_drive_view_status(self):
        db = self.Session()
        try:
            folder = models.Folder(path="D:\\Videos", scan_mode="video")
            media = models.Media(
                folder=folder,
                title="clip.mp4",
                relative_path="clip.mp4",
                absolute_path="D:\\Videos\\clip.mp4",
                media_type="video",
                extension=".mp4",
                file_size=2048,
                duration=100,
                progress=0,
                view_status="unviewed",
            )
            db.add(folder)
            db.commit()

            saved = db.query(models.Media).one()
            saved.progress = 40
            ratio = saved.progress / saved.duration
            saved.view_status = "viewed" if ratio >= 0.95 else "viewing"
            db.commit()

            self.assertEqual(saved.view_status, "viewing")

            saved.progress = 96
            ratio = saved.progress / saved.duration
            saved.view_status = "viewed" if ratio >= 0.95 else "viewing"
            db.commit()

            self.assertEqual(saved.view_status, "viewed")
        finally:
            db.close()

    def test_folder_media_delete_detaches_cross_table_references(self):
        db = self.Session()
        try:
            folder = models.Folder(path="D:\\Imported", scan_mode="image")
            media_a = models.Media(
                folder=folder,
                title="a.jpg",
                relative_path="a.jpg",
                absolute_path="D:\\Imported\\a.jpg",
                media_type="image",
                extension=".jpg",
                file_size=100,
            )
            media_b = models.Media(
                folder=folder,
                title="b.jpg",
                relative_path="b.jpg",
                absolute_path="D:\\Imported\\b.jpg",
                media_type="image",
                extension=".jpg",
                file_size=100,
            )
            source = models.XImportSource(name="X")
            post = models.XPost(source=source, tweet_id="1", url="https://x.test/1")
            post.media_items.append(
                models.XMediaItem(
                    media_index=0,
                    media_type="photo",
                    remote_url="https://x.test/a.jpg",
                    status="downloaded",
                )
            )
            db.add_all([folder, source])
            db.commit()

            media_ids = [media_a.id, media_b.id]
            x_item = db.query(models.XMediaItem).one()
            x_item.library_media_id = media_a.id
            db.add(
                models.DuplicateCandidate(
                    existing_media_id=media_a.id,
                    candidate_media_id=media_b.id,
                    level="suspected_duplicate",
                    similarity=90,
                )
            )
            db.commit()

            db.delete(folder)
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()

            media_cleanup.detach_media_references(db, media_ids)
            db.delete(folder)
            db.commit()

            self.assertEqual(db.query(models.Media).count(), 0)
            self.assertIsNone(db.query(models.XMediaItem).one().library_media_id)
            self.assertEqual(db.query(models.DuplicateCandidate).count(), 0)
        finally:
            db.close()

    def test_dedup_merge_transfers_x_media_reference_to_surviving_media(self):
        db = self.Session()
        try:
            folder = models.Folder(path="D:\\Imported", scan_mode="image")
            existing = models.Media(
                folder=folder,
                title="keep.jpg",
                relative_path="keep.jpg",
                absolute_path="D:\\Imported\\keep.jpg",
                media_type="image",
                extension=".jpg",
                file_size=100,
            )
            candidate = models.Media(
                folder=folder,
                title="candidate.jpg",
                relative_path="candidate.jpg",
                absolute_path="D:\\Imported\\candidate.jpg",
                media_type="image",
                extension=".jpg",
                file_size=100,
            )
            source = models.XImportSource(name="X")
            post = models.XPost(source=source, tweet_id="1", url="https://x.test/1")
            x_item = models.XMediaItem(
                post=post,
                media_index=0,
                media_type="photo",
                remote_url="https://x.test/candidate.jpg",
                status="downloaded",
            )
            db.add_all([folder, source, existing, candidate, x_item])
            db.flush()
            x_item.library_media_id = candidate.id
            pair = models.DuplicateCandidate(
                existing_media_id=existing.id,
                candidate_media_id=candidate.id,
                level="suspected_duplicate",
                similarity=90,
            )
            db.add(pair)
            db.commit()

            dedup_merge.apply_action(db, pair, dedup_merge.ACTION_KEEP_EXISTING)

            self.assertEqual(db.query(models.Media).count(), 2)
            self.assertEqual(db.query(models.XMediaItem).one().library_media_id, existing.id)
            saved_candidate = db.query(models.Media).filter(models.Media.id == candidate.id).one()
            self.assertEqual(saved_candidate.duplicate_status, "dedup_excluded")
            self.assertEqual(pair.status, "merged")
            self.assertEqual(pair.candidate_media_id, candidate.id)
        finally:
            db.close()

    def test_dedup_replace_path_requires_missing_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            existing_path = os.path.join(tmp, "existing.jpg")
            candidate_path = os.path.join(tmp, "candidate.jpg")
            Image.new("RGB", (10, 10)).save(existing_path)
            Image.new("RGB", (10, 10)).save(candidate_path)

            db = self.Session()
            try:
                folder = models.Folder(path=tmp, scan_mode="image")
                existing = models.Media(
                    folder=folder,
                    title="existing.jpg",
                    relative_path="existing.jpg",
                    absolute_path=existing_path,
                    media_type="image",
                    extension=".jpg",
                    file_size=100,
                )
                candidate = models.Media(
                    folder=folder,
                    title="candidate.jpg",
                    relative_path="candidate.jpg",
                    absolute_path=candidate_path,
                    media_type="image",
                    extension=".jpg",
                    file_size=100,
                )
                pair = models.DuplicateCandidate(
                    existing_media_id=1,
                    candidate_media_id=2,
                    level="strong_duplicate",
                    similarity=99,
                )
                db.add_all([folder, existing, candidate])
                db.flush()
                pair.existing_media_id = existing.id
                pair.candidate_media_id = candidate.id
                db.add(pair)
                db.commit()

                with self.assertRaisesRegex(ValueError, "已有文件丢失"):
                    dedup_merge.apply_action(db, pair, dedup_merge.ACTION_REPLACE_PATH)

                self.assertEqual(existing.absolute_path, existing_path)
                self.assertEqual(pair.status, "pending")
            finally:
                db.close()

    def test_dedup_delete_rejects_path_outside_library_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            library_root = os.path.join(tmp, "library")
            os.makedirs(library_root)
            outside_path = os.path.join(tmp, "outside.jpg")
            Image.new("RGB", (10, 10)).save(outside_path)

            db = self.Session()
            try:
                folder = models.Folder(path=library_root, scan_mode="image")
                media = models.Media(
                    folder=folder,
                    title="outside.jpg",
                    relative_path="../outside.jpg",
                    absolute_path=outside_path,
                    media_type="image",
                    extension=".jpg",
                    file_size=os.path.getsize(outside_path),
                )
                db.add(folder)
                db.commit()

                with self.assertRaises(HTTPException) as ctx:
                    dedup_routes.delete_media_file(
                        media.id,
                        schemas.DedupDeleteFileRequest(confirm=True),
                        db,
                    )
                self.assertEqual(ctx.exception.status_code, 409)
                self.assertTrue(os.path.exists(outside_path))
            finally:
                db.close()

    def test_audio_fingerprint_and_classification(self):
        with tempfile.TemporaryDirectory() as tmp:
            left_path = os.path.join(tmp, "left.mp3")
            right_path = os.path.join(tmp, "right.mp3")
            payload = (b"ID3" + bytes(range(256))) * 1024
            with open(left_path, "wb") as fp:
                fp.write(payload)
            with open(right_path, "wb") as fp:
                fp.write(payload)

            left = models.Media(
                title="left.mp3",
                relative_path="left.mp3",
                absolute_path=left_path,
                media_type="audio",
                extension=".mp3",
                file_size=len(payload),
            )
            right = models.Media(
                title="right.mp3",
                relative_path="right.mp3",
                absolute_path=right_path,
                media_type="audio",
                extension=".mp3",
                file_size=len(payload),
            )
            left_fp = dedup_fingerprint.fingerprint_for_media(left)
            right_fp = dedup_fingerprint.fingerprint_for_media(right)
            self.assertIsNotNone(left_fp)
            self.assertIsNotNone(right_fp)

            level, similarity, reasons = dedup_classify.classify(
                dedup_classify.FingerprintLite(**{
                    key: getattr(left_fp, key)
                    for key in dedup_classify.FingerprintLite.__dataclass_fields__
                }),
                dedup_classify.FingerprintLite(**{
                    key: getattr(right_fp, key)
                    for key in dedup_classify.FingerprintLite.__dataclass_fields__
                }),
            )
            self.assertEqual(level, dedup_classify.LEVEL_STRONG)
            self.assertEqual(similarity, 95)
            self.assertTrue(reasons)

    def test_dedup_page_filters_before_limit_and_batch_resolves(self):
        db = self.Session()
        try:
            folder = models.Folder(path="D:\\Library", scan_mode="auto")
            media_rows = []
            for index, media_type in enumerate(("video", "video", "image", "image"), start=1):
                media_rows.append(models.Media(
                    folder=folder,
                    title=f"item-{index}",
                    relative_path=f"item-{index}",
                    absolute_path=f"D:\\Library\\item-{index}",
                    media_type=media_type,
                    extension=".mp4" if media_type == "video" else ".jpg",
                    file_size=100 + index,
                ))
            db.add(folder)
            db.flush()
            video_pair = models.DuplicateCandidate(
                existing_media_id=media_rows[0].id,
                candidate_media_id=media_rows[1].id,
                level="strong_duplicate",
                similarity=99,
            )
            image_pair = models.DuplicateCandidate(
                existing_media_id=media_rows[2].id,
                candidate_media_id=media_rows[3].id,
                level="suspected_duplicate",
                similarity=75,
            )
            db.add_all([video_pair, image_pair])
            db.commit()

            page = dedup_routes.paged_duplicate_candidates(
                media_type="image",
                limit=1,
                offset=0,
                db=db,
            )
            self.assertEqual(page["total"], 1)
            self.assertEqual(len(page["items"]), 1)
            self.assertEqual(page["items"][0]["id"], image_pair.id)

            result = dedup_routes.batch_resolve_duplicate_candidates(
                schemas.DedupBatchActionRequest(
                    pair_ids=[video_pair.id, image_pair.id],
                    action="keep_both",
                ),
                db,
            )
            self.assertEqual(result, {"processed": 2, "skipped": 0})
            self.assertEqual(
                db.query(models.DuplicateCandidate)
                .filter(models.DuplicateCandidate.status == "pending")
                .count(),
                0,
            )
        finally:
            db.close()

    def test_manga_page_thumbnail_generation_and_cleanup(self):
        db = self.Session()
        try:
            with tempfile.TemporaryDirectory() as tmp_media, tempfile.TemporaryDirectory() as tmp_thumb:
                cbz_path = os.path.join(tmp_media, "test.cbz")
                img = Image.new("RGB", (400, 600), color="blue")
                page_img_path = os.path.join(tmp_media, "001.jpg")
                img.save(page_img_path, "JPEG")
                with zipfile.ZipFile(cbz_path, "w") as archive:
                    archive.write(page_img_path, "001.jpg")

                folder = models.Folder(path=tmp_media, scan_mode="manga")
                media = models.Media(
                    folder=folder,
                    title="test.cbz",
                    relative_path="test.cbz",
                    absolute_path=cbz_path,
                    media_type="manga",
                    extension=".cbz",
                    page_count=1,
                )
                db.add(folder)
                db.add(media)
                db.commit()

                with (
                    mock.patch.object(media_routes, "THUMBNAIL_DIR", tmp_thumb),
                    mock.patch.object(thumbnails, "THUMBNAIL_DIR", tmp_thumb),
                ):
                    # Request thumbnail
                    res = media_routes.get_manga_page(media.id, 0, thumbnail=True, db=db)
                    self.assertIsInstance(res, FileResponse)
                    self.assertEqual(res.headers.get("Cache-Control"), "private, max-age=604800, immutable")
                    self.assertEqual(res.media_type, "image/jpeg")

                    expected_thumb = os.path.join(tmp_thumb, f"manga_page_{media.id}_0_v2.jpg")
                    self.assertTrue(os.path.exists(expected_thumb))

                    # Verify thumbnail image dimensions
                    with Image.open(expected_thumb) as thumb_img:
                        self.assertLessEqual(thumb_img.width, 200)
                        self.assertLessEqual(thumb_img.height, 280)

                    # Second call hits disk cache
                    cached_res = media_routes.get_manga_page(media.id, 0, thumbnail=True, db=db)
                    self.assertIsInstance(cached_res, FileResponse)

                    # Full image call returns standard Response (not thumbnail FileResponse)
                    full_res = media_routes.get_manga_page(media.id, 0, thumbnail=False, db=db)
                    self.assertIsInstance(full_res, Response)
                    self.assertEqual(full_res.headers.get("Cache-Control"), "private, max-age=86400")

                    # Test thumbnail cleanup
                    thumbnails.remove_manga_page_thumbnails(media.id)
                    self.assertFalse(os.path.exists(expected_thumb))
        finally:
            db.close()

    def test_cleanup_orphaned_thumbnails_preserves_manga_pages_and_sprites(self):
        db = self.Session()
        try:
            with tempfile.TemporaryDirectory() as tmp_thumb:
                folder = models.Folder(path="/media", scan_mode="auto")
                db.add(folder)
                db.flush()
                manga = models.Media(
                    folder_id=folder.id,
                    title="Manga 1",
                    relative_path="m1.cbz",
                    absolute_path="/media/m1.cbz",
                    media_type="manga",
                    extension=".cbz",
                    cover_path="thumb_m_1.jpg",
                )
                video = models.Media(
                    folder_id=folder.id,
                    title="Video 1",
                    relative_path="v1.mp4",
                    absolute_path="/media/v1.mp4",
                    media_type="video",
                    extension=".mp4",
                    cover_path="thumb_v_abc_123.45.jpg",
                )
                db.add_all([manga, video])
                db.commit()

                keep_files = [
                    "thumb_m_1.jpg",
                    "thumb_v_abc_123.45.jpg",
                    "thumb_v_abc_123.45_0.jpg",
                    "thumb_v_abc_123.45.vtt",
                    f"manga_page_{manga.id}_0_v2.jpg",
                    f"manga_page_{manga.id}_12_v2.jpg",
                ]
                drop_files = [
                    "thumb_orphan_999.jpg",
                    f"manga_page_{manga.id + 999}_0_v2.jpg",
                    f"manga_page_{manga.id}_0.jpg",
                ]
                for name in keep_files + drop_files:
                    with open(os.path.join(tmp_thumb, name), "wb") as fp:
                        fp.write(b"x")
                os.makedirs(os.path.join(tmp_thumb, "manga_pages"), exist_ok=True)

                with (
                    mock.patch.object(thumbnails, "THUMBNAIL_DIR", tmp_thumb),
                    mock.patch.object(thumbnails.database, "SessionLocal", self.Session),
                ):
                    thumbnails.cleanup_orphaned_thumbnails()

                for name in keep_files:
                    self.assertTrue(os.path.exists(os.path.join(tmp_thumb, name)), f"expected kept: {name}")
                for name in drop_files:
                    self.assertFalse(os.path.exists(os.path.join(tmp_thumb, name)), f"expected removed: {name}")
                self.assertTrue(os.path.isdir(os.path.join(tmp_thumb, "manga_pages")))
        finally:
            db.close()

    def test_manga_page_zero_respects_explicit_viewing(self):
        db = self.Session()
        try:
            folder = models.Folder(path="/media", scan_mode="auto")
            db.add(folder)
            media = models.Media(
                folder=folder,
                title="multipage-manga",
                relative_path="multipage.cbz",
                absolute_path="/media/multipage.cbz",
                media_type="manga",
                extension=".cbz",
                file_size=1024,
                page_count=20,
                progress=5,
                view_status="viewing",
            )
            db.add(media)
            db.commit()

            # Normal progress=0 resets to unviewed if view_status not specified
            updated = media_routes.update_media(media.id, schemas.MediaUpdate(progress=0), db=db)
            self.assertEqual(updated.progress, 0)
            self.assertEqual(updated.view_status, "unviewed")

            # But explicit view_status='viewing' alongside progress=0 is respected
            updated2 = media_routes.update_media(
                media.id,
                schemas.MediaUpdate(progress=0, view_status="viewing"),
                db=db,
            )
            self.assertEqual(updated2.progress, 0)
            self.assertEqual(updated2.view_status, "viewing")
        finally:
            db.close()

    def test_search_matches_artist_metadata_xpost_synonyms_rating_and_random_seed(self):
        db = self.Session()
        try:
            folder = models.Folder(path="D:\\SearchLib", scan_mode="auto")
            db.add(folder)
            db.flush()

            manga = models.Media(
                folder_id=folder.id,
                title="[CircleA] Random Title",
                artist="ArtistAlpha",
                relative_path="manga1.cbz",
                absolute_path="D:\\SearchLib\\manga1.cbz",
                media_type="manga",
                extension=".cbz",
                file_size=100,
                rating=5,
                view_status="viewed",
                is_missing=False,
            )
            x_video = models.Media(
                folder_id=folder.id,
                title="clip_001",
                relative_path="x/clip_001.mp4",
                absolute_path="D:\\SearchLib\\clip_001.mp4",
                media_type="video",
                extension=".mp4",
                file_size=200,
                rating=2,
                view_status="unviewed",
                source_site="x",
                is_missing=False,
            )
            synonym_manga = models.Media(
                folder_id=folder.id,
                title="幼馴染との日々",
                relative_path="syn.cbz",
                absolute_path="D:\\SearchLib\\syn.cbz",
                media_type="manga",
                extension=".cbz",
                file_size=150,
                rating=4,
                view_status="viewing",
                is_missing=False,
            )
            db.add_all([manga, x_video, synonym_manga])
            db.flush()

            db.add(models.MangaMetadataProfile(
                media_id=manga.id,
                parsed_circle="CircleBeta",
                parody="BlueArchive",
                external_tags='["wholesome"]',
            ))
            x_src = models.XImportSource(name="src")
            db.add(x_src)
            db.flush()
            x_post = models.XPost(
                source_id=x_src.id,
                tweet_id="t1",
                url="https://x.com/u/1",
                author_screen_name="IllustratorX",
                author_name="画师X",
                full_text="Sketch animation showcase",
            )
            db.add(x_post)
            db.flush()
            db.add(models.XMediaItem(
                post_id=x_post.id,
                media_index=0,
                media_type="video",
                remote_url="https://x.com/v.mp4",
                library_media_id=x_video.id,
            ))
            db.commit()

            # Match artist & metadata_profile parody
            self.assertEqual([m.id for m in media_routes.list_media(Response(), search="ArtistAlpha", db=db)], [manga.id])
            self.assertEqual([m.id for m in media_routes.list_media(Response(), search="BlueArchive", db=db)], [manga.id])
            # Match XPost full_text and author
            self.assertEqual([m.id for m in media_routes.list_media(Response(), search="Sketch", db=db)], [x_video.id])
            self.assertEqual([m.id for m in media_routes.list_media(Response(), search="IllustratorX", db=db)], [x_video.id])
            # Match synonym expansion (青梅竹马 -> 幼馴染)
            self.assertEqual([m.id for m in media_routes.list_media(Response(), search="青梅竹马", db=db)], [synonym_manga.id])
            # Min rating filter
            high_rated = media_routes.list_media(Response(), min_rating=4, db=db)
            self.assertEqual({m.id for m in high_rated}, {manga.id, synonym_manga.id})
            # Deterministic random sort with seed
            r1 = [m.id for m in media_routes.list_media(Response(), sort="random", seed=12345, db=db)]
            r2 = [m.id for m in media_routes.list_media(Response(), sort="random", seed=12345, db=db)]
            self.assertEqual(r1, r2)
            self.assertEqual(set(r1), {manga.id, x_video.id, synonym_manga.id})
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()

