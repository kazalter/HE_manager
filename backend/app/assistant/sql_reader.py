"""Assistant SQLite reader. The caller selects the database, never the model."""
from contextlib import closing
import json
import math
from pathlib import Path
import re
import sqlite3
import time

# Only reviewed business fields. New schema columns do not become visible implicitly.
FIELDS = {
    "folders": "id path status last_scanned_at scan_mode thumbnail_enabled thumbnail_interval",
    "tags": "id name namespace",
    "media": "id folder_id title relative_path absolute_path media_type extension file_size cover_path created_at duration width height page_count rating favorite view_status progress last_opened_at source_url source_site is_missing cover_time_ms cover_source normalized_title duplicate_status missing_since artist",
    "media_tag": "media_id tag_id",
    "external_favorite_sources": "id source_type name status last_synced_at created_at updated_at download_root_path audio_format_filter audio_version_filter auto_sync_enabled auto_sync_interval_hours auto_sync_last_run_at auto_sync_next_run_at auto_sync_last_status",
    "external_favorite_items": "id source_id source_type external_id title url cover_url category_id category_name last_seen_at created_at updated_at sync_position va_names",
    "x_import_tasks": "id type status total_posts processed_posts total_media downloaded_media failed_count skipped_count created_at updated_at",
    "x_import_items": "id task_id post_id post_url author_id author_name author_username text post_created_at like_count repost_count reply_count bookmark_count media_type media_url media_index status download_progress local_path imported_at updated_at",
    "x_import_sources": "id name download_root_path last_archive_name last_archive_imported_at last_sync_at created_at updated_at auto_sync_enabled auto_sync_interval_hours auto_sync_last_run_at auto_sync_next_run_at auto_sync_last_status",
    "x_posts": "id source_id tweet_id url author_screen_name author_name posted_at full_text media_count has_media status last_attempt_at completed_at discovered_at archive_name",
    "x_media_items": "id post_id media_index media_type remote_url local_path file_size width height duration_ms library_media_id status downloaded_at",
    "media_fingerprints": "id media_id media_type file_size page_count duration width height hash_first hash_middle hash_last source_path source_mtime computed_at phash_first phash_middle phash_last",
    "duplicate_candidates": "id existing_media_id candidate_media_id level similarity reason status resolved_at resolution_note created_at updated_at",
    "manga_ai_profiles": "id media_id content_summary style_tags story_tags tone_tags recommendation_keywords sampled_pages ocr_text visual_features analyzer_version source_mtime created_at updated_at embedding_model",
    "manga_metadata_profiles": "id media_id normalized_title parsed_title parsed_artist parsed_circle parody language external_tags external_summary confidence analyzer_version source_signature created_at updated_at",
    "auto_sync_logs": "id source_type source_id action status synced_count downloaded_count failed_count started_at finished_at duration_seconds",
    "background_jobs": "job_id kind status created_at updated_at finished_at",
    "pawchive_posts": "id service creator_id post_id title creator_name source_url observed_at",
    "pawchive_attachments": "id post_id attachment_key original_index filename media_type status job_id local_path file_size sha256 media_id updated_at",
    "pawchive_creator_favorites": "id user_id service creator_id creator_name source_url created_at",
    "discarded_content": "id title source_type discarded_at media_count file_size media_ids_json cleanup_status",
    "discarded_identities": "key discard_id",
}


WATCH_FIELDS = {
    "watch_history": "media_id started_at last_at active_seconds watch_day completed_at",
    "watch_stats": "media_id view_count watch_days total_seconds first_watched_at last_watched_at views_30d completion_count last_completed_at",
    "preference_history": "media_id kind previous value changed_at",
    "preference_stats": "media_id favorited_at rated_at rating",
}


def _prepare_history(db, user_id):
    # Materialize only the caller's rows before the read-only authorizer is installed.
    db.execute("""CREATE TEMP TABLE watch_history AS
        SELECT media_id, started_at, last_at, active_ms/1000.0 AS active_seconds,
               date(started_at, '+8 hours') AS watch_day, completed_at
        FROM main.viewing_sessions s LEFT JOIN main.viewing_completions c ON c.session_id=s.id
        WHERE user_id=?""", (user_id,))
    db.execute("""CREATE TEMP TABLE watch_stats AS
        SELECT media_id, count(*) AS view_count, count(DISTINCT watch_day) AS watch_days,
               sum(active_seconds) AS total_seconds, min(started_at) AS first_watched_at,
               max(last_at) AS last_watched_at, sum(started_at >= datetime('now','-30 days')) AS views_30d,
               count(completed_at) AS completion_count, max(completed_at) AS last_completed_at
        FROM temp.watch_history GROUP BY media_id""")


def _prepare_preferences(db, user_id):
    db.execute("""CREATE TEMP TABLE preference_history AS
        SELECT media_id, kind, previous, value, changed_at FROM main.preference_events
        WHERE user_id=? ORDER BY id""", (user_id,))
    db.execute("""CREATE TEMP TABLE preference_stats AS
        WITH ranked AS (
          SELECT *, row_number() OVER (PARTITION BY media_id,kind ORDER BY rowid DESC) AS rn
          FROM temp.preference_history
        )
        SELECT media_id, max(CASE WHEN kind='favorite' AND value=1 THEN changed_at END) AS favorited_at,
               max(CASE WHEN kind='rating' AND value>0 THEN changed_at END) AS rated_at,
               max(CASE WHEN kind='rating' THEN value END) AS rating
        FROM ranked WHERE rn=1 GROUP BY media_id""")


def describe():
    return "\n".join(f"{t}({', '.join(fields.split())})" for t, fields in (FIELDS | WATCH_FIELDS).items())


def _guard(db):
    # Resolve built-ins before installing the authorizer. No application UDFs.
    safe = {row[0].lower() for row in db.execute("PRAGMA function_list") if row[1]}
    safe -= {"load_extension", "readfile", "writefile", "fts3_tokenizer",
             "sqlite_log", "edit", "eval", "shell", "sqlite_compileoption_get",
             "sqlite_compileoption_used", "sqlite_source_id"}
    for table in ("json_each", "json_tree"):
        db.execute(f"SELECT * FROM {table}('[]') LIMIT 0")
    # SQLite also reports count(*) over a CTE as a columnless READ.
    # Distinguish such aliases from physical tables (including private ones).
    physical = {row[1].lower() for row in db.execute("PRAGMA table_list")}
    physical.update({"sqlite_master", "sqlite_temp_master", "sqlite_schema", "sqlite_temp_schema"})
    allowed = {table: set(fields.split()) | {""} for table, fields in FIELDS.items()}

    def authorize(code, table, column, database, source):
        if code in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        if code == sqlite3.SQLITE_FUNCTION and (column or "").lower() in safe:
            return sqlite3.SQLITE_OK
        if code == sqlite3.SQLITE_READ:
            if (database is None and column == "" and table
                    and table.lower() not in physical and not table.lower().startswith(("sqlite_", "pragma_"))):
                return sqlite3.SQLITE_OK
            if table in ("json_each", "json_tree"):
                return sqlite3.SQLITE_OK
            if database in (None, "temp") and table in WATCH_FIELDS and column in ("", *WATCH_FIELDS[table].split()):
                return sqlite3.SQLITE_OK
            if database in (None, "main") and column in allowed.get(table, ()):
                return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    db.set_authorizer(authorize)


def _cell(value):
    if isinstance(value, bytes):
        return f"[binary {len(value)} bytes]"
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def _error(message):
    return {"columns": [], "rows": [], "has_more": False, "error": message}


def query(path, sql, user_id=None):
    """Execute exactly one SELECT with a fresh OS-level read-only handle."""
    if not path or path == ":memory:":
        return _error("只读数据库不可用")
    if not sql or not sql.strip():
        return {"columns": ["table", "columns"], "rows": [[k, v] for k, v in (FIELDS | (WATCH_FIELDS if user_id else {})).items()],
                "has_more": False, "error": ""}
    if not re.match(r"^\s*(SELECT|WITH|VALUES)\b", sql, re.I):
        return _error("仅支持单条 SQLite SELECT、WITH 或 VALUES 查询")
    try:
        uri = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1, cached_statements=0)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA temp_store=MEMORY")
            if user_id and re.search(r"watch_(stats|history)", sql, re.I):
                _prepare_history(db, user_id)
            if user_id and re.search(r"preference_(stats|history)", sql, re.I):
                _prepare_preferences(db, user_id)
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA cache_size=-2048")
            if hasattr(db, "setlimit"):
                for category, value in (
                    (sqlite3.SQLITE_LIMIT_LENGTH, 1024 * 1024),
                    (sqlite3.SQLITE_LIMIT_SQL_LENGTH, 32768),
                    (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 100),
                    (sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 40),
                    (sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 100),
                    (sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 1024),
                    (sqlite3.SQLITE_LIMIT_ATTACHED, 0),
                ):
                    db.setlimit(category, value)
            _guard(db)
            deadline = time.monotonic() + 5
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 2000)
            cur = db.execute(sql)
            columns = [col[0] for col in cur.description]
            size = len(json.dumps(columns, ensure_ascii=False).encode())
            rows = []
            more = False
            for row in cur:
                cells = [_cell(v) for v in row]
                size += len(json.dumps(cells, ensure_ascii=False).encode()) + 2
                if size > 30000 or len(rows) >= 200:
                    if not rows:
                        return _error("单行过大，请减少字段或用 substr 分段读取")
                    more = True
                    break
                rows.append(cells)
            return {"columns": columns, "rows": rows, "has_more": more, "error": ""}
    except (sqlite3.Error, OSError, ValueError, OverflowError) as exc:
        text = str(exc)
        if text == "interrupted":
            return _error("查询超时，请按范围拆分或优化联接")
        if text.startswith(("no such column:", "ambiguous column name:", "near ",
                            "incomplete input", "misuse of", "wrong number of arguments")):
            return _error(text[:150])
        return _error("只允许单条只读查询。请核对可用表、字段、函数与语法")
