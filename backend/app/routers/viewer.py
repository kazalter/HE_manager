"""Personal Viewer library. Only send explicit edits, never replace a remote list."""
import json
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from .. import auth, models
from ..database import get_db

router = APIRouter(prefix="/users/me/viewer", tags=["viewer"])
Key = Annotated[str, StringConstraints(pattern=r"^(azur|crosscore|bd2|bd2-costume)/[A-Za-z0-9_.:-]{1,200}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=48)]
Stamp = Annotated[int, Field(ge=1, le=9_999_999_999_999)]


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: Key
    at: Stamp
    star: bool | None = None
    seen: bool | None = None
    scene: str = Field(default="", max_length=200, pattern=r"^[A-Za-z0-9_.:-]*$")


class Organize(BaseModel):
    action: Literal["create", "rename", "delete", "add", "move", "remove", "tag", "untag"]
    name: Label
    to: Label | None = None
    keys: list[Key] = Field(default_factory=list, max_length=5000)


class Sync(BaseModel):
    model_config = ConfigDict(extra="forbid")
    legacy: list[Key] = Field(default_factory=list, max_length=10000)
    edits: list[Edit] = Field(default_factory=list, max_length=10000)
    clear: Stamp | None = None
    organize: Organize | None = None
    language: Literal["ja-JP", "ko-KR"] | None = None
    language_at: Stamp | None = None


def organize(state, op, now):
    folders = state.setdefault("folders", {})
    name = op.name
    if op.action in ("tag", "untag"):
        tags = state.setdefault("tags", {})
        for key in op.keys:
            values = set(tags.get(key, []))
            if op.action == "tag":
                values.add(name)
            else:
                values.discard(name)
            tags[key] = sorted(values)
        return
    if op.action in ("create", "rename"):
        target = name if op.action == "create" else op.to
        if not target or target in folders:
            raise HTTPException(409, "请输入未使用的收藏夹名称")
        if op.action == "create":
            folders[name] = []
            return
    if name not in folders:
        raise HTTPException(409, "收藏夹已变更，请刷新")
    if op.action == "rename":
        folders[op.to] = folders.pop(name)
    elif op.action == "delete":
        del folders[name]
    elif op.action == "remove":
        folders[name] = sorted(set(folders[name]).difference(op.keys))
    else:
        for key in op.keys:
            if state["stars"].get(key, 0) <= 0:
                state["stars"][key] = now
        if op.action == "move":
            for folder in folders:
                folders[folder] = sorted(set(folders[folder]).difference(op.keys))
        folders[name] = sorted(set(folders[name]).union(op.keys))


def merge(state, body, now):
    # Negative timestamps are tombstones. Even a first login from another
    # pre-sync installation must not resurrect a deliberately removed item.
    stars = state.setdefault("stars", {})
    history = state.setdefault("history", {})
    scenes = state.setdefault("scenes", {})
    for key in body.legacy:
        stars.setdefault(key, now)
    if body.clear:
        state["clear"] = max(state.get("clear", 0), min(body.clear, now))
        for key, stamp in list(history.items()):
            if abs(stamp) <= state["clear"]:
                history.pop(key)
                scenes.pop(key, None)
    for edit in body.edits:
        key, at = edit.key, min(edit.at, now)
        if edit.star is not None:
            prev = stars.get(key, 0)
            if at > abs(prev) or (at == abs(prev) and not edit.star):
                stars[key] = at if edit.star else -at
                if not edit.star:
                    for items in state.get("folders", {}).values():
                        if key in items:
                            items.remove(key)
        if edit.seen is not None:
            prev = abs(history.get(key, 0))
            if at > state.get("clear", 0) and (at > prev or (at == prev and not edit.seen)):
                history[key] = at if edit.seen else -at
                if edit.seen and edit.scene:
                    scenes[key] = edit.scene
                else:
                    scenes.pop(key, None)
    if body.organize:
        organize(state, body.organize, now)
    if body.language:
        stamp = min(body.language_at or 1, now)
        if stamp > state.get("language_at", 0):
            state.update(language=body.language, language_at=stamp)
    return {
        "stars": {k: v for k, v in stars.items() if v > 0},
        "history": {k: v for k, v in history.items() if v > 0},
        "scenes": scenes, "folders": state.get("folders", {}),
        "tags": state.get("tags", {}), "language": state.get("language"),
    }


@router.post("/sync")
def sync(body: Sync, user=Depends(auth.get_current_user), db: Session = Depends(get_db)):
    profile = models.ViewerProfile
    write = bool(body.legacy or body.edits or body.clear or body.organize or body.language)
    if write:
        # Acquire the SQLite writer lock before reading the current document.
        db.execute(insert(profile).values(user_id=user.id, state="{}").on_conflict_do_nothing())
    row = db.get(profile, user.id)
    state = json.loads(row.state) if row else {}
    result = merge(state, body, time.time_ns() // 1_000_000)
    if write:
        row.state = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        db.commit()
    return result
