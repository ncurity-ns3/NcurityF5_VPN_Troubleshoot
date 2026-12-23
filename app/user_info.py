"""User case information (stored under LOCALAPPDATA, shared across modules)."""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from app.paths import appdata_root

ISSUE_TIME_UNKNOWN = "발생 시각 모름"
ISSUE_TIME_UNKNOWN_LABEL = "정확한 시간을 모르겠어요"

_HOSTNAME_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")

_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y.%m.%d %H:%M:%S",
    "%Y.%m.%d %H:%M",
)


def validate_vpn_domain(raw: str) -> tuple[bool, str]:
    """Validate VPN domain (FQDN/hostname, optional :port) or IPv4/IPv6 address."""
    val = (raw or "").strip()
    if not val:
        return False, "VPN 접속 주소를 입력해 주세요."
    if any(ch.isspace() for ch in val) or "://" in val or "/" in val:
        return False, "주소만 입력해 주세요. 예: vpn.company.co.kr (앞에 https://를 붙이거나 뒤의 경로, 공백은 넣지 마세요.)"

    host = val
    # Handle [IPv6]:port or host:port
    if val.startswith("[") and "]" in val:
        end = val.find("]")
        host = val[1:end]
        rest = val[end + 1 :]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return False, "주소 뒤의 포트 번호를 확인해 주세요."
            p = int(rest[1:])
            if not (1 <= p <= 65535):
                return False, "포트 번호는 1부터 65535 사이의 숫자로 입력해 주세요."
    elif val.count(":") == 1:
        h_part, p_part = val.split(":", 1)
        if not p_part.isdigit():
            return False, "포트 번호는 숫자로 입력해 주세요."
        p = int(p_part)
        if not (1 <= p <= 65535):
            return False, "포트 번호는 1부터 65535 사이의 숫자로 입력해 주세요."
        host = h_part

    # Valid IPv4 or IPv6?
    try:
        ipaddress.ip_address(host)
        return True, ""
    except ValueError:
        pass

    # Valid FQDN (must contain at least one dot for VPN domain, e.g., vpn.company.co.kr)
    if len(host) > 253 or "." not in host:
        return False, "VPN 접속 주소를 확인해 주세요. 예: vpn.company.co.kr"
    labels = host.rstrip(".").split(".")
    if not labels or len(labels) < 2:
        return False, "VPN 접속 주소를 확인해 주세요. 예: vpn.company.co.kr"
    if not all(_HOSTNAME_LABEL_RE.match(lbl) for lbl in labels):
        return False, "VPN 접속 주소에 사용할 수 없는 문자가 있어요. 주소를 다시 확인해 주세요."
    if labels[-1].isdigit():
        return False, "VPN 접속 주소의 끝부분을 확인해 주세요. 예: vpn.company.co.kr"
    return True, ""


def validate_issue_time(raw: str) -> tuple[bool, str]:
    """Validate issue_time: either ISSUE_TIME_UNKNOWN or a valid YYYY-MM-DD HH:MM[:SS] string."""
    val = (raw or "").strip()
    if not val:
        return False, "문제 발생 일시를 선택하거나 '정확한 시간을 모르겠어요'를 선택해 주세요."
    if val in (ISSUE_TIME_UNKNOWN, ISSUE_TIME_UNKNOWN_LABEL):
        return True, ""
    for fmt in _DATETIME_FORMATS:
        try:
            datetime.strptime(val, fmt)
            return True, ""
        except ValueError:
            continue
    return False, "문제 발생 일시를 확인해 주세요. 예: 2026-04-12 14:30"


@dataclass
class UserCaseInfo:
    user_id: str = ""
    issue_time: str = ""
    vpn_domain: str = ""
    symptom: str = ""
    error_text: str = ""
    network_env: str = ""
    issue_time_unknown: bool = False

    def validation_errors(self) -> list[str]:
        errs: list[str] = []
        if not self.user_id.strip():
            errs.append("사용자 ID / 사번을 입력해 주세요.")
        if self.issue_time_unknown or self.issue_time.strip() == ISSUE_TIME_UNKNOWN:
            pass
        else:
            ok_t, msg_t = validate_issue_time(self.issue_time)
            if not ok_t:
                errs.append(msg_t)
        ok_d, msg_d = validate_vpn_domain(self.vpn_domain)
        if not ok_d:
            errs.append(msg_d)
        return errs

    def is_complete(self) -> bool:
        """True ONLY when required fields are present AND pass format validation."""
        return len(self.validation_errors()) == 0

    def is_issue_time_unknown(self) -> bool:
        return self.issue_time_unknown or self.issue_time.strip() == ISSUE_TIME_UNKNOWN

    def summary_line(self) -> str:
        parts = []
        if self.user_id:
            parts.append(f"ID: {self.user_id}")
        if self.vpn_domain:
            parts.append(f"VPN: {self.vpn_domain}")
        if self.is_issue_time_unknown():
            parts.append(f"시각: {ISSUE_TIME_UNKNOWN}")
        elif self.issue_time:
            parts.append(f"시각: {self.issue_time}")
        if self.network_env:
            parts.append(f"망: {self.network_env}")
        return " · ".join(parts) if parts else "입력되지 않음"

    def to_text(self) -> str:
        lines = [
            "===== 사용자 입력 정보 =====",
            f"사용자 ID / 사번 : {self.user_id or '(미입력)'}",
            f"이슈 발생 시각   : {ISSUE_TIME_UNKNOWN if self.is_issue_time_unknown() else (self.issue_time or '(미입력)')}",
            f"VPN 접속 도메인  : {self.vpn_domain or '(미입력)'}",
            f"네트워크 환경    : {self.network_env or '(미입력)'}",
            f"발생 증상        : {self.symptom or '(미입력)'}",
            f"오류 메시지      : {redact_sensitive_text(self.error_text or '') or '(미입력)'}",
            "",
        ]
        return "\n".join(lines)


def _json_path() -> Path:
    d = appdata_root()
    d.mkdir(parents=True, exist_ok=True)
    return d / "user_info.json"


def _txt_path() -> Path:
    d = appdata_root()
    d.mkdir(parents=True, exist_ok=True)
    return d / "user_info.txt"


_cached: UserCaseInfo | None = None
# True only after the user explicitly saves case info in this app session (wizard).
_session_case_confirmed: bool = False


def is_session_case_confirmed() -> bool:
    return _session_case_confirmed


def mark_session_case_confirmed() -> None:
    global _session_case_confirmed
    _session_case_confirmed = True


def clear_session_case_confirmed() -> None:
    """Forget in-session confirmation so stale VPN is not reused as the active target."""
    global _session_case_confirmed
    _session_case_confirmed = False


def get_user_info() -> UserCaseInfo:
    global _cached
    if _cached is not None:
        return _cached
    p = _json_path()
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            known_fields = set(UserCaseInfo.__dataclass_fields__.keys())
            filtered = {k: v for k, v in raw.items() if k in known_fields}
            info = UserCaseInfo(**filtered)
            info.error_text = redact_sensitive_text(info.error_text or "")
            if info.issue_time.strip() == ISSUE_TIME_UNKNOWN:
                info.issue_time_unknown = True
            _cached = info
            return _cached
        except Exception:  # noqa: BLE001
            pass
    _cached = UserCaseInfo()
    return _cached


_SENSITIVE_QUERY_KEYS = (
    "password",
    "passwd",
    "pwd",
    "otp",
    "pin",
    "token",
    "access_token",
    "refresh_token",
    "id_token",
    "secret",
    "session",
    "assertion",
    "saml",
    "samlresponse",
    "samlrequest",
    "relaystate",
    "code",
    "auth",
    "client_secret",
)


def redact_sensitive_text(text: str) -> str:
    """Hide passwords, OTP, tokens, SAML payloads, cookies, and secret URL parts."""
    import re
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    raw = text or ""
    if not raw:
        return ""

    def _mask_url(match: re.Match[str]) -> str:
        url = match.group(0)
        parts = urlsplit(url)
        query_items = []
        for key, value in parse_qsl(parts.query, keep_blank_values=True):
            if key.lower() in _SENSITIVE_QUERY_KEYS or any(
                token in key.lower() for token in ("token", "password", "secret", "saml", "session")
            ):
                query_items.append((key, "(숨김)"))
            else:
                # Drop diagnostic-irrelevant long opaque values
                if len(value) > 80:
                    query_items.append((key, "(생략)"))
                else:
                    query_items.append((key, value))
        netloc = parts.netloc
        if "@" in netloc:
            userinfo, hostpart = netloc.rsplit("@", 1)
            if ":" in userinfo:
                user, _password = userinfo.split(":", 1)
                userinfo = f"{user}:(숨김)"
            else:
                userinfo = "(숨김)"
            netloc = f"{userinfo}@{hostpart}"
        # Fragment often carries tokens — never keep it
        return urlunsplit((parts.scheme, netloc, parts.path, urlencode(query_items), ""))

    raw = re.sub(r"https?://[^\s<>\"']+", _mask_url, raw)
    raw = re.sub(
        r"(?i)\b([a-z][a-z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@",
        r"\1\2:(숨김)@",
        raw,
    )
    raw = re.sub(
        r"(?i)Authorization\s*:?\s*(Bearer|Basic|Digest|Negotiate)\s+\S+",
        lambda m: f"Authorization: {m.group(1)} (숨김)",
        raw,
    )
    raw = re.sub(
        r'(?i)("(?:password|passwd|pwd|otp|token|access_token|refresh_token|id_token|secret|'
        r'client_secret|session|mrhsession|cookie)"\s*:\s*)"(?:\\.|[^"\\])*"',
        r'\1"(숨김)"',
        raw,
    )
    raw = re.sub(
        r"(?i)\b((?:MRHSession|LastMRH_Session|F5_ST|TIN)\s*=\s*)([^\s;&\"']+)",
        r"\1(숨김)",
        raw,
    )
    raw = re.sub(
        r"(?i)(Cookie\s*:)\s*([^\r\n]+)",
        r"\1 (숨김)",
        raw,
    )
    raw = re.sub(
        r"(?i)(SAMLResponse|SAMLRequest|RelayState)\s*[=:]\s*([^\s&]+)",
        r"\1=(숨김)",
        raw,
    )
    key_alt = "|".join((*_SENSITIVE_QUERY_KEYS, "mrhsession", "cookie"))
    raw = re.sub(
        rf"(?i)\b({key_alt})\b\s*[=:]\s*([^\s&;\"']+)",
        r"\1=(숨김)",
        raw,
    )
    raw = re.sub(
        r"(?i)(비밀번호|패스워드|otp|일회용비밀번호|토큰|세션)\s*[:=]\s*\S+",
        r"\1=(숨김)",
        raw,
    )
    return raw


def redact_redirect_url(url: str) -> str:
    """Keep scheme/host/path; hide secret query values and drop fragment."""
    return redact_sensitive_text(url or "")


def save_user_info(info: UserCaseInfo) -> tuple[Path, Path]:
    global _cached
    if info.issue_time_unknown:
        info.issue_time = ISSUE_TIME_UNKNOWN
    elif info.issue_time.strip() == ISSUE_TIME_UNKNOWN:
        info.issue_time_unknown = True
    info.error_text = redact_sensitive_text(info.error_text or "")
    _cached = info
    jp = _json_path()
    tp = _txt_path()
    jp.write_text(json.dumps(asdict(info), ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "===== 사용자 입력 정보 =====",
        f"사용자 ID / 사번 : {info.user_id or '(미입력)'}",
        f"이슈 발생 시각   : {ISSUE_TIME_UNKNOWN if info.is_issue_time_unknown() else (info.issue_time or '(미입력)')}",
        f"VPN 접속 도메인  : {info.vpn_domain or '(미입력)'}",
        f"네트워크 환경    : {info.network_env or '(미입력)'}",
        f"발생 증상        : {info.symptom or '(미입력)'}",
        f"오류 메시지      : {info.error_text or '(미입력)'}",
        f"필수 항목 검증   : {'완료' if info.is_complete() else '미완료 (' + '; '.join(info.validation_errors()) + ')'}",
        "",
    ]
    tp.write_text("\n".join(lines), encoding="utf-8-sig")
    return jp, tp


def clear_user_info_cache() -> None:
    """Drop in-memory cache (tests / isolated runs)."""
    global _cached
    _cached = None


def set_selected_symptom_title(title: str) -> None:
    """Persist the chosen symptom title into the current case info."""
    info = get_user_info()
    info.symptom = (title or "").strip()
    save_user_info(info)
