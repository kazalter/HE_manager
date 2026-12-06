"""Import original or licensed Ogg clips for the viewer from a local manifest."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import uuid4


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.part")
    try:
        with temporary.open("xb") as staging:
            staging.write(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def import_audio(root: Path, manifest: Path) -> dict:
    document = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if not isinstance(document, dict) or document.get("schemaVersion") != 1:
        raise ValueError("Expected a schemaVersion 1 manifest")
    scene_id = document.get("sceneId")
    if not isinstance(scene_id, str) or not re.fullmatch(r"illust_dating\d+", scene_id):
        raise ValueError("Invalid sceneId")
    preview = root / "preview"
    config = preview / "guest" / f"{scene_id}.json"
    if not config.is_file():
        raise ValueError(f"The library has no scene configuration for {scene_id}")
    clips = document.get("clips")
    if not isinstance(clips, list) or not clips:
        raise ValueError("clips must be a non-empty list")

    base = manifest.resolve().parent
    sources = {}
    events = {}
    audio = {}
    for index, clip in enumerate(clips, 1):
        if not isinstance(clip, dict):
            raise ValueError(f"Clip {index} must be an object")
        for key in ("event", "file", "sourceEntry", "sourceVersion", "sha256"):
            if not isinstance(clip.get(key), str) or not clip[key].strip():
                raise ValueError(f"Clip {index} requires {key}")
        language = clip.get("language")
        if "language" not in clip or language not in (None, "ja-JP", "ko-KR"):
            raise ValueError(f"Clip {index} requires language ja-JP, ko-KR, or null for a sound effect")
        event = clip["event"]
        slot = language or "fx"
        provenance = sources.setdefault(event, {})
        if slot in provenance or (provenance and ((slot == "fx") != ("fx" in provenance))):
            raise ValueError(f"Incompatible or duplicate clip {index}: {event} ({slot})")
        path = Path(clip["file"])
        source = (base / path).resolve()
        if path.is_absolute() or not source.is_relative_to(base) or source.suffix.lower() != ".ogg":
            raise ValueError(f"Clip {index} requires an Ogg file relative to the manifest")
        data = source.read_bytes()
        digest = sha256(data).hexdigest()
        if not data.startswith(b"OggS") or digest != clip["sha256"]:
            raise ValueError(f"Clip {index} has an invalid Ogg header or SHA-256 mismatch")
        audio[digest] = data

        entry = events.setdefault(event, {})
        if language is None:
            entry["file"] = digest
        else:
            entry.setdefault("languages", {})[language] = digest
        if "loop" in clip:
            loop = clip["loop"]
            if not isinstance(loop, bool) or entry.get("loop", loop) != loop:
                raise ValueError(f"Clip {index} requires a consistent boolean loop flag for {event}")
            entry["loop"] = loop
        provenance[slot] = {key: clip[key] for key in ("file", "sourceEntry", "sourceVersion", "sha256")}

    for digest, data in audio.items():
        target = preview / "guest-audio" / f"{digest}.ogg"
        if not target.is_file() or sha256(target.read_bytes()).hexdigest() != digest:
            atomic_write(target, data)
    mapping = {"schemaVersion": 1, "sceneId": scene_id, "events": events, "sources": sources}
    atomic_write(preview / "guest-audio-imports" / config.name, (json.dumps(mapping, ensure_ascii=False, indent=2) + "\n").encode())
    return {slot: sum(slot in event for event in sources.values()) for slot in ("ja-JP", "ko-KR", "fx")}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Existing viewer asset library")
    parser.add_argument("manifest", type=Path, help="One scene's audio manifest")
    args = parser.parse_args()
    try:
        counts = import_audio(args.root, args.manifest)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    print(json.dumps(counts, ensure_ascii=False))


if __name__ == "__main__":
    main()
