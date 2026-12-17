"""Optional, isolated importer. Only an authenticated HE admin can enqueue a skin."""
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path("/library")
REQUEST = ROOT / "request"
STATUS = ROOT / "status.json"


def catalog():
    source = Path(__file__).parent / "resources/metadata/skins.json"
    return {
        row["painting"]: row for row in json.loads(source.read_text(encoding="utf8"))
        if row.get("type") == "spine" and re.fullmatch(r"[a-z0-9_-]+", row["painting"])
    }


def publish(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf8")
    temp.replace(path)


def extract_voice(key, temp):
    # Limit decoding to the cues referenced by this skin's actions.
    from core import voice

    voice.VGMSTREAM_CLI = Path("/worker/vgmstream-cli")
    voice.BUNDLE_ROOT = temp / "audio"
    voice.VOICE_ROOT = temp / "decoded"
    voice.export_voice(catalog()[key], temp / "output")


def import_one(key, temp):
    from plugins.extractors.crosscore_spine import CrossCoreSpineExtractor
    from plugins.sources.crosscore_cdn import CrossCoreSource

    skin = catalog()[key]
    dest = ROOT / "skins" / key
    if dest.exists():
        raise FileExistsError(key)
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
    if (skin.get("actions") or {}).get("audio"):
        publish(STATUS, {"id": key, "state": "voice"})
        try:
            subprocess.run([sys.executable, __file__, key, str(temp), "voice"], timeout=100, check=True)
        except (subprocess.SubprocessError, OSError):
            print("Voice unavailable. Keeping animation and subtitles.")
    output.rename(dest)


def summary(key, skin):
    actions = [
        item for item in (skin.get("actions") or {}).get("items", [])
        if item.get("sName") and item["sName"] != "in"
        and any(len(rect) >= 4 and rect[2] > 0 and rect[3] > 0 for rect in item.get("areas", []))
    ]
    return {
        "id": key, "character": skin["character"], "name": skin["name"],
        "actions": len(actions),
        "drags": sum(bool((a.get("content") or {}).get("gestureDatas")) for a in actions),
        "sequences": sum(bool((a.get("content") or {}).get("clicks")) for a in actions),
    }


def serve():
    skins = catalog()
    (ROOT / "skins").mkdir(exist_ok=True)
    publish(ROOT / "catalog.json", [summary(key, skin) for key, skin in skins.items()])
    while True:
        (ROOT / "heartbeat").touch()
        if REQUEST.is_file():
            key = REQUEST.read_text(encoding="utf8")
            try:
                if key not in skins:
                    raise ValueError("Unknown skin")
                if not (ROOT / "skins" / key / "character.json").exists():
                    publish(STATUS, {"id": key, "state": "downloading"})
                    # Bound network retries and native decoders, and clean staging on timeout.
                    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
                        subprocess.run([sys.executable, __file__, key, temp], timeout=600, check=True)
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
