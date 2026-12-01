"""Application exclusion rules and best-effort redaction of sensitive text.

Redaction is pattern based. It cannot find every secret: unfamiliar formats,
OCR misreadings and secrets with no recognisable context will get through.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from config.settings import ALWAYS_BLOCKED_PROCESSES, Settings

REDACTED = "[REDACTED]"


class Verdict(str, Enum):
    ALLOWED = "allowed"
    BLOCKED = "sensitive application"
    EXCLUDED = "excluded application"
    SENSITIVE_TITLE = "sensitive window title"
    NOT_ALLOWED = "application not on the allowlist"


def check_window(process_name: str, title: str, settings: Settings) -> Verdict:
    """Decide whether a window may be captured. Exclusions beat the allowlist."""
    process = process_name.strip().lower()
    if process in ALWAYS_BLOCKED_PROCESSES:
        return Verdict.BLOCKED
    if process in settings.excluded_apps:
        return Verdict.EXCLUDED
    if process not in settings.allowed_apps:
        return Verdict.NOT_ALLOWED
    lowered = title.lower()
    if any(keyword in lowered for keyword in settings.excluded_title_keywords):
        return Verdict.SENSITIVE_TITLE
    return Verdict.ALLOWED


# Each pattern's "secret" group (or the whole match) is replaced.
_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern)
    for pattern in (
        r"\bsk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_\-]{16,}",  # LLM API keys
        r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}",  # Stripe
        r"\bgh[pousr]_[A-Za-z0-9]{20,}",  # GitHub
        r"\bgithub_pat_[A-Za-z0-9_]{20,}",
        r"\bglpat-[A-Za-z0-9_\-]{16,}",  # GitLab
        r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",  # AWS access key id
        r"\bAIza[0-9A-Za-z_\-]{30,}",  # Google API key
        r"\bxox[abposr]-[A-Za-z0-9\-]{10,}",  # Slack
        r"\bhf_[A-Za-z0-9]{25,}",  # Hugging Face
        r"\bnpm_[A-Za-z0-9]{30,}",
        r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]*",  # JWT
        # Azure storage and service bus connection strings, and signed URLs.
        r"(?i)\b(?:AccountKey|SharedAccessKey)=(?P<secret>[A-Za-z0-9+/]{20,}={0,2})",
        r"(?i)[?&]sig=(?P<secret>[A-Za-z0-9%+/=]{20,})",
        r"(?i)\bbearer\s+(?P<secret>[A-Za-z0-9._~+/\-]{16,}=*)",
        r"(?i)\b[a-z][a-z0-9+.\-]*://[^\s:/@]+:(?P<secret>[^\s@/]+)@",  # URL password
    )
)

_SECRET_NAME = (
    r"(?:password|passwd|pwd|passcode|secret|api[_\- ]?key|access[_\- ]?key|"
    r"secret[_\- ]?key|private[_\- ]?key|client[_\- ]?secret|auth[_\- ]?token|"
    r"access[_\- ]?token|refresh[_\- ]?token|token|otp|cvv)"
)

# name = "literal"   |   "name": "literal"
_QUOTED_ASSIGNMENT = re.compile(
    rf"(?i){_SECRET_NAME}[A-Za-z0-9_]*[\"'`]?\s*(?::|=|=>)\s*"
    r"(?P<quote>[\"'`])(?P<secret>[^\"'`\s]{3,})(?P=quote)"
)

# NAME=value or name: value, where the value does not look like source code.
_BARE_ASSIGNMENT = re.compile(
    rf"(?i){_SECRET_NAME}[A-Za-z0-9_]*\s*[:=]\s*(?P<secret>[^\s\"'`,;(){{}}\[\]<>]{{6,}})"
    r"(?=\s*$|\s*[,;])"
)

# ENV_STYLE_NAME=value, where even an all-letter value is a literal, not code.
_ENV_ASSIGNMENT = re.compile(
    r"^\s*(?:export\s+|set\s+)?"
    r"(?P<name>[A-Z0-9_]*(?:PASSWORD|PASSWD|PWD|SECRET|TOKEN|API_?KEY|ACCESS_?KEY|"
    r"PRIVATE_?KEY)[A-Z0-9_]*)=(?P<secret>[^\s\"'#]{4,})"
)

# "my password is hunter2!" The value must contain a digit or symbol, so that
# sentences such as "the password is required" are left alone.
_PROSE_SECRET = re.compile(
    r"(?i)\b(?:password|passcode|passwd|pin|api key|secret key|access token)\s+"
    r"(?:is|was)\s*:?\s*(?P<secret>(?=[^\s]*[0-9!@#$%^&*_+=])[^\s]{4,})"
)

_OTP_WORDS = (
    r"(?:otp|one[\- ]?time (?:password|passcode|code|pin)|verification code|"
    r"security code|login code|2fa code)"
)
_OTP_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(rf"(?i)\b{_OTP_WORDS}\b[^\d\n]{{0,30}}?(?<!\d)(?P<secret>\d{{4,8}})(?!\d)"),
    re.compile(
        rf"(?i)(?<!\d)(?P<secret>\d{{4,8}})(?!\d)\s+is\s+(?:your|the)\s+{_OTP_WORDS}\b"
    ),
)

# A label on its own line; the value is expected on the following line.
_SECRET_LABEL = re.compile(
    r"(?i)^\s*(?:enter\s+|your\s+|new\s+|current\s+)?"
    r"(?:password|passwd|passcode|secret(?:\s+key)?|api[_\- ]?key|access[_\- ]?(?:key|token)|"
    r"client[_\- ]?secret|token|otp|pin|cvv)\s*[:=]?\s*$"
)

# Indian identity numbers.
_AADHAAR = re.compile(r"(?<![\w.])[2-9]\d{3}[ \-]?\d{4}[ \-]?\d{4}(?![\w.])")
_PAN = re.compile(r"\b[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z]\b")
_PAN_WITH_LABEL = re.compile(
    r"(?i:\bPAN\b)[^A-Za-z0-9\n]{0,20}(?:(?i:no|number|card)[^A-Za-z0-9\n]{0,10})?"
    r"(?P<secret>[A-Z]{5}\d{4}[A-Z])\b"
)

# The shell variables PWD and OLDPWD hold folders, not passwords.
_WORKING_DIRECTORY = re.compile(r"^\s*(?:export\s+)?(?:OLD)?PWD=(?:/|[A-Za-z]:)")

_CARD_CANDIDATE = re.compile(r"(?<![\w.])(?:\d[ \-]?){12,18}\d(?![\w.])")
_KEY_BEGIN = re.compile(r"-{3,}\s*BEGIN[A-Z ]*PRIVATE KEY")
_KEY_END = re.compile(r"-{3,}\s*END[A-Z ]*PRIVATE KEY")


def luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


# Verhoeff check digit tables, used by Aadhaar numbers.
_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6), (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8), (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2), (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4), (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2), (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0), (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5), (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def verhoeff_valid(digits: str) -> bool:
    check = 0
    for index, char in enumerate(reversed(digits)):
        check = _VERHOEFF_D[check][_VERHOEFF_P[index % 8][int(char)]]
    return check == 0


def _is_env_secret(name: str, value: str) -> bool:
    """Reject references, placeholders, paths and numeric limits such as MAX_TOKENS=4096."""
    if value.startswith(("$", "%", "<", "{", "/", "*", "[")) or re.match(r"[A-Za-z]:[\\/]", value):
        return False
    if value.lower() in {"none", "null", "true", "false", "undefined"}:
        return False
    if value.isdigit() and (len(value) < 8 or "TOKENS" in name):
        return False
    # Code such as TOKEN=os.getenv(...) is an expression.
    return not re.match(r"[A-Za-z_][\w.]*[(\[]", value)


def _looks_like_secret_value(line: str) -> bool:
    """A single word containing a digit or symbol, as expected below a label."""
    value = line.strip()
    return bool(
        4 <= len(value) <= 128
        and not re.search(r"\s", value)
        and re.search(r"[0-9!@#$%^&*_+=]", value)
    )


def _looks_like_code(value: str) -> bool:
    """Avoid redacting expressions such as ``password = request.password``."""
    if value.lower() in {"none", "null", "true", "false", "undefined", "string"}:
        return True
    if re.fullmatch(r"[A-Za-z_]+(?:\.[A-Za-z_]+)+", value):
        return True  # attribute access
    return bool(re.fullmatch(r"[A-Za-z_]+|\$\{?[A-Za-z_]+\}?", value))  # identifier


def _secret_spans(line: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for pattern in _TOKEN_PATTERNS:
        for match in pattern.finditer(line):
            spans.append(match.span("secret" if "secret" in pattern.groupindex else 0))
    for match in _QUOTED_ASSIGNMENT.finditer(line):
        spans.append(match.span("secret"))
    for match in _BARE_ASSIGNMENT.finditer(line):
        working_directory = _WORKING_DIRECTORY.match(line)
        if not working_directory and not _looks_like_code(match.group("secret")):
            spans.append(match.span("secret"))
    for match in _ENV_ASSIGNMENT.finditer(line):
        if _is_env_secret(match.group("name"), match.group("secret")):
            spans.append(match.span("secret"))
    for pattern in (_PROSE_SECRET, *_OTP_PATTERNS, _PAN_WITH_LABEL):
        spans.extend(match.span("secret") for match in pattern.finditer(line))
    spans.extend(match.span() for match in _PAN.finditer(line))
    mentions_aadhaar = bool(re.search(r"(?i)aadh?aar", line))
    for match in _AADHAAR.finditer(line):
        if mentions_aadhaar or verhoeff_valid(re.sub(r"\D", "", match.group())):
            spans.append(match.span())
    for match in _CARD_CANDIDATE.finditer(line):
        digits = re.sub(r"\D", "", match.group())
        if 13 <= len(digits) <= 19 and digits[0] in "23456" and luhn_valid(digits):
            spans.append(match.span())
    return spans


def _replace_spans(line: str, spans: list[tuple[int, int]]) -> str:
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    for start, end in reversed(merged):
        line = line[:start] + REDACTED + line[end:]
    return line


@dataclass(frozen=True)
class RedactionResult:
    lines: list[str]
    flagged: list[int]  # indices of lines that contained something sensitive

    @property
    def count(self) -> int:
        return len(self.flagged)


def redact_lines(lines: list[str]) -> RedactionResult:
    """Redact secrets, including private-key blocks and values below their label."""
    output: list[str] = []
    flagged: list[int] = []
    in_key = False
    after_label = False
    for index, line in enumerate(lines):
        if _KEY_BEGIN.search(line):
            in_key = True
        if in_key:
            output.append(REDACTED)
            flagged.append(index)
            if _KEY_END.search(line):
                in_key = False
            continue
        spans = _secret_spans(line)
        if after_label and _looks_like_secret_value(line):
            spans.append((len(line) - len(line.lstrip()), len(line.rstrip())))
        # Blank lines may separate a label from its value.
        if line.strip():
            after_label = bool(_SECRET_LABEL.match(line))
        if spans:
            flagged.append(index)
            line = _replace_spans(line, spans)
        output.append(line)
    return RedactionResult(output, flagged)


def redact_text(text: str) -> str:
    return "\n".join(redact_lines(text.split("\n")).lines)
