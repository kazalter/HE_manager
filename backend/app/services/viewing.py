"""Effective viewing history is private to the signed-in account."""
from datetime import datetime, timedelta
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, text

from ..models import Media, ViewingCompletion, ViewingReceipt, ViewingSession as View, ViewingSettings


class Rules(BaseModel):
    video_seconds: int = Field(60, ge=1, le=3600)
    video_percent: int = Field(30, ge=1, le=100)
    manga_seconds: int = Field(60, ge=1, le=3600)
    manga_pages: int = Field(3, ge=1, le=100)
    idle_seconds: int = Field(180, ge=10, le=3600)
    merge_minutes: int = Field(30, ge=1, le=1440)


class Report(BaseModel):
    completed: bool = False
    visit: UUID
    active_ms: int = Field(ge=1, le=604800000)
    pages: int = Field(0, ge=0, le=1000000)
    duration: float = Field(0, ge=0, le=604800)


def rules(db):
    row = db.get(ViewingSettings, 1)
    return Rules.model_validate_json(row.config) if row else Rules()


def aggregate(db, user_id):
    return db.query(
        View.media_id,
        func.count(View.id).label("view_count"),
        func.count(ViewingCompletion.session_id).label("completion_count"),
        func.max(ViewingCompletion.completed_at).label("last_completed_at"),
        func.count(func.distinct(func.date(View.started_at, "+8 hours"))).label("watch_days"),
        (func.sum(View.active_ms) / 1000.0).label("total_seconds"),
        func.min(View.started_at).label("first_watched_at"),
        func.max(View.last_at).label("last_watched_at"),
        func.count(View.id).filter(View.started_at >= datetime.utcnow() - timedelta(days=30)).label("views_30d"),
    ).outerjoin(ViewingCompletion, ViewingCompletion.session_id == View.id).filter(View.user_id == user_id).group_by(View.media_id)


def summary(db, user_id, media_id):
    row = aggregate(db, user_id).filter(View.media_id == media_id).first()
    return row._asdict() if row else None


def attach(db, user_id, items):
    if not items or not user_id:
        return
    rows = aggregate(db, user_id).filter(View.media_id.in_([item.id for item in items]))
    by_id = {row.media_id: row._asdict() for row in rows}
    for item in items:
        item.viewing = by_id.get(item.id)


def record(db, user_id, media_id, report):
    # Serialize the lookup and insert even for simultaneous first reports on SQLite.
    db.execute(text("BEGIN IMMEDIATE"))
    media = db.get(Media, media_id)
    if not media or media.is_missing or media.media_type not in ("video", "manga"):
        raise HTTPException(404, "该媒体不支持观看统计")
    policy = rules(db)
    visit = str(report.visit)
    receipt = db.get(ViewingReceipt, (user_id, visit))
    now = datetime.utcnow()
    if receipt:
        session = db.get(View, receipt.session_id)
        if session.media_id != media_id or session.user_id != user_id:
            raise HTTPException(409, "播放记录与媒体不匹配")
        delta = report.active_ms - receipt.active_ms
    else:
        if media.media_type == "video":
            duration = media.duration or report.duration
            minimum = min(policy.video_seconds, duration * policy.video_percent / 100) if duration else policy.video_seconds
            qualified = report.active_ms >= round(minimum * 1000)
        else:
            required = min(policy.manga_pages, media.page_count or policy.manga_pages)
            qualified = report.active_ms >= policy.manga_seconds * 1000 and report.pages >= required
        if not qualified:
            db.rollback()
            return False
        delta = report.active_ms
        start = now - timedelta(milliseconds=delta)
        session = db.query(View).filter(
            View.user_id == user_id, View.media_id == media_id,
            View.last_at >= start - timedelta(minutes=policy.merge_minutes),
        ).order_by(View.last_at.desc()).first()
        if not session:
            session = View(user_id=user_id, media_id=media_id, started_at=start, last_at=now, active_ms=0)
            db.add(session)
            db.flush()
        receipt = ViewingReceipt(session_id=session.id, user_id=user_id, visit=visit, active_ms=report.active_ms)
        db.add(receipt)
    if delta > 0:
        # Do not use an old idle gap as credit for simultaneous devices. Each
        # cumulative report covers at most the interval since the last device
        # advanced this session. Keep its full watermark even for an overlap.
        if session.active_ms and db.query(ViewingReceipt.visit).filter(
            ViewingReceipt.session_id == session.id, ViewingReceipt.visit != visit,
        ).first():
            delta = min(delta, max(0, round((now - session.last_at).total_seconds() * 1000)))
        session.active_ms = min(session.active_ms + delta, round((now - session.started_at).total_seconds() * 1000))
        session.last_at = now
        receipt.active_ms = report.active_ms
    if report.completed and not db.get(ViewingCompletion, session.id):
        db.add(ViewingCompletion(session_id=session.id, completed_at=now))
    db.commit()
    return True
