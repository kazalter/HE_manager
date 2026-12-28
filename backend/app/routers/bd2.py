import os

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session

from .. import auth, models
from ..database import get_db
from ..services.bd2_viewer import character_catalog, guest_config_with_audio, preview_file
from ..services.bd2_runtime import (
    _bd2_asset_root,
    _bd2_atlas_with_spine41_aliases,
    _bd2_char_info,
    _bd2_collect_spine_assets,
    _bd2_request_cancel,
    _bd2_run_download,
    _bd2_run_viewer_import,
    _bd2_spine_dir,
    _bd2_status_snapshot,
    _bd2_try_reserve_download,
)

router = APIRouter()


def _list_spine(root: str) -> list[dict]:
    char_info, spine_to_char = _bd2_char_info(root)
    return [
        *_bd2_collect_spine_assets(root, char_info, spine_to_char, kind="char", folder="char"),
        *_bd2_collect_spine_assets(root, char_info, spine_to_char, kind="cutscene", folder="cutscenes"),
        *_bd2_collect_spine_assets(root, char_info, spine_to_char, kind="illust", folder="illust"),
    ]


@router.get("/bd2/spine")
def list_bd2_spine_assets(db: Session = Depends(get_db)):
    root = _bd2_asset_root(db)
    return {"root": root, "assets": _list_spine(root)}


@router.get("/bd2/spine/viewer")
def list_bd2_characters(db: Session = Depends(get_db)):
    root = _bd2_asset_root(db)
    return {"root": root, "characters": character_catalog(root, _list_spine(root))}


@router.get("/bd2/spine/preview/{filename:path}")
def get_bd2_preview(filename: str, db: Session = Depends(get_db)):
    root = _bd2_asset_root(db)
    target = preview_file(root, filename)
    if not target:
        raise HTTPException(status_code=404, detail="Preview file not found")
    headers = {"Cache-Control": "private, max-age=300"}
    document = guest_config_with_audio(root, filename, target)
    if document is not None:
        return JSONResponse(document, headers={"Cache-Control": "private, no-cache"})
    return FileResponse(target, headers=headers)


@router.get("/bd2/spine/download/status")
def bd2_download_status(_: models.User = Depends(auth.require_admin)):
    return _bd2_status_snapshot()


@router.post("/bd2/spine/download/cancel")
def bd2_download_cancel(_: models.User = Depends(auth.require_admin)):
    if not _bd2_request_cancel():
        raise HTTPException(status_code=409, detail="No download in progress")
    return {"status": "cancelling"}


@router.post("/bd2/spine/download/viewer", status_code=202)
def bd2_import_viewer(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    _: models.User = Depends(auth.require_admin),
):
    root = _bd2_asset_root(db)
    catalog = {"characters": character_catalog(root, _list_spine(root))}
    if not _bd2_try_reserve_download(root, source="viewer"):
        raise HTTPException(status_code=409, detail="已有素材导入或同步正在进行")
    background_tasks.add_task(_bd2_run_viewer_import, root, catalog)
    return {"status": "started", "source": "viewer"}


@router.get("/bd2/spine/{kind}/{asset_id}/{filename}")
def get_bd2_spine_file_by_kind(kind: str, asset_id: str, filename: str, db: Session = Depends(get_db)):
    if kind not in {"char", "cutscene", "illust"}:
        raise HTTPException(status_code=400, detail="Invalid Spine asset kind")
    return _bd2_spine_file_response(asset_id, filename, kind=kind, db=db)


@router.get("/bd2/spine/{asset_id}/{filename}")
def get_bd2_spine_file(asset_id: str, filename: str, db: Session = Depends(get_db)):
    return _bd2_spine_file_response(asset_id, filename, kind="char", db=db)


def texture_name(directory, filename: str) -> str:
    # Some original atlases use lowercase page names on a case-sensitive volume.
    # Only accept a single, non-symlink sibling, never a path supplied by an atlas.
    if (os.path.basename(filename) == filename and filename.lower().endswith(".png")
            and not os.path.exists(os.path.join(directory, filename))):
        matches = [entry.name for entry in os.scandir(directory)
                   if entry.name.casefold() == filename.casefold() and entry.is_file(follow_symlinks=False)]
        if len(matches) == 1:
            return matches[0]
    return filename


def _bd2_spine_file_response(asset_id: str, filename: str, *, kind: str, db: Session):
    root = _bd2_asset_root(db)
    asset_dir = _bd2_spine_dir(root, asset_id, kind=kind)
    safe_name = os.path.basename(filename)
    if safe_name != filename:
        raise HTTPException(status_code=400, detail="Invalid filename")
    safe_name = texture_name(asset_dir, safe_name)
    target = os.path.realpath(os.path.join(asset_dir, safe_name))
    real_asset_dir = os.path.realpath(asset_dir)
    if not (target == real_asset_dir or target.startswith(real_asset_dir + os.sep)):
        raise HTTPException(status_code=400, detail="Invalid file path")
    if not os.path.exists(target) or not os.path.isfile(target):
        raise HTTPException(status_code=404, detail="Spine file not found")
    if safe_name.lower().endswith(".atlas"):
        with open(target, "r", encoding="utf-8", errors="replace") as file:
            atlas_text = file.read()
        return Response(
            content=_bd2_atlas_with_spine41_aliases(atlas_text),
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )
    return FileResponse(target)


@router.post("/bd2/spine/download")
def bd2_download(
    payload: dict,
    background_tasks: BackgroundTasks,
    _: models.User = Depends(auth.require_admin),
):
    target_dir = str(payload.get("target_dir") or "").strip()
    if not target_dir:
        raise HTTPException(status_code=400, detail="target_dir is required")
    target_dir = os.path.abspath(target_dir)
    if not _bd2_try_reserve_download(target_dir):
        raise HTTPException(status_code=409, detail="Download already in progress")
    background_tasks.add_task(_bd2_run_download, target_dir)
    return {"status": "started", "target_dir": target_dir}
