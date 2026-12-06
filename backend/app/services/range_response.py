import mimetypes
import os
import re
import stat
import urllib.parse

from fastapi import Request
from fastapi.responses import Response, StreamingResponse

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$", re.IGNORECASE)
_CHUNK_SIZE = 1024 * 1024


def media_accel_prefix() -> str:
    """Return configured Nginx internal redirect prefix for media files, or empty."""
    return os.getenv("HE_MEDIA_ACCEL_PREFIX", "").strip().rstrip("/")


def media_accel_root() -> str:
    """Return configured root directory mapped to HE_MEDIA_ACCEL_PREFIX."""
    return os.getenv("HE_MEDIA_ACCEL_ROOT", "").strip()


def should_accel_media(headers) -> bool:
    """True when Nginx media X-Accel-Redirect is configured and the request came via Nginx."""
    if not media_accel_prefix() or not media_accel_root():
        return False
    if hasattr(headers, "get"):
        return headers.get("x-he-accel-media") == "1"
    for key, value in headers:
        if key.lower() == b"x-he-accel-media":
            return value == b"1"
    return False


def _is_world_readable_within_root(real_file: str, root_dir: str) -> bool:
    """Check non-root Nginx worker can traverse every parent dir and read the target file.

    Never mutates permissions on user media files; if any ancestor lacks o+x or the file
    lacks o+r, caller transparently falls back to direct FileResponse / StreamingResponse.
    """
    if os.name == "nt":
        return True
    try:
        if not (os.stat(real_file).st_mode & stat.S_IROTH):
            return False
        cur = os.path.dirname(real_file)
        while True:
            if not (os.stat(cur).st_mode & stat.S_IXOTH):
                return False
            if cur == root_dir:
                return True
            parent = os.path.dirname(cur)
            if parent == cur:
                return False
            cur = parent
    except OSError:
        return False


def accel_media_response(
    request: Request,
    file_path: str,
    *,
    cache_control: str = "private, max-age=86400",
    media_type: str | None = None,
) -> Response | None:
    """Return an X-Accel-Redirect response when safe for Nginx sendfile, else None."""
    if not should_accel_media(request.headers):
        return None
    prefix = media_accel_prefix()
    raw_root = media_accel_root()
    if not prefix or not raw_root:
        return None
    root_dir = os.path.realpath(raw_root)
    real_file = os.path.realpath(file_path)
    try:
        if os.path.commonpath([root_dir, real_file]) != root_dir or not os.path.isfile(real_file):
            return None
    except ValueError:
        return None
    if not _is_world_readable_within_root(real_file, root_dir):
        return None
    rel_path = os.path.relpath(real_file, root_dir).replace(os.sep, "/")
    encoded_rel = urllib.parse.quote(rel_path, safe="/")
    guessed = media_type or mimetypes.guess_type(real_file)[0] or "application/octet-stream"
    return Response(
        status_code=200,
        media_type=guessed,
        headers={
            "X-Accel-Redirect": f"{prefix}/{encoded_rel}",
            "Cache-Control": cache_control,
            "Accept-Ranges": "bytes",
        },
    )


def _parse_single_range(range_header: str, file_size: int) -> tuple[int, int] | None:
    """Parse one RFC 7233 byte range; return ``None`` when unsatisfiable.

    Multipart ranges are intentionally unsupported because the media clients use
    one range at a time. They receive 416 rather than a malformed partial body.
    """
    match = _RANGE_RE.fullmatch(range_header.strip())
    if not match or file_size <= 0:
        return None

    start_text, end_text = match.groups()
    if not start_text and not end_text:
        return None

    if not start_text:
        suffix_length = int(end_text)
        if suffix_length <= 0:
            return None
        start = max(0, file_size - suffix_length)
        return start, file_size - 1

    start = int(start_text)
    if start >= file_size:
        return None

    if not end_text:
        return start, file_size - 1

    end = int(end_text)
    if end < start:
        return None
    return start, min(end, file_size - 1)


def _file_iterator(file_path: str, start: int, content_length: int):
    with open(file_path, "rb") as file:
        file.seek(start)
        remaining = content_length
        while remaining > 0:
            chunk = file.read(min(_CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def get_ranged_file_response(request: Request, file_path: str):
    file_size = os.stat(file_path).st_size
    range_header = request.headers.get("range")
    media_type = mimetypes.guess_type(file_path)[0] or "application/octet-stream"
    base_headers = {
        "Accept-Ranges": "bytes",
        "Content-Type": media_type,
        "Cache-Control": "private, max-age=86400",
    }

    if not range_header:
        headers = {**base_headers, "Content-Length": str(file_size)}
        return StreamingResponse(
            _file_iterator(file_path, 0, file_size),
            headers=headers,
            media_type=media_type,
        )

    byte_range = _parse_single_range(range_header, file_size)
    if byte_range is None:
        return Response(
            status_code=416,
            headers={
                **base_headers,
                "Content-Length": "0",
                "Content-Range": f"bytes */{file_size}",
            },
            media_type=media_type,
        )

    start, end = byte_range
    content_length = end - start + 1
    headers = {
        **base_headers,
        "Content-Length": str(content_length),
        "Content-Range": f"bytes {start}-{end}/{file_size}",
    }
    return StreamingResponse(
        _file_iterator(file_path, start, content_length),
        status_code=206,
        headers=headers,
        media_type=media_type,
    )
