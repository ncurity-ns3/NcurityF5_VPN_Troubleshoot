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
        info = self.redacted()
        lines = [
            "===== 사용자 입력 정보 =====",
            f"사용자 ID / 사번 : {info.user_id or '(미입력)'}",
            f"이슈 발생 시각   : {ISSUE_TIME_UNKNOWN if self.is_issue_time_unknown() else (info.issue_time or '(미입력)')}",
            f"VPN 접속 도메인  : {info.vpn_domain or '(미입력)'}",
            f"네트워크 환경    : {info.network_env or '(미입력)'}",
            f"발생 증상        : {info.symptom or '(미입력)'}",
            f"오류 메시지      : {info.error_text or '(미입력)'}",
            "",
        ]
        return "\n".join(lines)

    def redacted(self) -> UserCaseInfo:
        """Copy with every typed field masked. Use this for anything that is shared."""
        return UserCaseInfo(
            **{
                name: redact_user_input(value) if isinstance(value, str) else value
                for name, value in asdict(self).items()
            }
        )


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


# Key names whose value is a secret: otp, session_id, auth-token, MRHSession, ...
_SECRET_KEY = (
    r"(?:[A-Za-z0-9]{1,32}[_-]){0,4}"
    r"(?:password|passwd|pwd|passcode|otp|(?:access|refresh|id|auth|bearer)?token|secret|"
    r"(?:last)?(?:mrh_?)?session|saml(?:response|request|assertion)|cookie)"
    r"(?:[_-]?(?:id|key|value|code))?"
)
_SECRET_WORD_KO = (
    r"일회용\s?비밀번호|비밀번호|패스워드|인증\s?번호|인증\s?토큰|세션\s?(?:ID|값|키)|토큰|세션|OTP"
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
        r"(?i)\b([a-z][a-z0-9+.-]{0,30}://)([^/\s:@]+):([^/\s@]+)@",
        r"\1\2:(숨김)@",
        raw,
    )
    raw = re.sub(
        r"(?i)Authorization\s*:?\s*(Bearer|Basic|Digest|Negotiate)\s+\S+",
        lambda m: f"Authorization: {m.group(1)} (숨김)",
        raw,
    )
    # JSON members, including numeric values and JSON stored inside a string.
    raw = re.sub(
        rf'(?i)("{_SECRET_KEY}"\s*:\s*)(?:"(?:\\.|[^"\\])*"|-?\d[\d.]*)',
        r'\1"(숨김)"',
        raw,
    )
    raw = re.sub(
        rf'(?i)(\\{{1,8}}"{_SECRET_KEY}\\{{1,8}}"\s*:\s*)(?:(\\{{1,8}}").*?\\{{1,8}}"|-?\d[\d.]*)',
        lambda m: f"{m.group(1)}{m.group(2) or ''}(숨김){m.group(2) or ''}",
        raw,
    )
    raw = re.sub(
        rf"(?i)(&quot;{_SECRET_KEY}&quot;\s*:\s*)(?:&quot;.*?&quot;|-?\d[\d.]*)",
        r"\1&quot;(숨김)&quot;",
        raw,
    )
    # XML or HTML elements and quoted attributes or assignments.
    raw = re.sub(
        rf"(?i)(<({_SECRET_KEY})(?:\s[^<>]*)?>)[^<]+(</\2\s*>)",
        r"\1(숨김)\3",
        raw,
    )
    raw = re.sub(
        rf"""(?i)(?<![\w-])({_SECRET_KEY}\s*[=:]\s*)("[^"\r\n]*"|'[^'\r\n]*'|&quot;.*?&quot;)""",
        r"\1(숨김)",
        raw,
    )
    raw = re.sub(
        r"(?i)\b((?:MRHSession|LastMRH_Session|F5_ST|TIN)\s*=\s*)([^\s;&\"']+)",
        r"\1(숨김)",
        raw,
    )
    raw = re.sub(
        r"(?i)(Cookie\s*:)(?!\s*\(숨김\))\s*([^\r\n]+)",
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
        rf"(?i)(?<![\w-])({_SECRET_KEY}|(?:{key_alt})\b)\s*[=:]\s*(?!\(숨김\))([^\s&;\"'<>]+)",
        r"\1=(숨김)",
        raw,
    )
    raw = re.sub(
        rf"(?i)({_SECRET_WORD_KO})\s*[:=]\s*(?!\(숨김\))[^\s<>]+",
        r"\1=(숨김)",
        raw,
    )
    raw = re.sub(r"(?i)\bBearer\s+(?!\(숨김\))[A-Za-z0-9._~+/=-]{8,}", "Bearer (숨김)", raw)
    # "OTP 123456" or "비밀번호는 abc123!": no separator, so the value must look
    # like a secret. Plain words such as "password expired" are kept.
    raw = re.sub(
        rf"(?i)(?<![\w-])((?:password|passwd|pwd|otp|{_SECRET_WORD_KO})(?:는|은|가|이|를|을)?\s+)"
        r"(?=[!-~]*[0-9!@#$%^*])[^\s<>()=:&;\"',]{4,}",
        r"\1(숨김)",
        raw,
    )
    return raw


def redact_user_input(text: str) -> str:
    """Mask one value typed by the user.

    A typed value is not a document, so everything up to the next space belongs
    to the secret. This keeps the rest of values such as a&b;c from remaining.
    """
    import re

    raw = text or ""
    if not raw:
        return ""
    raw = re.sub(
        rf"""(?i)(?<![\w-])({_SECRET_KEY}|{_SECRET_WORD_KO})(?:는|은)?\s*[=:]\s*("[^"\r\n]*"|'[^'\r\n]*'|\S+)""",
        r"\1=(숨김)",
        raw,
    )
    return redact_sensitive_text(raw)


def redact_json_value(value: object, key: str = "") -> object:
    """Mask every string in parsed JSON without changing its structure."""
    import re

    if isinstance(value, dict):
        return {k: redact_json_value(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_json_value(v, key) for v in value]
    if (
        key
        and value not in (None, "")
        and not isinstance(value, bool)
        and re.fullmatch(rf"(?i){_SECRET_KEY}", key)
    ):
        return "(숨김)"
    if isinstance(value, str):
        return redact_sensitive_text(value)
    return value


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
    status = "완료" if info.is_complete() else "미완료 (" + "; ".join(info.validation_errors()) + ")"
    lines = [info.to_text().rstrip("\n"), f"필수 항목 검증   : {status}", ""]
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
