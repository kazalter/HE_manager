"""Authenticated Spine library shared with the optional CrossCore importer."""
import json
import math
import os
import re
import tempfile
import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from .. import auth

router = APIRouter(prefix="/l2d/models/crosscore", tags=["live2d"])
_ID = re.compile(r"[a-zA-Z0-9_-]{1,180}")
_TEXTURE = re.compile(r"[\w -][\w .-]*\.png", re.I)
_SOUND = re.compile(r"[\w -][\w .-]*\.(?:wav|mp3|ogg|m4a)", re.I)


def _root() -> Path:
    return Path(os.getenv("HE_CROSSCORE_DIR", "/mnt/hdd/.he-manager/crosscore")).expanduser()


def _read(path, default):
    if not path.is_file() or path.is_symlink():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError):
        raise HTTPException(422, "无法读取交错战线配置，请检查素材文件") from None


def _assets(key):
    if not _ID.fullmatch(key):
        raise HTTPException(404, "未找到装束")
    folder = _root() / "skins" / key
    if (folder / "assets").is_dir():
        folder /= "assets"
    if not folder.resolve().is_relative_to(_root().resolve()) or folder.is_symlink() or folder.parent.is_symlink():
        raise HTTPException(404, "未找到装束")
    return folder


def _local_path(folder, name):
    path = folder / name
    if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
        raise HTTPException(404, "装束文件缺失，请检查贴图、骨骼和语音文件")
    return path


def _index():
    rows = {row["id"]: row for row in _read(_root() / "catalog.json", [])
            if _ID.fullmatch(row["id"])}
    # These two 3.4 actions carry both a normal animation and an ASMR link.
    # Older library exports kept the former and omitted the scene membership.
    for base, target in (
        ("prefabs_spine_3006_skin_crestedplume03_spine", "prefabs_spine_3006_skin_crestedplume03_asmr_spine"),
        ("textures_bigs_character_7003_skin117_poseidon1_draw", "prefabs_spine_70030_skin_poseidon03_asmr_spine"),
    ):
        if base in rows and target in rows and not rows[base].get("scenes") and not rows[target].get("scenes"):
            for key in (base, target):
                rows[key].update(scenes=[base, target], asmrScene=target)
    return rows


@router.get("/status")
def import_status():
    root = _root()
    try:
        pending = (root / "request").read_text(encoding="utf8")
    except FileNotFoundError:
        pending = None
    try:
        online = time.time() - (root / "heartbeat").stat().st_mtime < (630 if pending else 30)
    except FileNotFoundError:
        online = False
    job = _read(root / "status.json", {})
    if pending:
        pending = pending.removeprefix("voice:")
    if pending and job.get("id") != pending:
        job = {"id": pending, "state": "queued"}
    return {"online": online, "pending": pending, "job": job}


def _preview_pack():
    # Opt-in read-only sibling volume. No client-controlled URL, file name or root.
    setting = os.getenv("HE_CROSSCORE_PREVIEWS")
    if not setting:
        return None, {}
    root = Path(setting)
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        return None, {}
    try:
        index = _read(root / "index.json", {})
    except HTTPException:
        return None, {}
    if not isinstance(index, dict) or index.get("version") != 1:
        return None, {}
    return root, index


def _backdrop_keys(index):
    # Never use display names from the pack to resolve files.
    for key in ("street", "yard", *(f"menu_{i:02}" for i in range(1, 34))):
        if _revision(index, "backgrounds", key):
            yield key


def _revision(index, group, key):
    group = index.get(group)
    value = group.get(key) if isinstance(group, dict) else None
    return value if isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) else None


@router.get("/previews/{group}/{key}")
def preview(group: str, key: str):
    root, index = _preview_pack()
    if (not root or group not in ("covers", "backgrounds") or not _ID.fullmatch(key)
            or not _revision(index, group, key)):
        raise HTTPException(404, "无可用预览")
    if group == "covers":
        if _index().get(key, {}).get("transition"):
            raise HTTPException(404, "无可用预览")
        folder = _assets(key)
        for name in ("character.json", "character.atlas"):
            _local_path(folder, name)
    elif key not in _backdrop_keys(index):
        raise HTTPException(404, "无可用背景")
    directory = root / group
    if directory.is_symlink() or not directory.resolve().is_relative_to(root.resolve()):
        raise HTTPException(404, "无可用预览")
    path = _local_path(directory, key + ".jpg")
    if not 0 < path.stat().st_size <= (512 if group == "covers" else 2048) * 1024:
        raise HTTPException(404, "无可用预览")
    return FileResponse(path, media_type="image/jpeg",
                        headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"})


@router.get("/catalog")
def list_skins():
    rows = _index()
    base = _root() / "skins"
    if base.is_dir() and not base.is_symlink():
        for folder in sorted(base.iterdir()):
            if not _ID.fullmatch(folder.name) or not folder.is_dir() or folder.is_symlink():
                continue
            path = _assets(folder.name)
            if not all((path / f"character.{ext}").is_file() for ext in ("json", "atlas")):
                # Some gallery entries use Unity particle effects over a separate illustration.
                try:
                    info = _read(path / "still.json", None)
                except HTTPException:
                    continue
                image = path / "character.png"
                if not isinstance(info, dict) or not image.is_file() or image.is_symlink():
                    continue
                rows.setdefault(folder.name, {
                    "id": folder.name, "character": str(info.get("character") or "交错画廊"),
                    "name": str(info.get("name") or folder.name),
                }).update(still=True, actions=0, drags=0, sequences=0)
            if folder.name not in rows:
                rows[folder.name] = {"id": folder.name, "character": folder.name, "name": "本地装束",
                                     "actions": int((path / "actions.json").is_file())}
            rows[folder.name]["installed"] = True
            rows[folder.name]["voiceReady"] = (path / "voice" / "voice.json").is_file()
            rows[folder.name]["canImportVoice"] = bool(
                rows[folder.name].get("voice") and not rows[folder.name].get("still")
                and path == folder and not (path / "voice").exists()
            )
    result = {"skins": [row for row in rows.values() if not row.get("transition")], **import_status()}
    _, index = _preview_pack()
    if index:
        for row in result["skins"]:
            revision = _revision(index, "covers", row["id"])
            if revision and row.get("installed") and not row.get("still"):
                row["preview"] = revision
        result["backgrounds"] = {k: _revision(index, "backgrounds", k) for k in _backdrop_keys(index)}
        labels = index.get("backgroundNames")
        if isinstance(labels, dict):
            result["backgroundNames"] = {
                k: labels[k] for k in result["backgrounds"]
                if k.startswith("menu_") and isinstance(labels.get(k), str)
                and 0 < len(labels[k]) <= 32 and labels[k].isprintable()
            }
    return result


@router.post("/{key}/import", status_code=202)
def enqueue(key: str, voice: bool = False, _admin=Depends(auth.require_admin)):
    row = _index().get(key)
    if not row or row.get("transition"):
        raise HTTPException(404, "装束不在导入清单中")
    folder = _assets(key)
    if voice:
        if not row.get("voice") or folder != _root() / "skins" / key or not (folder / "character.json").is_file():
            raise HTTPException(409, "当前装束不支持补充语音")
        if (folder / "voice").exists() or (folder / "voice").is_symlink():
            raise HTTPException(409, "已有语音目录，请刷新图鉴")
    elif folder.exists():
        raise HTTPException(409, "装束目录已存在，请刷新图鉴或检查目录")
    if not import_status()["online"]:
        raise HTTPException(503, "导入服务未运行，已导入的装束仍可播放")
    # Publish the complete key atomically, with a single slot shared by all admins.
    with tempfile.NamedTemporaryFile(dir=_root(), delete=False) as temp:
        temp.write((("voice:" if voice else "") + key).encode("ascii"))
    try:
        os.link(temp.name, _root() / "request")
    except FileExistsError:
        raise HTTPException(409, "已有导入任务，请稍后再试") from None
    finally:
        Path(temp.name).unlink(missing_ok=True)
    return {"id": key}


def _voices(folder):
    # Keep action-specific dialogue on its original trigger. When no mapping
    # exists, rotate touch lines first and only use lobby lines as a fallback.
    voice = folder / "voice"
    if voice.is_symlink():
        return [], []
    touches, lobby, tracks = [], [], []
    for line in _read(voice / "voice.json", {}).get("lines", []):
        name = line.get("file") or ""
        if not _SOUND.fullmatch(name) or not (voice / name).is_file() or (voice / name).is_symlink():
            continue
        category = line.get("category") or ""
        tracks.append({"file": name, "text": line.get("text") or "", "category": category})
        if line.get("manual"):
            continue
        if "接触" in category:
            target = touches
        elif category in ("看板", ""):
            target = lobby
        else:
            continue
        target.append({"file": name, "text": line.get("text") or ""})
    return touches or lobby, tracks


def _scene_ids(row, field):
    return [key for key in row.get(field, []) if isinstance(key, str) and _ID.fullmatch(key)]


def _switch(item, row):
    # Only use the worker's resolved IDs, never a path from an action file.
    value = item.get("switch")
    if not isinstance(value, dict) or value.get("target") not in _scene_ids(row, "scenes"):
        return None
    result = {"target": value["target"], "ms": min(10000, max(0, int(value.get("ms", 0))))}
    if value.get("via") in _scene_ids(row, "cuts"):
        result["via"] = value["via"]
    if str(value.get("follow")).isdigit():
        result["follow"] = str(value["follow"])
    if isinstance(value.get("map"), dict):
        result["map"] = {k: v for k, v in value["map"].items() if k.isdigit() and str(v).isdigit()}
    return result


def _rules(folder, item, content, scale):
    rules = {}
    if "sType" in item:
        rules["type"] = int(item["sType"])
    for key in ("conditions", "noClick", "needClicks", "reset7", "trackIndex", "needIdle",
                "guochange", "nextClick", "noFade", "inIgnore", "actions", "isSpineUI"):
        if key in content:
            rules[key] = content[key]
    codes = re.findall(r"\d+", str(content.get("jiCheng", "")))
    if codes:
        rules["inherit"] = dict(zip(codes[::2], codes[1::2]))
    prop = content.get("drag")
    if prop:
        # RectTransform children of 'pos' are already in skeleton units.
        rects = _read(folder / "interaction.json", {})
        rect = rects.get(prop.get("targetObjName"))
        if rect and len(rect) == 6:
            targets = []
            for target in prop.get("targetPosObjNames", []):
                key, _, anim = target.partition("_")
                if key in rects and anim:
                    targets.append([*rects[key][:2], anim])
            rules["object"] = {"rect": [*rect[:4], math.degrees(2 * math.atan2(*rect[4:]))],
                               "slots": prop.get("slots", []), "targets": targets, "radius": 10 / scale}
            if prop.get("hideSpine"):
                layer = "prefabs_spine_" + prop["hideSpine"].split("/")[-1].lower()
                if _ID.fullmatch(layer) and (folder.parent / layer / "character.json").is_file():
                    rules["object"]["layer"] = layer
    return rules


def _actions(folder, row=None):
    data = _read(folder / "actions.json", {})
    ui = _read(folder / "spine.json", {}).get("ui") or {}
    ox, oy = ui.get("pos") or [0, 0]
    # The renderer mirrors the skeleton for negative X scales. The world
    # coordinates and extents of its touch rectangles use the magnitude.
    scale = abs(ui.get("scale") or 1)
    result = []
    items = data.get("items", [])
    # In 3.4 the second ring is tagged role 1, but both TriggerIndex_10
    # and the destination of the inheritance map refer to it in role 2.
    source = "prefabs_spine_30490_skin_mareerouge06a_spine"
    if (folder.name == "prefabs_spine_30490_skin_mareerouge06b_spine"
            and source in _scene_ids(row or {}, "scenes") and not any(i.get("index") == 10 for i in items)):
        shared = _read(folder.parent / source / "actions.json", {}).get("items", [])
        items = [*items, *(i for i in shared if i.get("index") == 10 and i.get("sName") == "ring")]
    for item in items:
        # Wallpaper exports are already in skeleton coordinates. Workshop
        # extraction folders instead contain prefab positions and audio IDs.
        raw = "sName" in item or "areas" in item or "content" in item
        name = item.get("sName" if raw else "name") or ""
        content = (item.get("content") or {}) if raw else item
        order = [x for x in content.get("orderActions", []) if isinstance(x, str) and x]
        random = [x for x in content.get("randomActions", []) if isinstance(x, list) and len(x) == 2
                  and isinstance(x[0], str) and x[0] and isinstance(x[1], (int, float)) and x[1] > 0]
        if not name:
            name = order[0] if order else random[0][0] if random else ""
        switch = _switch(item, row or {})
        if switch and content.get("isSpineUI"):
            switch["panel"] = True
        if content.get("asmr") and row and row.get("asmrScene") in _scene_ids(row, "scenes"):
            switch = {"target": row["asmrScene"], "ms": 0}
        if not (item.get("sType") or (name and name != "in") or switch or content.get("changeIdle") or content.get("activation")):
            continue
        rects = []
        for area in item.get("areas" if raw else "rects", []):
            if len(area) < 4:
                continue
            x, y, w, h, *angle = map(float, area)
            if raw:
                x, y, w, h = (x - ox) / scale, (y - oy) / scale, w / scale, h / scale
            if w > 0 and h > 0:
                rects.append([x, y, w, h, angle[0] if angle else 0])
        if raw:
            rects = rects[:1]
        if item.get("subAction") or name == "in":
            # The client handles these through a nested UI. Placeholder areas
            # coincide at the origin, so expose them only in the action picker.
            rects = []
        if not rects and not item.get("sType") and not (row and row.get("scenes")):
            continue
        change = content.get("changeIdle")
        if isinstance(change, list) and change:
            change = {"anim": change[0], "delay": change[1] if len(change) > 1 else 0,
                      **({"keep": change[2:]} if len(change) > 2 else {})}
        lines = [(data.get("audio") or {}).get(str(a), {}) for a in item.get("audioId", [])] if raw else item.get("audio", [])
        audio = []
        for line in lines:
            filename = line.get("file") or (str(line.get("cue") or "") + ".wav")
            if not _SOUND.fullmatch(filename) or not (folder / "voice" / filename).is_file():
                filename = ""
            if not filename and not line.get("text") and not (order or random or content.get("clicks")):
                continue
            audio.append({"file": filename, "text": "" if item.get("hideTxt") else line.get("text", "")})
        # The source expresses short multi-click windows in seconds.
        timeout = float(content.get("clickTime") or (0 if raw else 3))
        result.append({
            **_rules(folder, item, content, scale),
            **({"order": order} if order else {}),
            **({"random": random} if random else {}),
            **({"subAction": True} if item.get("subAction") else {}),
            **({"switch": switch} if switch else {}),
            "id": str(item.get("index", len(result))), "name": name, "rects": rects,
            "hidden": bool(content.get("isHide")), "activation": content.get("activation") or {},
            "idle": change, "clicks": content.get("clicks") or [], "timeout": timeout * 1000 if timeout <= 60 else timeout,
            "gesture": item.get("gesture") or 0, "drag": content.get("gestureDatas"), "audio": audio,
        })
    return result


def _atlas(folder):
    atlas = _local_path(folder, "character.atlas")
    # Every atlas page starts a new paragraph. Never let a model request
    # arbitrary relative paths or remote URLs from the authenticated viewer.
    pages = []
    first = True
    for line in atlas.read_text(encoding="utf-8-sig").splitlines():
        name = line.strip()
        if not name:
            first = True
        elif first:
            if not _TEXTURE.fullmatch(name):
                raise HTTPException(422, "图集包含无效的贴图名")
            _local_path(folder, name)
            pages.append(name)
            first = False
    if not pages:
        raise HTTPException(422, "图集没有可用贴图")
    return atlas


@router.get("/{key}/scene")
def scene(key: str):
    folder = _assets(key)
    try:
        still = not (folder / "character.json").is_file() and isinstance(_read(folder / "still.json", None), dict)
        if still:
            _local_path(folder, "character.png")
        else:
            _local_path(folder, "character.json")
            _atlas(folder)
        row = {} if still else _index().get(key, {})
        scenes = _scene_ids(row, "scenes")
        actions = [] if still else _actions(folder, row)
        try:
            voices, tracks = _voices(folder)
        except (HTTPException, TypeError, AttributeError, OSError):
            # An optional voice manifest must not prevent animation playback.
            voices, tracks = [], []
        intro = next((a for a in actions if a["name"] == "in"), None)
        result = {"actions": [a for a in actions if a["name"] != "in"], "voices": voices}
        source = _read(folder / "origin.json", {}).get("source", key)
        if isinstance(source, str) and source.startswith("prefabs_spine_") and _ID.fullmatch(source):
            result["model"] = source.removesuffix("_fhx")
        if intro:
            result["intro"] = intro
        if still:
            result["still"] = True
        if tracks:
            result["tracks"] = tracks
        ui = (_read(folder / "spine.json", {}).get("ui") or {})
        if ui.get("pos") and ui.get("scale"):
            result["ui"] = ui
        if key in scenes:
            result["scenes"] = scenes
            if row.get("asmrScene") in scenes:
                result["asmrScene"] = row["asmrScene"]
            cuts = _scene_ids(row, "cuts")
            if len(scenes) == 2 and len(cuts) == 1 and row.get("switchTip"):
                result["tipSwitch"] = {"tip": row["switchTip"], "via": cuts[0], "ms": 2667,
                                       "target": scenes[1 - scenes.index(key)]}
        return result
    except (TypeError, KeyError, IndexError, ValueError, AttributeError, OSError):
        raise HTTPException(422, "无法读取装束的图集或互动配置") from None


@router.get("/{key}/files/{name:path}")
def asset(key: str, name: str):
    folder = _assets(key)
    if name == "character.atlas":
        path = _atlas(folder)
    elif name == "character.json" or _TEXTURE.fullmatch(name):
        path = _local_path(folder, name)
    elif name.startswith("voice/") and _SOUND.fullmatch(name[6:]):
        path = _local_path(folder, name)
    else:
        raise HTTPException(404, "未找到素材")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})
