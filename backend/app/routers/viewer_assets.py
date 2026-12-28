"""Adapters for the three existing players. Never move or rewrite model files."""
import io
import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Response, UploadFile
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth, models
from ..database import get_db
from ..services.bd2_release import atlas_pages
from ..services.bd2_viewer import preview_file
from . import bd2, crosscore, l2d
from .viewer import Key

router = APIRouter(prefix="/users/me/viewer", tags=["viewer"])
Resource = models.ViewerResource


class Metadata(BaseModel):
    key: Key
    name: str = Field(default="", max_length=100)
    tags: str = Field(default="", max_length=250)
    hidden: bool = False
    archived: bool = False
    reset_cover: bool = False


@router.put("/resource")
def save(item: Metadata, db: Session = Depends(get_db), _=Depends(auth.require_admin)):
    row = db.get(Resource, item.key) or Resource(key=item.key)
    row.name, row.tags = item.name.strip(), item.tags.strip()
    row.hidden, row.archived = item.hidden, item.archived
    if item.reset_cover:
        row.cover = None
    db.add(row)
    db.commit()
    return {"ok": True}


@router.post("/cover")
def set_cover(key: Key, file: UploadFile = File(...), db: Session = Depends(get_db), _=Depends(auth.require_admin)):
    data = file.file.read(8_388_609)
    try:
        if len(data) > 8_388_608:
            raise ValueError
        with Image.open(io.BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
            if image.width * image.height > 24_000_000:
                raise ValueError
            image.thumbnail((640, 800))
            result = io.BytesIO()
            image.convert("RGB").save(result, "JPEG", quality=86)
    except (OSError, ValueError, Image.DecompressionBombError):
        raise HTTPException(422, "请选择不超过 8 MB、2400 万像素的 JPG、PNG 或 WebP") from None
    row = db.get(Resource, key) or Resource(key=key)
    row.cover = result.getvalue()
    db.add(row)
    db.commit()
    return {"ok": True}


@router.get("/cover")
def cover(key: Key, db: Session = Depends(get_db), user=Depends(auth.get_current_user)):
    row = db.get(Resource, key)
    if not row or not row.cover or ((row.hidden or row.archived) and not user.is_admin):
        raise HTTPException(404)
    return Response(row.cover, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def _collect(db):
    items, warnings = [], []
    covers = _read(l2d._models_root() / ".he-viewer-covers/index.json")

    def add(key, character, name, **extra):
        digest = covers.get(key) if isinstance(covers, dict) else None
        path = (f"/l2d/models/.he-viewer-covers/{digest}.jpg"
                if isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest) else "")
        items.append(dict(key=key, character=character, name=name, cover=path, installed=True) | extra)

    try:
        for row in l2d.list_live2d_models():
            add("azur/" + row["id"], unquote(row["url"].split("/")[-3]), row["name"])
    except (HTTPException, OSError, ValueError):
        warnings.append("碧蓝航线")
    try:
        for row in crosscore.list_skins()["skins"]:
            key = row["id"]
            preview = f"/l2d/models/crosscore/previews/covers/{key}" if row.get("preview") else ""
            add("crosscore/" + key, row["character"], row["name"], installed=bool(row.get("installed")),
                cover=preview, voice=bool(row.get("voiceReady")), importVoice=bool(row.get("canImportVoice")),
                still=bool(row.get("still")), scenes=row.get("scenes", []))
    except (HTTPException, OSError, ValueError, KeyError):
        warnings.append("交错战线")
    try:
        for char in bd2.list_bd2_characters(db)["characters"]:
            for row in char["guests"]:
                add("bd2/" + row["id"], char["name"], row["name"], subtitles=bool(row.get("subtitles_url")))
            for row in char["costumes"]:
                if row["standing"] or row["cutscene"]:
                    add("bd2-costume/" + row["id"], char["name"], row["name"],
                        modes=[k for k in ("standing", "cutscene") if row[k]])
    except (HTTPException, OSError, ValueError, KeyError):
        warnings.append("棕色尘埃 2")
    return items, warnings


_cache_lock = threading.Lock()
_cached = None


@router.get("/catalog")
def catalog(refresh: bool = False, manage: bool = False, db: Session = Depends(get_db),
            user=Depends(auth.get_current_user)):
    global _cached
    if manage and not user.is_admin:
        raise HTTPException(403)
    with _cache_lock:
        if not _cached or time.monotonic() - _cached[0] > (2 if refresh else 120):
            items, warnings = _collect(db)
            _cached = time.monotonic(), items, warnings
        _, items, warnings = _cached
    overrides = {row.key: row for row in db.execute(select(
        Resource.key, Resource.name, Resource.tags, Resource.hidden, Resource.archived,
        Resource.cover.is_not(None).label("custom")))}
    rows = []
    for item in items:
        row = overrides.get(item["key"])
        if row:
            if (row.hidden or row.archived) and not manage:
                continue
            item = dict(item, name=row.name or item["name"], alias=row.name, tags=row.tags,
                        hidden=row.hidden, archived=row.archived, custom=row.custom)
        rows.append(item)
    return {"items": rows, "warnings": warnings}


def _size(folder):
    total = 0
    for directory, _, files in os.walk(folder):
        for name in files:
            path = Path(directory) / name
            try:
                if not path.is_symlink():
                    total += path.stat().st_size
            except OSError:
                continue
    return total


def _check_azur(row):
    model = l2d._model_file(unquote(row["url"].removeprefix("/l2d/models/")))
    refs = _read(model).get("FileReferences", {})
    textures = refs.get("Textures", [])
    files = [refs.get("Moc"), *textures]
    sounds = []
    for group in refs.get("Motions", {}).values():
        for motion in group:
            files.append(motion.get("File"))
            if motion.get("Sound"):
                sounds.append(motion["Sound"])
    for entry in _read(model.with_name(row["id"] + ".voices.json")).values():
        if isinstance(entry, dict) and entry.get("file"):
            sounds.append(entry["file"])
    for name in files + sounds:
        if not name or not textures or not (model.parent / name).resolve().is_relative_to(model.parent) or not (model.parent / name).is_file():
            raise ValueError
    return "有语音" if sounds else "未配置语音"


def _check_bd2(root, row):
    for model in row.get("poses", {}).values() if "poses" in row else [row.get("standing"), row.get("cutscene")]:
        if not model:
            continue
        def resolve(url):
            if url.startswith("/bd2/spine/preview/"):
                return preview_file(root, unquote(url.removeprefix("/bd2/spine/preview/")))
            kind, owner, name = url.removeprefix("/bd2/spine/").split("/")
            path = Path(bd2._bd2_spine_dir(root, owner, kind=kind)) / name
            return path if path.is_file() and not path.is_symlink() else None
        atlas = resolve(model["atlas_url"])
        if not atlas or not resolve(model["skeleton_url"]):
            raise ValueError
        pages = atlas_pages(atlas)
        if not model["atlas_url"].startswith("/bd2/spine/preview/"):
            pages = [bd2.texture_name(atlas.parent, page) for page in pages]
        if not pages or any(not (atlas.parent / page).is_file() for page in pages):
            raise ValueError
    if "config_url" not in row:
        return ""
    name = row["config_url"].removeprefix("/bd2/spine/preview/")
    target = preview_file(root, name)
    if not target:
        raise ValueError
    doc = bd2.guest_config_with_audio(root, name, target) or _read(target)
    events = doc["scene"].get("audio", {}).get("events", {})
    languages = set()
    for event, entry in events.items():
        localized = entry.get("languages", {})
        languages.update(localized)
        if event.endswith("_KR"):
            languages.add("ko-KR")
        if event.endswith("_JP"):
            languages.add("ja-JP")
        for digest in [entry.get("file"), *localized.values()]:
            if digest and not preview_file(root, f"guest-audio/{digest}.ogg"):
                raise ValueError
    return " / ".join(sorted(languages)) or ("有音效" if events else "未配置语音")


_scan_lock = threading.Lock()
_scan = {"status": "idle"}


def _run_scan(root):
    global _scan
    errors, voices, sizes = {}, {}, {}
    count = 0
    for game, directory in (("azur", l2d._models_root()), ("crosscore", crosscore._root()), ("bd2", Path(root) if root else None)):
        try:
            _scan = {"status": "running", "game": game, "count": count}
            if not directory or not directory.is_dir():
                errors[game] = "未找到素材目录"
                continue
            sizes[game] = _size(directory)
            if game == "azur":
                rows = [("azur/", row) for row in l2d.list_live2d_models()]
            elif game == "crosscore":
                rows = [("crosscore/", row) for row in crosscore.list_skins()["skins"] if row.get("installed")]
            else:
                chars = bd2.character_catalog(root, bd2._list_spine(root))
                rows = [(prefix, row) for c in chars for group, prefix in
                        (("guests", "bd2/"), ("costumes", "bd2-costume/")) for row in c[group]]
            for prefix, row in rows:
                key = prefix + row["id"]
                count += 1
                if count % 10 == 0:
                    _scan = {"status": "running", "game": game, "count": count}
                try:
                    if game == "azur":
                        voices[key] = _check_azur(row)
                    elif game == "crosscore":
                        folder = crosscore._assets(row["id"])
                        if row.get("still"):
                            crosscore._local_path(folder, "character.png")
                        else:
                            crosscore._atlas(folder)
                            if not _read(crosscore._local_path(folder, "character.json")):
                                raise ValueError
                        if row.get("voiceReady"):
                            tracks = crosscore._voices(folder)[1]
                            if not tracks or len(tracks) != len(_read(folder / "voice/voice.json")["lines"]):
                                raise ValueError
                            voices[key] = f"{len(tracks)} 条语音"
                    else:
                        voices[key] = _check_bd2(root, row)
                except (HTTPException, OSError, ValueError, TypeError, KeyError, AttributeError):
                    errors[key] = "请检查骨骼、配置、图集、贴图或语音引用"
        except Exception:
            errors[game] = "无法完整读取资源目录"
    _scan = dict(status="done", sizes=sizes, count=count, errors=errors, voices=voices, at=int(time.time()))


@router.get("/audit")
def audit_status(_=Depends(auth.require_admin)):
    return _scan


@router.post("/audit", status_code=202)
def audit(tasks: BackgroundTasks, db: Session = Depends(get_db), _=Depends(auth.require_admin)):
    global _scan
    try:
        root = bd2._bd2_asset_root(db)
    except HTTPException:
        root = None
    with _scan_lock:
        if _scan["status"] != "running":
            _scan = {"status": "running", "count": 0}
            tasks.add_task(_run_scan, root)
    return _scan


@router.post("/subtitles")
def import_subtitles(key: Key, file: UploadFile = File(...), db: Session = Depends(get_db),
                     _=Depends(auth.require_admin)):
    """Merge translated lines by the audio digest already used by both players."""
    import tempfile

    if not re.fullmatch(r"bd2/illust_dating[0-9]+", key):
        raise HTTPException(422, "仅有缘之客场景支持此字幕格式")
    root = bd2._bd2_asset_root(db)
    scene = key.split("/")[1]
    name = f"guest/{scene}.json"
    source = preview_file(root, name)
    if not source:
        raise HTTPException(404, "场景不存在")
    doc = bd2.guest_config_with_audio(root, name, source) or _read(source)
    events = doc.get("scene", {}).get("audio", {}).get("events", {})
    allowed = {digest for row in events.values() if isinstance(row, dict)
               for digest in [row.get("file"), *row.get("languages", {}).values()] if isinstance(digest, str)}
    try:
        raw = file.file.read(1_048_577)
        if len(raw) > 1_048_576:
            raise ValueError
        lines = json.loads(raw)
        if not isinstance(lines, dict) or not lines or any(
            not re.fullmatch("[0-9a-f]{64}", digest) or digest not in allowed
            or not isinstance(line, str) or not 0 < len(line.strip()) <= 2000
            for digest, line in lines.items()
        ):
            raise ValueError
    except (ValueError, TypeError):
        raise HTTPException(422, "请提供当前场景的语音摘要与译文对应表，JSON 文件最多 1 MB") from None
    folder = Path(root).resolve() / "preview" / "guest-subtitles"
    target = folder / f"{scene}.json"
    if folder.is_symlink() or folder.parent.is_symlink() or target.is_symlink():
        raise HTTPException(409, "不支持链接目录")
    with _cache_lock:
        global _cached
        folder.mkdir(exist_ok=True)
        existing = _read(target)
        if target.exists() and (not existing or not isinstance(existing, dict)):
            raise HTTPException(409, "请先检查已有字幕文件")
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
            temp = Path(stream.name)
        try:
            temp.write_text(json.dumps({**existing, **lines}, ensure_ascii=False), encoding="utf8")
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        _cached = None
    return {"updated": len(lines)}
