import os
import threading
import time

from fastapi import Request


LOGIN_FAILURES: dict[str, list[float]] = {}
_THROTTLE_LOCK = threading.Lock()
MAX_THROTTLE_KEYS = max(256, int(os.getenv("HE_LOGIN_MAX_KEYS", "4096")))
LOGIN_FAILURE_WINDOW_SECONDS = int(os.getenv("HE_LOGIN_FAILURE_WINDOW_SECONDS", "300"))
LOGIN_MAX_FAILURES = int(os.getenv("HE_LOGIN_MAX_FAILURES", "5"))
LOGIN_MAX_FAILURES_PER_USER = int(os.getenv("HE_LOGIN_MAX_FAILURES_PER_USER", "15"))
LOGIN_MAX_FAILURES_PER_IP = int(os.getenv("HE_LOGIN_MAX_FAILURES_PER_IP", "30"))
# Only honour X-Forwarded-For when explicitly told to by a trusted reverse proxy.
_TRUST_FORWARDED_FOR = os.getenv("HE_TRUST_FORWARDED_FOR", "").lower() in {"1", "true", "yes", "on"}


def _client_ip(request: Request) -> str:
    if _TRUST_FORWARDED_FOR:
        raw_xff = request.headers.get("x-forwarded-for") or ""
        parts = [p.strip() for p in raw_xff.split(",") if p.strip()]
        if parts:
            # Rightmost entry is appended by the trusted reverse proxy.
            return parts[-1]
    return request.client.host if request.client else "unknown"


def _login_failure_key(request: Request, username: str) -> str:
    return f"{_client_ip(request)}:{username.strip().lower()}"


def _ip_failure_key(request: Request) -> str:
    return f"ip:{_client_ip(request)}"


def _sweep_if_needed(now: float) -> None:
    if len(LOGIN_FAILURES) < MAX_THROTTLE_KEYS:
        return
    expired = [
        k for k, vals in LOGIN_FAILURES.items()
        if not vals or now - vals[-1] > LOGIN_FAILURE_WINDOW_SECONDS
    ]
    for k in expired:
        LOGIN_FAILURES.pop(k, None)
    while len(LOGIN_FAILURES) >= MAX_THROTTLE_KEYS:
        oldest_key = next(iter(LOGIN_FAILURES))
        LOGIN_FAILURES.pop(oldest_key, None)


def _pruned_login_failures(key: str) -> list[float]:
    now = time.time()
    with _THROTTLE_LOCK:
        failures = [ts for ts in LOGIN_FAILURES.get(key, []) if now - ts <= LOGIN_FAILURE_WINDOW_SECONDS]
        if failures:
            LOGIN_FAILURES[key] = failures
        else:
            LOGIN_FAILURES.pop(key, None)
        return list(failures)


def _record_login_failure(key: str) -> None:
    now = time.time()
    with _THROTTLE_LOCK:
        failures = [ts for ts in LOGIN_FAILURES.get(key, []) if now - ts <= LOGIN_FAILURE_WINDOW_SECONDS]
        if key not in LOGIN_FAILURES:
            _sweep_if_needed(now)
        failures.append(now)
        LOGIN_FAILURES[key] = failures


def clear_login_failures(*keys: str) -> None:
    with _THROTTLE_LOCK:
        for key in keys:
            if key:
                LOGIN_FAILURES.pop(key, None)
