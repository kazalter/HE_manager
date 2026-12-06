"""Character catalog and local preview data for the BD2 web viewer."""

import json
from pathlib import Path
import re
from urllib.parse import quote

from .bd2_runtime import _bd2_char_rows


_GUEST_ID = re.compile(r"illust_dating\d+")
_GUEST_POSE = re.compile(r"illust_dating\d+(?:_\d+)?(?:_c)?")
_COSTUME_ID = re.compile(r"\d{6}")
_PREVIEW_MODELS = {".atlas", ".skel", ".json", ".png", ".jpg", ".jpeg", ".webp"}


def preview_file(root: str, name: str) -> Path | None:
    """Resolve only the scene, timeline and model files that this player consumes."""
    parts = name.split("/")
    if any(not part or part in {".", ".."} or "\\" in part for part in parts):
        return None
    category, *parts = parts
    if len(parts) == 1:
        allowed = parts[0].endswith(".json") and (
            (category == "guest" and _GUEST_ID.fullmatch(parts[0][:-5]))
            or (category == "cutscene" and _COSTUME_ID.fullmatch(parts[0][:-5]))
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
        prefix = f"guest/{pose}/{pose}"
        atlas = preview_file(root, prefix + ".atlas")
        if not atlas:
            return None
        pages = _atlas_pages(atlas)
        if not pages or any(not preview_file(root, f"guest/{pose}/{page}") for page in pages):
            return None
        skeleton = next((prefix + suffix for suffix in (".skel", ".json") if preview_file(root, prefix + suffix)), "")
        if not skeleton:
            return None
        poses[pose] = {
            "id": pose,
            "skeleton_url": _preview_url(skeleton),
            "atlas_url": _preview_url(prefix + ".atlas"),
            "runtime": "4.2",
        }
    return {"id": scene_id, "name": f"场景 {scene_id.removeprefix('illust_dating')}", "config_url": _preview_url(config_path), "poses": poses}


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
    asset_by_id = {asset["asset_id"]: asset for asset in assets}
    catalog = []
    character_ids = {
        match.group(1)[:4] for asset in assets
        if (match := re.fullmatch(r"(?:cutscene_)?char(\d{6})(?:_c)?", asset["asset_id"]))
    } | names.keys() | indexed.keys()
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
            for kind in ("spine", "censored_spine", "cutscene")
            if isinstance(asset_id := meta.get(kind), str) and asset_id
        }
        costume_ids = set(source_costumes)
        costume_ids.update(value for value in canonical_ids.values() if value[:4] == char_id)
        costume_ids.update(
            match.group(1) for key in asset_by_id
            if (match := re.fullmatch(r"(?:cutscene_)?char(" + re.escape(char_id) + r"\d{2})(?:_c)?", key))
            and claimed_ids.get(key, match.group(1)) == match.group(1)
        )
        for costume_id in sorted(costume_ids):
            meta = source_costumes.get(costume_id, {})
            if canonical_ids.get(costume_id, costume_id) != costume_id:
                continue
            equivalents = [costume_id, *(key for key, value in aliases.items() if value == costume_id)]
            for suffix in ("", "_c"):
                standing_ids = [meta.get("spine")] if not suffix else [meta.get("censored_spine")]
                cutscene_ids = [meta.get("cutscene")] if not suffix else []
                standing_ids.extend(f"char{equivalent}{suffix}" for equivalent in equivalents)
                cutscene_ids.extend(f"cutscene_char{equivalent}{suffix}" for equivalent in equivalents)
                standing = next((asset_by_id[key] for key in standing_ids if key in asset_by_id), None)
                cutscene = next((asset_by_id[key] for key in cutscene_ids if key in asset_by_id), None)
                if not (standing or cutscene):
                    continue
                actual_cutscene = (cutscene or {}).get("asset_id", "").removeprefix("cutscene_char").removesuffix("_c")
                timeline = next((
                    path for equivalent in (actual_cutscene, *equivalents)
                    if preview_file(root, path := f"cutscene/{equivalent}.json")
                ), None) if cutscene else None
                localized = library_costumes.get(costume_id, {}).get("costume_name")
                label = localized.get("cn") if isinstance(localized, dict) else ""
                costumes.append({
                    "id": costume_id + suffix,
                    "name": (label or meta.get("costumeName") or costume_id) + ("（和谐版）" if suffix else ""),
                    "standing": _model(standing) if standing else None,
                    "cutscene": _model(cutscene, timeline) if cutscene else None,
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
    visible_ids = {
        model["id"] for character in catalog for costume in character["costumes"]
        for key in ("standing", "cutscene") if (model := costume[key])
    }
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
