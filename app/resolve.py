"""Resolve VPN FQDN and site settings from user info + config."""

from __future__ import annotations

from app.config import load_config
from app.user_info import get_user_info


def normalize_host(value: str) -> str:
    v = (value or "").strip()
    if not v:
        return ""
    for prefix in ("https://", "http://"):
        if v.lower().startswith(prefix):
            v = v[len(prefix) :]
    v = v.split("/")[0].strip()
    if "@" in v:
        v = v.rsplit("@", 1)[-1]
    if v.startswith("["):
        end = v.find("]")
        if end != -1:
            return v[: end + 1]
        return v
    if v.count(":") == 1:
        host, port = v.rsplit(":", 1)
        if port.isdigit():
            return host
    return v


def split_host_port(value: str, default_port: int = 443) -> tuple[str, int]:
    """Separate a host from an optional port without changing the host name."""
    raw = (value or "").strip()
    for prefix in ("https://", "http://"):
        if raw.lower().startswith(prefix):
            raw = raw[len(prefix) :]
    raw = raw.split("/")[0].strip()
    if "@" in raw:
        raw = raw.rsplit("@", 1)[-1]
    port = default_port
    if raw.startswith("["):
        end = raw.find("]")
        if end != -1:
            host = raw[: end + 1]
            rest = raw[end + 1 :]
            if rest.startswith(":") and rest[1:].isdigit():
                port = int(rest[1:])
            return host, port
    if raw.count(":") == 1:
        host, maybe_port = raw.rsplit(":", 1)
        if maybe_port.isdigit():
            return host, int(maybe_port)
    return raw, port


def resolve_vpn_fqdn() -> tuple[str, str]:
    """Return (fqdn, source) where source is 'user_info' | 'config' | ''.

    Stale disk user_info is ignored until the user confirms a case in this session
    (wizard save), so tools do not silently reuse a previous incident VPN target.
    """
    from app.user_info import is_session_case_confirmed

    if is_session_case_confirmed():
        info = get_user_info()
        host = normalize_host(info.vpn_domain)
        if host:
            return host, "user_info"
    cfg = load_config()
    host = normalize_host(cfg.vpn_fqdn)
    if host:
        return host, "config"
    return "", ""


def resolve_internal_hosts() -> list[str]:
    return list(load_config().internal_test_hosts or [])
