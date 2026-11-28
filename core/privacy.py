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
        if not _looks_like_code(match.group("secret")):
            spans.append(match.span("secret"))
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
    """Redact secrets line by line, including whole private-key blocks."""
    output: list[str] = []
    flagged: list[int] = []
    in_key = False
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
        if spans:
            flagged.append(index)
            line = _replace_spans(line, spans)
        output.append(line)
    return RedactionResult(output, flagged)


def redact_text(text: str) -> str:
    return "\n".join(redact_lines(text.split("\n")).lines)
