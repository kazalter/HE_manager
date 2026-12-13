import importlib
import json
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from app import recommendations, models
from tests.assistant_fixtures import assistant_fixture, business_snapshot


class AssistantReadonlyTests(unittest.TestCase):
    def setUp(self):
        try:
            self.readonly = importlib.import_module("app.assistant.readonly")
        except ModuleNotFoundError:
            self.fail("Assistant read-only tools have not been implemented")
        self.f = assistant_fixture(self)

    def execute(self, name, args=None):
        return self.readonly.execute_read_tool(
            self.f.db, self.f.principal, self.f.context, name, args or {}
        )

    def test_added_date_filter_and_stats_use_same_shanghai_midnights(self):
        from datetime import datetime
        db = self.f.db
        db.query(models.Media).update({models.Media.created_at: datetime(2020, 1, 1)})
        first = db.get(models.Media, 1)
        second = db.get(models.Media, 2)
        first.created_at = datetime(2026, 12, 6, 16)
        second.created_at = datetime(2026, 12, 6, 15, 59, 59, 999999)
        first.file_size = 12345
        db.commit()
        now = datetime(2026, 12, 13, 17, tzinfo=self.readonly.LOCAL)
        before = business_snapshot(self.f.engine)
        with patch.object(self.readonly, "local_now", return_value=now):
            result = self.execute("get_library_stats", {"last_days": 7, "group_by": "day", "include_size": True})
            self.assertEqual(result["total"], 1)
            self.assertEqual(len(result["groups"]), 7)
            self.assertEqual(result["groups"]["2026-12-07"], 1)
            self.assertEqual(result["groups"]["2026-12-13"], 0)
            self.assertNotIn("2026-12-14", result["groups"])
            self.assertEqual(sum(result["groups"].values()), 1)
            self.assertEqual(result["size_bytes"], 12345)
            self.assertEqual(result["added_from"], "2026-12-07")
            self.assertEqual(result["added_through"], "2026-12-13")
            self.assertEqual(self.execute("get_library_stats", {"last_hours": 168})["total"], 2)
            items = self.execute("search_media", {"last_days": 7, "sort": "newest"})["items"]
            self.assertEqual([x["id"] for x in items], [1])
            self.assertEqual(items[0]["added_at"], "2026-12-07T00:00:00+08:00")
            self.assertEqual(self.execute("get_library_stats", {"start_date": "2026-12-06",
                "end_date": "2026-12-06", "group_by": "day"})["groups"], {"2026-12-06": 1})
            self.assertEqual(self.execute("get_library_stats", {"last_days": 7,
                "media_type": "audio"})["total"], 0)
            self.assertEqual(self.execute("get_library_stats", {"period": "last_week"})["total"], 1)
            self.assertEqual(self.execute("get_library_stats", {"period": "today", "group_by": "rating"})["groups"], {})
        self.assertEqual(business_snapshot(self.f.engine), before)

    def test_stats_period_rollover_and_scope(self):
        from datetime import datetime
        now = datetime(2027, 1, 2, 12, tzinfo=self.readonly.LOCAL)
        with patch.object(self.readonly, "local_now", return_value=now):
            result = self.execute("get_library_stats", {"period": "last_month"})
            self.assertEqual(result["added_from"], "2026-12-01")
            self.assertEqual(result["added_through"], "2026-12-31")
        self.assertEqual(self.execute("get_library_stats", {"media_type": "video"})["total"], 60)
        self.assertEqual(self.execute("get_library_stats", {"scope": "all", "group_by": "folder_id"})["total"],
                         self.execute("search_media", {"scope": "all"})["total"])

    def test_statistics_reject_invalid_dates_and_raw_sql(self):
        for params in [
            {"sql": "select 1"}, {"group_by": "absolute_path"}, {"last_days": True},
            {"start_date": "2026-02-29"}, {"period": "today", "last_days": 3},
            {"last_days": 0}, {"start_date": "2026-12-07", "end_date": "2026-12-06"},
        ]:
            with self.assertRaises(HTTPException) as exc:
                self.execute("get_library_stats", params)
            self.assertEqual(exc.exception.status_code, 422)

    def test_search_filters_hidden_missing_and_has_bounded_paging(self):
        page = self.execute("search_media", {"limit": 50})
        self.assertEqual(page["total"], 62)
        self.assertEqual(len(page["items"]), 50)
        self.assertTrue(page["has_more"])
        ids = {row["id"] for row in page["items"]}
        self.assertNotIn(3, ids)
        self.assertNotIn(4, ids)
        tail = self.execute("search_media", {"limit": 50, "offset": 50})
        self.assertEqual(len(tail["items"]), 12)
        self.assertFalse(tail["has_more"])
        with self.assertRaises(HTTPException) as caught:
            self.execute("search_media", {"limit": 51})
        self.assertEqual(caught.exception.status_code, 422)

    def test_queries_do_not_write_business_tables(self):
        before = business_snapshot(self.f.engine)
        for name, args in [
            ("search_media", {"query": "温馨"}),
            ("get_media_detail", {"media_id": 1}),
            ("get_library_stats", {}),
            ("list_tags", {}),
            ("list_folders", {}),
            ("list_duplicate_candidates", {}),
            ("recommend_media", {"media_type": "audio"}),
        ]:
            self.execute(name, args)
        self.assertEqual(business_snapshot(self.f.engine), before)
        self.f.db.expire_all()
        media = self.f.db.get(models.Media, 1)
        self.assertEqual(media.view_status, "unviewed")
        self.assertIsNone(media.last_opened_at)

    def test_detail_preserves_untrusted_text_but_excludes_paths_and_urls(self):
        detail = self.execute("get_media_detail", {"media_id": 1})
        encoded = json.dumps(detail, ensure_ascii=False)
        self.assertIn("<script>", detail["title"])
        self.assertNotIn("absolute_path", encoded)
        self.assertNotIn("relative_path", encoded)
        self.assertNotIn("source_url", encoded)
        self.assertNotIn("SECRET", encoded)
        self.assertNotIn("/private/", encoded)
        with self.assertRaises(HTTPException):
            self.execute("get_media_detail", {"media_id": 3})

    def test_windows_and_linux_folder_names_never_return_absolute_paths(self):
        result = self.execute("list_folders")
        self.assertEqual(
            [x["display_name"] for x in result["items"]], ["Books", "Audio"]
        )
        self.assertNotIn("/private/", json.dumps(result))
        self.assertNotIn("D:", json.dumps(result))

    def test_stats_and_duplicate_records_are_real_bounded_metadata(self):
        stats = self.execute("get_library_stats")
        self.assertEqual(
            stats,
            {
                "scope": "normal",
                "total": 62,
                "by_type": {"manga": 1, "audio": 1, "video": 60},
                "favorite_count": 1,
                "watched_count": 0,
            },
        )
        dup = self.execute("list_duplicate_candidates")
        self.assertEqual(dup["items"][0]["media_ids"], [1, 3])
        self.assertEqual(dup["items"][0]["score"], 98)
        self.assertNotIn("/private/", json.dumps(dup))

    def test_audio_recommendation_uses_metadata_and_avoid_tags(self):
        result = self.execute("recommend_media", {"media_type": "audio"})
        self.assertEqual(result["method"], "metadata_filter")
        self.assertEqual([x["id"] for x in result["items"]], [2])
        self.assertTrue(result["basis"])
        excluded = self.execute(
            "recommend_media", {"media_type": "audio", "avoid_tags": ["音乐"]}
        )
        self.assertEqual(excluded["items"], [])

    def test_manga_recommendation_skips_both_internal_model_calls(self):
        with (
            patch.object(
                recommendations,
                "call_deepseek",
                side_effect=AssertionError("assistant must not call nested AI"),
            ),
            patch.object(recommendations, "deepseek_configured", return_value=True),
        ):
            result = self.execute(
                "recommend_media", {"media_type": "manga", "query": "温馨"}
            )
        self.assertEqual(result["method"], "manga_retrieval")
        self.assertTrue(result["items"])
        self.assertTrue(result["basis"])

    def test_legacy_recommendation_default_still_uses_ai(self):
        replies = [
            '{"intent":"browse","slots":{},"positive_terms":[],"avoid_terms":[],"tone":[],"length":"any"}',
            '{"items":[{"id":1,"reason":"Synthetic AI reason"}]}',
        ]
        with (
            patch.object(recommendations, "deepseek_configured", return_value=True),
            patch.object(
                recommendations, "call_deepseek", side_effect=replies
            ) as called,
        ):
            result = recommendations.recommend_manga(self.f.db, "随便", 1, [], [])
        self.assertEqual(called.call_count, 2)
        self.assertTrue(result["ai_enabled"])
        self.assertEqual(result["recommendations"][0]["reason"], "Synthetic AI reason")

    def test_unknown_fields_or_generic_tools_are_rejected(self):
        for name, args in [
            ("terminal", {"command": "rm"}),
            ("search_media", {"sql": "select *"}),
            ("get_media_detail", {"media_id": 1, "user_id": 2}),
        ]:
            with self.assertRaises(HTTPException):
                self.execute(name, args)

    def test_media_cards_keep_result_order_and_cover_for_the_admin_ui(self):
        for media_id, extension in ((1, ".cbz"), (2, ".mp3")):
            row = self.f.db.get(models.Media, media_id)
            row.extension, row.file_size = extension, 1024
        self.f.db.get(models.Media, 1).cover_path = "cover_1.jpg"
        self.f.db.commit()
        rows = self.readonly.media_cards(self.f.db, [2, 999, 1, 2, 0])
        self.assertEqual([row.id for row in rows], [2, 1])
        from app import schemas
        cards = [schemas.Media.model_validate(row).model_dump() for row in rows]
        self.assertEqual(cards[1]["cover_path"], "cover_1.jpg")
        self.assertEqual(self.readonly.media_cards(self.f.db, []), [])
        with self.assertRaises(HTTPException) as caught:
            self.readonly.media_cards(self.f.db, list(range(1, 62)))
        self.assertEqual(caught.exception.status_code, 422)
