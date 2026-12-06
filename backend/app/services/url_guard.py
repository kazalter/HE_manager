"""Outbound HTTP/HTTPS URL validation to prevent SSRF and file:// scheme abuse."""
from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit


def _allow_private_outbound() -> bool:
    return os.getenv("HE_ALLOW_PRIVATE_OUTBOUND", "0").strip().lower() in {"1", "true", "yes", "on"}


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_http_scheme(url: str, *, label: str = "URL") -> str:
    """Ensure a URL uses http or https (blocking file://, ftp://, data:, etc.)."""
    cleaned = (url or "").strip()
    if not cleaned or "\r" in cleaned or "\n" in cleaned:
        raise ValueError(f"{label} 无效")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"{label} 必须使用 http 或 https 协议")
    if parsed.username or parsed.password:
        raise ValueError(f"{label} 不允许包含内嵌凭据")
    return cleaned


def validate_outbound_http_url(
    url: str,
    *,
    label: str = "URL",
    allow_private: bool | None = None,
    resolve_dns: bool = True,
) -> str:
    """Validate an outbound HTTP(S) URL against SSRF to loopback/private hosts."""
    cleaned = validate_http_scheme(url, label=label)
    if allow_private is None:
        allow_private = _allow_private_outbound()
    if allow_private:
        return cleaned

    parsed = urlsplit(cleaned)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError(f"{label} 不能指向本机或内网地址")

    # Direct IP literal check (works even when offline / in unit tests without DNS).
    try:
        ip_literal = ipaddress.ip_address(host)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if _is_forbidden_ip(ip_literal):
            raise ValueError(f"{label} 不能指向本机或私有网络 IP")
        return cleaned

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme.lower() == "https" else 80), type=socket.SOCK_STREAM)
        except OSError:
            # DNS resolution may fail offline or when outbound goes via proxy;
            # literal IP & localhost checks above still enforced.
            return cleaned
        for info in infos:
            addr = info[4][0]
            try:
                ip_obj = ipaddress.ip_address(addr)
            except ValueError:
                continue
            if _is_forbidden_ip(ip_obj):
                raise ValueError(f"{label} 解析到受限内网 IP，已拒绝访问")
    return cleaned
