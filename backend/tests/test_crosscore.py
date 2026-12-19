import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth
from app.routers import crosscore, l2d


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("HE_CROSSCORE_DIR", str(tmp_path))
    (tmp_path / "catalog.json").write_text(json.dumps([
        {"id": "sample", "character": "Test", "name": "Demo", "actions": 1},
        {"id": "second", "character": "Test", "name": "Other", "actions": 0},
    ]))
    app = FastAPI()
    app.include_router(crosscore.router)
    app.include_router(l2d.router)
    return TestClient(app, base_url="http://test/l2d/models/crosscore/")


def test_import_requires_admin_live_worker_and_exact_catalog_key(client, tmp_path):
    assert client.post("sample/import").status_code in (401, 403)
    client.app.dependency_overrides[auth.require_admin] = lambda: object()
    assert client.post("sample/import").status_code == 503
    (tmp_path / "heartbeat").touch()
    assert client.post("unknown/import").status_code == 404
    assert client.post("sample/import").status_code == 202
    assert client.post("second/import").status_code == 409
    assert client.get("status").json()["pending"] == "sample"
    assert (tmp_path / "request").read_text() == "sample"


def fixture_files(folder):
    folder.mkdir(parents=True)
    (folder / "character.json").write_text("{}")
    (folder / "character.atlas").write_text("character.png\nsize:1,1\n\npage2.png\nsize:1,1")
    (folder / "character.png").write_bytes(b"test")
    (folder / "page2.png").write_bytes(b"test2")


def test_extracted_actions_and_asset_boundary(client, tmp_path):
    folder = tmp_path / "skins/sample"
    fixture_files(folder)
    (folder / "spine.json").write_text('{"ui":{"pos":[2,6],"scale":2}}')
    (folder / "actions.json").write_text(json.dumps({
        "items": [{"sName": "in"}, {"sName": "wave", "index": 8, "areas": [[8, 4, 12, 8, 90]],
                   "audioId": [12], "content": {"changeIdle": ["idle2", 750], "activation": {"9": 1}}}],
        "audio": {"12": {"cue": "test", "text": "Hello"}},
    }))
    assert client.get("catalog").json()["skins"][0]["installed"]
    result = client.get("sample/scene").json()["actions"]
    assert len(result) == 1
    action = result[0]
    assert action["id"] == "8"
    assert action["rects"] == [[3, -1, 6, 4, 90]]
    assert action["idle"] == {"anim": "idle2", "delay": 750}
    assert action["audio"] == [{"file": "", "text": "Hello"}]
    assert client.get("sample/files/page2.png").content == b"test2"
    assert client.get("sample/files/spine.json").status_code == 404
    assert client.get("sample/files/voice/%2e%2e%2fcharacter.json").status_code == 404
    (folder / "page2.png").unlink()
    assert client.get("sample/scene").status_code == 404
    (folder / "character.atlas").write_text("../character.png\nsize:1,1")
    assert client.get("sample/files/character.atlas").status_code == 422


def test_wallpaper_assets_keep_skeleton_coordinates_and_audio(client, tmp_path):
    folder = tmp_path / "skins/demo/assets"
    fixture_files(folder)
    (folder / "voice").mkdir()
    (folder / "voice/test.wav").write_bytes(b"audio")
    (folder / "actions.json").write_text(json.dumps({"items": [
        {"name": "step", "rects": [[1, 2, 3, 4]], "clicks": [0.5, 1], "clickTime": "2", "isHide": 1,
         "audio": [{"file": "test.wav", "text": "A"}]},
    ]}))
    action = client.get("demo/scene").json()["actions"][0]
    assert action["rects"] == [[1, 2, 3, 4, 0]]
    assert action["timeout"] == 2000
    assert action["hidden"] and action["clicks"] == [0.5, 1]
    assert client.get("demo/files/voice/test.wav").content == b"audio"


def test_voice_only_request_uses_same_queue_and_preserves_installed_files(client, tmp_path):
    (tmp_path / "catalog.json").write_text('[{"id":"sample","voice":true},{"id":"second"}]')
    (tmp_path / "heartbeat").touch()
    url = "sample/import?voice=true"
    assert client.post(url).status_code in (401, 403)
    client.app.dependency_overrides[auth.require_admin] = lambda: object()
    assert client.post(url).status_code == 409
    folder = tmp_path / "skins/sample"
    fixture_files(folder)
    assert client.get("catalog").json()["skins"][0]["canImportVoice"]
    assert client.post(url).status_code == 202
    assert (tmp_path / "request").read_text() == "voice:sample"
    assert client.get("status").json()["pending"] == "sample"
    assert client.post("second/import").status_code == 409
    (tmp_path / "request").unlink()
    (folder / "voice").mkdir()
    assert client.post(url).status_code == 409
    assert not client.get("catalog").json()["skins"][0]["canImportVoice"]
    assert (folder / "character.json").read_text() == "{}"


def test_touch_voices_without_action_metadata(client, tmp_path):
    folder = tmp_path / "skins/sample"
    fixture_files(folder)
    voice = folder / "voice"
    voice.mkdir()
    (voice / "speech.wav").write_bytes(b"data")
    (voice / "win.wav").write_bytes(b"data")
    manifest = voice / "voice.json"
    manifest.write_text(json.dumps({"lines": [
        {"file": "speech.wav", "category": "看板"},
        {"file": "../speech.wav", "category": "接触1"},
        {"file": "missing.wav", "category": "接触2"},
        {"file": "speech.wav", "category": "接触3", "text": "Hello"},
        {"file": "win.wav", "category": "胜利"},
    ]}))
    assert client.get("catalog").json()["skins"][0]["voiceReady"]
    scene = client.get("sample/scene").json()
    assert scene["actions"] == [] and scene["voices"] == [{"file": "speech.wav", "text": "Hello"}]
    assert [t["category"] for t in scene["tracks"]] == ["看板", "接触3", "胜利"]
    manifest.write_text("invalid")
    assert client.get("sample/scene").json() == {"actions": [], "voices": []}


def test_scene_links_are_limited_to_the_group_and_accept_nameless_hotspots(client, tmp_path):
    (tmp_path / "catalog.json").write_text(json.dumps([
        {"id": "sample", "scenes": ["sample", "second", "../other"], "cuts": ["cut"]},
        {"id": "second"}, {"id": "cut", "transition": True},
    ]))
    folder = tmp_path / "skins/sample"
    fixture_files(folder)
    fixture_files(tmp_path / "skins/cut")
    (folder / "actions.json").write_text(json.dumps({"items": [
        {"index": 1, "areas": [[3, 4, 5, 6]], "content": {"isSpineUI": 1}, "switch": {
            "target": "second", "via": "cut", "ms": 1800, "follow": "4", "map": {"8": "9"}}},
        {"index": 2, "areas": [[0, 0, 2, 2]], "switch": {"target": "../other", "ms": 5}},
        {"index": 3, "areas": [[1, 2, 3, 4]], "content": {"activation": {"1": 1}}},
        {"index": 4, "sName": "after", "content": {"isHide": 1}},
    ]}))
    scene = client.get("sample/scene").json()
    assert scene["scenes"] == ["sample", "second"]
    first, activate, follow = scene["actions"]
    assert first["name"] == "" and first["rects"] == [[3, 4, 5, 6, 0]]
    assert first["isSpineUI"] == 1
    assert first["switch"] == {"target": "second", "via": "cut", "ms": 1800, "panel": True,
                               "follow": "4", "map": {"8": "9"}}
    assert activate["activation"] == {"1": 1}
    assert follow["hidden"] and follow["rects"] == []
    assert [skin["id"] for skin in client.get("catalog").json()["skins"]] == ["sample", "second"]


def test_scene_join_preserves_he_ids_and_splits_shared_actions():
    from pathlib import Path
    import runpy

    attach = runpy.run_path(str(Path(__file__).resolve().parents[2] / "integrations/crosscore/scenes.py"))["attach_scenes"]
    skins = {"legacy": {"character": "Alice", "name": "Demo", "painting": "legacy",
                        "spine_key": "Custom/prefabs_spine_demo_a"}}
    items = [
        {"index": 1, "role": 1, "content": {"changerole": ["Demo_B", "Demo_C", 800]}},
        {"index": 2, "role": 2, "content": {"changerole": ["Demo_A", "Demo_C", 900, 3]}},
        {"index": 3, "role": 1, "sName": "follow"},
    ]
    attach(skins, {"models": [{"actions": items}], "cues": {}})
    assert skins["legacy"]["scenes"] == ["legacy", "prefabs_spine_demo_b"]
    assert skins["prefabs_spine_demo_c"]["transition"]
    assert [a["index"] for a in skins["legacy"]["actions"]["items"]] == [1, 3]
    assert skins["prefabs_spine_demo_b"]["actions"]["items"][0]["switch"] == {
        "target": "legacy", "via": "prefabs_spine_demo_c", "ms": 900, "follow": "3"}



def test_client_action_variants_and_subactions(client, tmp_path):
    folder = tmp_path / "skins/sample"
    fixture_files(folder)
    (tmp_path / "catalog.json").write_text(json.dumps([
        {"id": "sample", "scenes": ["sample", "second"], "asmrScene": "second"}
    ]))
    (folder / "actions.json").write_text(json.dumps({"items": [
        {"index": 1, "areas": [[0, 0, 50, 30]], "content": {"orderActions": ["x", "y"]}},
        {"index": 2, "areas": [[0, 0, 10, 20]], "content": {"randomActions": [["a", .8], ["b", .2]]}},
        {"index": 3, "areas": [[0, 0, 100, 100]], "subAction": True, "sName": "child", "audioId": [7, 8]},
    ], "audio": {"7": {"text": "line"}}}))
    scene = client.get("sample/scene").json()
    assert scene["asmrScene"] == "second"
    first, second, child = scene["actions"]
    assert first["order"] == ["x", "y"] and first["name"] == "x"
    assert second["random"] == [["a", .8], ["b", .2]] and second["name"] == "a"
    assert child["subAction"] and not child["rects"]
    assert child["audio"] == [{"file": "", "text": "line"}]


def test_client_catalog_requires_pinned_bytes(tmp_path, monkeypatch):
    import hashlib
    from pathlib import Path
    import runpy

    apply = runpy.run_path(str(Path(__file__).resolve().parents[2] / "integrations/crosscore/scenes.py"))["apply_client"]
    data = {"sample": {"switchTip": 3, "name": "Demo"}}
    path = tmp_path / "client-340.json"
    assert apply(data, path)["sample"]["switchTip"] == 3
    path.write_text('{"sample": {"actions": {}}, "new": {"name": "New"}}')
    with pytest.raises(ValueError):
        apply(data, path)
    monkeypatch.setitem(apply.__globals__, "CLIENT_SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    apply(data, path)
    assert data == {"sample": {"name": "Demo", "actions": {}}, "new": {"name": "New"}}



def test_mirrored_prefab_has_positive_world_hitbox(client, tmp_path):
    folder = tmp_path / "skins/sample"
    fixture_files(folder)
    (folder / "spine.json").write_text(json.dumps({"ui": {"pos": [-5, 10], "scale": -.5}}))
    (folder / "actions.json").write_text(json.dumps({"items": [
        {"sName": "click1", "areas": [[2, 0, 50, 30, 8]]}
    ]}))
    scene = client.get("sample/scene").json()
    assert scene["ui"]["scale"] == -.5
    assert scene["actions"][0]["rects"] == [[14, -20, 100, 60, 8]]


def test_local_illustration_and_manual_voice(client, tmp_path):
    folder = tmp_path / "skins/illustration"
    voice = folder / "voice"
    voice.mkdir(parents=True)
    (folder / "still.json").write_text(json.dumps({"name": "Art", "id": "../other"}))
    (folder / "character.png").write_bytes(b"png")
    (voice / "long.wav").write_bytes(b"data")
    (voice / "voice.json").write_text(json.dumps({"lines": [
        {"file": "long.wav", "category": "看板", "manual": True},
        {"file": "../secret.wav"}, {"file": "missing.wav"}
    ]}))
    skin = next(s for s in client.get("catalog").json()["skins"] if s["id"] == "illustration")
    assert skin["installed"] and skin["still"] and skin["name"] == "Art"
    result = client.get("illustration/scene").json()
    assert result["still"] and not result["voices"] and not result["actions"]
    assert [t["file"] for t in result["tracks"]] == ["long.wav"]
    assert client.get("illustration/files/character.png").content == b"png"
    (folder / "character.png").unlink()
    assert client.get("illustration/scene").status_code == 404



def test_native_programmatic_actions_and_object_targets(client, tmp_path):
    folder = tmp_path / "skins/sample"
    fixture_files(folder)
    (folder / "spine.json").write_text('{"ui":{"pos":[2,6],"scale":0.5}}')
    (folder / "interaction.json").write_text(json.dumps({
        "prop": [2, 3, 4, 5, 0, 1], "target": [88, -45, 100, 100, 0, 1],
    }))
    (folder / "actions.json").write_text(json.dumps({"items": [
        {"sName": "in", "sType": 1, "index": 1},
        {"sName": "ring", "sType": 7, "index": 2, "content": {"clicks": [.4, 1], "trackIndex": 12}},
        {"index": 3, "sType": 2, "content": {"nextClick": 4, "conditions": [2, .4],
         "reset7": [5], "changeIdle": ["idle2", 300, 2], "jiCheng": "2_4"}},
        {"index": 4, "sType": 5, "gesture": 5, "areas": [[6, 7, 10, 20]],
         "content": {"drag": {"targetObjName": "prop", "slots": ["cap"], "targetPosObjNames": ["target_hit"]}}},
    ]}))
    scene = client.get("sample/scene").json()
    assert scene["intro"]["id"] == "1"
    ring, auto, prop = scene["actions"]
    assert not ring["rects"] and ring["timeout"] == 0 and ring["trackIndex"] == 12
    assert auto["nextClick"] == 4 and auto["conditions"] == [2, .4] and auto["reset7"] == [5]
    assert auto["inherit"] == {"2": "4"} and auto["idle"]["keep"] == [2]
    assert prop["object"] == {"rect": [2, 3, 4, 5, 0], "targets": [[88, -45, "hit"]],
                              "slots": ["cap"], "radius": 20}
    assert prop["rects"] == [[8, 2, 20, 40, 0]]

def test_preview_pack_is_opt_in_and_only_advertises_installed_outfits(client, tmp_path, monkeypatch):
    fixture_files(tmp_path / "skins/sample")
    pack = tmp_path / "previews"
    (pack / "covers").mkdir(parents=True)
    (pack / "backgrounds").mkdir()
    (pack / "covers/sample.jpg").write_bytes(b"example")
    (pack / "covers/second.jpg").write_bytes(b"uninstalled")
    (pack / "backgrounds/street.jpg").write_bytes(b"background")
    rev = "a" * 64
    (pack / "index.json").write_text(json.dumps({
        "version": 1, "covers": {"sample": rev, "second": rev},
        "backgrounds": {"street": rev, "yard": "bad", "unexpected": rev},
    }))
    monkeypatch.delenv("HE_CROSSCORE_PREVIEWS", raising=False)
    assert client.get("previews/covers/sample").status_code == 404
    monkeypatch.setenv("HE_CROSSCORE_PREVIEWS", str(pack))
    catalog = client.get("catalog").json()
    assert catalog["skins"][0]["preview"] == rev
    assert "preview" not in catalog["skins"][1]
    assert catalog["backgrounds"] == {"street": rev}
    assert client.get("previews/backgrounds/street").content == b"background"
    preview = client.get("previews/covers/sample")
    assert preview.content == b"example"
    assert "private" in preview.headers["cache-control"]
    for path in ("covers/second", "covers/sample.jpg", "covers/%2E%2E", "covers/x",
                 "backgrounds/yard", "backgrounds/unexpected", "other/sample"):
        assert client.get("previews/" + path).status_code == 404
    (pack / "index.json").write_text("broken")
    assert "preview" not in client.get("catalog").json()["skins"][0]
    assert client.get("previews/covers/sample").status_code == 404


def test_menu_backdrops_are_scoped_to_known_ids(client, tmp_path, monkeypatch):
    pack = tmp_path / "pack"
    folder = pack / "backgrounds"
    folder.mkdir(parents=True)
    keys = ["menu_01", "menu_22", "menu_33", "menu_00", "menu_34", "menu_1", "cover"]
    for key in keys:
        (folder / f"{key}.jpg").write_bytes(b"frame")
    (pack / "index.json").write_text(json.dumps({
        "version": 1,
        "backgrounds": {k: "2" * 64 for k in keys},
        "backgroundNames": {"menu_01": "A", "menu_33": "B", "menu_22": "bad\nline", "menu_34": "X"},
    }))
    monkeypatch.setenv("HE_CROSSCORE_PREVIEWS", str(pack))
    catalog = client.get("catalog").json()
    assert set(catalog["backgrounds"]) == set(keys[:3])
    assert catalog["backgroundNames"] == {"menu_01": "A", "menu_33": "B"}
    for i, key in enumerate(keys):
        assert client.get("previews/backgrounds/" + key).status_code == (200 if i < 3 else 404)


def test_preview_routes_require_active_session(tmp_path, monkeypatch):
    """Exercise the actual application middleware on a disposable database."""
    from hashlib import sha256

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app import database, main, models

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    models.Base.metadata.create_all(bind=engine)
    session = sessionmaker(bind=engine)
    monkeypatch.setattr(database, "SessionLocal", session)
    monkeypatch.setenv("HE_CROSSCORE_DIR", str(tmp_path / "library"))
    fixture_files(tmp_path / "library/skins/sample")
    pack = tmp_path / "pack"
    monkeypatch.setenv("HE_CROSSCORE_PREVIEWS", str(pack))
    data = b"synthetic"
    revision = sha256(data).hexdigest()
    index = {"version": 1}
    for group, key in (("covers", "sample"), ("backgrounds", "street")):
        (pack / group).mkdir(parents=True)
        (pack / group / (key + ".jpg")).write_bytes(data)
        index[group] = {key: revision}
    (pack / "index.json").write_text(json.dumps(index))

    base = "/l2d/models/crosscore/"
    paths = ("catalog", "previews/covers/sample", "previews/backgrounds/street")
    auth.invalidate_auth_cache()
    try:
        with session() as db:
            user = models.User(username="viewer", password_hash="unused", is_admin=False, is_active=True)
            db.add(user)
            db.commit()
            token = auth.create_access_token(db, user)
        api = TestClient(main.app)
        try:
            headers = {"Authorization": f"Bearer {token}"}
            for path in paths:
                assert api.get(base + path).status_code == 401
                response = api.get(base + path, headers=headers)
                assert response.status_code == 200
                if path == "catalog":
                    assert response.json()["skins"][0]["preview"] == revision
                    assert response.json()["backgrounds"] == index["backgrounds"]
                else:
                    assert response.headers["content-type"] == "image/jpeg"
                    assert "private" in response.headers["cache-control"]
                    assert sha256(response.content).hexdigest() == revision
            with session() as db:
                assert auth.revoke_access_token(db, token)
            for path in paths:
                assert api.get(base + path, headers=headers).status_code == 401
        finally:
            api.close()
    finally:
        auth.invalidate_auth_cache()
        engine.dispose()
