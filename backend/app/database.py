from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
import os

# SQLite database file path (absolute path based on this file's location).
# HE_DATABASE_URL overrides it (e.g. point at a mounted volume in Docker:
# sqlite:////data/library.db). Unset -> library.db next to the app package, so
# the Windows / bare-metal setup is unchanged.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_DATABASE_URL = f"sqlite:///{os.path.join(BASE_DIR, 'library.db')}"
SQLALCHEMY_DATABASE_URL = os.getenv("HE_DATABASE_URL", _DEFAULT_DATABASE_URL)

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False, "timeout": 15.0},
    pool_size=8,
    max_overflow=8,
    pool_timeout=60,
    pool_pre_ping=True,
)

@event.listens_for(engine, "connect")
def set_sqlite_pragma(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    # WAL lets readers and the writer run concurrently.
    cursor.execute("PRAGMA journal_mode=WAL")
    # Wait up to 15s on write contention before failing with database is locked.
    cursor.execute("PRAGMA busy_timeout=15000")
    cursor.execute("PRAGMA synchronous=NORMAL")
    # WAL auto-checkpoint at 200 pages (~800KB) keeps WAL bounded.
    cursor.execute("PRAGMA wal_autocheckpoint=200")
    # 8 MiB per-connection page cache (bounded across pooled connections), 64 MiB mmap, RAM temp tables.
    cursor.execute("PRAGMA cache_size=-8192")
    cursor.execute("PRAGMA mmap_size=67108864")
    cursor.execute("PRAGMA temp_store=MEMORY")
    cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def secure_data_permissions(database_url: str | None = None) -> None:
    """Best-effort owner-only permissions for the SQLite data and secrets."""
    if os.name == "nt":
        return
    try:
        url = make_url(database_url or SQLALCHEMY_DATABASE_URL)
        if url.drivername != "sqlite" or not url.database or url.database == ":memory:":
            return
        db_path = os.path.abspath(url.database)
        data_dir = os.path.dirname(db_path)
        if os.path.isdir(data_dir):
            os.chmod(data_dir, 0o700)
        sensitive_paths = {
            db_path,
            f"{db_path}-wal",
            f"{db_path}-shm",
            os.path.join(data_dir, "external_config.json"),
            os.path.join(data_dir, "pawchive_stream.key"),
            os.getenv("HE_AI_CONFIG_PATH", os.path.join(data_dir, "deepseek.json")),
            os.path.join(data_dir, "assistant", "profiles.json"),
            os.path.join(data_dir, "assistant", "hermes-model.json"),
        }
        for path in sensitive_paths:
            if path and os.path.isfile(path):
                os.chmod(path, 0o600)
    except (OSError, ValueError):
        # Permissions differ across bind mounts and Windows-compatible filesystems;
        # failure to chmod must not make the media server unavailable.
        return


# Utility to get DB session
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
