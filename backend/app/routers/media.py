from datetime import datetime
from io import BytesIO
import logging
import mimetypes
import os
import string
import tempfile
from typing import List, Optional
import zipfile
from PIL import Image

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import and_, exists, func, or_, text
from sqlalchemy.orm import Session, selectinload

from .. import auth, manga_search, media_cleanup, models, scanner, schemas, tagging, zh_conv
from ..database import get_db
from ..services import media_fts, video_collections, video_covers, viewing, preferences
from ..services.manga_pages import get_manga_image_files, get_manga_page_dimensions
from ..services.media_access import get_media_or_404
from ..services.range_response import accel_media_response, get_ranged_file_response
from ..services.media_operation_guard import guarded_mutation
from ..services.thumbnails import (
    THUMBNAIL_DIR,
    remove_cover_thumbnails,
    remove_manga_page_thumbnails,
    remove_thumbnails_batch,
    serve_thumbnail_file,
)

logger = logging.getLogger(__name__)

router = APIRouter()


def _queue_folder_scan(folder_id: int, background_tasks: BackgroundTasks) -> None:
    reservation = scanner.reserve_folder_scan(folder_id)
    if reservation is None:
        raise HTTPException(status_code=409, detail="Folder scan already queued or running")
    try:
        background_tasks.add_task(scanner.scan_folder, folder_id, reservation)
    except Exception:
        scanner.release_folder_scan(folder_id, reservation)
        raise


@router.get("/search-folder")
def search_folder(name: str):
    results = []
    search_roots = []

    for letter in string.ascii_uppercase:
        drive = f"{letter}:\\"
        if os.path.exists(drive):
            search_roots.append(drive)

    search_roots.append(os.path.expanduser("~"))

    for root in search_roots:
        try:
            for entry in os.listdir(root):
                full = os.path.join(root, entry)
                if os.path.isdir(full) and entry.lower() == name.lower():
                    results.append(full)
        except (PermissionError, OSError):
            continue

    return {"results": results}


@router.post("/folders", response_model=schemas.Folder)
@guarded_mutation
def create_folder(folder: schemas.FolderCreate, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    if not os.path.exists(folder.path):
        raise HTTPException(status_code=400, detail="指定的文件夹路径不存在，请检查路径是否正确。")

    if not os.path.isdir(folder.path):
        raise HTTPException(status_code=400, detail="指定的路径不是一个目录。")

    db_folder = db.query(models.Folder).filter(models.Folder.path == folder.path).first()
    if db_folder:
        db_folder.scan_mode = folder.scan_mode
        db_folder.thumbnail_enabled = folder.thumbnail_enabled
        db_folder.thumbnail_interval = folder.thumbnail_interval
        db.commit()
        db.refresh(db_folder)
        _queue_folder_scan(db_folder.id, background_tasks)
        return db_folder

    new_folder = models.Folder(
        path=folder.path,
        scan_mode=folder.scan_mode,
        thumbnail_enabled=folder.thumbnail_enabled,
        thumbnail_interval=folder.thumbnail_interval,
    )
    db.add(new_folder)
    db.commit()
    db.refresh(new_folder)

    _queue_folder_scan(new_folder.id, background_tasks)
    return new_folder


@router.post("/folders/scan-all", response_model=schemas.FolderScanAllResponse)
def scan_all_folders(background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    folders = db.query(models.Folder).all()
    queued_ids: List[int] = []
    for folder in folders:
        try:
            _queue_folder_scan(folder.id, background_tasks)
            queued_ids.append(folder.id)
        except HTTPException as exc:
            if exc.status_code == 409:
                continue
            raise
    return schemas.FolderScanAllResponse(
        queued_count=len(queued_ids),
        total_count=len(folders),
        queued_folder_ids=queued_ids,
    )


@router.post("/folders/{folder_id}/scan", response_model=schemas.Folder)
def scan_folder(folder_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    db_folder = db.query(models.Folder).filter(models.Folder.id == folder_id).first()
    if not db_folder:
        raise HTTPException(status_code=404, detail="Folder not found")

    _queue_folder_scan(folder_id, background_tasks)
    return db_folder


@router.get("/folders", response_model=List[schemas.Folder])
def list_folders(db: Session = Depends(get_db)):
    return db.query(models.Folder).all()


@router.delete("/folders/{folder_id}")
@guarded_mutation
def delete_folder(folder_id: int, db: Session = Depends(get_db)):
    db_folder = db.query(models.Folder).filter(models.Folder.id == folder_id).first()
    if not db_folder:
        raise HTTPException(status_code=404, detail="Folder not found")

    associated_media = db.query(models.Media).filter(models.Media.folder_id == folder_id).all()
    media_ids = [media.id for media in associated_media]
    media_cleanup.detach_media_references(db, media_ids)
    remove_thumbnails_batch([media.cover_path for media in associated_media], media_ids)

    db.delete(db_folder)
    db.commit()
    return {"message": "Folder and associated media deleted from library"}



def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")


def _parse_csv_values(raw: Optional[str]) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def _apply_media_tag_filters(
    query,
    *,
    tag: Optional[str] = None,
    tags: Optional[str] = None,
    tag_mode: str = "all",
    exclude_tags: Optional[str] = None,
    tag_namespace: Optional[str] = None,
):
    include_tags: list[str] = []
    for item in ([tag.strip()] if tag and tag.strip() else []) + _parse_csv_values(tags):
        if item not in include_tags:
            include_tags.append(item)

    if include_tags:
        include_clauses = []
        for item in include_tags:
            variants = zh_conv.expand_zh_variants(item)
            if len(variants) > 1:
                include_clauses.append(models.Media.tags.any(models.Tag.name.in_(variants)))
            else:
                include_clauses.append(models.Media.tags.any(models.Tag.name == item))
        if (tag_mode or "all").strip().lower() == "any":
            query = query.filter(or_(*include_clauses))
        else:
            for clause in include_clauses:
                query = query.filter(clause)

    for item in _parse_csv_values(exclude_tags):
        variants = zh_conv.expand_zh_variants(item)
        if len(variants) > 1:
            query = query.filter(~models.Media.tags.any(models.Tag.name.in_(variants)))
        else:
            query = query.filter(~models.Media.tags.any(models.Tag.name == item))

    ns = (tag_namespace or "").strip()
    if ns:
        query = query.filter(models.Media.tags.any(models.Tag.namespace == ns))

    return query


def _apply_media_search_filter(query, search: Optional[str], db: Optional[Session] = None):
    raw = (search or "").strip()
    if not raw:
        return query
    if db is not None and media_fts.fts_is_ready(db):
        fts_expr = media_fts.build_fts_match_expression(raw)
        if fts_expr:
            query = query.filter(
                text("media.id IN (SELECT rowid FROM media_fts WHERE media_fts MATCH :fts_expr)")
                .bindparams(fts_expr=fts_expr)
            )
    terms = [t for t in raw.split() if t][:6]
    for term in terms:
        seed_variants = zh_conv.expand_zh_variants(term) or [term]
        variants = manga_search.expand_query_tokens(seed_variants)[:14]
        if not variants:
            variants = seed_variants
        term_clauses = []
        for variant in variants:
            pattern = f"%{_escape_like(variant)}%"
            term_clauses.extend([
                models.Media.title.ilike(pattern, escape="\\"),
                models.Media.artist.ilike(pattern, escape="\\"),
                models.Media.relative_path.ilike(pattern, escape="\\"),
                models.Media.tags.any(models.Tag.name.ilike(pattern, escape="\\")),
                models.Media.metadata_profile.has(
                    or_(
                        models.MangaMetadataProfile.parsed_title.ilike(pattern, escape="\\"),
                        models.MangaMetadataProfile.parsed_artist.ilike(pattern, escape="\\"),
                        models.MangaMetadataProfile.parsed_circle.ilike(pattern, escape="\\"),
                        models.MangaMetadataProfile.parody.ilike(pattern, escape="\\"),
                        models.MangaMetadataProfile.external_tags.ilike(pattern, escape="\\"),
                    )
                ),
                exists().where(
                    and_(
                        models.XMediaItem.library_media_id == models.Media.id,
                        models.XPost.id == models.XMediaItem.post_id,
                        or_(
                            models.XPost.author_screen_name.ilike(pattern, escape="\\"),
                            models.XPost.author_name.ilike(pattern, escape="\\"),
                            models.XPost.full_text.ilike(pattern, escape="\\"),
                        ),
                    )
                ),
            ])
        query = query.filter(or_(*term_clauses))
    return query


def _x_timeline(db, media_ids=None):
    # Dedup can point several posts at a single surviving file. Prefer its
    # original URL, and select exactly one link before applying pagination.
    media, link, post = models.Media, models.XMediaItem, models.XPost
    rows = (
        db.query(
            link.library_media_id.label("media_id"), post.posted_at, post.tweet_id,
            link.media_index, post.media_count,
            func.row_number().over(
                partition_by=link.library_media_id,
                order_by=((media.source_url == post.url).desc(), link.id.asc()),
            ).label("position"),
        )
        .select_from(link)
        .join(post, post.id == link.post_id)
        .join(media, media.id == link.library_media_id)
        .filter(media.source_site == "x", post.posted_at.isnot(None))
    )
    if media_ids is not None:
        rows = rows.filter(link.library_media_id.in_(media_ids))
    ranked = rows.subquery()
    return db.query(ranked).filter(ranked.c.position == 1).subquery()


def _attach_x_dates(db, items):
    by_id = {item.id: item for item in items if item.source_site == "x"}
    if not by_id:
        return
    for row in db.query(_x_timeline(db, list(by_id))):
        item = by_id[row.media_id]
        item.posted_at = row.posted_at
        item.post_index = row.media_index
        item.post_count = row.media_count


def _media_order(query, sort: str, seed: Optional[int] = None):
    if sort == "date":
        timeline = _x_timeline(query.session)
        return query.outerjoin(timeline, timeline.c.media_id == models.Media.id), (
            func.coalesce(timeline.c.posted_at, models.Media.created_at).desc(),
            timeline.c.tweet_id.desc(), timeline.c.media_index.asc(), models.Media.id.desc(),
        )
    if sort == "title":
        return query, (models.Media.title.asc(), models.Media.id.asc())
    if sort == "rating":
        return query, (models.Media.rating.desc(), models.Media.id.desc())
    if sort == "opened":
        return query, (models.Media.last_opened_at.desc(), models.Media.id.desc())
    if sort == "random":
        if seed is not None:
            safe_seed = abs(int(seed))
            return query, (
                ((models.Media.id * ((safe_seed % 9973) + 131) + safe_seed * 37) % 1000003),
                models.Media.id.asc(),
            )
        return query, (func.random(),)
    return query, (models.Media.id.desc(),)


@router.get("/media", response_model=List[schemas.Media | schemas.VideoCollection])
def list_media(
    response: Response,
    media_type: Optional[str] = None,
    search: Optional[str] = None,
    tag: Optional[str] = None,
    tags: Optional[str] = None,
    tag_mode: str = "all",
    exclude_tags: Optional[str] = None,
    tag_namespace: Optional[str] = None,
    favorite: Optional[bool] = None,
    view_status: Optional[str] = None,
    min_rating: Optional[int] = None,
    is_missing: Optional[bool] = None,
    duplicate_status: Optional[str] = None,
    include_hidden_duplicates: bool = False,
    source_site: Optional[str] = None,
    sort: str = "date",
    seed: Optional[int] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    request: Request = None,
    min_views: int = 0,
    worth: bool = False,
    group_videos: bool = False,
    video_collection: Optional[str] = None,
    db: Session = Depends(get_db),
):
    query = db.query(models.Media).options(selectinload(models.Media.tags))
    if media_type:
        query = query.filter(models.Media.media_type == media_type)
    if video_collection:
        query = query.filter(models.Media.media_type == "video", video_collections.folder_key() == video_collection)
    if search:
        query = _apply_media_search_filter(query, search, db=db)
    query = _apply_media_tag_filters(
        query,
        tag=tag,
        tags=tags,
        tag_mode=tag_mode,
        exclude_tags=exclude_tags,
        tag_namespace=tag_namespace,
    )
    if favorite is not None:
        query = query.filter(models.Media.favorite == favorite)
    if view_status:
        query = query.filter(models.Media.view_status == view_status)
    if min_rating is not None and min_rating > 0:
        query = query.filter(models.Media.rating >= min_rating)
    if is_missing is not None:
        query = query.filter(models.Media.is_missing == is_missing)
    if source_site:
        if source_site == "local":
            query = query.filter(models.Media.source_site.is_(None))
        else:
            query = query.filter(models.Media.source_site == source_site)
    hidden_duplicates_count = 0
    if duplicate_status:
        query = query.filter(models.Media.duplicate_status == duplicate_status)
    elif not include_hidden_duplicates:
        query = query.filter(
            or_(
                models.Media.duplicate_status.is_(None),
                models.Media.duplicate_status != "dedup_excluded",
            )
        )

    user_id = getattr(getattr(getattr(request, "state", None), "current_user", None), "id", None)
    watch_sort = sort in ("view_count", "watch_days", "total_seconds", "last_watched_at")
    if watch_sort or min_views > 0 or worth:
        stats = viewing.aggregate(db, user_id).subquery()
        query = query.outerjoin(stats, stats.c.media_id == models.Media.id)
        if min_views > 0:
            query = query.filter(stats.c.view_count >= min_views)
        if worth:
            query = query.filter(
                stats.c.view_count >= 3, stats.c.watch_days >= 2,
                models.Media.favorite.isnot(True), models.Media.is_missing.isnot(True),
                func.coalesce(models.Media.duplicate_status, "").notin_(("dedup_excluded", "strong_duplicate")),
            )

    grouped = group_videos and media_type == "video" and not video_collection
    if not grouped:
        total = query.count()
    if watch_sort:
        order = (stats.c[sort].desc(), stats.c.view_count.desc(), models.Media.id.desc())
    else:
        query, order = _media_order(query, sort, seed=seed)

    effective_limit = 200 if limit is None else max(1, min(limit, 200))
    start = max(0, offset or 0)
    exposed = "X-Total-Count, X-Hidden-Duplicates-Count"
    if grouped:
        cards, items, total, video_count = video_collections.page(query, order, start, effective_limit)
        response.headers["X-Video-Count"] = str(video_count)
        exposed += ", X-Video-Count"
    else:
        items = query.order_by(*order).limit(effective_limit).offset(start).all()
        cards = items
    response.headers["X-Total-Count"] = str(total)
    response.headers["X-Hidden-Duplicates-Count"] = str(hidden_duplicates_count)
    response.headers["Access-Control-Expose-Headers"] = exposed

    # Old imports can lack geometry. The reader needs it before laying out the
    # strip, not after each full image finishes downloading and decoding.
    dimensions_changed = False
    for item in items:
        if item.media_type == 'image' and (not item.width or not item.height) and not item.is_missing:
            dimensions = scanner.get_image_metadata(item.absolute_path)
            if dimensions['width'] and dimensions['height']:
                item.width, item.height = dimensions['width'], dimensions['height']
                dimensions_changed = True
        elif (
            item.media_type == 'video'
            and (not item.width or not item.height or not item.duration)
            and not item.is_missing
            and item.absolute_path
            and os.path.exists(item.absolute_path)
        ):
            v_meta = scanner.get_video_metadata(item.absolute_path)
            if not item.width and v_meta.get('width'):
                item.width = v_meta['width']
                dimensions_changed = True
            if not item.height and v_meta.get('height'):
                item.height = v_meta['height']
                dimensions_changed = True
            if not item.duration and v_meta.get('duration'):
                item.duration = v_meta['duration']
                dimensions_changed = True
    if dimensions_changed:
        db.commit()
    viewing.attach(db, user_id, items)
    _attach_x_dates(db, items)
    return cards


@router.get("/mobile/media", response_model=List[schemas.Media])
def list_mobile_media(
    response: Response,
    media_type: Optional[str] = None,
    search: Optional[str] = None,
    tag: Optional[str] = None,
    tags: Optional[str] = None,
    tag_mode: str = "all",
    exclude_tags: Optional[str] = None,
    tag_namespace: Optional[str] = None,
    view_status: Optional[str] = None,
    min_rating: Optional[int] = None,
    sort: str = "date",
    seed: Optional[int] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    _: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    query = (
        db.query(models.Media)
        .filter(models.Media.is_missing == False)
        .filter(
            or_(
                models.Media.duplicate_status.is_(None),
                models.Media.duplicate_status != "dedup_excluded",
            )
        )
        .options(selectinload(models.Media.tags))
    )
    if media_type:
        query = query.filter(models.Media.media_type == media_type)
    if search:
        query = _apply_media_search_filter(query, search, db=db)
    query = _apply_media_tag_filters(
        query,
        tag=tag,
        tags=tags,
        tag_mode=tag_mode,
        exclude_tags=exclude_tags,
        tag_namespace=tag_namespace,
    )
    if view_status:
        query = query.filter(models.Media.view_status == view_status)
    if min_rating is not None and min_rating > 0:
        query = query.filter(models.Media.rating >= min_rating)

    total = query.order_by(None).count()
    response.headers["X-Total-Count"] = str(total)
    response.headers["Access-Control-Expose-Headers"] = "X-Total-Count"

    query, order = _media_order(query, sort, seed=seed)
    query = query.order_by(*order)

    # Omitted pagination remains a full array for released Android clients.
    # New clients can page with a bounded limit and the total response header.
    if limit is not None:
        query = query.limit(max(1, min(limit, 200)))
    if offset is not None:
        query = query.offset(max(0, offset))
    return query.all()


@router.get("/mobile/media/{media_id}", response_model=schemas.Media)
def get_mobile_media(media_id: int, _: models.User = Depends(auth.get_current_user), db: Session = Depends(get_db)):
    return get_media_or_404(media_id, db)


@router.get("/mobile/thumbnails/{filename}")
def get_mobile_thumbnail(
    filename: str,
    _: models.User = Depends(auth.get_current_user),
    request: Request = None,
):
    safe_name = os.path.basename(filename)
    thumb_path = os.path.join(THUMBNAIL_DIR, safe_name)
    if not os.path.isfile(thumb_path):
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    return serve_thumbnail_file(
        thumb_path,
        request=request,
        cache_control="private, max-age=86400",
    )


@router.get("/media/{media_id}", response_model=schemas.Media)
@guarded_mutation
def get_media(media_id: int, db: Session = Depends(get_db)):
    media = get_media_or_404(media_id, db)

    if media.is_missing and os.path.exists(media.absolute_path):
        media.is_missing = False
        media.missing_since = None

    if media.media_type == 'image' and (not media.width or not media.height):
        dimensions = scanner.get_image_metadata(media.absolute_path)
        if dimensions['width'] and dimensions['height']:
            media.width, media.height = dimensions['width'], dimensions['height']
    elif (
        media.media_type == 'video'
        and (not media.width or not media.height or not media.duration)
        and media.absolute_path
        and os.path.exists(media.absolute_path)
    ):
        v_meta = scanner.get_video_metadata(media.absolute_path)
        if not media.width and v_meta.get('width'):
            media.width = v_meta['width']
        if not media.height and v_meta.get('height'):
            media.height = v_meta['height']
        if not media.duration and v_meta.get('duration'):
            media.duration = v_meta['duration']

    media.last_opened_at = datetime.utcnow()
    if media.view_status == "unviewed":
        media.view_status = "viewing"
    db.commit()
    db.refresh(media)
    return media


@router.patch("/media/{media_id}", response_model=schemas.Media)
@guarded_mutation
def update_media(media_id: int, payload: schemas.MediaUpdate, db: Session = Depends(get_db), request: Request = None):
    media = get_media_or_404(media_id, db)
    data = payload.dict(exclude_unset=True)
    if "view_status" in data and data["view_status"] not in {"unviewed", "viewing", "viewed"}:
        raise HTTPException(status_code=400, detail="view_status must be unviewed, viewing, or viewed")

    if request is not None:
        preferences.log_changes(db, request.state.current_user.id, media, data)
    for key, value in data.items():
        setattr(media, key, value)

    if "progress" in data:
        progress = int(media.progress or 0)
        if media.media_type == "video":
            if progress <= 0:
                media.view_status = "unviewed"
            elif media.duration:
                ratio = progress / max(1, int(media.duration))
                media.view_status = "viewed" if ratio >= 0.95 else "viewing"
            else:
                media.view_status = "viewing"
        elif media.media_type == "manga" and media.page_count:
            if progress >= int(media.page_count) - 1:
                media.view_status = "viewed"
            elif progress > 0:
                media.view_status = "viewing"
            elif "view_status" in data:
                media.view_status = data["view_status"]
            else:
                media.view_status = "unviewed"

    db.commit()
    db.refresh(media)
    return media


@router.delete("/media/{media_id}")
@guarded_mutation
def delete_media(media_id: int, db: Session = Depends(get_db)):
    media = get_media_or_404(media_id, db)
    remove_cover_thumbnails(media.cover_path)
    remove_manga_page_thumbnails(media.id)

    media_cleanup.detach_media_references(db, [media.id])

    db.delete(media)
    db.commit()
    return {"message": "Media removed from library"}


@router.post("/media/{media_id}/recheck", response_model=schemas.Media)
@guarded_mutation
def recheck_media(media_id: int, db: Session = Depends(get_db)):
    media = get_media_or_404(media_id, db)

    if os.path.exists(media.absolute_path):
        media.is_missing = False
        media.missing_since = None
        media.last_opened_at = datetime.utcnow()
        try:
            media.file_size = os.path.getsize(media.absolute_path)
        except OSError:
            pass
        db.commit()
        db.refresh(media)
        return media

    if not media.is_missing:
        media.is_missing = True
        media.missing_since = datetime.utcnow()
        db.commit()
        db.refresh(media)
    raise HTTPException(status_code=404, detail="File still missing")


@router.post("/system/recheck-missing")
@guarded_mutation
def recheck_all_missing(background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    missing_items = db.query(models.Media).filter(models.Media.is_missing == True).all()
    recovered_count = 0
    for media in missing_items:
        if os.path.exists(media.absolute_path):
            media.is_missing = False
            media.missing_since = None
            recovered_count += 1

    if recovered_count > 0:
        db.commit()

    return {"message": "Recheck completed", "total_missing_checked": len(missing_items), "recovered": recovered_count}


@router.get("/tags", response_model=List[schemas.Tag])
def list_tags(
    namespace: Optional[str] = None,
    q: Optional[str] = None,
    min_count: int = 0,
    media_type: Optional[str] = None,
    sort: str = "name",
    limit: Optional[int] = None,
    db: Session = Depends(get_db),
):
    count_expr = func.count(models.media_tags.c.media_id).label("count")
    query = db.query(
        models.Tag.id,
        models.Tag.name,
        models.Tag.namespace,
        count_expr,
    )
    if media_type:
        query = (
            query.join(models.media_tags, models.Tag.id == models.media_tags.c.tag_id)
            .join(models.Media, models.Media.id == models.media_tags.c.media_id)
            .filter(
                models.Media.media_type == media_type,
                models.Media.is_missing == False,  # noqa: E712
            )
        )
    else:
        query = query.outerjoin(models.media_tags, models.Tag.id == models.media_tags.c.tag_id)

    if namespace:
        query = query.filter(models.Tag.namespace == namespace)

    if q and q.strip():
        variants = zh_conv.expand_zh_variants(q.strip())[:4]
        query = query.filter(
            or_(*(models.Tag.name.ilike(f"%{_escape_like(v)}%", escape="\\") for v in variants))
        )

    query = query.group_by(models.Tag.id, models.Tag.name, models.Tag.namespace)
    if min_count and min_count > 0:
        query = query.having(count_expr >= int(min_count))

    if sort == "count":
        query = query.order_by(count_expr.desc(), models.Tag.name.asc())
    else:
        query = query.order_by(models.Tag.name.asc())

    if limit is not None:
        query = query.limit(max(1, min(int(limit), 5000)))

    rows = query.all()
    return [
        schemas.Tag(
            id=r.id,
            name=r.name,
            namespace=r.namespace or "general",
            count=int(r.count or 0),
        )
        for r in rows
    ]


@router.patch("/tags/{tag_id}", response_model=schemas.Tag)
@guarded_mutation
def update_tag(tag_id: int, payload: schemas.TagUpdate, db: Session = Depends(get_db)):
    tag = db.query(models.Tag).filter(models.Tag.id == tag_id).first()
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")

    new_name = payload.name.strip() if payload.name is not None else tag.name
    if not new_name:
        raise HTTPException(status_code=400, detail="Tag name cannot be empty")

    new_ns = (payload.namespace or "general").strip() if payload.namespace is not None else (tag.namespace or "general")

    existing = (
        db.query(models.Tag)
        .filter(models.Tag.name == new_name, models.Tag.namespace == new_ns, models.Tag.id != tag.id)
        .first()
    )
    if existing:
        raise HTTPException(status_code=409, detail="Tag with this name and namespace already exists")

    tag.name = new_name
    tag.namespace = new_ns
    db.commit()
    db.refresh(tag)

    count = db.query(models.media_tags).filter(models.media_tags.c.tag_id == tag.id).count()
    return schemas.Tag(
        id=tag.id,
        name=tag.name,
        namespace=tag.namespace or "general",
        count=count,
    )


@router.post("/tags/{tag_id}/merge")
@guarded_mutation
def merge_tag(tag_id: int, payload: schemas.TagMergeRequest, db: Session = Depends(get_db)):
    if tag_id == payload.target_id:
        raise HTTPException(status_code=400, detail="Cannot merge a tag into itself")

    source_tag = db.query(models.Tag).filter(models.Tag.id == tag_id).first()
    if not source_tag:
        raise HTTPException(status_code=404, detail="Source tag not found")

    target_tag = db.query(models.Tag).filter(models.Tag.id == payload.target_id).first()
    if not target_tag:
        raise HTTPException(status_code=404, detail="Target tag not found")

    for media in list(source_tag.media_items):
        if target_tag not in media.tags:
            media.tags.append(target_tag)
        if source_tag in media.tags:
            media.tags.remove(source_tag)

    db.delete(source_tag)
    db.commit()
    return {"message": "Merged successfully", "source_id": tag_id, "target_id": payload.target_id}


@router.delete("/tags/{tag_id}")
@guarded_mutation
def delete_tag(tag_id: int, db: Session = Depends(get_db)):
    tag = db.query(models.Tag).filter(models.Tag.id == tag_id).first()
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")

    for media in list(tag.media_items):
        if tag in media.tags:
            media.tags.remove(tag)

    db.delete(tag)
    db.commit()
    return {"message": "Tag deleted successfully", "id": tag_id}


@router.post("/media/{media_id}/tags", response_model=schemas.Media)
@guarded_mutation
def add_media_tag(media_id: int, payload: schemas.TagCreate, db: Session = Depends(get_db)):
    media = get_media_or_404(media_id, db)
    tag_name = payload.name.strip()
    if not tag_name:
        raise HTTPException(status_code=400, detail="Tag name cannot be empty")

    namespace = (payload.namespace or "general").strip() or "general"
    tag = tagging.attach_tag(db, media, tag_name, namespace)
    db.commit()
    db.refresh(media)
    return media


@router.delete("/media/{media_id}/tags/{tag_id}", response_model=schemas.Media)
@guarded_mutation
def remove_media_tag(media_id: int, tag_id: int, db: Session = Depends(get_db)):
    media = get_media_or_404(media_id, db)
    tag = db.query(models.Tag).filter(models.Tag.id == tag_id).first()
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    if tag in media.tags:
        media.tags.remove(tag)
    db.commit()
    db.refresh(media)
    return media


def _stream_media_file(request: Request, media_id: int, db: Session):
    media = get_media_or_404(media_id, db)
    media_path = media.absolute_path
    is_video = media.media_type == "video"

    if not os.path.isfile(media_path):
        if not media.is_missing:
            media.is_missing = True
            media.missing_since = datetime.utcnow()
            db.commit()
        raise HTTPException(status_code=404, detail="File not found on disk")
    elif media.is_missing:
        media.is_missing = False
        media.missing_since = None
        db.commit()

    # Release the DB session before streaming large files so long transfers do not hold a pool slot.
    db.rollback()
    cache_control = "private, no-cache" if is_video else "private, max-age=86400"
    accel = accel_media_response(request, media_path, cache_control=cache_control)
    if accel is not None:
        return accel
    if not is_video and request.method != "HEAD":
        return get_ranged_file_response(request, media_path)

    # FileResponse handles If-Range and multipart reads and closes the file on
    # disconnect when the player cancels a read to seek to another offset.
    return FileResponse(media_path, headers={"Cache-Control": cache_control})


@router.get("/stream/{media_id}")
@router.head("/stream/{media_id}", include_in_schema=False)
@guarded_mutation
def stream_media(request: Request, media_id: int, db: Session = Depends(get_db)):
    return _stream_media_file(request, media_id, db)


@router.get("/mobile/stream/{media_id}")
@router.head("/mobile/stream/{media_id}", include_in_schema=False)
@guarded_mutation
def stream_mobile_media(
    request: Request,
    media_id: int,
    _: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    return _stream_media_file(request, media_id, db)


@router.get("/manga/{media_id}/pages")
def get_manga_pages_count(
    media_id: int,
    db: Session = Depends(get_db),
    include_dimensions: bool = False,
):
    media = get_media_or_404(media_id, db)
    if media.media_type != "manga":
        return {"total_pages": 0, **({"page_dimensions": []} if include_dimensions else {})}

    from types import SimpleNamespace
    book = SimpleNamespace(id=media.id, absolute_path=media.absolute_path, extension=media.extension)
    fallback_count = media.page_count or 0
    db.rollback()  # Return the connection before walking files or reading image headers.
    try:
        files = get_manga_image_files(book)
        total_pages = len(files)
        db.query(models.Media).filter(models.Media.id == media_id).update({models.Media.page_count: total_pages})
        db.commit()
        result = {"total_pages": total_pages}
        if include_dimensions:
            result["page_dimensions"] = get_manga_page_dimensions(book, files)
        return result
    except Exception:
        return {
            "total_pages": fallback_count,
            **({"page_dimensions": []} if include_dimensions else {}),
        }


@router.get("/mobile/manga/{media_id}/pages")
def get_mobile_manga_pages_count(
    media_id: int,
    _: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
):
    return get_manga_pages_count(media_id, db)


@router.get("/manga/{media_id}/page/{page_index}")
@guarded_mutation
def get_manga_page(
    media_id: int,
    page_index: int,
    track_progress: bool = False,
    thumbnail: bool = False,
    db: Session = Depends(get_db),
    request: Request = None,
):
    media = get_media_or_404(media_id, db)
    if media.media_type != "manga":
        raise HTTPException(status_code=404, detail="Manga not found")

    if media.is_missing and os.path.exists(media.absolute_path):
        media.is_missing = False
        media.missing_since = None
        db.commit()

    from types import SimpleNamespace
    book = SimpleNamespace(id=media.id, absolute_path=media.absolute_path, extension=media.extension)
    db.rollback()  # File and thumbnail I/O must not occupy a pool connection.
    # v2 excludes auxiliary images, so old page-index thumbnails may point at
    # a different image. Keep the media-id prefix for existing cleanup logic.
    thumb_path = os.path.join(THUMBNAIL_DIR, f"manga_page_{book.id}_{page_index}_v2.jpg") if thumbnail else None
    if thumbnail and thumb_path and os.path.exists(thumb_path):
        return serve_thumbnail_file(
            thumb_path,
            request=request,
            media_type="image/jpeg",
            cache_control="private, max-age=604800, immutable",
        )

    try:
        files = get_manga_image_files(book)
        if not 0 <= page_index < len(files):
            raise HTTPException(status_code=404, detail="Page not found")

        if track_progress:
            media = get_media_or_404(media_id, db)
            media.last_opened_at = datetime.utcnow()
            media.progress = page_index
            if page_index >= len(files) - 1:
                media.view_status = "viewed"
            elif page_index > 0:
                media.view_status = "viewing"
            elif media.view_status == "unviewed":
                media.view_status = "viewing"
            db.commit()

        if book.extension == ".dir":
            img_path = files[page_index]
            mime, _ = mimetypes.guess_type(img_path)
            if not thumbnail:
                return FileResponse(
                    img_path,
                    media_type=mime or "application/octet-stream",
                    headers={"Cache-Control": "private, max-age=86400"},
                )
            with open(img_path, "rb") as f:
                content = f.read()
        else:
            with zipfile.ZipFile(book.absolute_path, "r") as archive:
                filename = files[page_index]
                with archive.open(filename) as f:
                    content = f.read()
                mime, _ = mimetypes.guess_type(filename)

        if thumbnail and thumb_path:
            try:
                with Image.open(BytesIO(content)) as img:
                    if img.mode in ("RGBA", "P"):
                        img = img.convert("RGB")
                    img.thumbnail((200, 280))
                    # Publish only a complete JPEG: another request may be serving
                    # this same page while the thumbnail is being generated.
                    temp_path = None
                    try:
                        with tempfile.NamedTemporaryFile(dir=THUMBNAIL_DIR, suffix=".tmp", delete=False) as temp:
                            temp_path = temp.name
                            img.save(temp, "JPEG", quality=80)
                        if os.name != "nt":
                            os.chmod(temp_path, 0o644)
                        os.replace(temp_path, thumb_path)
                    finally:
                        if temp_path and os.path.exists(temp_path):
                            os.unlink(temp_path)
                return serve_thumbnail_file(
                    thumb_path,
                    request=request,
                    media_type="image/jpeg",
                    cache_control="private, max-age=604800, immutable",
                )
            except Exception as e:
                logger.warning("Failed to generate thumbnail for manga %s page %s: %s", media_id, page_index, e)
                return Response(
                    content=content,
                    media_type=mime or "application/octet-stream",
                    headers={"Cache-Control": "private, max-age=86400"},
                )

        return Response(
            content=content,
            media_type=mime or "application/octet-stream",
            headers={"Cache-Control": "private, max-age=86400"},
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Failed to serve manga page %s/%s: %s", media_id, page_index, e)
        raise HTTPException(status_code=500, detail="Failed to read page")


@router.post("/media/{media_id}/regenerate-thumbnail")
def regenerate_thumbnail(media_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    media = get_media_or_404(media_id, db)
    if media.media_type != "video":
        raise HTTPException(status_code=400, detail="Only videos support thumbnail regeneration")

    if video_covers.protected(media.cover_source, media.cover_path):
        raise HTTPException(409, "已保护手动或外部封面")
    background_tasks.add_task(do_regenerate_thumbnail, media.id)
    return {"message": "Thumbnail regeneration task started"}


def do_regenerate_thumbnail(media_id: int):
    return video_covers.change_cover(media_id)


@router.get("/mobile/manga/{media_id}/page/{page_index}")
def get_mobile_manga_page(
    media_id: int,
    page_index: int,
    track_progress: bool = False,
    thumbnail: bool = False,
    _: models.User = Depends(auth.get_current_user),
    db: Session = Depends(get_db),
    request: Request = None,
):
    return get_manga_page(media_id, page_index, track_progress, thumbnail, db, request)
