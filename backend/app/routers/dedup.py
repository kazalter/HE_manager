import os
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import case, or_
from sqlalchemy.orm import Session, aliased

from .. import media_cleanup, models, schemas
from ..database import get_db
from ..dedup import merge as dedup_merge
from ..dedup import worker as dedup_worker

router = APIRouter()


def _serialize_dedup_media(media: models.Media) -> dict:
    return {
        "id": media.id,
        "title": media.title,
        "display_path": media.relative_path or media.title,
        "media_type": media.media_type,
        "extension": media.extension,
        "file_size": media.file_size,
        "cover_path": media.cover_path,
        "duration": media.duration,
        "width": media.width,
        "height": media.height,
        "page_count": media.page_count,
        "is_missing": bool(media.is_missing),
        "duplicate_status": media.duplicate_status or "unique",
        "favorite": bool(media.favorite),
        "rating": media.rating or 0,
        "source_url": media.source_url,
        "source_site": media.source_site,
    }


def _serialize_pair_from_media(
    pair: models.DuplicateCandidate,
    existing_dict: Optional[dict],
    candidate_dict: Optional[dict],
) -> Optional[dict]:
    if not existing_dict or not candidate_dict:
        return None
    return {
        "id": pair.id,
        "level": pair.level,
        "similarity": pair.similarity or 0,
        "reason": pair.reason,
        "status": pair.status,
        "created_at": pair.created_at,
        "resolved_at": pair.resolved_at,
        "resolution_note": pair.resolution_note,
        "existing": existing_dict,
        "candidate": candidate_dict,
    }


def _serialize_pairs_bulk(pairs: List[models.DuplicateCandidate], db: Session) -> List[dict]:
    if not pairs:
        return []
    media_ids = list(
        {
            mid
            for pair in pairs
            for mid in (pair.existing_media_id, pair.candidate_media_id)
            if mid is not None
        }
    )
    media_map: dict[int, dict] = {}
    for start in range(0, len(media_ids), 500):
        chunk = media_ids[start : start + 500]
        for media in db.query(models.Media).filter(models.Media.id.in_(chunk)).all():
            media_map[media.id] = _serialize_dedup_media(media)
    out: List[dict] = []
    for pair in pairs:
        item = _serialize_pair_from_media(
            pair,
            media_map.get(pair.existing_media_id),
            media_map.get(pair.candidate_media_id),
        )
        if item is not None:
            out.append(item)
    return out


def _serialize_pair(pair: models.DuplicateCandidate, db: Session) -> Optional[dict]:
    existing = db.query(models.Media).filter(models.Media.id == pair.existing_media_id).first()
    candidate = db.query(models.Media).filter(models.Media.id == pair.candidate_media_id).first()
    if not existing or not candidate:
        return None
    return _serialize_pair_from_media(
        pair,
        _serialize_dedup_media(existing),
        _serialize_dedup_media(candidate),
    )


def _filtered_candidate_query(
    db: Session,
    *,
    level: Optional[str],
    status: str,
    media_type: Optional[str],
):
    existing_media = aliased(models.Media)
    candidate_media = aliased(models.Media)
    query = (
        db.query(models.DuplicateCandidate)
        .join(existing_media, existing_media.id == models.DuplicateCandidate.existing_media_id)
        .join(candidate_media, candidate_media.id == models.DuplicateCandidate.candidate_media_id)
    )
    if status and status != "all":
        query = query.filter(models.DuplicateCandidate.status == status)
    if level:
        query = query.filter(models.DuplicateCandidate.level == level)
    if media_type:
        query = query.filter(
            existing_media.media_type == media_type,
            candidate_media.media_type == media_type,
        )
    return query


def _ordered_candidate_query(query, sort: str):
    if sort == "newest":
        return query.order_by(models.DuplicateCandidate.id.desc())
    if sort == "oldest":
        return query.order_by(models.DuplicateCandidate.id.asc())
    return query.order_by(
        models.DuplicateCandidate.status.asc(),
        models.DuplicateCandidate.similarity.desc(),
        models.DuplicateCandidate.id.desc(),
    )


@router.get("/dedup/summary", response_model=schemas.DedupSummary)
def dedup_summary(db: Session = Depends(get_db)):
    pending = _filtered_candidate_query(db, level=None, status="pending", media_type=None)
    base = db.query(models.Media).filter(
        models.Media.is_missing == False,  # noqa: E712
        models.Media.duplicate_status != "dedup_excluded",
    )
    fingerprinted = base.join(models.MediaFingerprint).filter(
        or_(models.MediaFingerprint.hash_first.isnot(None),
            models.MediaFingerprint.hash_middle.isnot(None),
            models.MediaFingerprint.hash_last.isnot(None)),
    ).count()
    total_media = base.count()
    return {
        "pending_pairs": pending.count(),
        "strong_duplicate": pending.filter(models.DuplicateCandidate.level == "strong_duplicate").count(),
        "suspected_duplicate": pending.filter(models.DuplicateCandidate.level == "suspected_duplicate").count(),
        "weak_suspected": pending.filter(models.DuplicateCandidate.level == "weak_suspected").count(),
        "stale_pairs": _filtered_candidate_query(db, level=None, status="stale", media_type=None).count(),
        "checking": base.filter(models.Media.duplicate_status.in_(["checking", "dedup_pending"])).count(),
        "failed": base.filter(models.Media.duplicate_status == "dedup_error").count(),
        "total_media": total_media,
        "fingerprinted": fingerprinted,
        "unchecked": total_media - fingerprinted,
        "queue_size": dedup_worker.queue_size(),
        "worker_running": dedup_worker.is_running(),
    }


@router.post("/dedup/recheck")
@__import__("app.services.media_operation_guard",fromlist=["guarded_mutation"]).guarded_mutation
def recheck_library_dedup(db: Session = Depends(get_db)):
    media = db.query(models.Media).filter(
        models.Media.is_missing == False,  # noqa: E712
        models.Media.duplicate_status != "dedup_excluded",
        models.Media.media_type.in_(["image", "manga", "video", "audio"]),
    ).order_by(models.Media.id.asc()).all()
    media_ids = [item.id for item in media]
    for start in range(0, len(media_ids), 500):
        chunk = media_ids[start : start + 500]
        db.query(models.Media).filter(
            models.Media.id.in_(chunk),
            models.Media.duplicate_status != "dedup_excluded",
        ).update({"duplicate_status": case(
            (models.Media.duplicate_status.in_(["checking", "strong_duplicate", "suspected_duplicate"]), "checking"),
            else_="dedup_pending",
        )}, synchronize_session=False)
    db.commit()
    queued = dedup_worker.enqueue(item.id for item in media)
    return {"queued": queued, "total": len(media)}


@router.get("/dedup/candidates", response_model=List[schemas.DuplicateCandidatePair])
def list_duplicate_candidates(
    level: Optional[str] = None,
    status: str = "pending",
    media_type: Optional[str] = None,
    limit: int = 200,
    offset: int = 0,
    sort: str = "confidence",
    db: Session = Depends(get_db),
):
    query = _filtered_candidate_query(
        db, level=level, status=status, media_type=media_type
    )
    pairs = (
        _ordered_candidate_query(query, sort)
        .offset(max(0, offset))
        .limit(max(1, min(limit, 500)))
        .all()
    )
    return _serialize_pairs_bulk(pairs, db)


@router.get("/dedup/candidates-page", response_model=schemas.DedupCandidatePage)
def paged_duplicate_candidates(
    level: Optional[str] = None,
    status: str = "pending",
    media_type: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
    sort: str = "confidence",
    db: Session = Depends(get_db),
):
    safe_limit = max(1, min(limit, 100))
    safe_offset = max(0, offset)
    query = _filtered_candidate_query(
        db, level=level, status=status, media_type=media_type
    )
    total = query.count()
    rows = (
        _ordered_candidate_query(query, sort)
        .offset(safe_offset)
        .limit(safe_limit)
        .all()
    )
    items = _serialize_pairs_bulk(rows, db)
    return {
        "items": items,
        "total": total,
        "limit": safe_limit,
        "offset": safe_offset,
    }


@router.get("/dedup/candidates/{pair_id}", response_model=schemas.DuplicateCandidatePair)
def get_duplicate_candidate(pair_id: int, db: Session = Depends(get_db)):
    pair = db.query(models.DuplicateCandidate).filter(models.DuplicateCandidate.id == pair_id).first()
    if not pair:
        raise HTTPException(status_code=404, detail="重复条目不存在")
    serialized = _serialize_pair(pair, db)
    if not serialized:
        raise HTTPException(status_code=404, detail="对应媒体已不存在")
    return serialized


_DEDUP_ACTIONS = {
    dedup_merge.ACTION_KEEP_EXISTING,
    dedup_merge.ACTION_REPLACE_PATH,
    dedup_merge.ACTION_KEEP_BOTH,
    dedup_merge.ACTION_IGNORE,
}


@router.post("/dedup/candidates/{pair_id}/resolve", response_model=schemas.DuplicateCandidatePair)
@__import__("app.services.media_operation_guard",fromlist=["guarded_mutation"]).guarded_mutation
def resolve_duplicate_candidate(
    pair_id: int,
    payload: schemas.DedupActionRequest,
    db: Session = Depends(get_db),
):
    if payload.action not in _DEDUP_ACTIONS:
        raise HTTPException(status_code=400, detail="不支持的合并动作")
    pair = db.query(models.DuplicateCandidate).filter(models.DuplicateCandidate.id == pair_id).first()
    if not pair:
        raise HTTPException(status_code=404, detail="重复条目不存在")
    if pair.status != "pending":
        raise HTTPException(status_code=409, detail="该条目已被处理过")

    candidate_id = pair.candidate_media_id
    candidate_snapshot = None
    if payload.action == dedup_merge.ACTION_REPLACE_PATH and candidate_id is not None:
        cand_row = db.query(models.Media).filter(models.Media.id == candidate_id).first()
        if cand_row is not None:
            candidate_snapshot = _serialize_dedup_media(cand_row)
    try:
        pair = dedup_merge.apply_action(
            db,
            pair,
            payload.action,
            note=payload.note,
            commit=(payload.action != dedup_merge.ACTION_KEEP_BOTH),
        )
        if payload.action == dedup_merge.ACTION_KEEP_BOTH:
            if candidate_id is not None:
                dedup_worker._refresh_media_status(db, candidate_id, preserve_pending=False)
            db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.refresh(pair)
    if payload.action == dedup_merge.ACTION_REPLACE_PATH and candidate_snapshot is not None:
        existing_row = db.query(models.Media).filter(models.Media.id == pair.existing_media_id).first()
        serialized = _serialize_pair_from_media(
            pair,
            _serialize_dedup_media(existing_row) if existing_row else None,
            candidate_snapshot,
        )
    else:
        serialized = _serialize_pair(pair, db)
    if not serialized:
        raise HTTPException(status_code=404, detail="处理后媒体已不存在")
    return serialized


@router.post("/dedup/candidates-batch-resolve", response_model=schemas.DedupBatchActionResponse)
@__import__("app.services.media_operation_guard",fromlist=["guarded_mutation"]).guarded_mutation
def batch_resolve_duplicate_candidates(
    payload: schemas.DedupBatchActionRequest,
    db: Session = Depends(get_db),
):
    if payload.action not in {dedup_merge.ACTION_KEEP_BOTH, dedup_merge.ACTION_IGNORE}:
        raise HTTPException(status_code=400, detail="批量处理只支持‘两者不是重复’或‘忽略’")
    pair_ids = list(dict.fromkeys(payload.pair_ids))
    if not pair_ids or len(pair_ids) > 100:
        raise HTTPException(status_code=400, detail="每次请选择 1 到 100 组重复条目")

    pairs = (
        db.query(models.DuplicateCandidate)
        .filter(models.DuplicateCandidate.id.in_(pair_ids))
        .all()
    )
    processed = 0
    skipped = len(pair_ids) - len(pairs)
    affected_ids = set()
    for pair in pairs:
        if pair.status != "pending":
            skipped += 1
            continue
        if pair.candidate_media_id:
            affected_ids.add(pair.candidate_media_id)
        dedup_merge.apply_action(
            db,
            pair,
            payload.action,
            note=payload.note,
            commit=False,
        )
        processed += 1
    db.flush()
    if payload.action == dedup_merge.ACTION_KEEP_BOTH:
        for media_id in affected_ids:
            dedup_worker._refresh_media_status(db, media_id, preserve_pending=False)
    db.commit()
    return {"processed": processed, "skipped": skipped}


@router.post("/dedup/candidates-bulk-resolve", response_model=schemas.DedupBatchActionResponse)
@__import__("app.services.media_operation_guard",fromlist=["guarded_mutation"]).guarded_mutation
def bulk_resolve_duplicate_candidates(
    payload: schemas.DedupBulkResolveRequest,
    db: Session = Depends(get_db),
):
    if payload.action not in {dedup_merge.ACTION_KEEP_BOTH, dedup_merge.ACTION_IGNORE}:
        raise HTTPException(status_code=400, detail="批量处理只支持‘两者不是重复’或‘忽略’")
    if payload.level not in {"weak_suspected", "suspected_duplicate", "strong_duplicate"}:
        raise HTTPException(status_code=400, detail="请指定有效的置信等级")

    pairs = _filtered_candidate_query(
        db,
        level=payload.level,
        status="pending",
        media_type=payload.media_type,
    ).all()
    processed = 0
    affected_ids = set()
    for pair in pairs:
        if pair.candidate_media_id:
            affected_ids.add(pair.candidate_media_id)
        dedup_merge.apply_action(
            db,
            pair,
            payload.action,
            note=payload.note,
            commit=False,
        )
        processed += 1
    db.flush()
    if payload.action == dedup_merge.ACTION_KEEP_BOTH:
        for media_id in affected_ids:
            dedup_worker._refresh_media_status(db, media_id, preserve_pending=False)
    db.commit()
    return {"processed": processed, "skipped": 0}


@router.post("/dedup/candidates-cleanup-stale", response_model=schemas.DedupCleanupStaleResponse)
@__import__("app.services.media_operation_guard",fromlist=["guarded_mutation"]).guarded_mutation
def cleanup_stale_duplicate_candidates(db: Session = Depends(get_db)):
    deleted = (
        db.query(models.DuplicateCandidate)
        .filter(models.DuplicateCandidate.status == "stale")
        .delete(synchronize_session=False)
    )
    db.commit()
    return {"deleted": int(deleted or 0)}


@router.post("/dedup/media/{media_id}/recheck")
@__import__("app.services.media_operation_guard",fromlist=["guarded_mutation"]).guarded_mutation
def recheck_media_dedup(media_id: int, db: Session = Depends(get_db)):
    media = db.query(models.Media).filter(models.Media.id == media_id).first()
    if not media:
        raise HTTPException(status_code=404, detail="Media not found")
    if media.duplicate_status == "dedup_excluded":
        raise HTTPException(status_code=409, detail="此条目已处理并隐藏，无需重新检测")
    db.query(models.Media).filter(
        models.Media.id == media.id,
        models.Media.duplicate_status != "dedup_excluded",
    ).update({"duplicate_status": case(
        (models.Media.duplicate_status.in_(["checking", "strong_duplicate", "suspected_duplicate"]), "checking"),
        else_="dedup_pending",
    )}, synchronize_session="fetch")
    db.commit()
    dedup_worker.enqueue([media.id])
    return {"queued": True, "media_id": media.id}


@router.delete("/dedup/media/{media_id}/file")
def delete_media_file(
    media_id: int,
    payload: schemas.DedupDeleteFileRequest,
    db: Session = Depends(get_db),
):
    if not payload.confirm:
        raise HTTPException(status_code=400, detail="请通过 confirm=true 二次确认")
    from ..services import media_discard
    plan = media_discard.build_plan(db, "media", media_id)
    result = media_discard.discard(db, "media", media_id, plan["preview_hash"])
    return {"file_deleted": result["cleanup_status"] == "completed" and any(p["exists"] for p in plan["targets"]),
            "media_id": media_id, "discarded": True, "cleanup_status": result["cleanup_status"],
            "cleanup_error": result["cleanup_error"]}
