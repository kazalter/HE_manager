import json
import os
import shutil
import tempfile
import threading
from typing import Optional

from .services.url_guard import validate_outbound_http_url

_CONFIG_LOCK = threading.Lock()
_CONFIG_CACHE: tuple[str, int | None, dict] | None = None


DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_DEEPSEEK_MODEL = "deepseek-chat"

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
LEGACY_CONFIG_DIR = os.path.join(BACKEND_DIR, "instance")
LEGACY_CONFIG_PATH = os.path.join(LEGACY_CONFIG_DIR, "deepseek.json")
CONFIG_PATH = os.getenv("HE_AI_CONFIG_PATH", LEGACY_CONFIG_PATH)
# Compatibility alias for existing scripts/tests; writes derive the directory
# from CONFIG_PATH so an explicit persistent path remains authoritative.
CONFIG_DIR = os.path.dirname(CONFIG_PATH) or "."


def _migrate_legacy_config() -> None:
    if CONFIG_PATH == LEGACY_CONFIG_PATH or os.path.exists(CONFIG_PATH):
        return
    if not os.path.isfile(LEGACY_CONFIG_PATH):
        return
    os.makedirs(os.path.dirname(CONFIG_PATH) or ".", mode=0o700, exist_ok=True)
    shutil.copy2(LEGACY_CONFIG_PATH, CONFIG_PATH)
    if os.name != "nt":
        os.chmod(CONFIG_PATH, 0o600)


def _read_file_config() -> dict:
    global _CONFIG_CACHE
    _migrate_legacy_config()
    try:
        mtime_ns = os.stat(CONFIG_PATH).st_mtime_ns
    except OSError:
        mtime_ns = None
    with _CONFIG_LOCK:
        if _CONFIG_CACHE is not None and _CONFIG_CACHE[0] == CONFIG_PATH and _CONFIG_CACHE[1] == mtime_ns:
            return dict(_CONFIG_CACHE[2])
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            parsed = data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        parsed = {}
    with _CONFIG_LOCK:
        _CONFIG_CACHE = (CONFIG_PATH, mtime_ns, dict(parsed))
    return parsed


def _write_file_config(data: dict) -> None:
    global _CONFIG_CACHE
    config_dir = os.path.dirname(CONFIG_PATH) or "."
    os.makedirs(config_dir, mode=0o700, exist_ok=True)
    with _CONFIG_LOCK:
        fd, temp_path = tempfile.mkstemp(prefix=".deepseek-", suffix=".tmp", dir=config_dir)
        try:
            if os.name != "nt":
                os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(temp_path, CONFIG_PATH)
        finally:
            if os.path.exists(temp_path):
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass
        _CONFIG_CACHE = None


def get_deepseek_config() -> dict:
    file_config = _read_file_config()
    api_key = (os.getenv("DEEPSEEK_API_KEY") or file_config.get("api_key") or "").strip()
    model = (os.getenv("DEEPSEEK_MODEL") or file_config.get("model") or DEFAULT_DEEPSEEK_MODEL).strip()
    base_url = (os.getenv("DEEPSEEK_API_BASE") or file_config.get("base_url") or DEFAULT_DEEPSEEK_BASE_URL).strip()
    return {
        "api_key": api_key,
        "model": model or DEFAULT_DEEPSEEK_MODEL,
        "base_url": (base_url or DEFAULT_DEEPSEEK_BASE_URL).rstrip("/"),
        "key_saved": bool((file_config.get("api_key") or "").strip()),
        "env_key_present": bool((os.getenv("DEEPSEEK_API_KEY") or "").strip()),
    }


def update_deepseek_config(
    api_key: Optional[str] = None,
    model: Optional[str] = None,
    base_url: Optional[str] = None,
    clear_api_key: bool = False,
) -> dict:
    config = _read_file_config()

    if clear_api_key:
        config.pop("api_key", None)
    elif api_key is not None:
        key = api_key.strip()
        if key:
            config["api_key"] = key

    if model is not None:
        value = model.strip()
        config["model"] = value or DEFAULT_DEEPSEEK_MODEL

    if base_url is not None:
        value = base_url.strip().rstrip("/")
        if value:
            value = validate_outbound_http_url(value, label="DeepSeek base_url")
        config["base_url"] = value or DEFAULT_DEEPSEEK_BASE_URL

    _write_file_config(config)
    return get_deepseek_config()
