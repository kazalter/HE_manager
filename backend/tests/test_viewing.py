from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4
import tempfile
import unittest

from fastapi import HTTPException, Response
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.assistant.sql_reader import query
from app.routers.media import list_media
from app.services import viewing


class ViewingTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = temp.name + "/test.db"
        engine = create_engine("sqlite:///" + self.path)
        self.addCleanup(engine.dispose)
        models.Base.metadata.create_all(engine)
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.db.add_all([models.User(id=i, username=str(i)) for i in (1, 2)])
        for i, kind in enumerate(("video", "manga", "image", "audio", "video", "manga"), 1):
            self.db.add(models.Media(id=i, title=str(i), relative_path=str(i), extension=".mp4", file_size=1, media_type=kind, width=100, height=100,
                                      duration=10 if i == 5 else 3600, page_count=2 if i == 6 else 20))
        self.db.commit()

    def send(self, mid=1, ms=60000, pages=0, uid=1, visit=None):
        return viewing.record(self.db, uid, mid, viewing.Report(visit=visit or uuid4(), active_ms=ms, pages=pages))

    def test_thresholds(self):
        self.assertFalse(self.send(ms=59999))
        self.assertFalse(self.send(5, 2999))
        self.assertTrue(self.send(5, 3000))
        self.assertFalse(self.send(2, 60000, 2))
        self.assertFalse(self.send(2, 59999, 3))
        self.assertTrue(self.send(2, 60000, 3))
        self.assertTrue(self.send(6, 60000, 2))
        for mid in (3, 4):
            with self.assertRaises(HTTPException):
                self.send(mid)
            self.db.rollback()
        self.assertIsNone(viewing.summary(self.db, 1, 1))

    def test_merge_retry_and_identity(self):
        visit = uuid4()
        self.send(visit=visit)
        row = self.db.query(models.ViewingSession).one()
        row.started_at -= timedelta(seconds=30)
        self.db.commit()
        self.send(ms=90000, visit=visit)
        self.send(ms=70000, visit=visit)
        self.send(uid=2, visit=visit)
        self.send()
        self.assertEqual(viewing.summary(self.db, 1, 1)["view_count"], 1)
        self.assertAlmostEqual(viewing.summary(self.db, 1, 1)["total_seconds"], 90, delta=1)
        row.last_at -= timedelta(hours=1)
        row.started_at -= timedelta(hours=1)
        self.db.commit()
        self.send()
        self.assertEqual(viewing.summary(self.db, 1, 1)["view_count"], 2)
        self.assertEqual(viewing.summary(self.db, 2, 1)["view_count"], 1)

    def test_private_queries_filters_and_discovery(self):
        for hour in (14, 15, 17):
            start = (datetime.utcnow() - timedelta(days=40)).replace(hour=hour)
            self.db.add(models.ViewingSession(user_id=1, media_id=1, started_at=start,
                                              last_at=start + timedelta(minutes=2), active_ms=120000))
        self.db.commit()
        self.send(5, uid=2)
        self.send(2, pages=3)
        def rows(sql, uid=1):
            result = query(self.path, sql, uid)
            self.assertFalse(result["error"])
            return result["rows"]
        self.assertEqual(rows("SELECT media_id,view_count,watch_days,total_seconds,views_30d FROM watch_stats ORDER BY media_id"),
                         [[1, 3, 2, 360, 0], [2, 1, 1, 60, 1]])
        self.assertEqual(rows("SELECT count(*) FROM watch_history", 2), [[1]])
        self.assertEqual(rows("SELECT m.id FROM media m JOIN watch_stats w ON m.id=w.media_id", 2), [[5]])
        self.assertTrue(query(self.path, "SELECT * FROM viewing_sessions", 1)["error"])
        self.assertTrue(query(self.path, "SELECT count(*) FROM viewing_receipts", 1)["error"])
        request = SimpleNamespace(state=SimpleNamespace(current_user=self.db.get(models.User, 1)))
        def ids(**kwargs):
            return [m.id for m in list_media(Response(), db=self.db, request=request, **kwargs)]
        self.assertEqual(ids(sort="view_count", limit=2), [1, 2])
        self.assertEqual(ids(min_views=2), [1])
        self.assertEqual(ids(worth=True), [1])
        self.assertEqual(ids(worth=True, min_rating=3), [])
        self.db.get(models.Media, 1).favorite = True
        self.db.commit()
        self.assertEqual(ids(worth=True), [])

    def test_web_api(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.database import get_db
        from app.routers import stats, media
        app = FastAPI()
        app.include_router(stats.router)
        app.include_router(media.router)
        engine = self.db.get_bind()
        def fixture_db():
            with Session(engine) as db:
                yield db
        app.dependency_overrides[get_db] = fixture_db

        @app.middleware("http")
        async def account(request, next_handler):
            request.state.current_user = SimpleNamespace(id=1, is_admin=request.headers.get("admin") == "yes")
            return await next_handler(request)

        with TestClient(app) as client:
            base = "/stats/viewing"
            rules = client.get(base).json()
            self.assertEqual(rules["video_percent"], 30)
            rules["video_seconds"] = 5
            self.assertEqual(client.put(base, json=rules).status_code, 403)
            self.assertEqual(client.put(base, json=rules, headers={"admin": "yes"}).status_code, 200)
            data = {"visit": str(uuid4()), "active_ms": 5000}
            res = client.post(base + "/1", json=data)
            self.assertEqual(res.json()["viewing"]["view_count"], 1)
            result = client.get("/media?sort=watch_days&min_views=1")
            self.assertEqual(result.headers["X-Total-Count"], "1")
            self.assertEqual(result.json()[0]["viewing"]["total_seconds"], 5)
            self.assertEqual(client.get(base + "/1").json()["viewing"]["watch_days"], 1)
            self.assertEqual(client.get("/stats/preferences").json()["views"], 1)
            for patch in ({"favorite": True, "rating": 4}, {"rating": 4}, {"favorite": False}, {"rating": 5}):
                self.assertEqual(client.patch("/media/1", json=patch).status_code, 200)
            changes = client.get("/stats/preferences").json()
            self.assertEqual([x["value"] for x in changes["favorites"]], [0, 1])
            self.assertEqual([x["value"] for x in changes["ratings"]], [5, 4])
            sql = "SELECT favorited_at, rated_at IS NOT NULL, rating FROM preference_stats"
            self.assertEqual(query(self.path, sql, 1)["rows"], [[None, 1, 5]])
            self.assertEqual(query(self.path, sql, 2)["rows"], [])
            self.assertEqual(query(self.path, "SELECT count(*) FROM preference_history", 1)["rows"], [[4]])
            self.assertTrue(query(self.path, "SELECT * FROM preference_events", 1)["error"])

    def test_preferences_and_completion(self):
        from app.services.preferences import dashboard
        video = self.db.get(models.Media, 1)
        video.artist = "Writer"
        video.tags = [models.Tag(name="One"), models.Tag(name="One", namespace="category")]
        self.db.get(models.Media, 2).created_at = datetime.utcnow() - timedelta(days=100)
        self.db.commit()
        visit = uuid4()
        self.send(visit=visit)
        done = viewing.Report(visit=visit, active_ms=60000, completed=True)
        for _ in range(2):
            viewing.record(self.db, 1, 1, done)
        self.send(5, uid=2)
        summary = dashboard(self.db, 1, 7)
        self.assertEqual(summary["completions"], 1)
        self.assertEqual(summary["tags"][0]["seconds"], 60)
        self.assertEqual(summary["authors"][0]["name"], "Writer")
        self.assertEqual(summary["idle_count"], 1)
        self.assertEqual(summary["idle"][0]["id"], 2)
        self.assertEqual(len(summary["trend"]), 7)
        self.assertEqual(len(summary["finished"]), 1)
        self.assertEqual(len(dashboard(self.db, 2, 7)["finished"]), 0)
        sql = "SELECT completion_count, last_completed_at IS NOT NULL FROM watch_stats"
        self.assertEqual(query(self.path, sql, 1)["rows"], [[1, 1]])
        self.assertEqual(query(self.path, sql, 2)["rows"], [[0, 0]])
        self.assertTrue(query(self.path, "SELECT * FROM viewing_completions", 1)["error"])

    def test_overlapping_devices_cannot_charge_an_earlier_idle_gap(self):
        from unittest.mock import patch
        clock = datetime(2026, 12, 13, 8, 0)
        with patch("app.services.viewing.datetime") as time:
            time.utcnow.return_value = clock
            self.send()
            # Two devices return together after 5 minutes idle, then play 75s in parallel.
            a, b = uuid4(), uuid4()
            time.utcnow.return_value = clock + timedelta(minutes=6)
            self.send(visit=a)
            self.send(visit=b)
            time.utcnow.return_value += timedelta(seconds=15)
            for visit in (a, b, a):
                viewing.record(self.db, 1, 1, viewing.Report(visit=visit, active_ms=75000, completed=True))
            stats = viewing.summary(self.db, 1, 1)
            self.assertEqual((stats["view_count"], stats["completion_count"]), (1, 1))
            self.assertEqual(stats["total_seconds"], 135)
