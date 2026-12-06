"""Per-type sampled fingerprints.

We never hash the whole content of a large file. For manga / image-set we sample three
pages; for video we sample three frames; for single images the file is small enough that
a full SHA-1 is fine.

All hashes are truncated to 16 hex characters (8 bytes) — collision risk negligible at
home-library scale, half the storage of a full SHA-1.
"""
from __future__ import annotations

import hashlib
import os
import zipfile
from dataclasses import dataclass
from typing import List, Optional

import cv2
from PIL import Image

from .. import models


HASH_LENGTH = 16  # truncated SHA-1 hex chars
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".avif"}
AUDIO_EXTS = {".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".wma"}
SAMPLE_BYTES = 64 * 1024


@dataclass
class FingerprintResult:
    media_type: str
    file_size: Optional[int] = None
    page_count: Optional[int] = None
    duration: Optional[int] = None
    width: Optional[int] = None
    height: Optional[int] = None
    hash_first: Optional[str] = None
    hash_middle: Optional[str] = None
    hash_last: Optional[str] = None
    source_path: Optional[str] = None
    source_mtime: Optional[int] = None


def _short_hash(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:HASH_LENGTH]


def _safe_size(path: str) -> Optional[int]:
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _safe_mtime(path: str) -> Optional[int]:
    try:
        return int(os.path.getmtime(path))
    except OSError:
        return None


def _is_image(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in IMAGE_EXTS


def _is_audio(name: str) -> bool:
    return os.path.splitext(name)[1].lower() in AUDIO_EXTS


def _sample_file_chunks(path: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    size = _safe_size(path)
    if not size:
        return None, None, None
    hashes: List[Optional[str]] = []
    try:
        with open(path, "rb") as fp:
            for position in (0, max(0, size // 2 - SAMPLE_BYTES // 2), max(0, size - SAMPLE_BYTES)):
                fp.seek(position)
                hashes.append(_short_hash(fp.read(SAMPLE_BYTES)))
    except OSError:
        return None, None, None
    return hashes[0], hashes[1], hashes[2]


def _sampled_file_hash(path: str) -> Optional[str]:
    hashes = [value for value in _sample_file_chunks(path) if value]
    return _short_hash("|".join(hashes).encode("ascii")) if hashes else None


def _pick_three(values: List) -> List:
    n = len(values)
    if n == 0:
        return []
    if n == 1:
        return [values[0], None, None]
    if n == 2:
        return [values[0], None, values[-1]]
    return [values[0], values[n // 2], values[-1]]


def _hash_file_chunks(path: str, chunk_size: int = SAMPLE_BYTES) -> Optional[str]:
    """Stream file bytes in fixed-size chunks to compute the truncated SHA-1."""
    hasher = hashlib.sha1()
    try:
        with open(path, "rb") as fp:
            while True:
                chunk = fp.read(chunk_size)
                if not chunk:
                    break
                hasher.update(chunk)
        return hasher.hexdigest()[:HASH_LENGTH]
    except OSError:
        return None


def fingerprint_image(path: str) -> FingerprintResult:
    size = _safe_size(path)
    width = height = None
    try:
        with Image.open(path) as img:
            width, height = img.size
    except Exception:
        pass

    file_hash = _hash_file_chunks(path)

    return FingerprintResult(
        media_type="image",
        file_size=size,
        width=width,
        height=height,
        hash_first=file_hash,
        source_path=path,
        source_mtime=_safe_mtime(path),
    )


def _hash_stream(fp, chunk_size: int = SAMPLE_BYTES) -> str:
    hasher = hashlib.sha1()
    while True:
        chunk = fp.read(chunk_size)
        if not chunk:
            break
        hasher.update(chunk)
    return hasher.hexdigest()[:HASH_LENGTH]


def _hash_zip_member(zf: zipfile.ZipFile, name: str) -> Optional[str]:
    try:
        with zf.open(name) as fp:
            return _hash_stream(fp)
    except (KeyError, zipfile.BadZipFile, OSError):
        return None


def fingerprint_manga_zip(path: str) -> FingerprintResult:
    size = _safe_size(path)
    page_count: Optional[int] = None
    h_first = h_middle = h_last = None
    try:
        with zipfile.ZipFile(path, "r") as zf:
            images = sorted(name for name in zf.namelist() if _is_image(name))
            page_count = len(images)
            picks = _pick_three(images)
            if picks:
                h_first = _hash_zip_member(zf, picks[0]) if picks[0] else None
                h_middle = _hash_zip_member(zf, picks[1]) if picks[1] else None
                h_last = _hash_zip_member(zf, picks[2]) if picks[2] else None
    except (zipfile.BadZipFile, OSError):
        pass

    return FingerprintResult(
        media_type="manga",
        file_size=size,
        page_count=page_count,
        hash_first=h_first,
        hash_middle=h_middle,
        hash_last=h_last,
        source_path=path,
        source_mtime=_safe_mtime(path),
    )


def fingerprint_manga_dir(path: str, media_size: Optional[int] = None) -> FingerprintResult:
    images: List[str] = []
    computed_size = 0
    for root, _, files in os.walk(path):
        for name in files:
            if _is_image(name):
                full_path = os.path.join(root, name)
                images.append(full_path)
                if media_size is None:
                    sz = _safe_size(full_path)
                    if sz:
                        computed_size += sz
    images.sort()
    page_count = len(images)

    h_first = h_middle = h_last = None
    picks = _pick_three(images)
    if picks:
        for idx, file_path in enumerate(picks):
            if not file_path:
                continue
            digest = _hash_file_chunks(file_path)
            if not digest:
                continue
            if idx == 0:
                h_first = digest
            elif idx == 1:
                h_middle = digest
            elif idx == 2:
                h_last = digest

    return FingerprintResult(
        media_type="manga",
        file_size=media_size if media_size is not None else computed_size,
        page_count=page_count,
        hash_first=h_first,
        hash_middle=h_middle,
        hash_last=h_last,
        source_path=path,
        source_mtime=_safe_mtime(path),
    )


def _hash_video_frame(cap: "cv2.VideoCapture", t_ms: float) -> Optional[str]:
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t_ms))
        success, frame = cap.read()
        if not success or frame is None:
            return None
        # Downscale for stability — same content shouldn't differ on minor codec quirks.
        h, w = frame.shape[:2]
        if w > 256:
            scale = 256 / w
            frame = cv2.resize(frame, (256, int(h * scale)))
        ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
        if not ok:
            return None
        return _short_hash(buf.tobytes())
    except Exception:
        return None


def fingerprint_video(path: str) -> FingerprintResult:
    size = _safe_size(path)
    duration = width = height = None
    h_first = h_middle = h_last = None

    cap = None
    try:
        cap = cv2.VideoCapture(path)
        if cap.isOpened():
            fps = cap.get(cv2.CAP_PROP_FPS)
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            if w > 0:
                width = w
            if h > 0:
                height = h
            duration_ms = 0.0
            if fps and fps > 0 and total_frames > 0:
                duration_ms = (total_frames / fps) * 1000.0
                duration = int(duration_ms / 1000)

            sample_points = []
            if duration_ms > 0:
                sample_points = [duration_ms * 0.05, duration_ms * 0.5, max(0.0, duration_ms - 1000)]
            else:
                sample_points = [0.0, 1000.0, 5000.0]

            h_first = _hash_video_frame(cap, sample_points[0])
            h_middle = _hash_video_frame(cap, sample_points[1])
            h_last = _hash_video_frame(cap, sample_points[2])
    except Exception:
        pass
    finally:
        if cap is not None:
            try:
                cap.release()
            except Exception:
                pass

    return FingerprintResult(
        media_type="video",
        file_size=size,
        duration=duration,
        width=width,
        height=height,
        hash_first=h_first,
        hash_middle=h_middle,
        hash_last=h_last,
        source_path=path,
        source_mtime=_safe_mtime(path),
    )


def fingerprint_audio_file(path: str) -> FingerprintResult:
    h_first, h_middle, h_last = _sample_file_chunks(path)
    return FingerprintResult(
        media_type="audio",
        file_size=_safe_size(path),
        hash_first=h_first,
        hash_middle=h_middle,
        hash_last=h_last,
        source_path=path,
        source_mtime=_safe_mtime(path),
    )


def fingerprint_audio_dir(path: str, media_size: Optional[int]) -> FingerprintResult:
    tracks: List[str] = []
    for root, _, files in os.walk(path):
        for name in files:
            if _is_audio(name):
                tracks.append(os.path.join(root, name))
    tracks.sort()
    picks = _pick_three(tracks)
    hashes = [_sampled_file_hash(value) if value else None for value in picks]
    while len(hashes) < 3:
        hashes.append(None)
    return FingerprintResult(
        media_type="audio",
        file_size=media_size,
        page_count=len(tracks),
        hash_first=hashes[0],
        hash_middle=hashes[1],
        hash_last=hashes[2],
        source_path=path,
        source_mtime=_safe_mtime(path),
    )


def fingerprint_for_media(media: "models.Media") -> Optional[FingerprintResult]:
    path = media.absolute_path
    if not path or not os.path.exists(path):
        return None
    if media.media_type == "image":
        return fingerprint_image(path)
    if media.media_type == "video":
        return fingerprint_video(path)
    if media.media_type == "manga":
        if media.extension == ".dir":
            return fingerprint_manga_dir(path, media.file_size)
        return fingerprint_manga_zip(path)
    if media.media_type == "audio":
        if os.path.isdir(path):
            return fingerprint_audio_dir(path, media.file_size)
        return fingerprint_audio_file(path)
    return None


def fingerprint_cache_is_fresh(record: "models.MediaFingerprint", media: "models.Media") -> bool:
    """True if the stored fingerprint can be reused without recomputation."""
    if not record:
        return False
    if record.source_path != media.absolute_path:
        return False
    current_size = media.file_size if os.path.isdir(media.absolute_path) else _safe_size(media.absolute_path)
    current_mtime = _safe_mtime(media.absolute_path)
    if current_size is None or current_mtime is None:
        return False
    if record.file_size != current_size:
        return False
    if record.source_mtime != current_mtime:
        return False
    return True
