"""Bounded HTTP and SSE protocol for the local HE socket."""
import asyncio
import json
import re
from uuid import UUID
import httpx
from .store import canonical_json

JSON_LIMIT = 8 * 1024 * 1024
EVENT_LIMIT = 128 * 1024


class UpstreamError(Exception):
    def __init__(self, code, http_status=None):
        self.code = code
        self.http_status = http_status
        super().__init__(code)


def event_from_lines(lines):
    data = []
    event_id = None
    for line in lines:
        if line.startswith(b"data:"):
            data.append(line[5:].removeprefix(b" "))
        elif line.startswith(b"id:"):
            event_id = line[3:].strip()
    if not data:
        return None
    try:
        value = json.loads(b"\n".join(data).decode("utf-8"))
        seq = value["seq"]
        if (
            not isinstance(value, dict)
            or type(seq) is not int
            or seq < 0
            or (event_id is not None and event_id != str(seq).encode())
        ):
            raise ValueError
        return value
    except (ValueError, UnicodeError, KeyError, TypeError, RecursionError):
        raise UpstreamError("upstream_invalid_response") from None


async def iter_sse(chunks):
    """Check received bytes before buffering/parsing, including incomplete lines."""
    buffer = bytearray()
    lines = []
    event_bytes = 0
    first = True
    async for chunk in chunks:
        if not isinstance(chunk, bytes):
            raise UpstreamError("upstream_invalid_response")
        # Each received chunk is scanned before a growing event is allocated.
        start = 0
        while start < len(chunk):
            end = chunk.find(b"\n", start)
            end = len(chunk) if end < 0 else end + 1
            piece = chunk[start:end]
            if event_bytes + len(piece) > EVENT_LIMIT:
                raise UpstreamError("upstream_response_too_large")
            event_bytes += len(piece)
            buffer.extend(piece)
            start = end
            if not buffer.endswith(b"\n"):
                continue
            line = bytes(buffer[:-1]).removesuffix(b"\r")
            buffer.clear()
            if first:
                line = line.removeprefix(b"\xef\xbb\xbf")
                first = False
            if not line:
                value = event_from_lines(lines)
                lines = []
                event_bytes = 0
                if value is not None:
                    yield value
            elif not line.startswith(b":"):
                lines.append(line)
    if buffer:
        lines.append(bytes(buffer).removesuffix(b"\r"))
    if lines:
        value = event_from_lines(lines)
        if value is not None:
            yield value


class RunTransport:
    def __init__(self, socket):
        self.base_url = "http://harness"
        transport = httpx.AsyncHTTPTransport(uds=socket)
        self.http = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(10, read=15),
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            follow_redirects=False,
            trust_env=False,
        )
        self.stream_http = httpx.AsyncClient(
            transport=transport,
            timeout=httpx.Timeout(10, read=120),
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
            follow_redirects=False,
            trust_env=False,
        )

    def _url(self, profile, path):
        if profile.profile_name != "he-user-" + str(profile.user_id):
            raise UpstreamError("assistant_invalid_profile")
        return self.base_url + "/p/" + profile.profile_name + path

    @staticmethod
    def run_id(value):
        if not isinstance(value, str) or not re.fullmatch(r"run_[0-9a-f]{32}", value):
            raise UpstreamError("upstream_invalid_response")
        return value

    @staticmethod
    def session_id(value):
        try:
            if (
                not isinstance(value, str)
                or not value.startswith("he-")
                or "he-" + str(UUID(value[3:])) != value
            ):
                raise ValueError
        except ValueError:
            raise UpstreamError("upstream_invalid_response") from None
        return value

    async def _json(self, profile, method, path, *, body=None, headers=None):
        attempts = 2 if method == "GET" else 1
        for attempt in range(attempts):
            try:
                async with asyncio.timeout(15):
                    async with self.http.stream(
                        method,
                        self._url(profile, path),
                        headers={"Accept-Encoding": "identity", **(headers or {})},
                        content=(
                            canonical_json(body).encode() if body is not None else None
                        ),
                    ) as response:
                        status = response.status_code
                        if status == 429:
                            raise UpstreamError("upstream_busy", status)
                        if status >= 500:
                            raise UpstreamError("upstream_unavailable", status)
                        if status == 404:
                            raise UpstreamError("upstream_not_found", status)
                        if status == 409:
                            raise UpstreamError("upstream_conflict", status)
                        if status not in (200, 201, 202):
                            raise UpstreamError("upstream_rejected", status)
                        if response.headers.get("content-encoding", "identity") not in (
                            "",
                            "identity",
                        ):
                            raise UpstreamError("upstream_invalid_response")
                        raw = bytearray()
                        async for chunk in response.aiter_raw(16384):
                            if len(raw) + len(chunk) > JSON_LIMIT:
                                raise UpstreamError("upstream_response_too_large")
                            raw.extend(chunk)
                        try:
                            value = json.loads(raw)
                            if not isinstance(value, dict):
                                raise ValueError
                        except (ValueError, UnicodeError, RecursionError):
                            raise UpstreamError("upstream_invalid_response") from None
                        return value
            except (httpx.HTTPError, TimeoutError):
                if attempt + 1 >= attempts:
                    raise UpstreamError("upstream_unavailable") from None
            except UpstreamError as exc:
                if attempt + 1 >= attempts or exc.code not in (
                    "upstream_busy",
                    "upstream_unavailable",
                ):
                    raise
        raise UpstreamError("upstream_unavailable")

    async def get_run(self, profile, upstream_run_id):
        rid = self.run_id(upstream_run_id)
        value = await self._json(profile, "GET", "/v1/runs/" + rid)
        if value.get("run_id") != rid:
            raise UpstreamError("upstream_invalid_response")
        return value

    async def stop_run(self, profile, upstream_run_id):
        rid = self.run_id(upstream_run_id)
        value = await self._json(profile, "POST", "/v1/runs/" + rid + "/stop")
        if value.get("run_id") != rid or value.get("status") not in (
            "stopping",
            "completed",
            "failed",
            "cancelled",
            "interrupted",
        ):
            raise UpstreamError("upstream_invalid_response")
        return value

    async def aclose(self):
        await self.http.aclose()
        await self.stream_http.aclose()
