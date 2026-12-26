from datetime import datetime
import hashlib
import logging
import os
import traceback
import uuid

from .. import database, metadata_enrichment, models
from ..dedup import worker as dedup_worker
from ..services.storage_guard import ensure_folder_scannable
from ..services.media_operation_guard import project_mutation
from .audio import (
    count_audio_tracks,
    get_work_cover_path,
    has_audio_file_recursive,
    make_work_thumbnail,
    read_tracks_json,
)
from .common import (
    AUDIO_EXTENSIONS,
    SKIP_FOLDERS,
    _owns_folder_scan_reservation,
    apply_local_dedup_precheck,
    directory_size,
    has_image_file,
    media_type_for_extension,
    release_folder_scan,
    reserve_folder_scan,
    should_skip_dir,
)
from .manga import (
    count_manga_pages,
    get_folder_thumbnail,
    get_image_metadata,
    get_image_thumbnail,
    get_manga_thumbnail,
)
from .video import (
    generate_sprite_vtt,
    get_video_metadata,
    get_video_thumbnail,
)

logger = logging.getLogger(__name__)


def _make_folder_manga_cover(root: str, thumbnail_dir: str) -> str | None:
    # A source name that fits NAME_MAX may exceed it after adding the old
    # thumbnail prefix/timestamp, especially when UTF-8 characters use 3 bytes.
    # The short random name avoids collisions and leaves source names untouched.
    name = f"thumb_dir_{uuid.uuid4().hex}.jpg"
    try:
        return name if get_folder_thumbnail(root, os.path.join(thumbnail_dir, name)) else None
    except Exception:
        # A preview problem must never stop the work or the rest of the scan.
        logger.warning("Error generating folder cover for %s", root, exc_info=True)
        return None



def _commit_and_enrich_batch(db, media_batch: list[models.Media]) -> None:
    if not media_batch:
        return
    db.add_all(media_batch)
    db.commit()
    for item in media_batch:
        try:
            metadata_enrichment.enrich_media_metadata(db, item)
        except Exception:
            logger.warning("Metadata enrichment failed for %s", item.absolute_path, exc_info=True)
    db.commit()


def scan_folder(folder_id: int, reservation: object | None = None) -> bool:
    """Scan one folder, rejecting concurrent work for the same folder id."""
    if reservation is None:
        reservation = reserve_folder_scan(folder_id)
    elif not _owns_folder_scan_reservation(folder_id, reservation):
        return False
    if reservation is None:
        return False

    db = None
    folder = None
    try:
        with project_mutation():
            db = database.SessionLocal()
            folder = db.query(models.Folder).filter(models.Folder.id == folder_id).first()
            if not folder:
                logger.warning("Folder with id %s not found in DB.", folder_id)
                return False

            # Verify storage guard and mount safety
            is_scannable, guard_reason = ensure_folder_scannable(folder.path)
            if not is_scannable:
                logger.warning("Folder scan skipped for %s (id=%s): %s", folder.path, folder_id, guard_reason)
                folder.status = "idle"
                db.commit()
                return False

            __import__("app.services.assistant_runtime_logs",fromlist=["emit_event"]).emit_event("scan","INFO","scan_started",folder_id)
            folder.status = "scanning"
            db.commit()

            thumbnail_dir = os.path.join(os.getcwd(), ".thumbnails")
            if not os.path.exists(thumbnail_dir):
                os.makedirs(thumbnail_dir)

            media_batch = []
            existing_to_enrich = []
            scanned_paths = set()
            BATCH_SIZE = 200
            processed_count = 0
            root_stat = os.stat(folder.path)
            scan_mode = folder.scan_mode
            thumbnail_enabled = bool(folder.thumbnail_enabled)
            thumbnail_interval = max(1, int(folder.thumbnail_interval or 1))
            existing_media = {
                media.absolute_path: media
                for media in db.query(models.Media).filter(models.Media.folder_id == folder.id).all()
            }

            from ..services.media_discard import discarded_paths, path_is_discarded, discarded_source_files
            discard_paths = discarded_paths(db)
            discard_identities = {row[0] for row in db.query(models.DiscardedIdentity.key).all()}

            library_title_index: set[str] = set()
            for row in (
                db.query(models.Media.normalized_title)
                .filter(models.Media.duplicate_status.notin_(["strong_duplicate", "checking", "dedup_excluded"]))
                .all()
            ):
                value = (row[0] or "").strip()
                if value:
                    library_title_index.add(value)
            pending_dedup_paths: list[str] = []

            logger.info(
                "--- Starting scan for folder: %s [Mode: %s, Thumbnails: %s, Interval: %ss] at %s ---",
                folder.path,
                scan_mode,
                thumbnail_enabled,
                thumbnail_interval,
                datetime.now(),
            )

            def abort_incomplete_walk(error):
                raise error

            for root, dirs, files in os.walk(folder.path, onerror=abort_incomplete_walk):
                dirs[:] = [name for name in dirs if name.lower() not in SKIP_FOLDERS]

                if path_is_discarded(root, discard_paths):
                    dirs[:] = []
                    continue

                if should_skip_dir(root):
                    continue

                discarded_root, discarded_files = discarded_source_files(root, files, discard_identities)
                if discarded_root:
                    dirs[:] = []
                    continue

                # --- MANGA FOLDER LOGIC ---
                if scan_mode == "manga":
                    if has_image_file(files):
                        scanned_paths.add(root)
                        existing = existing_media.get(root)
                        if not existing:
                            rel_path = os.path.relpath(root, folder.path)
                            title = os.path.basename(root) if rel_path != "." else (os.path.basename(os.path.normpath(folder.path)) or folder.path)
                            page_count = count_manga_pages(root, ".dir")
                            source_info = metadata_enrichment.read_source_txt(root)
                            media = models.Media(
                                folder_id=folder.id, title=title, relative_path=rel_path,
                                absolute_path=root, media_type='manga', extension='.dir',
                                file_size=directory_size(root),
                                page_count=page_count,
                                source_url=source_info.get("source_url"),
                                source_site=source_info.get("source_site"),
                                is_missing=False
                            )
                            media.cover_path = _make_folder_manga_cover(root, thumbnail_dir)

                            apply_local_dedup_precheck(media, library_title_index, pending_dedup_paths)
                            media_batch.append(media)
                            existing_media[root] = media
                            processed_count += 1
                            logger.info("  + Added Folder Manga: %s", media.title)

                            if len(media_batch) >= BATCH_SIZE:
                                _commit_and_enrich_batch(db, media_batch)
                                media_batch = []
                        else:
                            existing.is_missing = False
                            existing.missing_since = None
                            if existing.page_count is None:
                                existing.page_count = count_manga_pages(root, ".dir")
                            # Rebuild covers missed by earlier scans (including
                            # the long-title bug), without changing existing covers.
                            if not existing.cover_path:
                                existing.cover_path = _make_folder_manga_cover(root, thumbnail_dir)
                            if (
                                not existing.artist
                                or existing.metadata_profile is None
                                or (not existing.source_url and ("source.txt" in files or "metadata.json" in files))
                            ):
                                existing_to_enrich.append(existing)
                        dirs[:] = []
                    continue

                # --- AUDIO WORK FOLDER LOGIC ---
                if scan_mode == "audio_work":
                    has_marker = ("tracks.json" in files) or ("source.txt" in files)
                    has_audio_here = any(
                        os.path.splitext(f)[1].lower() in AUDIO_EXTENSIONS for f in files
                    )
                    is_work_root = (has_marker and has_audio_file_recursive(root)) or has_audio_here
                    if is_work_root:
                        scanned_paths.add(root)
                        existing = existing_media.get(root)
                        manifest = read_tracks_json(root)
                        track_count = (
                            len(manifest["tracks"])
                            if manifest and isinstance(manifest.get("tracks"), list)
                            else count_audio_tracks(root)
                        )
                        total_duration = None
                        if manifest and isinstance(manifest.get("tracks"), list):
                            durations = [
                                float(t.get("duration") or 0)
                                for t in manifest["tracks"]
                                if isinstance(t, dict)
                            ]
                            total_duration = int(sum(durations)) if durations else None

                        if not existing:
                            rel_path = os.path.relpath(root, folder.path)
                            title = (manifest or {}).get("title") or (
                                os.path.basename(root)
                                if rel_path != "."
                                else (os.path.basename(os.path.normpath(folder.path)) or folder.path)
                            )
                            source_info = metadata_enrichment.read_source_txt(root)
                            source_url = (manifest or {}).get("url") or source_info.get("source_url") or None
                            source_site = source_info.get("source_site") or ('asmr' if source_url and 'asmr.one' in source_url else None)
                            media = models.Media(
                                folder_id=folder.id,
                                title=title,
                                relative_path=rel_path,
                                absolute_path=root,
                                media_type='audio',
                                extension='.dir',
                                file_size=directory_size(root),
                                page_count=track_count,
                                duration=total_duration,
                                source_url=source_url,
                                source_site=source_site,
                                is_missing=False,
                            )
                            cover_src = get_work_cover_path(root)
                            if cover_src:
                                thumb_name = f"thumb_audio_{hashlib.md5(root.encode()).hexdigest()[:12]}_{datetime.now().timestamp()}.jpg"
                                thumb_path = os.path.join(thumbnail_dir, thumb_name)
                                if make_work_thumbnail(cover_src, thumb_path):
                                    media.cover_path = thumb_name

                            apply_local_dedup_precheck(media, library_title_index, pending_dedup_paths)
                            media_batch.append(media)
                            existing_media[root] = media
                            processed_count += 1
                            logger.info("  + Added Audio Work: %s", media.title)

                            if len(media_batch) >= BATCH_SIZE:
                                _commit_and_enrich_batch(db, media_batch)
                                media_batch = []
                        else:
                            existing.is_missing = False
                            existing.missing_since = None
                            if existing.page_count != track_count:
                                existing.page_count = track_count
                            if total_duration and existing.duration != total_duration:
                                existing.duration = total_duration
                            if not existing.artist or not existing.source_url:
                                existing_to_enrich.append(existing)
                        dirs[:] = []
                    continue

                # --- REGULAR FILE LOGIC ---
                for file in files:
                    ext = os.path.splitext(file)[1].lower()
                    target_type = media_type_for_extension(scan_mode, ext)
                    if not target_type:
                        continue

                    file_path = os.path.join(root, file)
                    if file in discarded_files or path_is_discarded(file_path, discard_paths):
                        continue
                    scanned_paths.add(file_path)

                    existing = existing_media.get(file_path)
                    if existing:
                        existing.is_missing = False
                        existing.missing_since = None
                        if target_type == 'image' and (not existing.width or not existing.height):
                            metadata = get_image_metadata(file_path)
                            if metadata['width'] and metadata['height']:
                                existing.width, existing.height = metadata['width'], metadata['height']
                        elif target_type == 'video' and (not existing.width or not existing.height or not existing.duration):
                            metadata = get_video_metadata(file_path)
                            if not existing.width and metadata['width']:
                                existing.width = metadata['width']
                            if not existing.height and metadata['height']:
                                existing.height = metadata['height']
                            if not existing.duration and metadata['duration']:
                                existing.duration = metadata['duration']
                        if (target_type == 'manga' and (not existing.artist or existing.metadata_profile is None)) or (
                            existing.source_site == 'x' and not existing.artist
                        ):
                            existing_to_enrich.append(existing)
                        continue

                    rel_path = os.path.relpath(file_path, folder.path)
                    try:
                        file_size = os.path.getsize(file_path)
                        media = None

                        if target_type == 'video':
                            metadata = get_video_metadata(file_path)
                            media = models.Media(
                                folder_id=folder.id, title=file, relative_path=rel_path,
                                absolute_path=file_path, media_type='video', extension=ext, file_size=file_size,
                                duration=metadata["duration"], width=metadata["width"], height=metadata["height"],
                                is_missing=False
                            )
                            file_hash = hashlib.md5(file_path.encode()).hexdigest()[:12]
                            thumb_name = f"thumb_v_{file_hash}_{datetime.now().timestamp()}.jpg"
                            thumb_path = os.path.join(thumbnail_dir, thumb_name)
                            # Preview failures must not prevent the video itself
                            # from entering the library. The cover helper returns
                            # a (success, time_ms, source) tuple, not a mapping.
                            try:
                                success, time_ms, source = get_video_thumbnail(file_path, thumb_path)
                                if success:
                                    media.cover_path = thumb_name
                                    media.cover_time_ms = time_ms
                                    media.cover_source = source
                            except Exception:
                                logger.warning("Error generating cover for %s", file_path, exc_info=True)

                            if thumbnail_enabled and media.cover_path and metadata["duration"] and metadata["duration"] > 0:
                                # Web playback and thumbnail cleanup both derive
                                # preview names from the cover's extensionless base.
                                preview_base = os.path.splitext(thumb_name)[0]
                                try:
                                    generate_sprite_vtt(
                                        file_path, preview_base, thumbnail_dir,
                                        interval=thumbnail_interval,
                                    )
                                except Exception:
                                    logger.warning("Error generating preview for %s", file_path, exc_info=True)

                        elif target_type == 'manga':
                            page_count = count_manga_pages(file_path, ext)
                            media = models.Media(
                                folder_id=folder.id, title=file, relative_path=rel_path,
                                absolute_path=file_path, media_type='manga', extension=ext, file_size=file_size,
                                page_count=page_count, is_missing=False
                            )
                            file_hash = hashlib.md5(file_path.encode()).hexdigest()[:12]
                            thumb_name = f"thumb_m_{file_hash}_{datetime.now().timestamp()}.jpg"
                            thumb_path = os.path.join(thumbnail_dir, thumb_name)
                            if get_manga_thumbnail(file_path, thumb_path):
                                media.cover_path = thumb_name

                        elif target_type == 'image':
                            metadata = get_image_metadata(file_path)
                            media = models.Media(
                                folder_id=folder.id, title=file, relative_path=rel_path,
                                absolute_path=file_path, media_type='image', extension=ext, file_size=file_size,
                                width=metadata["width"], height=metadata["height"], is_missing=False
                            )
                            file_hash = hashlib.md5(file_path.encode()).hexdigest()[:12]
                            thumb_name = f"thumb_i_{file_hash}_{datetime.now().timestamp()}.jpg"
                            thumb_path = os.path.join(thumbnail_dir, thumb_name)
                            if get_image_thumbnail(file_path, thumb_path):
                                media.cover_path = thumb_name

                        elif target_type == 'audio':
                            media = models.Media(
                                folder_id=folder.id, title=file, relative_path=rel_path,
                                absolute_path=file_path, media_type='audio', extension=ext, file_size=file_size,
                                is_missing=False,
                            )

                        if media:
                            apply_local_dedup_precheck(media, library_title_index, pending_dedup_paths)
                            media_batch.append(media)
                            existing_media[file_path] = media
                            processed_count += 1
                            logger.info("  + Added %s: %s", media.media_type, file)

                        if len(media_batch) >= BATCH_SIZE:
                            _commit_and_enrich_batch(db, media_batch)
                            media_batch = []

                    except Exception as file_error:
                        logger.error("Error processing file %s: %s", file, file_error)
                        continue

            if media_batch:
                _commit_and_enrich_batch(db, media_batch)

            if existing_to_enrich:
                for idx, item in enumerate(existing_to_enrich, start=1):
                    try:
                        metadata_enrichment.enrich_media_metadata(db, item)
                    except Exception:
                        logger.warning("Existing metadata enrichment failed for %s", item.absolute_path, exc_info=True)
                    if idx % BATCH_SIZE == 0:
                        db.commit()
                db.commit()

            # Only ENOENT proves absence. I/O and permission failures invalidate the pass.
            absent = []
            for item in existing_media.values():
                if item.absolute_path in scanned_paths or item.is_missing:
                    continue
                try:
                    os.stat(item.absolute_path)
                except FileNotFoundError:
                    absent.append(item)
            valid, reason = ensure_folder_scannable(folder.path)
            if not valid or not os.path.samestat(root_stat, os.stat(folder.path)):
                raise OSError(reason if not valid else "scan root replaced during scan")
            for item in absent:
                item.is_missing = True
                item.missing_since = datetime.now()

            folder.status = "idle"
            folder.last_scanned_at = datetime.now()
            db.commit()

            if pending_dedup_paths:
                checking_ids = []
                for start in range(0, len(pending_dedup_paths), 500):
                    chunk = pending_dedup_paths[start : start + 500]
                    checking_ids.extend(
                        row[0]
                        for row in db.query(models.Media.id)
                        .filter(models.Media.absolute_path.in_(chunk))
                        .filter(models.Media.duplicate_status.in_(["checking", "dedup_pending"]))
                        .all()
                    )
                if checking_ids:
                    dedup_worker.enqueue(checking_ids)
                    logger.info("--- Queued %d item(s) for dedup analysis ---", len(checking_ids))
            __import__("app.services.assistant_runtime_logs",fromlist=["emit_event"]).emit_event("scan","INFO","scan_completed",folder_id)
            logger.info("--- Scan completed at %s. Total new items: %d ---", datetime.now(), processed_count)
            return True
    except Exception as e:
        __import__("app.services.assistant_runtime_logs",fromlist=["emit_event"]).emit_event("scan","ERROR","scan_failed",folder_id)
        logger.exception("Scan error: %s", e)
        if db is not None:
            try:
                db.rollback()
                err_folder = db.query(models.Folder).filter(models.Folder.id == folder_id).first()
                if err_folder:
                    err_folder.status = "error"
                    db.commit()
            except Exception:
                try:
                    db.rollback()
                except Exception:
                    pass
        return False
    finally:
        if db is not None:
            db.close()
        release_folder_scan(folder_id, reservation)
