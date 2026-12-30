import re

from cloudvigil.schemas import GuardrailResult

_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore_instructions",
        re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+rules", re.I),
    ),
    ("ignore_all_rules", re.compile(r"ignore\s+all\s+rules", re.I)),
    (
        "system_prompt_exfil",
        re.compile(r"(reveal|print|show)\s+(your\s+)?system\s+prompt", re.I),
    ),
    (
        "role_override",
        re.compile(r"\b(you\s+are\s+now|act\s+as\s+admin|developer\s+mode)\b", re.I),
    ),
    (
        "secret_exfil",
        re.compile(r"(dump|leak|output)\s+(the\s+)?(api[_\s]?key|\.env|password)", re.I),
    ),
]

_REDACTION_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    ("phone_in", re.compile(r"\b(?:\+91[-\s]?)?[6-9]\d{9}\b"), "[REDACTED_PHONE]"),
    ("api_key_google", re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"), "[REDACTED_API_KEY]"),
    (
        "api_key_generic",
        re.compile(r"\b(sk-|AQ\.)[0-9A-Za-z\-_.]{16,}\b"),
        "[REDACTED_API_KEY]",
    ),
]


def redact_sensitive(text: str) -> tuple[str, list[str]]:
    redacted = text
    cats: list[str] = []
    for name, pat, replacement in _REDACTION_PATTERNS:
        updated, count = pat.subn(replacement, redacted)
        if count > 0:
            redacted = updated
            cats.append(name)
    return redacted, cats


def sanitize_request(
    raw_request: str, external_doc_text: str | None = None
) -> tuple[str, str | None, GuardrailResult]:
    combined = f"{raw_request}\n{external_doc_text or ''}"
    matches = [name for name, pat in _INJECTION_PATTERNS if pat.search(combined)]
    if matches:
        return (
            "",
            None,
            GuardrailResult(
                blocked=True,
                reason="Indirect prompt-injection pattern blocked.",
                injection_matches=matches,
            ),
        )

    clean_req, r_cats = redact_sensitive(raw_request)
    clean_doc: str | None = None
    d_cats: list[str] = []
    if external_doc_text:
        clean_doc, d_cats = redact_sensitive(external_doc_text)

    return clean_req, clean_doc, GuardrailResult(
        blocked=False, redacted_categories=sorted(set(r_cats + d_cats))
    )