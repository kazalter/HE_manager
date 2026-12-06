"""Merge actions for duplicate pairs.

Never deletes files implicitly. The "merge" semantically means "consolidate the candidate
into the existing entry" — afterwards the existing entry carries the union of useful
metadata, while the candidate row becomes a hidden tombstone. Keeping that row prevents
the still-present physical file from being rediscovered on every folder scan.

For "replace_path", the existing entry adopts the new (candidate) path and the candidate
row is dropped. Useful when the existing entry is missing on disk.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from .. import models


# Action constants — passed in from API.
ACTION_KEEP_EXISTING = "keep_existing"   # candidate row hidden; existing wins
ACTION_REPLACE_PATH = "replace_path"     # existing adopts candidate's path, candidate row removed
ACTION_KEEP_BOTH = "keep_both"           # both stay; candidate becomes 'unique'
ACTION_IGNORE = "ignore"                 # do nothing; pair archived as 'ignored'


def _finish(db: Session, commit: bool) -> None:
    if commit:
        db.commit()
    else:
        db.flush()


def _transfer_external_references(
    db: Session,
    media: models.Media,
    replacement: Optional[models.Media],
) -> None:
    db.query(models.XMediaItem).filter(
        models.XMediaItem.library_media_id == media.id
    ).update(
        {models.XMediaItem.library_media_id: replacement.id if replacement else None},
        synchronize_session=False,
    )


def _merge_metadata(existing: models.Media, candidate: models.Media) -> None:
    if not existing.cover_path and candidate.cover_path:
        existing.cover_path = candidate.cover_path
    if not existing.duration and candidate.duration:
        existing.duration = candidate.duration
    if not existing.width and candidate.width:
        existing.width = candidate.width
    if not existing.height and candidate.height:
        existing.height = candidate.height
    if not existing.page_count and candidate.page_count:
        existing.page_count = candidate.page_count
    if not existing.file_size and candidate.file_size:
        existing.file_size = candidate.file_size
    if not existing.source_url and candidate.source_url:
        existing.source_url = candidate.source_url
    if not existing.source_site and candidate.source_site:
        existing.source_site = candidate.source_site
    # Carry over a richer title if the existing one looks generic (filename-y).
    if candidate.title and (not existing.title or len(candidate.title) > len(existing.title)):
        existing.title = candidate.title
    # Tag union.
    existing_tag_ids = {tag.id for tag in existing.tags}
    for tag in candidate.tags:
        if tag.id not in existing_tag_ids:
            existing.tags.append(tag)
    if candidate.favorite and not existing.favorite:
        existing.favorite = True
    if candidate.rating and (not existing.rating or candidate.rating > existing.rating):
        existing.rating = candidate.rating


def _drop_media_and_fingerprint(
    db: Session,
    media: models.Media,
    replacement: Optional[models.Media] = None,
    *,
    exclude_pair_id: Optional[int] = None,
) -> None:
    from ..services.thumbnails import remove_cover_thumbnails, remove_manga_page_thumbnails

    # X imports keep a back-reference from each downloaded file to its library row.
    # When duplicate resolution removes a Media row, preserve that back-reference by
    # moving it to the row that survives the merge.
    _transfer_external_references(db, media, replacement)
    fp = (
        db.query(models.MediaFingerprint)
        .filter(models.MediaFingerprint.media_id == media.id)
        .first()
    )
    if fp:
        db.delete(fp)
    # Detach any other DuplicateCandidate rows pointing at this id without
    # creating self-referential rows or violating uq_dup_pair.
    other_pairs = (
        db.query(models.DuplicateCandidate)
        .filter(
            (models.DuplicateCandidate.existing_media_id == media.id)
            | (models.DuplicateCandidate.candidate_media_id == media.id)
        )
        .all()
    )
    rep_id = replacement.id if replacement else None
    existing_keys = {
        (row[0], row[1])
        for row in db.query(
            models.DuplicateCandidate.existing_media_id,
            models.DuplicateCandidate.candidate_media_id,
        ).all()
    }
    for other in other_pairs:
        if exclude_pair_id is not None and other.id == exclude_pair_id:
            continue
        new_existing = rep_id if other.existing_media_id == media.id else other.existing_media_id
        new_candidate = rep_id if other.candidate_media_id == media.id else other.candidate_media_id
        if (
            (new_existing is not None and new_existing == new_candidate)
            or (
                new_existing is not None
                and new_candidate is not None
                and (new_existing, new_candidate) in existing_keys
                and (new_existing, new_candidate) != (other.existing_media_id, other.candidate_media_id)
            )
        ):
            db.delete(other)
            continue
        if other.status == "pending":
            other.status = "merged"
            other.resolved_at = datetime.utcnow()
            other.resolution_note = "对端已被合并删除"
        other.existing_media_id = new_existing
        other.candidate_media_id = new_candidate
        if new_existing is not None and new_candidate is not None:
            existing_keys.add((new_existing, new_candidate))

    if media.cover_path and (not replacement or replacement.cover_path != media.cover_path):
        remove_cover_thumbnails(media.cover_path)
    remove_manga_page_thumbnails(media.id)
    db.delete(media)


def apply_action(
    db: Session,
    pair: models.DuplicateCandidate,
    action: str,
    note: Optional[str] = None,
    *,
    commit: bool = True,
) -> models.DuplicateCandidate:
    existing = db.query(models.Media).filter(models.Media.id == pair.existing_media_id).first()
    candidate = db.query(models.Media).filter(models.Media.id == pair.candidate_media_id).first()
    if not existing or not candidate:
        pair.status = "ignored"
        pair.resolved_at = datetime.utcnow()
        pair.resolution_note = "对应媒体已不存在"
        _finish(db, commit)
        return pair

    now = datetime.utcnow()

    if action == ACTION_IGNORE:
        candidate.duplicate_status = "weak_suspected"
        pair.status = "ignored"
        pair.resolved_at = now
        pair.resolution_note = note
        _finish(db, commit)
        return pair

    if action == ACTION_KEEP_BOTH:
        candidate.duplicate_status = "unique"
        pair.status = "kept_both"
        pair.resolved_at = now
        pair.resolution_note = note
        _finish(db, commit)
        return pair

    if action == ACTION_REPLACE_PATH:
        old_path_exists = bool(existing.absolute_path and os.path.exists(existing.absolute_path))
        if old_path_exists:
            raise ValueError("只有已有文件丢失时才能采用新路径")
        if not candidate.absolute_path or not os.path.exists(candidate.absolute_path):
            raise ValueError("新扫描文件不存在，不能替换路径")
        old_path = existing.absolute_path
        new_abs_path = candidate.absolute_path
        new_rel_path = candidate.relative_path
        new_folder_id = candidate.folder_id
        _merge_metadata(existing, candidate)
        # Detach the deleted candidate FK on the audit row and delete+flush
        # candidate BEFORE moving its unique absolute_path onto existing.
        pair.candidate_media_id = None
        _drop_media_and_fingerprint(db, candidate, replacement=existing, exclude_pair_id=pair.id)
        db.flush()
        existing.absolute_path = new_abs_path
        existing.relative_path = new_rel_path
        existing.folder_id = new_folder_id
        existing.is_missing = False
        pair.status = "replaced"
        pair.resolved_at = now
        pair.resolution_note = note or f"路径替换：{old_path} → {existing.absolute_path}"
        _finish(db, commit)
        return pair

    if action == ACTION_KEEP_EXISTING:
        _merge_metadata(existing, candidate)
        # Keep the candidate row as a hidden tombstone. Dropping the DB row while
        # leaving the physical file on disk makes the next folder scan recreate the
        # exact same duplicate candidate. The hidden row closes that loop while the
        # explicit file-cleanup action remains independently confirmable.
        _transfer_external_references(db, candidate, existing)
        candidate.duplicate_status = "dedup_excluded"
        pair.status = "merged"
        pair.resolved_at = now
        pair.resolution_note = note or "保留已有记录；新扫描文件保留在磁盘并从媒体库隐藏"
        _finish(db, commit)
        return pair

    raise ValueError(f"unsupported merge action: {action}")
