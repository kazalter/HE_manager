"""Character catalog and local preview data for the BD2 web viewer."""

import json
from pathlib import Path
import re
from urllib.parse import quote

from .bd2_runtime import _bd2_char_rows


_GUEST_ID = re.compile(r"illust_dating\d+")
_GUEST_POSE = re.compile(r"illust_dating\d+(?:_\d+)?(?:_c)?")
_AUDIO_HASH = re.compile(r"[a-f0-9]{64}")
_COSTUME_ID = re.compile(r"\d{6}")
_RELEASE_OWNER = re.compile(r"(?:[0-9]{4,6}|npc-[A-Za-z0-9_-]+)")
_RELEASE_REVISION = re.compile(r"[a-f0-9]{16}")
_PREVIEW_MODELS = {".atlas", ".skel", ".json", ".png", ".jpg", ".jpeg", ".webp"}


def preview_file(root: str, name: str) -> Path | None:
    """Resolve only the scene, timeline and model files that this player consumes."""
    parts = name.split("/")
    if any(not part or part in {".", ".."} or "\\" in part for part in parts):
        return None
    category, *parts = parts
    if category == "guest-audio":
        allowed = len(parts) == 1 and parts[0].endswith(".ogg") and _AUDIO_HASH.fullmatch(parts[0][:-4])
    elif len(parts) == 1:
        allowed = parts[0].endswith(".json") and (
            (category in {"guest", "guest-subtitles"} and _GUEST_ID.fullmatch(parts[0][:-5]))
            or (category == "cutscene" and _COSTUME_ID.fullmatch(parts[0][:-5]))
        )
    elif category == "release":
        allowed = (
            len(parts) == 4 and parts[0] in {"standing", "cutscene"}
            and _RELEASE_OWNER.fullmatch(parts[1]) and _RELEASE_REVISION.fullmatch(parts[2])
            and Path(parts[3]).suffix.lower() in _PREVIEW_MODELS
        )
    else:
        allowed = (
            len(parts) == 2 and category == "guest" and _GUEST_POSE.fullmatch(parts[0])
            and Path(parts[1]).suffix.lower() in _PREVIEW_MODELS
        )
    if not allowed:
        return None
    try:
        library = Path(root).resolve()
        base = (library / "preview").resolve()
        target = base.joinpath(category, *parts).resolve()
        if base.is_relative_to(library) and target.is_relative_to(base) and target.is_file():
            return target
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def _json(path: Path | None) -> dict:
    if path:
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}
    return {}


def guest_config_with_audio(root: str, filename: str, target: Path) -> dict | None:
    category, _, name = filename.partition("/")
    scene_id = name.removesuffix(".json")
    if category != "guest" or not name.endswith(".json") or not _GUEST_ID.fullmatch(scene_id):
        return None
    local = _json(Path(root) / "preview" / "guest-audio-imports" / name)
    if local.get("schemaVersion") != 1 or local.get("sceneId") != scene_id or not isinstance(local.get("events"), dict):
        return None
    document = _json(target)
    scene = document.get("scene")
    if document.get("schemaVersion") != 1 or document.get("sceneId") != scene_id or not isinstance(scene, dict):
        return None
    audio = scene.get("audio")
    if not isinstance(audio, dict) or not isinstance(audio.get("points"), dict) or not isinstance(audio.get("events"), dict):
        return None

    def available(digest: object) -> bool:
        return (
            isinstance(digest, str)
            and _AUDIO_HASH.fullmatch(digest) is not None
            and preview_file(root, f"guest-audio/{digest}.ogg") is not None
        )

    events = audio["events"]
    updated = False
    for name, override in local["events"].items():
        if not name or not isinstance(override, dict):
            continue
        file = override.get("file")
        languages = override.get("languages")
        languages = languages if isinstance(languages, dict) else {}
        verified = {locale: languages[locale] for locale in ("ja-JP", "ko-KR") if available(languages.get(locale))}
        has_file = available(file)
        if not verified and not has_file:
            continue
        existing = events.get(name)
        entry = dict(existing) if isinstance(existing, dict) else {}
        if verified:
            inherited = entry.get("languages")
            entry["languages"] = {**(inherited if isinstance(inherited, dict) else {}), **verified}
        if has_file:
            entry["file"] = file
        if isinstance(override.get("loop"), bool):
            entry["loop"] = override["loop"]
        events[name] = entry
        updated = True
    return document if updated else None


def _preview_url(path: str) -> str:
    return "/bd2/spine/preview/" + quote(path, safe="/")


def _atlas_pages(path: Path) -> list[str]:
    pages = []
    expect_page = True
    try:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line:
                expect_page = True
            elif expect_page:
                if ":" in line or "/" in line or "\\" in line:
                    return []
                pages.append(line)
                expect_page = False
    except (OSError, UnicodeError):
        return []
    return pages


def _preview_model(root: str, owner: str, directory: str, skeleton: str, atlas: str, runtime: str) -> dict | None:
    if not all(isinstance(name, str) and "/" not in name for name in (skeleton, atlas)):
        return None
    atlas_path = preview_file(root, f"{directory}/{atlas}")
    if not atlas_path or not preview_file(root, f"{directory}/{skeleton}"):
        return None
    pages = _atlas_pages(atlas_path)
    if not pages or any(not preview_file(root, f"{directory}/{page}") for page in pages):
        return None
    return {
        "id": owner,
        "skeleton_url": _preview_url(f"{directory}/{skeleton}"),
        "atlas_url": _preview_url(f"{directory}/{atlas}"),
        "runtime": runtime,
    }


def _release_models(root: str, aliases: dict) -> tuple[dict, list]:
    document = _json(Path(root) / "preview" / "release" / "catalog.json")
    entries = document.get("models")
    if document.get("schemaVersion") != 1 or not isinstance(entries, dict):
        return {}, []
    costumes = {}
    npc = []
    for owner, entry in entries.items():
        if not _RELEASE_OWNER.fullmatch(owner) or not isinstance(entry, dict):
            continue
        for kind in ("standing", "cutscene"):
            meta = entry.get(kind)
            if not isinstance(meta, dict):
                continue
            revision, runtime = meta.get("revision"), meta.get("runtime")
            if not isinstance(revision, str) or not _RELEASE_REVISION.fullmatch(revision) or runtime not in ("4.1", "4.2"):
                continue
            directory = f"release/{kind}/{owner}/{revision}"
            model = _preview_model(root, f"release:{kind}:{owner}", directory, meta.get("skeleton"), meta.get("atlas"), runtime)
            if not model:
                continue
            aliases_map = meta.get("animationAliases")
            if isinstance(aliases_map, dict):
                model["animation_aliases"] = {
                    key: name for key, name in aliases_map.items() if isinstance(name, str) and name
                }
            timeline = f"{directory}/timeline.json"
            if kind == "cutscene" and meta.get("timeline") == "timeline.json" and preview_file(root, timeline):
                model["timeline_url"] = _preview_url(timeline)
            label = meta.get("label")
            label = label if isinstance(label, str) and label.strip() else owner
            if kind == "standing" and meta.get("category") == "npc":
                npc.append({"id": owner, "name": label, "standing": model, "cutscene": None})
            elif _COSTUME_ID.fullmatch(owner):
                costume_id = aliases.get(owner, owner)
                costume = costumes.setdefault(costume_id, {"label": label})
                if kind not in costume or owner == costume_id:
                    costume[kind] = model
    return costumes, sorted(npc, key=lambda costume: costume["name"].casefold())


def _guest_preview(root: str, scene_id: str) -> dict | None:
    if not _GUEST_ID.fullmatch(scene_id):
        return None
    config_path = f"guest/{scene_id}.json"
    document = _json(preview_file(root, config_path))
    scene = document.get("scene")
    if document.get("schemaVersion") != 1 or document.get("sceneId") != scene_id or not isinstance(scene, dict):
        return None
    groups = scene.get("groups")
    if not isinstance(groups, list) or not groups or not isinstance(scene.get("points"), list):
        return None
    poses = {}
    default_pose = scene.get("skeleton")
    for group in groups:
        if not isinstance(group, dict):
            return None
        pose = group.get("skeleton") or default_pose
        if not isinstance(pose, str) or not _GUEST_POSE.fullmatch(pose):
            return None
        if pose in poses:
            continue
        directory = f"guest/{pose}"
        skeleton = next((pose + suffix for suffix in (".skel", ".json") if preview_file(root, f"{directory}/{pose}{suffix}")), "")
        if not skeleton:
            return None
        model = _preview_model(root, pose, directory, skeleton, pose + ".atlas", "4.2")
        if not model:
            return None
        poses[pose] = model
    subtitles = f"guest-subtitles/{scene_id}.json"
    subtitle_fields = {"subtitles_url": _preview_url(subtitles)} if preview_file(root, subtitles) else {}
    return {**subtitle_fields, "id": scene_id, "name": f"场景 {scene_id.removeprefix('illust_dating')}", "config_url": _preview_url(config_path), "poses": poses}


def _scene_ids(value) -> list[str]:
    values = value if isinstance(value, list) else [value]
    return list(dict.fromkeys(item for item in values if isinstance(item, str) and _GUEST_ID.fullmatch(item)))


def _model(asset: dict, timeline: str | None = None) -> dict:
    return {
        "id": asset["id"],
        "skeleton_url": asset["skeleton_url"],
        "atlas_url": asset["atlas_url"],
        "runtime": "4.1",
        **({"timeline_url": _preview_url(timeline)} if timeline else {}),
    }


def character_catalog(root: str, assets: list[dict]) -> list[dict]:
    index = _json(Path(root) / "preview" / "index.json")
    library = _json(Path(root) / "preview" / "characters.json")
    raw_library_costumes = library.get("characters")
    library_costumes = {
        entry["id"]: entry for entry in raw_library_costumes
        if isinstance(entry, dict) and isinstance(entry.get("id"), str)
    } if isinstance(raw_library_costumes, list) else {}
    scene_owners = library.get("dating")
    scene_owners = scene_owners if isinstance(scene_owners, dict) else {}
    legacy = _bd2_char_rows(root)
    names = {str(character["charId"]): character for character in legacy if character.get("charId")}
    indexed = {key: entry for key, entry in index.items() if isinstance(entry, dict)}
    canonical_ids = {
        alias: canonical for entry in indexed.values()
        if isinstance(aliases := entry.get("costumeIdAliases"), dict)
        for alias, canonical in aliases.items()
        if isinstance(canonical, str) and _COSTUME_ID.fullmatch(alias) and _COSTUME_ID.fullmatch(canonical)
    }
    censored = {
        costume["censored_spine"] for character in legacy
        for costume in character.get("costumes") or []
        if isinstance(costume, dict) and isinstance(costume.get("censored_spine"), str)
    }
    assets = [asset for asset in assets if asset["kind"] != "char"
              or (asset["asset_id"] not in censored and not asset["asset_id"].endswith("_c"))]
    asset_by_id = {asset["asset_id"]: asset for asset in assets}
    imported, npc = _release_models(root, canonical_ids)
    catalog = []
    visible_ids = set()
    character_ids = {
        match.group(1)[:4] for asset in assets
        if (match := re.fullmatch(r"(?:cutscene_)?char(\d{6})(?:_c)?", asset["asset_id"]))
    } | names.keys() | indexed.keys() | {costume[:4] for costume in imported}
    for char_id in sorted(character_ids):
        char = names.get(char_id, {})
        extra = indexed.get(char_id, {})
        english_name = extra.get("englishName") or char.get("charName")
        name = extra.get("chineseName") or english_name or char_id
        costumes = []
        source_costumes = {
            str(row.get("costumeId")): row for row in char.get("costumes") or []
            if isinstance(row, dict)
        }
        raw_aliases = extra.get("costumeIdAliases")
        aliases = raw_aliases if isinstance(raw_aliases, dict) else {}
        claimed_ids = {
            asset_id: costume_id for costume_id, meta in source_costumes.items()
            for kind in ("spine", "cutscene")
            if isinstance(asset_id := meta.get(kind), str) and asset_id
        }
        costume_ids = set(source_costumes)
        costume_ids.update(costume for costume in imported if costume[:4] == char_id)
        costume_ids.update(value for value in canonical_ids.values() if value[:4] == char_id)
        costume_ids.update(
            match.group(1) for key in asset_by_id
            if (match := re.fullmatch(r"(?:cutscene_)?char(" + re.escape(char_id) + r"\d{2})(?:_c)?", key))
            and claimed_ids.get(key, match.group(1)) == match.group(1)
        )
        if not english_name:
            english_name = next((
                label.split(": ", 1)[0] for costume_id in sorted(costume_ids)
                if isinstance(label := imported.get(costume_id, {}).get("label"), str)
            ), "")
            name = extra.get("chineseName") or english_name or char_id
        for costume_id in sorted(costume_ids):
            meta = source_costumes.get(costume_id, {})
            if canonical_ids.get(costume_id, costume_id) != costume_id:
                continue
            equivalents = [costume_id, *(key for key, value in aliases.items() if value == costume_id)]
            for suffix in ("", "_c"):
                standing_ids = [meta.get("spine"), *(f"char{equivalent}" for equivalent in equivalents)] if not suffix else []
                cutscene_ids = [meta.get("cutscene")] if not suffix else []
                cutscene_ids.extend(f"cutscene_char{equivalent}{suffix}" for equivalent in equivalents)
                standing = next((asset_by_id[key] for key in standing_ids if key in asset_by_id), None)
                cutscene = next((asset_by_id[key] for key in cutscene_ids if key in asset_by_id), None)
                native = imported.get(costume_id, {}) if not suffix else {}
                if not (standing or cutscene or native):
                    continue
                visible_ids.update(asset["id"] for asset in (standing, cutscene) if asset)
                actual_cutscene = (cutscene or {}).get("asset_id", "").removeprefix("cutscene_char").removesuffix("_c")
                timeline = next((
                    path for equivalent in (actual_cutscene, *equivalents)
                    if preview_file(root, path := f"cutscene/{equivalent}.json")
                ), None) if cutscene else None
                localized = library_costumes.get(costume_id, {}).get("costume_name")
                label = localized.get("cn") if isinstance(localized, dict) else ""
                source_label = native.get("label", "").split(": ", 1)[-1]
                costumes.append({
                    "id": costume_id + suffix,
                    "name": (label or meta.get("costumeName") or source_label or costume_id) + ("（和谐版）" if suffix else ""),
                    "standing": native.get("standing") or (_model(standing) if standing else None),
                    "cutscene": native.get("cutscene") or (_model(cutscene, timeline) if cutscene else None),
                })
        candidate_scenes = _scene_ids(extra.get("datingIds"))
        candidate_scenes.extend(
            f"illust_dating{key}" for key, value in scene_owners.items()
            if str(key).isdigit() and isinstance(value, str) and value[:4] == char_id
        )
        for key in ("guest", "prestigeSkin"):
            item = char.get(key)
            if isinstance(item, dict):
                candidate_scenes.extend(_scene_ids(item.get("interact")))
        guest = [
            scene for scene_id in dict.fromkeys(candidate_scenes)
            if (scene := _guest_preview(root, scene_id))
        ]
        for scene in guest:
            owner = scene_owners.get(scene["id"].removeprefix("illust_dating"))
            label = next((costume["name"] for costume in costumes if costume["id"] == owner), "")
            if label:
                scene["name"] = label
        if costumes or guest:
            catalog.append({"id": char_id, "name": name, "english_name": english_name or "", "costumes": costumes, "guests": guest})
    if npc:
        catalog.append({"id": "npc", "name": "剧情与 NPC", "english_name": "", "costumes": npc, "guests": []})
    guest_ids = {scene["id"] for character in catalog for scene in character["guests"]}
    other = [
        {
            "id": asset["id"], "name": asset["title"],
            "standing": _model(asset) if asset["kind"] != "cutscene" else None,
            "cutscene": _model(asset) if asset["kind"] == "cutscene" else None,
        }
        for asset in assets if asset["id"] not in visible_ids
        and asset["asset_id"] not in guest_ids
    ]
    if other:
        catalog.append({"id": "other", "name": "其他素材", "english_name": "", "costumes": other, "guests": []})
    return catalog
