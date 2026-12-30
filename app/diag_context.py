"""In-session diagnosis context (not persisted to disk autofill).

Holds optional pre-diagnosis answers and user-entered destinations for the
current VPN troubleshooting session only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlparse


# slow symptom scope: connect_slow | internet_slow | internal_slow | unknown | ""
SLOW_SCOPE_CONNECT = "connect_slow"
SLOW_SCOPE_INTERNET = "internet_slow"
SLOW_SCOPE_INTERNAL = "internal_slow"
SLOW_SCOPE_UNKNOWN = "unknown"

_SLOW_SCOPE_CHECK_SETS: dict[str, frozenset[str]] = {
    SLOW_SCOPE_CONNECT: frozenset(
        {
            "vpn_tunnel_state",
            "vpn_adapter",
            "proxy_settings",
            "routing_default",
            "slow_scope_note",
        }
    ),
    SLOW_SCOPE_INTERNET: frozenset(
        {
            "vpn_tunnel_state",
            "vpn_adapter",
            "latency_dns",
            "latency_https",
            "proxy_settings",
            "routing_default",
            "slow_scope_note",
        }
    ),
    SLOW_SCOPE_INTERNAL: frozenset(
        {
            "vpn_tunnel_state",
            "vpn_adapter",
            "latency_user_target",
            "proxy_settings",
            "routing_default",
            "slow_scope_note",
        }
    ),
    SLOW_SCOPE_UNKNOWN: frozenset(
        {
            "vpn_tunnel_state",
            "vpn_adapter",
            "latency_dns",
            "latency_https",
            "latency_user_target",
            "proxy_settings",
            "routing_default",
            "slow_scope_note",
        }
    ),
}


@dataclass
class DiagContext:
    """Mutable session bag cleared on explicit new diagnosis."""

    # connected | disconnected | unknown | "" (not asked / not answered)
    vpn_link_answer: str = ""
    # browser | client | both | ""
    access_path: str = ""
    # Raw user-entered internal target (FQDN / IP / URL)
    internal_target: str = ""
    internal_target_unknown: bool = False
    # Parsed fields for dest tests
    internal_host: str = ""
    internal_port: int = 443
    internal_do_https: bool = True
    # slow symptom scope (see SLOW_SCOPE_*)
    slow_scope: str = ""


_CTX = DiagContext()


def get_diag_context() -> DiagContext:
    return _CTX


def clear_diag_context() -> None:
    global _CTX
    _CTX = DiagContext()


def set_vpn_link_answer(value: str) -> None:
    v = (value or "").strip().lower()
    if v in ("connected", "disconnected", "unknown", ""):
        _CTX.vpn_link_answer = v


def set_access_path(value: str) -> None:
    v = (value or "").strip().lower()
    if v in ("browser", "client", "both", ""):
        _CTX.access_path = v


def set_slow_scope(value: str) -> None:
    v = (value or "").strip().lower()
    allowed = {
        SLOW_SCOPE_CONNECT,
        SLOW_SCOPE_INTERNET,
        SLOW_SCOPE_INTERNAL,
        SLOW_SCOPE_UNKNOWN,
        "",
    }
    if v in allowed:
        _CTX.slow_scope = v


def filter_symptom_check_ids(symptom_id: str, check_ids: list[str] | tuple[str, ...]) -> list[str]:
    """Narrow check list by session context (e.g. slow symptom scope)."""
    ordered = list(check_ids)
    if symptom_id != "slow":
        return ordered
    scope = (_CTX.slow_scope or SLOW_SCOPE_UNKNOWN).strip().lower()
    allowed = _SLOW_SCOPE_CHECK_SETS.get(scope) or _SLOW_SCOPE_CHECK_SETS[SLOW_SCOPE_UNKNOWN]
    filtered = [cid for cid in ordered if cid in allowed]
    # Keep the internal latency check when no host was entered so it is recorded
    # as not checked instead of disappearing from the result.
    return filtered or ordered


def parse_user_destination(raw: str) -> tuple[str, int, bool, str]:
    """Parse FQDN / IP / URL into (host, port, do_https, error).

    Empty raw → ("", 443, True, "").
    """
    text = (raw or "").strip()
    if not text:
        return "", 443, True, ""

    do_https = True
    port = 443
    host = text

    if "://" in text:
        try:
            parsed = urlparse(text if "://" in text else f"https://{text}")
        except Exception:  # noqa: BLE001
            return "", 443, True, "주소 형식을 확인할 수 없습니다."
        scheme = (parsed.scheme or "https").lower()
        do_https = scheme != "http"
        host = parsed.hostname or ""
        try:
            parsed_port = parsed.port
        except ValueError:
            return "", 443, True, "포트 번호는 1부터 65535 사이여야 합니다."
        if parsed_port:
            port = int(parsed_port)
        elif scheme == "http":
            port = 80
        else:
            port = 443
        if not host:
            return "", 443, True, "호스트를 확인할 수 없습니다."
        return host, port, do_https, ""

    # host:port (avoid treating IPv6 as host:port — require single colon)
    if text.count(":") == 1 and not text.startswith("["):
        h, p = text.split(":", 1)
        host = h.strip()
        try:
            port = int(p.strip())
        except ValueError:
            return "", 443, True, "포트 번호가 올바르지 않습니다."
        do_https = port == 443
        return host, port, do_https, ""

    # [ipv6]:port
    if text.startswith("[") and "]:" in text:
        bracket, p = text.rsplit("]:", 1)
        host = bracket[1:].strip()
        try:
            port = int(p.strip())
        except ValueError:
            return "", 443, True, "포트 번호가 올바르지 않습니다."
        do_https = port == 443
        return host, port, do_https, ""

    return host.strip("[]"), port, do_https, ""


def set_internal_target(raw: str, *, unknown: bool = False) -> str:
    """Store internal target. Returns error message or empty string."""
    _CTX.internal_target_unknown = bool(unknown)
    if unknown:
        _CTX.internal_target = ""
        _CTX.internal_host = ""
        _CTX.internal_port = 443
        _CTX.internal_do_https = True
        return ""
    text = (raw or "").strip()
    _CTX.internal_target = text
    if not text:
        _CTX.internal_host = ""
        _CTX.internal_port = 443
        _CTX.internal_do_https = True
        return ""
    try:
        host, port, do_https, err = parse_user_destination(text)
    except ValueError:
        _CTX.internal_host = ""
        return "포트 번호는 1부터 65535 사이여야 합니다."
    if err:
        _CTX.internal_host = ""
        return err
    from app.dest_test import validate_destination_input

    ok, msg = validate_destination_input(host, port)
    if not ok:
        return msg
    _CTX.internal_host = host
    _CTX.internal_port = port
    _CTX.internal_do_https = do_https
    return ""
