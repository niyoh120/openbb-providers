"""Error text redaction for the openbb_hithink package (shared contract with sibling openbb_* packages)."""

from __future__ import annotations

import ipaddress
import os
import re
from urllib.parse import urlsplit

#: Primary API key environment variable owned by this package.
API_KEY_ENV = "HITHINK_API_KEY"
#: Official HiThink Financial-API compatible environment variable fallback.
COMPAT_API_KEY_ENV = "HITHINK_FINANCE_API_KEY"

#: Maximum characters kept from an upstream message before truncation.
MAX_MESSAGE_LENGTH = 300

#: Replacement text for every masked fragment (idempotent: it stays ``***``).
_REDACTED = "***"

_URL_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9+.\-]{0,31}|[0-9]{1,32})://([^\s\"]*?)(?=[\s\"]|$|[A-Za-z][A-Za-z0-9+.\-]*://)"
)
_URL_SCHEMES = frozenset({"http", "https"})
_BARE_USERINFO_RE = re.compile(r"(?<![A-Za-z0-9_@/])([^\s/@:]+):([^\s/]+)@")

_SECRET_PREFIX_LENGTH = 8
_MAX_REGISTERED_SECRETS = 32
_SECRETS: list[str] = []
_WEAK_SECRET_PATTERNS: dict[str, re.Pattern[str]] = {}


def register_secret(value: object) -> None:
    """Remember a value that must never surface in a message (key, base URL)."""
    text = str(value or "").strip()
    if not text or text == _REDACTED or text in _SECRETS:
        return
    _SECRETS.append(text)
    if len(_SECRETS) > _MAX_REGISTERED_SECRETS:
        del _SECRETS[0]


def is_valid_base_url(raw: str) -> bool:
    """True when *raw* is a usable http(s) base URL, checked exactly as given."""
    if not isinstance(raw, str) or not raw:
        return False
    if raw != raw.strip():
        return False
    if any(character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F for character in raw):
        return False
    if "?" in raw or "#" in raw:
        return False
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return False
    if parsed.scheme.lower() not in _URL_SCHEMES:
        return False
    netloc = parsed.netloc
    if not netloc or "@" in netloc:
        return False
    if netloc.startswith("["):
        closing = netloc.find("]")
        if closing < 0:
            return False
        try:
            ipaddress.IPv6Address(netloc[1:closing])
        except ValueError:
            return False
        tail = netloc[closing + 1 :]
        return tail == "" or (tail.startswith(":") and _is_port_text(tail[1:]))
    host = netloc
    if ":" in netloc:
        host, _, port = netloc.rpartition(":")
        if not _is_port_text(port):
            return False
    if not host:
        return False
    try:
        ipaddress.IPv4Address(host)
        return True
    except ValueError:
        pass
    try:
        import idna

        idna.encode(host, uts46=True)
    except Exception:
        return False
    return True


def is_valid_api_key(raw: str) -> bool:
    """True when *raw* can travel safely as an HTTP header value."""
    if not isinstance(raw, str) or not raw:
        return False
    if not raw.isascii():
        return False
    return not any(character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F for character in raw)


def _is_port_text(text: str) -> bool:
    return text.isdigit() and 1 <= int(text) <= 65535


def _host_keeps_port(text: str) -> bool:
    if text.startswith("["):
        closing = text.find("]")
        if closing < 0:
            return False
        try:
            ipaddress.IPv6Address(text[1:closing])
        except ValueError:
            return False
        tail = text[closing + 1 :]
        return tail == "" or (tail.startswith(":") and _is_port_text(tail[1:]))
    if ":" in text:
        name, _, port = text.rpartition(":")
        return bool(name) and _is_port_text(port)
    return True


def _first_separator(text: str) -> int:
    positions = [text.find("/"), text.find("?")]
    found = [position for position in positions if position >= 0]
    return min(found) if found else -1


def _split_rest(rest: str) -> tuple[str, str]:
    separator = _first_separator(rest)
    if separator < 0:
        return rest.rsplit("@", 1)[-1], ""
    before, tail = rest[:separator], rest[separator:]
    if "@" in before:
        return before.rsplit("@", 1)[-1], tail
    if "@" in tail and ":" in before:
        body = rest.rsplit("@", 1)[1]
        inner = _first_separator(body)
        return (body, "") if inner < 0 else (body[:inner], body[inner:])
    return before, tail


def _redact_url(match: re.Match[str]) -> str:
    scheme = match.group(1).lower()
    rest = match.group(2).split("#", 1)[0]
    host, tail = _split_rest(rest)
    if tail.startswith("?"):
        tail = ""
    elif tail.startswith("/"):
        path = tail[1:]
        if "?" in path:
            path = path.split("?", 1)[0]
        tail = f"/{path}"
    if host and ":" in host and not _host_keeps_port(host):
        host = _REDACTED
    kept_scheme = scheme if scheme in _URL_SCHEMES else _REDACTED
    return f"{kept_scheme}://{host}{tail}"


def _mask_weak_secret(text: str, secret: str) -> str:
    pattern = _WEAK_SECRET_PATTERNS.get(secret)
    if pattern is None:
        pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(secret)}(?![A-Za-z0-9])")
        _WEAK_SECRET_PATTERNS[secret] = pattern
    return pattern.sub(_REDACTED, text)


def _mask_prefixes(text: str, secret: str) -> str:
    anchor = secret[:_SECRET_PREFIX_LENGTH]
    if anchor not in text:
        return text
    pieces: list[str] = []
    index = 0
    while True:
        hit = text.find(anchor, index)
        if hit < 0:
            pieces.append(text[index:])
            break
        end = hit + _SECRET_PREFIX_LENGTH
        while end < len(text) and end - hit < len(secret) and text[end] == secret[end - hit]:
            end += 1
        pieces.append(text[index:hit])
        pieces.append(_REDACTED)
        index = end
    return "".join(pieces)


def _mask_secret(text: str, secret: str) -> str:
    if len(secret) < _SECRET_PREFIX_LENGTH:
        return _mask_weak_secret(text, secret)
    text = text.replace(secret, _REDACTED)
    if "://" in secret:
        return text
    return _mask_prefixes(text, secret)


def _secret_values() -> list[str]:
    values = {
        value
        for value in (
            os.environ.get(API_KEY_ENV, "").strip(),
            os.environ.get(COMPAT_API_KEY_ENV, "").strip(),
            *_SECRETS,
        )
        if value and value != _REDACTED
    }
    return sorted(values, key=len, reverse=True)


def redact_text(text: object, *, limit: int = MAX_MESSAGE_LENGTH) -> str:
    """Redact URLs, bare userinfo and configured secrets before truncation."""
    cleaned = _URL_RE.sub(_redact_url, str(text))
    cleaned = _BARE_USERINFO_RE.sub(f"{_REDACTED}@", cleaned)
    for secret in _secret_values():
        cleaned = _mask_secret(cleaned, secret)
    return cleaned[:limit]
