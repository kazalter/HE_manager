"""Account-scoped preference events and dashboard projections."""
from datetime import datetime, time, timedelta

from sqlalchemy import func

from ..models import Media, PreferenceEvent, Tag, ViewingCompletion, ViewingSession, media_tags
from . import viewing


def log_changes(db, user_id, media, patch):
    # Called before applying the patch and committed atomically with it.
    for kind in ("favorite", "rating"):
        if kind not in patch:
            continue
        previous, value = int(getattr(media, kind) or 0), int(patch[kind] or 0)
        if previous != value:
            db.add(PreferenceEvent(user_id=user_id, media_id=media.id, kind=kind,
                                   previous=previous, value=value))


def dashboard(db, user_id, days):
    days = days if days in (7, 30, 90) else 30
    now = datetime.utcnow()
    offset = timedelta(hours=8)
    first = (now + offset).date() - timedelta(days=days - 1)
    since = datetime.combine(first, time.min) - offset
    visible = (Media.is_missing.isnot(True),
               func.coalesce(Media.duplicate_status, "").notin_(("strong_duplicate", "dedup_excluded")))
    eligible = (*visible, Media.media_type.in_(("video", "manga")))
    period = viewing.aggregate(db, user_id).filter(ViewingSession.started_at >= since).subquery()
    lifetime = viewing.aggregate(db, user_id).subquery()

    trend = {(first + timedelta(days=i)).isoformat(): {"video": 0, "manga": 0} for i in range(days)}
    day = func.date(ViewingSession.started_at, "+8 hours")
    for date, kind, ms in db.query(day, Media.media_type, func.sum(ViewingSession.active_ms)).join(
        Media, Media.id == ViewingSession.media_id
    ).filter(*eligible, ViewingSession.user_id == user_id, ViewingSession.started_at >= since).group_by(day, Media.media_type):
        if date in trend:
            trend[date][kind] = ms / 1000

    def library(stats):
        return db.query(Media.id, Media.title, Media.media_type, Media.file_size,
                        stats.c.view_count, stats.c.watch_days, stats.c.total_seconds,
                        stats.c.last_watched_at).outerjoin(stats, stats.c.media_id == Media.id).filter(*eligible)

    def top(query):
        return [row._asdict() for row in query.limit(5)]

    recent = library(period).filter(period.c.view_count > 0)
    views, works, completions = recent.with_entities(
        func.sum(period.c.view_count), func.count(Media.id), func.sum(period.c.completion_count)
    ).one()
    repeat = recent.filter(period.c.view_count >= 2).order_by(
        period.c.view_count.desc(), period.c.watch_days.desc(), period.c.last_watched_at.desc(), Media.id.desc())
    worth = library(lifetime).filter(lifetime.c.view_count >= 3, lifetime.c.watch_days >= 2,
                                     Media.favorite.isnot(True)).order_by(
        lifetime.c.watch_days.desc(), lifetime.c.view_count.desc(), Media.id.desc())
    cutoff = now - timedelta(days=90)
    idle = library(lifetime).filter(
        Media.created_at < cutoff, func.coalesce(lifetime.c.last_watched_at, Media.created_at) < cutoff,
    )
    idle_count, idle_bytes = idle.with_entities(func.count(Media.id), func.sum(Media.file_size)).one()

    # Rank by active seconds. Each tag gets the full duration of the associated work.
    def rank(name):
        seconds = func.sum(period.c.total_seconds).label("seconds")
        return recent.with_entities(name.label("name"), seconds, func.count(Media.id).label("works"),
                                    func.sum(period.c.view_count).label("views")).group_by(name).order_by(
            seconds.desc(), func.count(Media.id).desc(), name)

    names = db.query(media_tags.c.media_id, Tag.name).join(
        Tag, Tag.id == media_tags.c.tag_id
    ).filter(Tag.namespace != "artist", Tag.name != "").distinct().subquery()
    tags = rank(names.c.name).join(names, names.c.media_id == Media.id)
    artist = func.trim(Media.artist)
    authors = rank(artist).filter(artist != "")

    changes = db.query(
        Media.id, Media.title, PreferenceEvent.kind, PreferenceEvent.previous,
        PreferenceEvent.value, PreferenceEvent.changed_at,
    ).join(PreferenceEvent, PreferenceEvent.media_id == Media.id).filter(
        *visible, PreferenceEvent.user_id == user_id, PreferenceEvent.changed_at >= since,
    ).order_by(PreferenceEvent.changed_at.desc(), PreferenceEvent.id.desc())
    finished = db.query(Media.id, Media.title, Media.media_type, ViewingCompletion.completed_at).join(
        ViewingSession, ViewingSession.media_id == Media.id
    ).join(ViewingCompletion, ViewingCompletion.session_id == ViewingSession.id).filter(
        *eligible, ViewingSession.user_id == user_id, ViewingCompletion.completed_at >= since,
    ).order_by(ViewingCompletion.completed_at.desc(), ViewingSession.id.desc())

    return {
        "days": days, "views": views or 0, "works": works, "completions": completions or 0,
        "trend": [{"day": date, **values} for date, values in trend.items()],
        "tags": top(tags), "authors": top(authors), "repeat": top(repeat), "worth": top(worth),
        "idle": top(idle.order_by(Media.file_size.desc(), Media.id.desc())),
        "idle_count": idle_count, "idle_bytes": idle_bytes or 0,
        "favorites": top(changes.filter(PreferenceEvent.kind == "favorite")),
        "ratings": top(changes.filter(PreferenceEvent.kind == "rating")),
        "finished": top(finished),
    }
