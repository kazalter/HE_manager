import json
import zipfile

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import auth, models
from app.database import get_db
from app.media_files import manga_image_files as api_files
from app.routers import manga_chapters as api


@pytest.fixture
def library(tmp_path, monkeypatch):
    engine = create_engine("sqlite:///" + str(tmp_path / "test.db"), connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(engine)
    monkeypatch.setattr(api, "get_manga_image_files",
                        lambda m: api_files(m.absolute_path, m.extension))
    with Session(engine) as db:
        for mid in range(1, 6):
            root = tmp_path / str(mid)
            root.mkdir()
            for name in ["2025-01-10a_1", "2025-01-10a_2", "2025-01-10b_1"]:
                (root / (name + ".jpg")).touch()
            db.add(models.Media(id=mid, absolute_path=str(root), extension=".dir", page_count=3,
                                media_type="manga", artist="a" if mid != 3 else "b", title=str(mid)))
        db.commit()
        app = FastAPI()
        app.include_router(api.router)
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[auth.get_current_user] = lambda: models.User(is_admin=True)
        yield TestClient(app), db, tmp_path
    engine.dispose()


def url(mid):
    return f"/manga/{mid}/chapters"


def test_inference_and_metadata(library):
    client, db, root = library
    data = client.get(url(1)).json()
    assert data["source"] == "dates"
    assert [(r["start"], r["end"]) for r in data["chapters"]] == [(1, 2), (3, 3)]
    meta = root / "1" / "metadata.json"
    meta.write_text(json.dumps({"chapters": [{"name": "One", "start": 1, "end": 3}]}))
    assert client.get(url(1)).json()["chapters"][0]["title"] == "One"
    meta.write_text('{"chapters":[{"name":"bad","start":1,"end":9}]}')
    assert client.get(url(1)).json()["source"] == "dates"
    archive = root / "test.cbz"
    with zipfile.ZipFile(archive, "w") as z:
        for name in ["a/1.jpg", "mask/1.jpg", "b/2.jpg", "b/1.jpg"]:
            z.writestr(name, "")
    db.add(models.Media(id=6, absolute_path=str(archive), media_type="manga", extension=".cbz"))
    db.commit()
    assert [r["title"] for r in client.get(url(6)).json()["chapters"]] == ["a", "b"]
    assert db.query(models.MangaChapterIndex).count() == 0


def test_saved_index_scope_and_conflicts(library):
    client, db, root = library
    for mid in range(1, 6):
        data = client.get(url(mid)).json()
        data["chapters"][0].update(series="Group", order=mid)
        response = client.put(url(mid), json=data)
        assert response.status_code == 200 and response.json()["source"] == "saved"
        assert client.put(url(mid), json=data).status_code == 409
    db.get(models.Media, 4).duplicate_status = "dedup_excluded"
    db.get(models.Media, 5).is_missing = True
    db.commit()
    assert client.get(url(4)).status_code == client.get(url(5)).status_code == 404
    data = client.get(url(1)).json()
    assert [b["id"] for b in data["books"]] == [2]
    data["chapters"][0]["order"] = 2
    assert client.put(url(1), json=data).status_code == 409
    data["chapters"][0]["order"] = 3
    assert client.put(url(1), json=data).status_code == 200
    assert client.put(url(1), json=data).status_code == 409
    (root / "1" / "2025-01-10a_1.jpg").rename(root / "1" / "other.jpg")
    assert client.get(url(1)).json()["source"] == "stale"
    assert db.get(models.Media, 1).progress == 0


def test_validation_and_permissions(library):
    client, db, _ = library
    for bad in [dict(title=" "), dict(start=0), dict(end=4), dict(end=3), dict(series="S"), dict(order=2)]:
        data = client.get(url(1)).json()
        data["chapters"][0].update(bad)
        assert client.put(url(1), json=data).status_code == 422
    client.app.dependency_overrides[auth.get_current_user] = lambda: models.User(is_admin=False)
    data = client.get(url(1)).json()
    assert client.put(url(1), json=data).status_code == 403
    assert db.query(models.MangaChapterIndex).count() == 0
