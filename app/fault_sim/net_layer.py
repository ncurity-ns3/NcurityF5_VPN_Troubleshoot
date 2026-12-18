"""Fault-sim network layer — no real external/internal network I/O.

Drives DNS / TCP / TLS / HTTPS outcomes from EnvState and raises the same
exception types the real diagnose/dest_test paths handle.
"""

from __future__ import annotations

import io
import socket
import ssl
import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request

from app.fault_sim.state import EnvState

# One-shot latency injection for time.perf_counter (no real sleep for slow cases)
_armed_latency_sec: float = 0.0
_real_perf_counter = time.perf_counter
_orig_getaddrinfo = socket.getaddrinfo
_orig_create_connection = socket.create_connection


def arm_latency_ms(ms: float) -> None:
    global _armed_latency_sec
    _armed_latency_sec = max(0.0, float(ms)) / 1000.0


def mock_perf_counter() -> float:
    """time.perf_counter stand-in: applies armed latency once after mock I/O."""
    global _armed_latency_sec
    value = _real_perf_counter() + _armed_latency_sec
    _armed_latency_sec = 0.0
    return value


def host_kind(host: str) -> str:
    h = (host or "").lower().strip("[]")
    if any(tok in h for tok in ("microsoft", "google", "cloudflare", "office.com", "live.com")):
        return "public"
    if any(tok in h for tok in ("intranet", "internal", "portal")) or h.startswith(
        ("10.", "192.168.", "172.")
    ):
        return "internal"
    return "vpn"


@dataclass
class NetOutcome:
    dns_ok: bool = True
    tcp_mode: str = "ok"  # ok | refused | timeout | fail
    tls_ok: bool = True
    https_mode: str = "ok"  # ok | timeout | fail | tls_fail
    http_status: int = 200
    latency_dns_ms: float = 40.0
    latency_https_ms: float = 80.0


def outcome_for(st: EnvState | None, host: str) -> NetOutcome:
    kind = host_kind(host)
    out = NetOutcome()
    if st is None:
        # No scenario — block as hard fail (never hit real network)
        return NetOutcome(dns_ok=False, tcp_mode="fail", tls_ok=False, https_mode="fail")

    out.latency_dns_ms = st.latency_dns_ms
    out.latency_https_ms = st.latency_https_ms
    out.http_status = int(st.http_status or 200)

    if kind == "vpn":
        out.dns_ok = st.dns_vpn_ok
        out.tcp_mode = st.tcp_vpn_mode if not st.tcp_vpn_ok else "ok"
        if st.tcp_vpn_ok:
            out.tcp_mode = "ok"
        elif st.tcp_vpn_mode in ("refused", "timeout", "fail"):
            out.tcp_mode = st.tcp_vpn_mode
        else:
            out.tcp_mode = "fail"
        out.tls_ok = st.tls_vpn_ok
        if st.https_vpn_timeout:
            out.https_mode = "timeout"
        elif not st.https_vpn_ok:
            out.https_mode = "tls_fail" if not st.tls_vpn_ok else "fail"
        else:
            out.https_mode = "ok"
    elif kind == "public":
        out.dns_ok = st.dns_public_ok
        if st.tcp_public_ok:
            out.tcp_mode = "ok"
        else:
            out.tcp_mode = st.tcp_public_mode or "fail"
        out.tls_ok = st.tls_public_ok
        if st.https_public_timeout:
            out.https_mode = "timeout"
        elif not st.https_public_ok:
            out.https_mode = "tls_fail" if not st.tls_public_ok else "fail"
        else:
            out.https_mode = "ok"
    else:
        out.dns_ok = st.internal_dns_ok
        if st.internal_tcp_ok:
            out.tcp_mode = "ok"
        else:
            out.tcp_mode = st.internal_tcp_mode or "fail"
        out.tls_ok = st.internal_tls_ok
        if st.internal_https_timeout:
            out.https_mode = "timeout"
        elif not st.internal_https_ok:
            out.https_mode = "tls_fail" if not st.internal_tls_ok else "fail"
        else:
            out.https_mode = "ok"

    # Global overrides
    if st.force_tcp_timeout:
        out.tcp_mode = "timeout"
    if st.force_https_timeout:
        out.https_mode = "timeout"
    return out


class MockHTTPResponse(io.BytesIO):
    """Minimal urllib response for urlopen context manager usage."""

    def __init__(self, status: int = 200, body: bytes = b"ok", url: str = "") -> None:
        super().__init__(body)
        self.status = status
        self.code = status
        self.reason = "OK" if status < 400 else "Error"
        self.headers = {"Content-Type": "text/plain"}
        self.url = url
        self.msg = self.reason

    def getcode(self) -> int:
        return self.status

    def geturl(self) -> str:
        return self.url

    def info(self):
        return self.headers

    def __enter__(self) -> MockHTTPResponse:
        return self

    def __exit__(self, *args: object) -> bool:
        self.close()
        return False


def _request_url(req_or_url: Any) -> str:
    if isinstance(req_or_url, Request):
        return req_or_url.full_url
    if isinstance(req_or_url, str):
        return req_or_url
    return str(req_or_url)


def _host_from_url(url: str) -> str:
    # https://host:443/path
    u = url.strip()
    for prefix in ("https://", "http://"):
        if u.lower().startswith(prefix):
            u = u[len(prefix) :]
            break
    host = u.split("/", 1)[0]
    if host.startswith("[") and "]" in host:
        return host[1 : host.index("]")]
    if ":" in host and host.count(":") == 1:
        host = host.split(":", 1)[0]
    return host


def mock_urlopen(req, data=None, timeout=None, *, context=None, cafile=None, capath=None, cadefault=False, **kwargs):
    """Stand-in for urllib.request.urlopen — never opens a real socket."""
    from app.fault_sim.hooks import get_hook_bundle

    st = get_hook_bundle().get_state()
    url = _request_url(req)
    host = _host_from_url(url)
    out = outcome_for(st, host)

    method = "GET"
    if isinstance(req, Request):
        method = (req.get_method() or "GET").upper()

    if not out.dns_ok:
        raise URLError(socket.gaierror(11001, f"fault_sim DNS failed for {host}"))

    if out.tcp_mode == "timeout":
        raise TimeoutError(f"fault_sim TCP timeout connecting to {host}")
    if out.tcp_mode == "refused":
        raise URLError(ConnectionRefusedError(f"fault_sim TCP refused: {host}"))
    if out.tcp_mode != "ok":
        raise URLError(OSError(f"fault_sim TCP failed: {host}"))

    if out.https_mode == "timeout" or (isinstance(timeout, (int, float)) and timeout == 0):
        # Honor https timeout scenario (do not sleep)
        raise TimeoutError(f"fault_sim HTTPS timeout for {host}")
    if out.https_mode == "tls_fail" or (context is not None and not out.tls_ok):
        cause = (st.tls_cause if st is not None else "") or "verify_failed"
        ssl_exc = ssl.SSLError(f"fault_sim tls {cause} for {host}")
        if st is not None and st.tls_as_urlerror:
            raise URLError(ssl_exc)
        raise ssl_exc
    if out.https_mode == "fail":
        raise URLError(f"fault_sim HTTPS failed for {host}")

    # Controllable measured latency without long wall-clock waits
    arm_latency_ms(out.latency_https_ms if method in ("GET", "HEAD") else out.latency_dns_ms)

    status = out.http_status
    if status >= 400:
        fp = io.BytesIO(b"fault_sim error body")
        raise HTTPError(url, status, f"fault_sim HTTP {status}", hdrs=None, fp=fp)

    return MockHTTPResponse(status=status, body=b"fault_sim ok", url=url)


def mock_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    from app.fault_sim.hooks import get_hook_bundle

    st = get_hook_bundle().get_state()
    out = outcome_for(st, str(host))
    if not out.dns_ok:
        raise socket.gaierror(11001, f"fault_sim getaddrinfo failed for {host}")
    arm_latency_ms(out.latency_dns_ms)
    port_i = int(port) if port else 0
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port_i))]


def mock_create_connection(address, timeout=None, source_address=None):
    """TCP-only mock — not a full SSL transport. HTTPS must go through mock_urlopen."""
    from app.fault_sim.hooks import get_hook_bundle

    host, port = address[0], address[1]
    st = get_hook_bundle().get_state()
    out = outcome_for(st, str(host))
    if not out.dns_ok:
        raise socket.gaierror(11001, f"fault_sim DNS failed for {host}")
    if out.tcp_mode == "timeout":
        raise TimeoutError(f"fault_sim TCP timeout: {host}:{port}")
    if out.tcp_mode == "refused":
        raise ConnectionRefusedError(f"fault_sim TCP refused: {host}:{port}")
    if out.tcp_mode != "ok":
        raise OSError(f"fault_sim TCP failed: {host}:{port}")
    if st is not None and st.latency_tcp_ms > 0:
        arm_latency_ms(st.latency_tcp_ms)

    # TLS wrap_socket on this object is unsupported — raise clearly (no real network fallback)
    class _TcpOnlySock:
        def setsockopt(self, *args: object, **kwargs: object) -> None:
            return None

        def settimeout(self, *args: object, **kwargs: object) -> None:
            return None

        def getpeername(self):
            return ("10.0.0.1", int(port))

        def getsockname(self):
            return ("127.0.0.1", 0)

        def close(self) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> bool:
            self.close()
            return False

        def send(self, *args: object, **kwargs: object) -> int:
            raise NotImplementedError("fault_sim: use mock_urlopen for TLS/HTTPS — no raw socket I/O")

        def recv(self, *args: object, **kwargs: object) -> bytes:
            raise NotImplementedError("fault_sim: use mock_urlopen for TLS/HTTPS — no raw socket I/O")

    return _TcpOnlySock()


def mock_wrap_socket(self, sock, *args, **kwargs):
    """ssl.SSLContext.wrap_socket — never performs real handshake."""
    from app.fault_sim.hooks import get_hook_bundle

    server_hostname = kwargs.get("server_hostname") or ""
    st = get_hook_bundle().get_state()
    out = outcome_for(st, str(server_hostname) or "vpn")
    if not out.tls_ok or out.https_mode == "tls_fail":
        raise ssl.SSLCertVerificationError("fault_sim certificate verify failed")

    class _TlsSock:
        def version(self) -> str:
            return "TLSv1.3"

        def getpeercert(self, binary_form: bool = False):
            return {"subject": ((("commonName", server_hostname or "fault_sim"),),)}

        def close(self) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> bool:
            self.close()
            return False

    return _TlsSock()


def build_dest_test_result(
    host: str,
    port: int,
    *,
    do_https: bool = False,
    protocol: str | None = None,
    st: EnvState | None,
    log: Callable | None = None,
):
    from app.dest_test import DestTestResult, resolve_protocol

    proto = resolve_protocol(protocol=protocol, do_https=do_https, port=port)
    out = outcome_for(st, host)
    dns_ok = out.dns_ok
    tcp_ok = out.tcp_mode == "ok" and dns_ok
    tls_ok: bool | None = None
    https_ok: bool | None = None
    http_ok: bool | None = None
    http_status: int | None = None
    tls_detail = ""
    https_detail = ""
    http_detail = ""

    if proto == "https":
        if not tcp_ok:
            tls_ok = False
            tls_detail = "실행 안 함 (TCP 연결 실패)"
            https_ok = False
            https_detail = "실행 안 함 (TCP 연결 실패)"
        else:
            tls_ok = bool(out.tls_ok)
            cause = (st.tls_cause if st is not None else "") or "verify_failed"
            tls_detail = "fault_sim TLS ok" if tls_ok else f"fault_sim tls {cause}"
            if out.https_mode == "timeout":
                https_ok = False
                https_detail = "fault_sim HTTPS timeout"
            elif out.https_mode == "tls_fail":
                https_ok = False
                https_detail = "fault_sim TLS/HTTPS failed"
                tls_ok = False
            elif out.https_mode == "fail":
                https_ok = False
                https_detail = "fault_sim HTTPS failed"
            else:
                http_status = out.http_status
                # Mirror dest_test: HTTP 4xx/5xx still means network/TLS layer succeeded
                https_ok = True
                https_detail = f"HTTP {http_status} 응답 수신 (fault_sim)"
    elif proto == "http":
        if not tcp_ok:
            http_ok = False
            http_detail = "실행 안 함 (TCP 연결 실패)"
        elif out.https_mode in ("timeout", "fail"):
            http_ok = False
            http_detail = f"fault_sim HTTP {out.https_mode}"
        else:
            http_status = out.http_status
            http_ok = True
            http_detail = f"HTTP {http_status} 응답 수신 (fault_sim)"

    if log:
        log(f"[fault_sim] dest {host}:{port} proto={proto} dns={dns_ok} tcp={tcp_ok} tls={tls_ok} https={https_ok} http={http_ok}")

    return DestTestResult(
        host=host,
        port=port,
        dns_ok=dns_ok,
        dns_detail=f"fault_sim dns={'ok' if dns_ok else 'fail'}",
        tcp_ok=tcp_ok,
        tcp_detail=f"fault_sim tcp={out.tcp_mode}",
        dns_status="ok" if dns_ok else "failed",
        resolved_ips=["10.0.0.1"] if dns_ok else [],
        tls_ok=tls_ok,
        tls_detail=tls_detail,
        https_ok=https_ok,
        https_detail=https_detail,
        http_ok=http_ok,
        http_detail=http_detail,
        http_status=http_status,
        protocol=proto,
    )
