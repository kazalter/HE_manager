from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import auth, models
from app.database import get_db
from app.routers import viewer, viewer_assets


@pytest.fixture
def client(tmp_path):
    engine = create_engine("sqlite:///" + str(tmp_path / "test.db"), connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(engine)
    factory = sessionmaker(engine)

    def session():
        with factory() as db:
            yield db

    app = FastAPI()
    app.include_router(viewer.router)
    app.include_router(viewer_assets.router)
    app.dependency_overrides[get_db] = session
    app.dependency_overrides[auth.get_current_user] = lambda: SimpleNamespace(id=1, is_admin=False)
    with TestClient(app, base_url="http://test/users/me/viewer/") as c:
        yield c


def test_ios_android_and_stale_install(client):
    a, b, c = "crosscore/a", "azur/b", "bd2/c"
    def sync(**payload):
        r = client.post("sync", json=payload)
        assert r.status_code == 200, r.text
        return r.json()
    sync(legacy=[a])
    assert set(sync(legacy=[a,b,c])["stars"]) == {a,b,c}
    now = 9999999999999
    sync(edits=[dict(key=a, at=now, star=False)])
    assert set(sync(legacy=[a,b])["stars"]) == {b,c}
    assert a not in sync(edits=[dict(key=a, at=5, star=True)])["stars"]
    assert set(sync()["stars"]) == {b,c}
    client.app.dependency_overrides[auth.get_current_user] = lambda: SimpleNamespace(id=2, is_admin=False)
    assert not sync()["stars"]
    assert client.post("sync", json={"user_id":1}).status_code == 422
    assert client.post("audit").status_code == 403
    assert client.put("resource",json={"key":a}).status_code == 403
    assert client.get("catalog?manage=true").status_code == 403


def test_history_preferences_and_folders(client):
    key = "crosscore/a"
    def sync(**payload):
        return client.post("sync", json=payload).json()
    sync(edits=[dict(key=key, seen=True, scene="b", at=42)], language="ko-KR", language_at=20)
    data = sync(edits=[dict(key=key, seen=True, scene="a", at=40)], language="ja-JP")
    assert data["scenes"][key] == "b" and data["language"] == "ko-KR"
    sync(clear=43)
    assert not sync(edits=[dict(key=key, at=42, seen=True)])["history"]
    for name in ("A","B"):
        sync(organize=dict(action="create",name=name))
    sync(organize=dict(action="add",name="A",keys=[key]))
    assert sync(organize=dict(action="move",name="B",keys=[key]))["folders"] == {"A":[], "B":[key]}
    assert sync(organize=dict(action="tag",name="test",keys=[key]))["tags"][key] == ["test"]
    assert not sync(edits=[dict(key=key,at=9999999999999,star=False)])["folders"]["B"]


def test_two_writers(client):
    with ThreadPoolExecutor(4) as pool:
        replies = list(pool.map(lambda n: client.post("sync", json={"legacy":[f"azur/{n}"]}), range(12)))
    assert all(r.status_code == 200 for r in replies)
    assert len(client.post("sync",json={}).json()["stars"]) == 12


def test_admin_overlay(client, monkeypatch):
    key = "azur/a"
    monkeypatch.setattr(viewer_assets, "_cached", None)
    monkeypatch.setattr(viewer_assets, "_collect", lambda db: ([dict(key=key, name="original")], []))
    client.app.dependency_overrides[auth.require_admin] = lambda: object()
    assert client.put("resource",json=dict(key=key, name="alias", archived=True)).is_success
    assert not client.get("catalog").json()["items"]
    assert client.put("resource",json=dict(key=key, name="alias")).is_success
    assert client.get("catalog").json()["items"][0]["name"] == "alias"
    assert client.post("cover",params={"key":key},files={"file":("test.jpg",b"invalid")}).status_code == 422


def test_personal_routes_dont_require_admin():
    from app.main import _admin_path
    assert not _admin_path("POST", "/users/me/viewer/sync")
    assert not _admin_path("GET", "/users/me/viewer/catalog")
    assert not _admin_path("GET", "/users/me/viewer/cover")
    for method, path in [("POST", "/users/me/viewer/cover"), ("PUT", "/users/me/viewer/resource"),
                         ("GET", "/users"), ("GET", "/users/me/viewer/audit"), ("PUT", "/users/1")]:
        assert _admin_path(method, path)


def test_original_spine_texture_case(tmp_path):
    from app.routers import bd2
    (tmp_path / "Char0701.png").write_bytes(b"png")
    assert (tmp_path / bd2.texture_name(tmp_path, "char0701.png")).is_file()
    assert bd2.texture_name(tmp_path, "sample.json") == "sample.json"
    assert bd2.texture_name(tmp_path, "../asset.png") == "../asset.png"


def test_guest_subtitles_only_accept_mapped_audio(client, tmp_path, monkeypatch):
    import json
    root = tmp_path / "preview" / "guest"
    root.mkdir(parents=True)
    digest = "a" * 64
    (root / "illust_dating1.json").write_text(json.dumps({"scene":{"audio":{"events":{"voice":{"file":digest}}}}}))
    monkeypatch.setattr(viewer_assets.bd2, "_bd2_asset_root", lambda _: str(tmp_path))
    monkeypatch.setattr(viewer_assets, "_cached", None)
    def upload(key):
        return client.post("subtitles", params={"key":"bd2/illust_dating1"},
                           files={"file":("lines.json",json.dumps({key:"译文"}))})
    assert upload(digest).status_code == 403
    client.app.dependency_overrides[auth.require_admin] = lambda: object()
    assert upload("b"*64).status_code == 422
    assert upload(digest).status_code == 200
    assert json.loads((root.parent/"guest-subtitles"/"illust_dating1.json").read_text())[digest] == "译文"
