"""Destination reachability tests (DNS / multi-IP TCP / strict TLS verify / HTTP status / proxy)."""

from __future__ import annotations

import ipaddress
import re
import socket
import ssl
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, getproxies, urlopen

from app.paths import troubleshoot_dir

LogFn = Callable[[str], None]

PRESETS = {
    "HTTPS": 443,
    "HTTP": 80,
    "RDP": 3389,
    "SMB": 445,
}

_HOST_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


@dataclass
class DestTestResult:
    host: str
    port: int
    dns_ok: bool
    dns_detail: str
    tcp_ok: bool
    tcp_detail: str
    # ok | failed | na (for direct IP input)
    dns_status: str = "ok"
    resolved_ips: list[str] = field(default_factory=list)
    tcp_per_ip: dict[str, str] = field(default_factory=dict)
    tls_ok: bool | None = None
    tls_detail: str = ""
    https_ok: bool | None = None
    https_detail: str = ""
    http_ok: bool | None = None
    http_detail: str = ""
    http_status: int | None = None
    # https | http | tcp
    protocol: str = "tcp"
    proxy_info: str = ""
    input_valid: bool = True
    notes: list[str] = field(default_factory=list)


# Same-destination reuse within one diagnosis / tool run
_DEST_CACHE: dict[tuple[str, int, str, bool], DestTestResult] = {}


def clear_destination_cache() -> None:
    _DEST_CACHE.clear()


def resolve_protocol(*, protocol: str | None = None, do_https: bool | None = None, port: int = 443) -> str:
    """Normalize protocol. Explicit protocol wins; do_https is legacy."""
    if protocol:
        p = protocol.strip().lower()
        if p in ("https", "http", "tcp"):
            return p
    if do_https is True:
        return "https"
    if do_https is False:
        return "tcp"
    if port == 443:
        return "https"
    if port == 80:
        return "http"
    return "tcp"


def is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def validate_destination_input(host: str, port: int) -> tuple[bool, str]:
    from app.user_info import redact_address

    h = (host or "").strip()
    if not h:
        return False, "호스트 또는 IP가 비어 있습니다."
    if any(ch.isspace() for ch in h) or "://" in h or "/" in h:
        return False, f"유효하지 않은 호스트 형식입니다: {redact_address(h)} (프로토콜/경로 없이 호스트명 또는 IP만 입력하세요)"
    try:
        p = int(port)
    except (TypeError, ValueError):
        return False, f"유효하지 않은 포트 번호입니다: {port}"
    if p < 1 or p > 65535:
        return False, f"포트 번호 범위를 벗어났습니다(1~65535): {p}"

    if is_ip_literal(h):
        return True, ""

    # Hostname validation (supports single-label internal hosts & FQDNs)
    if len(h) > 253:
        return False, "호스트명이 너무 깁니다(최대 253자)."
    labels = h.rstrip(".").split(".")
    if not labels or not all(_HOST_LABEL_RE.match(lbl) for lbl in labels):
        return False, f"유효하지 않은 호스트명입니다: {redact_address(h)}"
    return True, ""


def _detect_proxy_summary(host: str, protocol: str) -> str:
    try:
        proxies = getproxies()
    except Exception:  # noqa: BLE001
        proxies = {}
    scheme = "https" if protocol == "https" else "http"
    proxy_url = proxies.get(scheme) or proxies.get("all") or ""
    if proxy_url:
        from app.user_info import redact_sensitive_text

        return f"프록시 경유 가능 ({scheme}={redact_sensitive_text(proxy_url)})"
    return f"직접 연결 (시스템 {scheme.upper()} 프록시 미설정, 대상={host})"


def _format_url_host(host: str) -> str:
    bare = host.strip("[]")
    if ":" in bare:
        return f"[{bare}]"
    return bare


def _check_tls_certificate(target_ip: str, server_name: str, port: int, timeout: float = 8.0) -> tuple[bool, str]:
    """Strict TLS handshake + certificate validation (NEVER disables verification)."""
    ctx = ssl.create_default_context()
    # Explicitly ensure strict verification is active
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    try:
        with socket.create_connection((target_ip, port), timeout=timeout) as raw:
            with ctx.wrap_socket(raw, server_hostname=server_name) as tls_sock:
                ver = tls_sock.version() or "TLS"
                cert = tls_sock.getpeercert() or {}
                subj = dict(x[0] for x in cert.get("subject", ()))
                cn = subj.get("commonName", "")
                return True, f"검증 성공 ({ver}, CN={cn or '-'}, via {target_ip}:{port})"
    except ssl.SSLCertVerificationError as exc:
        return False, f"인증서 검증 실패 ({exc.verify_message or exc})"
    except ssl.SSLError as exc:
        return False, f"TLS 핸드셰이크 실패 ({exc})"
    except Exception as exc:  # noqa: BLE001
        return False, f"TLS 연결 실패 ({exc})"


class NoRedirect(HTTPRedirectHandler):
    """Report a redirect as the first response.

    The Location header is never read: it can hold internal addresses and login
    values, and a malformed one would hide the response code.
    """

    def http_error_302(self, req, fp, code, msg, headers):  # noqa: ANN001,N802
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _http_get(
    url: str,
    *,
    use_tls: bool,
    log: LogFn | None = None,
) -> tuple[bool, str, int | None, str]:
    """Return (ok, detail, status, kind) where kind is response|redirect|tls|connect|other.

    Redirects are not followed so an HTTP→HTTPS upgrade is reported as redirect,
    not as a TLS failure on the follow-up hop.
    """
    def _log(m: str) -> None:
        if log:
            log(m)

    from urllib.request import build_opener, HTTPSHandler

    from app.user_info import redact_sensitive_text

    headers = {"User-Agent": "F5-VPN-Troubleshoot/1.9"}
    try:
        req = Request(url, method="GET", headers=headers)
        if use_tls:
            ctx = ssl.create_default_context()
            opener = build_opener(NoRedirect, HTTPSHandler(context=ctx))
        else:
            opener = build_opener(NoRedirect)
        with opener.open(req, timeout=10) as resp:  # noqa: S310
            status = int(getattr(resp, "status", getattr(resp, "code", 200)))
            detail = f"HTTP {status} 응답 수신 ({url})"
            _log(f"  {'HTTPS' if use_tls else 'HTTP'} 응답: {detail}")
            return True, detail, status, "response"
    except HTTPError as exc:
        status = int(exc.code)
        kind = "redirect" if status in (301, 302, 303, 307, 308) else "response"
        label = "HTTPS" if use_tls else "HTTP"
        if status in (301, 302, 303, 307, 308):
            detail = f"HTTP {status} 이동 응답 수신 ({url}). 이동 응답만으로 서비스 이용 가능 여부는 확인하지 못했어요."
            _log(f"  {label} 응답: {detail}")
            return False, detail, status, kind
        if status >= 400:
            if status in (401, 403):
                meaning = "인증 요구 또는 접근 거부"
            elif status == 407:
                meaning = "프록시 인증 요구"
            elif status == 404:
                meaning = "요청한 경로를 찾지 못함"
            elif status >= 500:
                meaning = "서버 또는 중계 구간의 오류 응답"
            else:
                meaning = "요청이 처리되지 않은 응답"
            detail = f"HTTP {status} 응답 수신 ({url}) — {meaning}. 응답 수신만으로 서비스 이용이 가능하다고 볼 수 없어요."
            _log(f"  {label} 응답: {detail}")
            return False, detail, status, "http_error"
        detail = (
            f"HTTP {status} 응답 수신 ({url} — 네트워크"
            + ("·TLS" if use_tls else "")
            + " 통신 정상, 인증/경로/리다이렉트 응답)"
        )
        _log(f"  {label} 응답: {detail}")
        return True, detail, status, kind
    except URLError as exc:
        reason = getattr(exc, "reason", None)
        shown = redact_sensitive_text(str(reason))
        if isinstance(reason, ssl.SSLError):
            detail = f"TLS 예외 ({shown})"
            _log(f"  HTTPS 응답: {detail}")
            return False, detail, None, "tls"
        detail = f"연결 실패 ({shown})"
        _log(f"  {'HTTPS' if use_tls else 'HTTP'} 응답: {detail}")
        return False, detail, None, "connect"
    except Exception as exc:  # noqa: BLE001
        detail = f"실패 ({exc})"
        _log(f"  {'HTTPS' if use_tls else 'HTTP'} 응답: {detail}")
        return False, detail, None, "other"


def test_destination(
    host: str,
    port: int,
    *,
    protocol: str | None = None,
    do_https: bool | None = None,
    log: LogFn | None = None,
    use_cache: bool = True,
    include_http: bool = True,
) -> DestTestResult:
    def _log(m: str) -> None:
        if log:
            log(m)

    host = (host or "").strip()
    proto = resolve_protocol(protocol=protocol, do_https=do_https, port=port if isinstance(port, int) else 443)
    valid, err_msg = validate_destination_input(host, port)
    if not valid:
        _log(f"[오류] 입력 검증 실패: {err_msg}")
        return DestTestResult(
            host=host,
            port=port if isinstance(port, int) else 0,
            dns_ok=False,
            dns_detail=err_msg,
            dns_status="failed",
            tcp_ok=False,
            tcp_detail="실행 안 함 (입력 오류)",
            protocol=proto,
            input_valid=False,
            notes=[err_msg],
        )

    cache_key = (host.lower(), int(port), proto, include_http)
    if use_cache and cache_key in _DEST_CACHE:
        cached = _DEST_CACHE[cache_key]
        _log(f"목적지 통신 테스트(재사용): {host}:{port} [{proto}]")
        return cached

    label = {"https": " (HTTPS·TLS 검증)", "http": " (HTTP 응답)", "tcp": ""}.get(proto, "")
    _log(f"목적지 통신 테스트: {host}:{port}{label}")
    proxy_info = _detect_proxy_summary(host, proto)
    _log(f"  연결 경로: {proxy_info}")
    notes: list[str] = [
        "ICMP(Ping) 실패만으로 통신 장애를 확정하지 마세요. 방화벽에서 ICMP를 막을 수 있습니다."
    ]

    # 1. DNS (skip with 'na' when direct IP literal is provided)
    resolved: list[str] = []
    if is_ip_literal(host):
        bare_ip = host.strip("[]")
        dns_ok = True
        dns_status = "na"
        dns_detail = "해당 없음 (IP 직접 입력)"
        resolved = [bare_ip]
        _log(f"  DNS: {dns_detail}")
    else:
        dns_ok = False
        dns_status = "failed"
        dns_detail = ""
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            resolved = list(dict.fromkeys(i[4][0] for i in infos))
            dns_ok = True
            dns_status = "ok"
            dns_detail = f"성공 ({len(resolved)}개 IP) → {', '.join(resolved[:5])}"
            _log(f"  DNS: {dns_detail}")
        except Exception as exc:  # noqa: BLE001
            dns_detail = f"실패 ({exc})"
            _log(f"  DNS: {dns_detail}")
            notes.append("DNS 이름 해석 실패 — 내부/공인 DNS 및 도메인 입력을 확인하세요.")

    # 2. TCP across each resolved IP (up to 5)
    tcp_per_ip: dict[str, str] = {}
    succeeded_ips: list[str] = []
    failed_ips: list[str] = []
    targets = resolved[:5] if resolved else ([host] if dns_ok else [])
    for ip in targets:
        try:
            t0 = time.perf_counter()
            with socket.create_connection((ip, port), timeout=8) as sock:
                elapsed = (time.perf_counter() - t0) * 1000
                sock.close()
            tcp_per_ip[ip] = f"성공 ({elapsed:.0f} ms)"
            succeeded_ips.append(ip)
            _log(f"  TCP {ip}:{port} → 성공 ({elapsed:.0f} ms)")
        except Exception as exc:  # noqa: BLE001
            tcp_per_ip[ip] = f"실패 ({exc})"
            failed_ips.append(ip)
            _log(f"  TCP {ip}:{port} → 실패 ({exc})")

    tcp_ok = bool(succeeded_ips)
    if not targets:
        tcp_detail = "실행 안 함 (DNS 해석 실패)"
    elif succeeded_ips and not failed_ips:
        tcp_detail = f"성공 ({len(succeeded_ips)}/{len(targets)} IP: {', '.join(succeeded_ips)})"
    elif succeeded_ips and failed_ips:
        tcp_detail = (
            f"부분 성공 ({len(succeeded_ips)}/{len(targets)} IP — "
            f"성공: {', '.join(succeeded_ips)} / 실패: {', '.join(failed_ips)})"
        )
        notes.append("DNS가 반환한 복수 IP 중 일부만 TCP 연결에 성공했습니다.")
    else:
        tcp_detail = f"실패 (0/{len(targets)} IP — {next(iter(tcp_per_ip.values()), '연결 불가')})"
        if dns_ok:
            notes.append("TCP 연결 실패 — 라우팅·방화벽·서비스 포트를 확인하세요.")

    # 3. Application layer — HTTPS (TLS+response), HTTP (response only), or TCP-only
    tls_ok: bool | None = None
    tls_detail = ""
    https_ok: bool | None = None
    https_detail = ""
    http_ok: bool | None = None
    http_detail = ""
    http_status: int | None = None
    url_host = _format_url_host(host)

    if proto == "https":
        if tcp_ok:
            tls_target = succeeded_ips[0]
            tls_ok, tls_detail = _check_tls_certificate(tls_target, host.strip("[]"), port, timeout=8.0)
            _log(f"  TLS 인증서 검증: {tls_detail}")
            if not tls_ok:
                notes.append("TLS 인증서 검증 실패 — 인증서 체인·도메인 불일치·프록시 TLS 검사를 확인하세요.")
        else:
            tls_ok = False
            tls_detail = "실행 안 함 (TCP 연결 실패)"

        if include_http:
            url = f"https://{url_host}/" if port == 443 else f"https://{url_host}:{port}/"
            ok, detail, status, kind = _http_get(url, use_tls=True, log=log)
            https_ok = ok
            https_detail = detail
            http_status = status
            if kind == "tls":
                notes.append("HTTPS 응답 단계의 TLS 예외입니다. 일반 연결 실패와 구분합니다.")
            elif kind == "connect":
                notes.append("HTTPS 연결에 실패했습니다. TLS 예외와는 구분됩니다.")
            elif kind == "redirect":
                notes.append("리다이렉트 응답을 받았습니다. TLS 실패로 보지 않습니다.")
        else:
            https_detail = "실행 안 함 (인증서 검사만 수행)"
    elif proto == "http":
        # Never force TLS on HTTP — avoids SSL: WRONG_VERSION_NUMBER on plain :80
        url = f"http://{url_host}/" if port == 80 else f"http://{url_host}:{port}/"
        ok, detail, status, kind = _http_get(url, use_tls=False, log=log)
        http_ok = ok
        http_detail = detail
        http_status = status
        if kind == "tls":
            # Unexpected on http:// — treat as connect anomaly, not HTTPS force
            notes.append("HTTP 요청 중 TLS 관련 오류가 보였습니다. HTTPS 강제 검사가 아닙니다.")
        elif kind == "redirect":
            notes.append("HTTP 리다이렉트 응답입니다. TLS 실패와 구분합니다.")
        elif not ok:
            notes.append("HTTP 응답을 확인하지 못했습니다. TCP 성공과 별개입니다.")

    result = DestTestResult(
        host=host,
        port=port,
        dns_ok=dns_ok,
        dns_detail=dns_detail,
        dns_status=dns_status,
        resolved_ips=resolved,
        tcp_ok=tcp_ok,
        tcp_detail=tcp_detail,
        tcp_per_ip=tcp_per_ip,
        tls_ok=tls_ok,
        tls_detail=tls_detail,
        https_ok=https_ok,
        https_detail=https_detail,
        http_ok=http_ok,
        http_detail=http_detail,
        http_status=http_status,
        protocol=proto,
        proxy_info=proxy_info,
        input_valid=True,
        notes=notes,
    )
    if use_cache:
        _DEST_CACHE[cache_key] = result
    return result


def write_dest_report(result: DestTestResult, log: LogFn | None = None) -> Path:
    base = troubleshoot_dir() / "02_Network"
    base.mkdir(parents=True, exist_ok=True)
    safe_host = re.sub(r"[^A-Za-z0-9._-]+", "_", result.host) or "dest"
    path = base / f"dest_test_{safe_host}_{result.port}.txt"
    lines = [
        "===== 목적지 통신 테스트 =====",
        f"Host: {result.host}",
        f"Port: {result.port}",
        f"Proxy/Path: {result.proxy_info or '-'}",
        f"DNS ({result.dns_status}): {result.dns_detail}",
        f"TCP: {result.tcp_detail}",
    ]
    if result.tcp_per_ip:
        lines.append("TCP per IP:")
        for ip, detail in result.tcp_per_ip.items():
            lines.append(f"  - {ip}:{result.port} -> {detail}")
    lines.append(f"Protocol: {result.protocol}")
    if result.tls_ok is not None:
        lines.append(f"TLS Verify: {result.tls_detail}")
    if result.https_ok is not None:
        lines.append(f"HTTPS Response: {result.https_detail}")
    if result.http_ok is not None:
        lines.append(f"HTTP Response: {result.http_detail}")
    lines.append("")
    lines.append("Notes:")
    lines.extend(f"· {n}" for n in result.notes)
    from app.user_info import write_masked_text

    write_masked_text(path, "\n".join(lines))
    if log:
        log(f"저장: {path}")
    return path


# Session values set by UI before running action
_pending_host = ""
_pending_port = 443
_pending_protocol = "https"


def set_pending_destination(
    host: str,
    port: int,
    do_https: bool | None = None,
    *,
    protocol: str | None = None,
) -> None:
    global _pending_host, _pending_port, _pending_protocol
    _pending_host = host
    _pending_port = port
    _pending_protocol = resolve_protocol(protocol=protocol, do_https=do_https, port=port)


def run_pending_destination(log: LogFn) -> tuple[bool, str]:
    if not _pending_host.strip():
        log("목적지 호스트가 없습니다. 도구에서 대상을 입력해 주세요.")
        return False, "no host"
    clear_destination_cache()
    result = test_destination(
        _pending_host,
        _pending_port,
        protocol=_pending_protocol,
        log=log,
    )
    if not result.input_valid:
        return False, result.dns_detail
    path = write_dest_report(result, log)
    ok = result.dns_ok and result.tcp_ok
    if _pending_protocol == "https":
        ok = ok and (result.tls_ok is True) and (result.https_ok is True)
    elif _pending_protocol == "http":
        ok = ok and (result.http_ok is True)
    if _pending_protocol == "https" and result.https_detail:
        summary = result.https_detail
    elif _pending_protocol == "http" and result.http_detail:
        summary = result.http_detail
    else:
        summary = result.tcp_detail
    return ok, f"{path} ({summary})"
