"""Optional, isolated importer. Only an authenticated HE admin can enqueue a skin."""
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from scenes import apply_client, attach_scenes, supplement

ROOT = Path("/library")
REQUEST = ROOT / "request"
STATUS = ROOT / "status.json"


def catalog():
    source = Path(__file__).parent / "resources/metadata/skins.json"
    skins = {
        row["painting"]: row for row in json.loads(source.read_text(encoding="utf8"))
        if row.get("type") == "spine" and re.fullmatch(r"[a-z0-9_-]+", row["painting"])
    }
    supplement(skins)
    attach_scenes(skins, json.loads(source.with_name("interactions.json").read_text(encoding="utf8")))
    return apply_client(skins, ROOT / "client-340.json")


def publish(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf8")
    temp.replace(path)


def has_voice(skin):
    return bool((skin.get("actions") or {}).get("audio") or skin.get("voice_sheet"))


def extract_voice(key, temp):
    from core import voice

    voice.VGMSTREAM_CLI = Path("/worker/vgmstream-cli")
    voice.BUNDLE_ROOT = temp / "audio"
    voice.VOICE_ROOT = temp / "decoded"
    if not voice.export_voice(catalog()[key], temp / "output"):
        raise ValueError("No voice clips exported")


def decode_voice(key, temp):
    publish(STATUS, {"id": key, "state": "voice"})
    subprocess.run([sys.executable, __file__, key, str(temp), "voice"], timeout=100, check=True)


def add_voice(key, temp):
    folder = ROOT / "skins" / key
    if folder.is_symlink() or not (folder / "character.json").is_file() or (folder / "voice").exists():
        raise ValueError("Expected installed skin without voice")
    decode_voice(key, temp)
    (temp / "output" / "voice").rename(folder / "voice")


def import_one(key, temp):
    from plugins.extractors.crosscore_spine import CrossCoreSpineExtractor
    from plugins.sources.crosscore_cdn import CrossCoreSource

    skin = catalog()[key]
    dest = ROOT / "skins" / key
    if dest.exists():
        raise FileExistsError(key)
    # HE does not use the optional gallery cover. Avoid fetching a second bundle.
    skin["draw_key"] = ""
    if skin.get("gk_spine"):
        skin["gk_spine"].pop("cover", None)
    if not CrossCoreSource().download(skin, str(temp)):
        raise RuntimeError("Source unavailable")
    publish(STATUS, {"id": key, "state": "extracting"})
    output = temp / "output"
    meta = CrossCoreSpineExtractor().extract(str(temp / "spine" / key), str(output))
    if not meta.get("animations") or not meta.get("atlas_pages"):
        raise ValueError("Incomplete Spine metadata")
    for page in ["character.png", *meta["atlas_pages"][1:]]:
        if Path(page).name != page or not (output / page).is_file():
            raise ValueError("Missing atlas texture")
    (output / "asset.bin").unlink(missing_ok=True)
    publish(output / "actions.json", skin.get("actions") or {})
    if has_voice(skin):
        try:
            decode_voice(key, temp)
        except (subprocess.SubprocessError, OSError):
            partial = output / "voice"
            if partial.exists():
                partial.rename(temp / "partial-voice")
            print("Voice unavailable. Keeping animation and subtitles.")
    output.rename(dest)


def summary(key, skin):
    actions = [
        item for item in (skin.get("actions") or {}).get("items", [])
        if not item.get("subAction") and item.get("sName") != "in"
        and (item.get("sName") or item.get("switch") or any(
            (item.get("content") or {}).get(k) for k in ("orderActions", "randomActions", "changeIdle", "activation")
        ))
        and any(len(rect) >= 4 and rect[2] > 0 and rect[3] > 0 for rect in item.get("areas", []))
    ]
    return {
        "id": key, "character": skin["character"], "name": skin["name"],
        **{field: skin[field] for field in ("scenes", "cuts", "transition", "switchTip", "asmrScene") if field in skin},
        "actions": len(actions), "voice": has_voice(skin),
        "drags": sum(bool((a.get("content") or {}).get("gestureDatas")) for a in actions),
        "sequences": sum(bool((a.get("content") or {}).get("clicks")) for a in actions),
    }


def install_group(key, skins):
    row = skins[key]
    members = [*row.get("cuts", []), *row.get("scenes", [key])]
    # Publish the requested scene last. Retries retain already validated files.
    for member in sorted(members, key=lambda name: name == key):
        (ROOT / "heartbeat").touch()
        if (ROOT / "skins" / member / "character.json").is_file():
            continue
        publish(STATUS, {"id": key, "state": "downloading"})
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            subprocess.run([sys.executable, __file__, member, temp], timeout=600, check=True)


def serve():
    skins = catalog()
    (ROOT / "skins").mkdir(exist_ok=True)
    publish(ROOT / "catalog.json", [summary(key, skin) for key, skin in skins.items()])
    while True:
        (ROOT / "heartbeat").touch()
        if REQUEST.is_file():
            request = REQUEST.read_text(encoding="utf8")
            key = request.removeprefix("voice:")
            try:
                if key not in skins:
                    raise ValueError("Unknown skin")
                if request.startswith("voice:"):
                    if not has_voice(skins[key]):
                        raise ValueError("No voice metadata")
                    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
                        add_voice(key, Path(temp))
                else:
                    install_group(key, skins)
                publish(STATUS, {"id": key, "state": "done"})
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                print("Import failed:", type(exc).__name__)
                publish(STATUS, {"id": key, "state": "error"})
            finally:
                REQUEST.unlink(missing_ok=True)
        time.sleep(2)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[3] == "voice":
        extract_voice(sys.argv[1], Path(sys.argv[2]))
    elif len(sys.argv) == 3:
        import_one(sys.argv[1], Path(sys.argv[2]))
    else:
        serve()
