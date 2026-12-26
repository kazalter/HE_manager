from sqlalchemy import inspect, text
from .database import engine
from . import models

def ensure_folder_option_columns():
    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("folders")}

    with engine.begin() as conn:
        if "thumbnail_enabled" not in columns:
            conn.execute(text("ALTER TABLE folders ADD COLUMN thumbnail_enabled BOOLEAN NOT NULL DEFAULT 1"))
        if "thumbnail_interval" not in columns:
            conn.execute(text("ALTER TABLE folders ADD COLUMN thumbnail_interval INTEGER NOT NULL DEFAULT 1"))


def ensure_media_option_columns():
    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("media")}
    definitions = {
        "duration": "INTEGER",
        "width": "INTEGER",
        "height": "INTEGER",
        "page_count": "INTEGER",
        "rating": "INTEGER NOT NULL DEFAULT 0",
        "favorite": "BOOLEAN NOT NULL DEFAULT 0",
        "view_status": "VARCHAR NOT NULL DEFAULT 'unviewed'",
        "progress": "INTEGER NOT NULL DEFAULT 0",
        "last_opened_at": "DATETIME",
        "source_url": "VARCHAR",
        "source_site": "VARCHAR",
        "is_missing": "BOOLEAN NOT NULL DEFAULT 0",
        "missing_since": "DATETIME",
        "artist": "VARCHAR",
    }

    with engine.begin() as conn:
        for name, definition in definitions.items():
            if name not in columns:
                conn.execute(text(f"ALTER TABLE media ADD COLUMN {name} {definition}"))


def ensure_external_source_columns():
    inspector = inspect(engine)
    if not inspector.has_table("external_favorite_sources"):
        return
    columns = {column["name"] for column in inspector.get_columns("external_favorite_sources")}

    asmr_columns = {
        "api_mirrors": "TEXT",
        "audio_format_filter": "VARCHAR",
        "audio_version_filter": "VARCHAR",
        "username": "VARCHAR",
        "playlist_url": "VARCHAR",
    }

    auto_sync_columns = {
        "auto_sync_enabled": "BOOLEAN DEFAULT 0",
        "auto_sync_interval_hours": "INTEGER DEFAULT 24",
        "auto_sync_last_run_at": "DATETIME",
        "auto_sync_next_run_at": "DATETIME",
        "auto_sync_last_status": "VARCHAR",
        "auto_sync_last_message": "TEXT",
        "proxy": "VARCHAR",
    }

    with engine.begin() as conn:
        if "download_root_path" not in columns:
            conn.execute(text("ALTER TABLE external_favorite_sources ADD COLUMN download_root_path VARCHAR"))
        for name, definition in asmr_columns.items():
            if name not in columns:
                conn.execute(text(f"ALTER TABLE external_favorite_sources ADD COLUMN {name} {definition}"))
        for name, definition in auto_sync_columns.items():
            if name not in columns:
                conn.execute(text(f"ALTER TABLE external_favorite_sources ADD COLUMN {name} {definition}"))


def ensure_x_import_auto_sync_columns():
    inspector = inspect(engine)
    if not inspector.has_table("x_import_sources"):
        return
    columns = {column["name"] for column in inspector.get_columns("x_import_sources")}
    auto_sync_columns = {
        "auto_sync_enabled": "BOOLEAN DEFAULT 0",
        "auto_sync_interval_hours": "INTEGER DEFAULT 24",
        "auto_sync_last_run_at": "DATETIME",
        "auto_sync_next_run_at": "DATETIME",
        "auto_sync_last_status": "VARCHAR",
        "auto_sync_last_message": "TEXT",
        "proxy": "VARCHAR",
    }
    with engine.begin() as conn:
        for name, definition in auto_sync_columns.items():
            if name not in columns:
                conn.execute(text(f"ALTER TABLE x_import_sources ADD COLUMN {name} {definition}"))


def ensure_external_favorite_item_columns():
    inspector = inspect(engine)
    if not inspector.has_table("external_favorite_items"):
        return
    columns = {column["name"] for column in inspector.get_columns("external_favorite_items")}

    with engine.begin() as conn:
        if "sync_position" not in columns:
            conn.execute(text("ALTER TABLE external_favorite_items ADD COLUMN sync_position INTEGER"))


def ensure_media_indexes():
    from .services.video_collections import install_index
    with engine.begin() as conn:
        install_index(conn)
        conn.execute(text("UPDATE media SET duplicate_status = 'unique' WHERE duplicate_status IS NULL"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_folder_id ON media (folder_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_media_type ON media (media_type)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_folder_missing ON media (folder_id, is_missing)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_last_opened_at ON media (last_opened_at)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_dup_type_id ON media (duplicate_status, media_type, id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_artist ON media (media_type, artist) WHERE artist IS NOT NULL"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_visible_type_id ON media (media_type, id DESC) WHERE duplicate_status != 'dedup_excluded'"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_tag_tag_media ON media_tag (tag_id, media_id)"))


def ensure_media_cover_info_columns():
    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("media")}
    with engine.begin() as conn:
        if "cover_time_ms" not in columns:
            conn.execute(text("ALTER TABLE media ADD COLUMN cover_time_ms INTEGER"))
        if "cover_source" not in columns:
            conn.execute(text("ALTER TABLE media ADD COLUMN cover_source VARCHAR"))


def ensure_manga_ai_profile_columns():
    inspector = inspect(engine)
    if not inspector.has_table("manga_ai_profiles"):
        return
    columns = {column["name"] for column in inspector.get_columns("manga_ai_profiles")}
    with engine.begin() as conn:
        if "embedding" not in columns:
            conn.execute(text("ALTER TABLE manga_ai_profiles ADD COLUMN embedding BLOB"))
        if "embedding_model" not in columns:
            conn.execute(text("ALTER TABLE manga_ai_profiles ADD COLUMN embedding_model VARCHAR"))


def ensure_x_import_indexes():
    inspector = inspect(engine)
    if not inspector.has_table("x_posts"):
        return
    with engine.begin() as conn:
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_x_posts_source_status ON x_posts (source_id, status)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_x_media_items_post ON x_media_items (post_id)"))


def ensure_dedup_columns():
    inspector = inspect(engine)
    columns = {column["name"] for column in inspector.get_columns("media")}
    with engine.begin() as conn:
        if "normalized_title" not in columns:
            conn.execute(text("ALTER TABLE media ADD COLUMN normalized_title VARCHAR"))
        if "duplicate_status" not in columns:
            conn.execute(text("ALTER TABLE media ADD COLUMN duplicate_status VARCHAR NOT NULL DEFAULT 'unique'"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_normalized_title ON media (normalized_title)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_duplicate_status ON media (duplicate_status)"))


def ensure_dedup_indexes():
    inspector = inspect(engine)
    with engine.begin() as conn:
        if inspector.has_table("duplicate_candidates"):
            conn.execute(text("DROP INDEX IF EXISTS ix_dup_candidates_status"))
            conn.execute(text("DROP INDEX IF EXISTS ix_dup_candidates_level"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_duplicate_candidates_status ON duplicate_candidates (status)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_duplicate_candidates_level ON duplicate_candidates (level)"))
        if inspector.has_table("media_fingerprints"):
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_fingerprints_hash_first ON media_fingerprints (hash_first)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_fingerprints_hash_middle ON media_fingerprints (hash_middle)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_media_fingerprints_hash_last ON media_fingerprints (hash_last)"))


def drop_redundant_pk_indexes():
    """Drop redundant secondary indexes on INTEGER PRIMARY KEY columns in SQLite."""
    redundant = (
        "ix_access_tokens_id",
        "ix_auto_sync_logs_id",
        "ix_duplicate_candidates_id",
        "ix_external_favorite_items_id",
        "ix_external_favorite_sources_id",
        "ix_folders_id",
        "ix_manga_ai_profiles_id",
        "ix_manga_metadata_profiles_id",
        "ix_media_id",
        "ix_media_fingerprints_id",
        "ix_tags_id",
        "ix_users_id",
        "ix_x_import_items_id",
        "ix_x_import_sources_id",
        "ix_x_import_tasks_id",
        "ix_x_media_items_id",
        "ix_x_posts_id",
    )
    with engine.begin() as conn:
        for idx in redundant:
            conn.execute(text(f"DROP INDEX IF EXISTS {idx}"))


def ensure_tag_columns():
    inspector = inspect(engine)
    if not inspector.has_table("tags"):
        return
    columns = {column["name"] for column in inspector.get_columns("tags")}
    with engine.begin() as conn:
        if "namespace" not in columns:
            conn.execute(text("ALTER TABLE tags ADD COLUMN namespace VARCHAR NOT NULL DEFAULT 'general'"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_tags_namespace ON tags (namespace)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_tags_name_namespace ON tags (name, namespace)"))


def ensure_pawchive_tables():
    """Idempotently create Pawchive content, favorites, and account-session tables."""
    models.PawchivePost.__table__.create(bind=engine, checkfirst=True)
    models.PawchiveAttachment.__table__.create(bind=engine, checkfirst=True)
    models.PawchiveCreatorFavorite.__table__.create(bind=engine, checkfirst=True)
    models.PawchiveAccountSession.__table__.create(bind=engine, checkfirst=True)


def ensure_assistant_tables(bind=None):
    """Only the main HE process creates assistant tables."""
    from .assistant import models as assistant_models
    for name in ("AssistantToolIdentity", "AssistantSession", "AssistantRun", "AssistantProposal", "AssistantAudit", "AssistantToolEvent", "AssistantFileOperation"):
        getattr(assistant_models, name).__table__.create(bind=bind or engine, checkfirst=True)
    target = bind or engine
    columns = {c["name"] for c in inspect(target).get_columns("assistant_runs")}
    if "tool_results_truncated" not in columns:
        with target.begin() as conn:
            conn.execute(text("ALTER TABLE assistant_runs ADD COLUMN tool_results_truncated BOOLEAN NOT NULL DEFAULT 0"))

    columns = {c["name"] for c in inspect(target).get_columns("assistant_proposals")}
    additions={"reason":"VARCHAR(1000) NOT NULL DEFAULT ''", "impact_count":"INTEGER NOT NULL DEFAULT 1", "reversibility":"VARCHAR(100) NOT NULL DEFAULT '需重新审批'", "targets_json":"TEXT NOT NULL DEFAULT '[]'"}
    with target.begin() as conn:
        for name,definition in additions.items():
            if name not in columns:conn.execute(text(f"ALTER TABLE assistant_proposals ADD COLUMN {name} {definition}"))


def run_schema_migrations():
    """Runs all manual idempotent schema migrations."""
    ensure_folder_option_columns()
    ensure_media_option_columns()
    ensure_external_source_columns()
    ensure_x_import_auto_sync_columns()
    ensure_external_favorite_item_columns()
    ensure_media_indexes()
    ensure_media_cover_info_columns()
    ensure_manga_ai_profile_columns()
    ensure_x_import_indexes()
    ensure_dedup_columns()
    ensure_dedup_indexes()
    drop_redundant_pk_indexes()
    ensure_tag_columns()
    ensure_pawchive_tables()
    ensure_assistant_tables()
    from .services.media_fts import ensure_fts_table
    ensure_fts_table(engine)
    models.DiscardedContent.__table__.create(bind=engine, checkfirst=True)
    models.DiscardedIdentity.__table__.create(bind=engine, checkfirst=True)
