import json
import logging
import os
from typing import Optional
from PIL import Image

from .common import AUDIO_EXTENSIONS, IMAGE_EXTENSIONS

logger = logging.getLogger(__name__)


def has_audio_file_recursive(work_root: str) -> bool:
    """True iff `work_root` contains at least one audio file at any depth."""
    for _, _, files in os.walk(work_root):
        for file in files:
            if os.path.splitext(file)[1].lower() in AUDIO_EXTENSIONS:
                return True
    return False


def read_tracks_json(work_root: str) -> Optional[dict]:
    """Try to load the ASMR-downloader-style tracks.json sitting at the work
    root. Returns the parsed dict on success, None on missing / corrupt file.
    """
    path = os.path.join(work_root, "tracks.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:  # noqa: BLE001 - any parse / IO failure is "no manifest"
        logger.warning("Failed to parse tracks.json at %s: %s", path, exc)
        return None


def count_audio_tracks(work_root: str) -> int:
    """How many audio files inside this work root (any depth)."""
    total = 0
    for _, _, files in os.walk(work_root):
        total += sum(1 for f in files if os.path.splitext(f)[1].lower() in AUDIO_EXTENSIONS)
    return total


def get_work_cover_path(work_root: str) -> Optional[str]:
    """First image directly inside the work root, used as the audio_work thumbnail source."""
    try:
        for entry in sorted(os.listdir(work_root)):
            ext = os.path.splitext(entry)[1].lower()
            if ext in IMAGE_EXTENSIONS:
                return os.path.join(work_root, entry)
    except OSError:
        pass
    return None


def make_work_thumbnail(cover_path: str, thumb_path: str) -> bool:
    """Copy/resize an existing cover file into the thumbnail cache."""
    try:
        with Image.open(cover_path) as raw_img:
            img = raw_img.convert("RGB") if raw_img.mode in ("RGBA", "P") else raw_img
            img.thumbnail((400, 600))
            img.save(thumb_path, "JPEG")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("Error generating work thumbnail: %s", exc)
        return False
