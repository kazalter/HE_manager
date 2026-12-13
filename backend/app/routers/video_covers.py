from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..scanners.cover_selection import CoverOptions, load_options
from ..services import video_covers

# Mounted under /system so the regular administrator checks apply to every route.
router = APIRouter(prefix="/video-covers")


@router.get("")
def preferences():
    return {"options": load_options(), "job": video_covers.repair_status()}


@router.put("")
def save_preferences(options: CoverOptions, db: Session = Depends(get_db)):
    db.merge(models.VideoCoverPreference(id=1, options=options.model_dump_json()))
    db.commit()
    return options


class Frame(BaseModel):
    time_ms: int = Field(ge=0, le=2_147_483_647)


@router.post("/frame/{media_id}")
def set_frame(media_id: int, frame: Frame):
    changed = video_covers.change_cover(media_id, manual_ms=frame.time_ms)
    if not changed:
        raise HTTPException(404, "视频不可用")
    return changed


@router.post("/repair")
def repair(tasks: BackgroundTasks):
    return video_covers.begin_repair(tasks)


@router.post("/cancel")
def cancel():
    video_covers.cancel_repair()
    return {"ok": True}
