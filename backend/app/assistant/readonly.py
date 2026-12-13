"""Bounded metadata reads. Never open media files or call view/history routes."""

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import case, func, or_
from sqlalchemy.orm import selectinload
from .. import models, recommendations
from .identity import require_tool_context
from . import schemas

READ_TOOLS = frozenset(
    {
        "query_sql",
        "search_media",
        "get_media_detail",
        "get_library_stats",
        "recommend_media",
        "list_duplicate_candidates",
        "list_tags",
        "list_folders",
    }
)
HIDDEN = models.HIDDEN_DUP_STATUSES


class DetailQuery(schemas.ScopeQuery):
    media_id: schemas.PositiveID


ARGS = {
    "query_sql": schemas.SQLQuery,
    "search_media": schemas.MediaQuery,
    "get_media_detail": DetailQuery,
    "get_library_stats": schemas.StatsQuery,
    "recommend_media": schemas.RecommendationQuery,
    "list_duplicate_candidates": schemas.PageQuery,
    "list_tags": schemas.PageQuery,
    "list_folders": schemas.PageQuery,
}


def scoped(db, scope="normal"):
    rows = db.query(models.Media).filter(models.Media.media_type.in_(("manga", "video", "image", "audio")))
    if scope == "all":
        return rows
    if scope == "missing":
        return rows.filter(models.Media.is_missing == True)
    if scope == "duplicate":
        return rows.filter(models.Media.duplicate_status.in_(("strong_duplicate", "suspected_duplicate", "dedup_excluded", "weak_suspected")))
    if scope == "checking":
        return rows.filter(models.Media.duplicate_status.in_(("checking", "dedup_pending")))
    return visible(db)


def visible(db):
    return db.query(models.Media).filter(
        models.Media.is_missing == False,
        models.Media.duplicate_status.notin_(HIDDEN),
        models.Media.media_type.in_(("manga", "video", "image", "audio")),
    )


def tag_dto(tag, count=0):
    return schemas.TagDTO(
        id=tag.id,
        name=(tag.name or "")[:80],
        namespace=(tag.namespace or "general")[:40],
        count=count,
    ).model_dump()


def safe_source_url(value):
    try:
        schemas.MediaPatch(source_url=value)
        return value
    except ValueError:
        return None


def folder_label(path, fallback):
    # Model-facing results name roots without exposing server absolute paths.
    label = (path or "").replace("\\", "/").rstrip("/").split("/")[-1]
    return label[:500] if label and not label.endswith(":") else fallback


def media_dto(row):
    tags = sorted(row.tags, key=lambda t: t.id)
    site = row.source_site
    if site and any(c in site for c in ("://", "/", "\\", "@", "?")):
        site = None
    return schemas.MediaDetailDTO(
        id=row.id,
        added_at=(row.created_at.replace(tzinfo=timezone.utc).astimezone(LOCAL).isoformat()
                  if row.created_at else None),
        title=(row.title or "")[:500],
        artist=(row.artist[:500] if row.artist else None),
        media_type=row.media_type,
        tags=[tag_dto(t) for t in tags[:50]],
        rating=max(0, min(5, row.rating or 0)),
        favorite=bool(row.favorite),
        view_status=(row.view_status or "unviewed")[:30],
        duration=max(0, row.duration) if row.duration is not None else None,
        page_count=max(0, row.page_count) if row.page_count is not None else None,
        source_site=site[:100] if site else None,
        folder_id=row.folder_id,
        file_size=max(0, row.file_size) if row.file_size is not None else None,
        progress=max(0, row.progress or 0),
        is_missing=bool(row.is_missing),
        duplicate_status=row.duplicate_status or "unique",
        source_url=safe_source_url(row.source_url),
        truncated=len(tags) > 50
        or len(row.title or "") > 500
        or len(row.artist or "") > 500,
    ).model_dump()


MAX_CARD_IDS = 60


def media_cards(db, ids):
    """Admin UI rows for result cards (covers etc.); never returned to the model."""
    wanted = list(dict.fromkeys(i for i in ids if isinstance(i, int) and i > 0))
    if len(wanted) > MAX_CARD_IDS:
        raise HTTPException(422, "assistant_invalid_tool_args")
    if not wanted:
        return []
    rows = (
        db.query(models.Media)
        .options(selectinload(models.Media.tags))
        .filter(models.Media.id.in_(wanted))
        .all()
    )
    by_id = {row.id: row for row in rows}
    return [by_id[i] for i in wanted if i in by_id]


def page(items, total, args):
    return {
        "items": items,
        "total": total,
        "offset": args.offset,
        "has_more": args.offset + len(items) < total,
        "next_offset": args.offset + len(items) if args.offset + len(items) < total else None,
    }


LOCAL = timezone(timedelta(hours=8))
GROUP_LIMIT = 100


def local_now():
    return datetime.now(LOCAL)


def as_utc(value):
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def date_bounds(query):
    """Inclusive local dates to a half-open interval. SQLite stores naive UTC."""
    now = local_now()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    one = timedelta(days=1)
    if query.last_days:
        return day - (query.last_days - 1) * one, day + one
    if query.last_hours:
        return now - timedelta(hours=query.last_hours), now
    if query.period:
        week = day - timedelta(days=day.weekday())
        month = day.replace(day=1)
        year = month.replace(month=1)
        return {
            "today": (day, day + one),
            "yesterday": (day - one, day),
            "this_week": (week, day + one),
            "last_week": (week - 7 * one, week),
            "this_month": (month, day + one),
            "last_month": ((month - one).replace(day=1), month),
            "this_year": (year, day + one),
            "last_year": (year.replace(year=year.year - 1), year),
        }[query.period]
    start = datetime.fromisoformat(query.start_date).replace(tzinfo=LOCAL) if query.start_date else None
    end = datetime.fromisoformat(query.end_date).replace(tzinfo=LOCAL) + one if query.end_date else None
    return start, end


def filtered_media(db, query):
    rows = scoped(db, query.scope)
    media = models.Media
    if query.query:
        rows = rows.filter(media.title.icontains(query.query, autoescape=True))
    if query.tag:
        rows = rows.filter(media.tags.any(models.Tag.name == query.tag))
    for field in ("media_type", "favorite", "view_status", "folder_id", "rating"):
        value = getattr(query, field)
        if value is not None:
            rows = rows.filter(getattr(media, field) == value)
    start, end = date_bounds(query)
    if start:
        rows = rows.filter(media.created_at >= as_utc(start))
    if end:
        rows = rows.filter(media.created_at < as_utc(end))
    return rows, start, end


def inclusive_end(end, rolling):
    if end is None:
        return None
    last = end - timedelta(microseconds=1)
    return last.isoformat() if rolling else last.date().isoformat()


def library_stats(db, query):
    rows, start, end = filtered_media(db, query)
    m = models.Media
    summary = rows.with_entities(
        m.media_type, func.count(m.id),
        func.sum(case((m.favorite.is_(True), 1), else_=0)),
        func.sum(case((m.view_status == "viewed", 1), else_=0)),
        func.sum(case((m.file_size > 0, m.file_size), else_=0)),
    ).group_by(m.media_type).all()
    result = {
        "scope": query.scope, "total": sum(x[1] for x in summary),
        "by_type": {x[0]: x[1] for x in summary},
        "favorite_count": sum(x[2] for x in summary),
        "watched_count": sum(x[3] for x in summary),
        "added_from": (start.isoformat() if query.last_hours else start.date().isoformat()) if start else None,
        "added_through": inclusive_end(end, query.last_hours),
    }
    if query.include_size:
        result["size_bytes"] = sum(x[4] for x in summary)
    if query.group_by:
        formats = {"day": "%Y-%m-%d", "month": "%Y-%m", "year": "%Y"}
        if query.group_by in formats:
            # SQLite rounds fractional seconds. Cut off subseconds before grouping.
            field = func.strftime(formats[query.group_by], func.substr(m.created_at, 1, 19), "+8 hours")
        else:
            field = {"rating": m.rating, "folder_id": m.folder_id,
                     "view_status": m.view_status, "duplicate_status": m.duplicate_status}[query.group_by]
        groups = (rows.with_entities(field, func.count(m.id)).group_by(field)
                  .order_by(field).offset(query.group_offset).limit(GROUP_LIMIT + 1).all())
        result["group_by"] = query.group_by
        result["groups"] = {str(k) if k is not None else "unknown": n for k, n in groups[:GROUP_LIMIT]}
        if (query.group_by == "day" and start and end and not query.last_hours
                and (end - start).days <= GROUP_LIMIT and query.group_offset == 0):
            counts = result["groups"]
            result["groups"] = {}
            for index in range((end - start).days):
                day = (start.date() + timedelta(days=index)).isoformat()
                result["groups"][day] = counts.get(day, 0)
        if len(groups) > GROUP_LIMIT:
            result["next_group_offset"] = query.group_offset + GROUP_LIMIT
    return result


def execute_read_tool(db, principal, context, name, args):
    if name not in READ_TOOLS:
        raise HTTPException(404, "assistant_unknown_tool")
    require_tool_context(db, principal, context)
    try:
        query = ARGS[name].model_validate(args)
    except ValidationError:
        raise HTTPException(422, "assistant_invalid_tool_args") from None
    if name == "query_sql":
        from .sql_reader import query as run_sql
        result = run_sql(db.get_bind().url.database, query.sql, user_id=principal.user_id)
    elif name == "search_media":
        rows, _, _ = filtered_media(db, query)
        rows = rows.options(selectinload(models.Media.tags))
        m = models.Media
        order = {"id_desc": (m.id.desc(),), "title": (m.title, m.id),
                 "newest": (m.created_at.desc(), m.id.desc()), "oldest": (m.created_at, m.id)}
        total = rows.count()
        items = [
            media_dto(x)
            for x in rows.order_by(*order[query.sort])
            .offset(query.offset)
            .limit(query.limit)
        ]
        result = page(items, total, query)
    elif name == "get_media_detail":
        row = (
            scoped(db, query.scope)
            .options(selectinload(models.Media.tags))
            .filter(models.Media.id == query.media_id)
            .first()
        )
        if row is None:
            raise HTTPException(404, "assistant_media_not_found")
        result = media_dto(row)
    elif name == "get_library_stats":
        result = library_stats(db, query)
    elif name == "recommend_media":
        if query.media_type in (None, "manga"):
            reply = recommendations.recommend_manga(
                db,
                query.query,
                query.limit,
                query.avoid_tags,
                query.preferred_tags,
                seed=query.seed,
                allow_ai=False,
            )
            result = {
                "items": [media_dto(x["media"]) for x in reply["recommendations"]],
                "method": "manga_retrieval",
                "basis": (
                    "依据已有标题、标签、画像及本地检索排序；未分析媒体原文件。"
                    + (reply.get("message") or "")
                )[:2000],
            }
        else:
            rows = (
                visible(db)
                .options(selectinload(models.Media.tags))
                .filter(models.Media.media_type == query.media_type)
            )
            if query.query:
                rows = rows.filter(
                    models.Media.title.icontains(query.query, autoescape=True)
                )
            if query.avoid_tags:
                rows = rows.filter(
                    ~models.Media.tags.any(models.Tag.name.in_(query.avoid_tags))
                )
            score = sum(
                (
                    case((models.Media.tags.any(models.Tag.name == t), 1), else_=0)
                    for t in query.preferred_tags
                ),
                0,
            )
            if query.preferred_tags:
                rows = rows.order_by(score.desc())
            result = {
                "items": [
                    media_dto(x)
                    for x in rows.order_by(
                        models.Media.rating.desc(), models.Media.id.desc()
                    ).limit(query.limit)
                ],
                "method": "metadata_filter",
                "basis": "依据已有标题、标签、评分和 ID 筛选排序；信息不足时无法判断内容品质，未分析媒体原文件。",
            }
    elif name == "list_tags":
        # Count only normal library items; tags remain useful even with zero matches.
        allowed = visible(db).with_entities(models.Media.id).subquery()
        counts = (
            db.query(models.media_tags.c.tag_id, func.count())
            .filter(models.media_tags.c.media_id.in_(db.query(allowed.c.id)))
            .group_by(models.media_tags.c.tag_id)
            .subquery()
        )
        rows = db.query(models.Tag, func.coalesce(counts.c[1], 0)).outerjoin(
            counts, models.Tag.id == counts.c.tag_id
        )
        result = page(
            [
                tag_dto(t, int(n))
                for t, n in rows.order_by(models.Tag.id)
                .offset(query.offset)
                .limit(query.limit)
            ],
            db.query(models.Tag).count(),
            query,
        )
    elif name == "list_folders":
        rows = db.query(models.Folder)
        items = []
        for row in (
            rows.order_by(models.Folder.id).offset(query.offset).limit(query.limit)
        ):
            items.append(
                {
                    "id": row.id,
                    "display_name": folder_label(row.path, "目录 " + str(row.id)),
                    "status": (row.status or "idle")[:80],
                    "readable": __import__("os").path.isdir(row.path or ""),
                }
            )
        result = page(items, rows.count(), query)
    else:
        rows = db.query(models.DuplicateCandidate).filter(
            models.DuplicateCandidate.status == "pending"
        )
        total = rows.count()
        page_rows = (
            rows.order_by(models.DuplicateCandidate.id)
            .offset(query.offset)
            .limit(query.limit)
            .all()
        )
        all_media_ids = list(
            {
                mid
                for r in page_rows
                for mid in (r.existing_media_id, r.candidate_media_id)
                if mid is not None
            }
        )
        title_map = (
            {
                mid: (title or "")[:500]
                for mid, title in db.query(models.Media.id, models.Media.title)
                .filter(models.Media.id.in_(all_media_ids))
                .all()
            }
            if all_media_ids
            else {}
        )
        items = []
        for row in page_rows:
            media_ids = [row.existing_media_id, row.candidate_media_id]
            titles = [
                title_map[i] if i in title_map else "已移除条目"
                for i in media_ids
            ]
            items.append(
                {
                    "id": row.id,
                    "media_ids": media_ids,
                    "titles": titles,
                    "score": float(row.similarity or 0),
                    "basis": "已有重复候选记录："
                    + ("强重复" if row.level == "strong_duplicate" else "疑似重复")
                    + "；仅供核查，未执行合并或删除。",
                }
            )
        result = page(items, total, query)
    return schemas.RESULT_TYPES[name].model_validate(result).model_dump(mode="json")
