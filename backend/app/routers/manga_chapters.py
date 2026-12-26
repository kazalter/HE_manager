"""Shared, non-destructive manga indexes. All chapter boundaries are 1-based, inclusive."""
import hashlib
import json
import os
import re
import zipfile
from itertools import groupby
from pathlib import Path, PurePosixPath
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import auth
from ..database import get_db
from ..models import HIDDEN_DUP_STATUSES, MangaChapterIndex, Media
from ..services.manga_pages import get_manga_image_files
from ..services.media_operation_guard import guarded_mutation

router = APIRouter(tags=["chapters"])
MAX_ROWS = 3000
DATED = re.compile(r"^(?:\d{3,6}_)?((\d{4}-\d{2}-\d{2})[a-zA-Z]?)[_-]\d+(?:[_-]\d+)*$")


class Chapter(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, strict=True)
    title: str = Field(min_length=1, max_length=240)
    start: int = Field(ge=1)
    end: int = Field(ge=1)
    series: str = Field(default="", max_length=120)
    order: int = Field(default=0, ge=0, le=99999)
    date: str = Field(default="", max_length=32)


class ChapterEdit(BaseModel):
    revision: str = Field(max_length=32)
    signature: str = Field(max_length=64)
    chapters: list[Chapter] = Field(max_length=MAX_ROWS)


def _visible(db):
    return db.query(Media).filter(
        Media.media_type == "manga", Media.is_missing.is_not(True),
        or_(Media.duplicate_status.is_(None), Media.duplicate_status.notin_(HIDDEN_DUP_STATUSES)),
    )


def _book(db, media_id):
    media = _visible(db).filter(Media.id == media_id).first()
    if not media:
        raise HTTPException(404, "未找到这本漫画")
    try:
        files = get_manga_image_files(media)
    except (OSError, zipfile.BadZipFile):
        files = []
    if not files:
        raise HTTPException(409, "无法读取本册页面")
    names = [os.path.relpath(f, media.absolute_path) if media.extension == ".dir" else f for f in files]
    names = [name.replace("\\", "/") for name in names]
    signature = hashlib.sha256("\0".join(names).encode("utf-8", "surrogatepass")).hexdigest()
    return media, names, signature


def _normalize(rows, count):
    result, orders = [], set()
    for row in sorted(rows, key=lambda c: c.start):
        if row.start > row.end or row.end > count or (result and result[-1]["end"] >= row.start):
            raise ValueError("页码范围超出本册或与其他篇目重叠")
        if bool(row.series) != bool(row.order):
            raise ValueError("请同时填写系列名和正整数篇序")
        if row.series:
            key = (row.series, row.order)
            if key in orders:
                raise ValueError("系列内的篇序不能重复")
            orders.add(key)
        result.append(row.model_dump())
    return result


def _metadata(media, count):
    if media.extension != ".dir":
        return []
    path = Path(media.absolute_path) / "metadata.json"
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
            return []
        rows = json.loads(path.read_text(encoding="utf-8-sig")).get("chapters")
        if not isinstance(rows, list) or not 0 < len(rows) <= MAX_ROWS:
            return []
        return _normalize([Chapter.model_validate({**r, "title": r.get("title") or r.get("name")})
                           for r in rows], count)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return []


def _infer(media, names):
    rows = _metadata(media, len(names))
    if rows:
        return "metadata", rows
    paths = [PurePosixPath(name) for name in names]
    folders = [p.parent.name for p in paths]
    if all(folders) and len(set(folders)) > 1:
        source, labels = "folders", folders
    else:
        matches = [DATED.fullmatch(p.stem) for p in paths]
        if not all(matches):
            return "empty", []
        source, labels = "dates", [m[1] for m in matches]
    start = 1
    for label, group in groupby(labels):
        end = start + sum(1 for _ in group) - 1
        rows.append(Chapter(title=label[:240], start=start, end=end,
                            date=label[:10] if source == "dates" else "").model_dump())
        if len(rows) > MAX_ROWS:
            return "empty", []
        start = end + 1
    return (source, rows) if len(rows) > 1 else ("empty", [])


def _siblings(db, media):
    if not (media.artist or "").strip():
        return []
    books = (_visible(db).join(MangaChapterIndex)
             .filter(Media.artist == media.artist, Media.id != media.id,
                     or_(Media.page_count.is_(None), Media.page_count == MangaChapterIndex.page_count))
             .with_entities(Media.id, Media.title, MangaChapterIndex.chapters_json)
             .order_by(Media.title, Media.id))
    return [dict(id=mid, title=title, chapters=json.loads(raw)) for mid, title, raw in books if raw != "[]"]


def _response(db, media, names, signature):
    index = db.get(MangaChapterIndex, media.id)
    if index:
        source = "saved" if index.page_signature == signature else "stale"
        rows = json.loads(index.chapters_json)
    else:
        source, rows = _infer(media, names)
    return dict(source=source, chapters=rows, total=len(names), signature=signature,
                revision=index.revision if index else "", books=_siblings(db, media))


@router.get("/mobile/manga/{media_id}/chapters", dependencies=[Depends(auth.get_current_user)])
@router.get("/manga/{media_id}/chapters", dependencies=[Depends(auth.get_current_user)])
def get_chapters(media_id: int, db: Session = Depends(get_db)):
    return _response(db, *_book(db, media_id))


@router.put("/manga/{media_id}/chapters", dependencies=[Depends(auth.require_admin)])
@guarded_mutation
def save_chapters(media_id: int, edit: ChapterEdit, db: Session = Depends(get_db)):
    media, names, signature = _book(db, media_id)
    conflict = HTTPException(409, "目录或页面已变更，请重新打开目录后再编辑")
    if edit.signature != signature:
        raise conflict
    try:
        rows = _normalize(edit.chapters, len(names))
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    values = dict(page_count=len(names), page_signature=signature, revision=uuid4().hex,
                  chapters_json=json.dumps(rows, ensure_ascii=False))
    # Claim the revision before comparing sibling orders, in the same SQLite write transaction.
    try:
        if edit.revision:
            changed = db.query(MangaChapterIndex).filter_by(media_id=media_id, revision=edit.revision).update(values)
            if not changed:
                raise conflict
        else:
            db.add(MangaChapterIndex(media_id=media_id, **values))
            db.flush()
        orders = {(c["series"], c["order"]) for c in rows if c["series"]}
        if orders and any((c["series"], c["order"]) in orders for b in _siblings(db, media) for c in b["chapters"]):
            raise HTTPException(409, "同作者的其他分册已使用这个系列篇序")
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise conflict from error
    except HTTPException:
        db.rollback()
        raise
    return _response(db, media, names, signature)


@router.get("/manga/series")
def manga_series(db: Session = Depends(get_db)):
    from ..services.external.series import shelf
    return shelf(db)
