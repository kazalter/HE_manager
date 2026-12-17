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
    manifest = voice / "voice.json"
    manifest.write_text(json.dumps({"lines": [
        {"file": "speech.wav", "category": "看板"},
        {"file": "../speech.wav", "category": "接触1"},
        {"file": "missing.wav", "category": "接触2"},
        {"file": "speech.wav", "category": "接触3", "text": "Hello"},
    ]}))
    assert client.get("catalog").json()["skins"][0]["voiceReady"]
    assert client.get("sample/scene").json() == {"actions": [], "voices": [{"file": "speech.wav", "text": "Hello"}]}
    manifest.write_text("invalid")
    assert client.get("sample/scene").json() == {"actions": [], "voices": []}
