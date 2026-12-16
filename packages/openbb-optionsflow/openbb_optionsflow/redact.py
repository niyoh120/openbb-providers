"""Error text redaction and PostgreSQL DSN validation for ``openbb_optionsflow``.

Follows the shared R4 redaction contract across sibling ``openbb_*`` packages:

- **URLs & DSNs**: strips userinfo (even passwords containing ``?`` or ``@``),
  query strings and fragments before truncation; preserves ``scheme://host/path``
  for ``http``/``https``/``postgres``/``postgresql``/``postgresql+asyncpg`` and
  collapses unknown/glued scheme prefixes to ``***``.
- **Secrets**: masks configured DSNs and any password extracted from
  ``OPTIONSFLOW_DATABASE_URL``, ``FA_DATABASE_URL`` or explicit constructor
  credentials (both percent-encoded and decoded forms, including truncated
  prefixes >= 8 characters and whole-token short secrets).
- **DSN validation**: :func:`normalize_database_url` validates raw DSN strings
  without pre-stripping whitespace and normalizes ``postgresql+asyncpg://`` to
  libpq-compatible ``postgresql://`` for ``asyncpg.connect``.
"""

from __future__ import annotations

import ipaddress
import os
import re
from urllib.parse import parse_qs, unquote, urlsplit

#: Primary PostgreSQL DSN environment variable owned by this package.
DATABASE_URL_ENV = "OPTIONSFLOW_DATABASE_URL"
#: Compatibility fallback environment variable shared with ``finance-agent``.
COMPAT_DATABASE_URL_ENV = "FA_DATABASE_URL"

#: Maximum characters kept from an upstream message before truncation.
MAX_MESSAGE_LENGTH = 300

#: Replacement text for every masked fragment (idempotent: it stays ``***``).
_REDACTED = "***"

_URL_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9+.\-]{0,31}|[0-9]{1,32})://([^\s\"]*?)(?=[\s\"]|$|[A-Za-z][A-Za-z0-9+.\-]*://)"
)
_URL_SCHEMES = frozenset({"http", "https", "postgres", "postgresql", "postgresql+asyncpg"})
_PG_SCHEMES = frozenset({"postgres", "postgresql", "postgresql+asyncpg"})
_BARE_USERINFO_RE = re.compile(r"(?<![A-Za-z0-9_@/])([^\s/@:]+):([^\s/]+)@")

_SECRET_PREFIX_LENGTH = 8
_MAX_REGISTERED_SECRETS = 64
_SECRETS: list[str] = []
_WEAK_SECRET_PATTERNS: dict[str, re.Pattern[str]] = {}


def register_secret(value: object) -> None:
    """Remember a value that must never surface in an error message."""
    text = str(value or "").strip()
    if not text or text == _REDACTED or text in _SECRETS:
        return
    _SECRETS.append(text)
    if len(_SECRETS) > _MAX_REGISTERED_SECRETS:
        del _SECRETS[0]


def _extract_dsn_secrets(raw: str | None) -> list[str]:
    """Extract raw DSN plus any embedded password (encoded and decoded) for masking."""
    if not isinstance(raw, str):
        return []
    text = raw.strip()
    if not text or text == _REDACTED:
        return []
    secrets: list[str] = [text]
    if "://" in text:
        _, _, rest = text.partition("://")
        authority, _, tail = rest.partition("/")
        if "?" in authority:
            authority, _, q_part = authority.partition("?")
            query_text = q_part.split("#", 1)[0]
        else:
            query_text = tail.partition("?")[2].split("#", 1)[0] if "?" in tail else ""
        if "@" in authority:
            userinfo = authority.rsplit("@", 1)[0]
            if ":" in userinfo:
                _, _, pw = userinfo.partition(":")
                if pw:
                    secrets.append(pw)
                    decoded = unquote(pw)
                    if decoded and decoded != pw:
                        secrets.append(decoded)
        if query_text:
            for key, values in parse_qs(query_text, keep_blank_values=False).items():
                if key.lower() in {"password", "pass", "pwd", "token", "api_key", "sslpassword"}:
                    for item in values:
                        if item:
                            secrets.append(item)
    return [item for item in secrets if item and item != _REDACTED]


def register_dsn_secrets(raw: object) -> None:
    """Register both the DSN and any embedded password tokens for redaction."""
    if raw is None:
        return
    text = str(raw)
    register_secret(text)
    for item in _extract_dsn_secrets(text):
        register_secret(item)


def normalize_database_url(raw: str) -> str:
    """Validate *raw* as a PostgreSQL DSN and normalize SQLAlchemy's ``+asyncpg`` driver suffix.

    Accepted schemes (case-insensitive): ``postgresql``, ``postgres``,
    ``postgresql+asyncpg``. Surrounding or embedded whitespace/control
    characters, fragments (``#...``), out-of-range or non-numeric ports, and
    DSNs with neither a host nor a ``?host=...`` socket parameter are rejected.
    """
    if not isinstance(raw, str) or not raw:
        raise ValueError("Database URL must be a non-empty string")
    if raw != raw.strip():
        raise ValueError("Database URL must not contain leading or trailing whitespace")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValueError("Database URL must not contain whitespace or control characters")
    if "#" in raw or "://" not in raw:
        raise ValueError("Database URL is malformed")

    scheme_raw, _, remainder = raw.partition("://")
    scheme = scheme_raw.lower()
    if scheme not in _PG_SCHEMES:
        raise ValueError("Database URL must use postgresql://, postgres://, or postgresql+asyncpg://")

    normalized_scheme = "postgresql" if scheme == "postgresql+asyncpg" else scheme
    candidate = f"{normalized_scheme}://{remainder}"

    try:
        parsed = urlsplit(candidate)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Database URL has an invalid host or port") from exc

    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Database URL port is out of range")

    # Verify host: either a TCP host in authority or a Unix socket ``?host=/path`` query parameter.
    authority = parsed.netloc
    host_part = authority.rsplit("@", 1)[-1] if "@" in authority else authority
    query_params = parse_qs(parsed.query, keep_blank_values=False)
    query_hosts = [item.strip() for item in query_params.get("host", []) if item.strip()]

    if host_part.startswith("["):
        closing = host_part.find("]")
        if closing < 0:
            raise ValueError("Database URL has an unclosed IPv6 literal")
        try:
            ipaddress.IPv6Address(host_part[1:closing])
        except ValueError as exc:
            raise ValueError("Database URL has an invalid IPv6 address") from exc
        tail = host_part[closing + 1 :]
        if tail and not (tail.startswith(":") and _is_port_text(tail[1:])):
            raise ValueError("Database URL has an invalid IPv6 port")
    else:
        hostname = parsed.hostname
        if hostname is None:
            if host_part or not query_hosts:
                raise ValueError("Database URL must specify a host")
        else:
            if not _is_valid_pg_host(hostname):
                raise ValueError("Database URL has an invalid hostname")

    return candidate


def is_valid_database_url(raw: str) -> bool:
    """True when *raw* is a valid PostgreSQL DSN accepted by :func:`normalize_database_url`."""
    try:
        normalize_database_url(raw)
    except ValueError:
        return False
    return True


def _is_valid_pg_host(host: str) -> bool:
    """True when *host* is an IPv4 address, ``localhost``, Docker/DNS host, or IDNA domain."""
    if not host:
        return False
    try:
        ipaddress.IPv4Address(host)
        return True
    except ValueError:
        pass
    # Container service names in Docker Compose occasionally use underscores
    # (e.g. ``postgres_db``) while DNS / IDN names validate via IDNA UTS-46.
    if re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9_]*[A-Za-z0-9])?", host) and len(host) <= 63:
        return True
    try:
        import idna

        idna.encode(host, uts46=True)
    except Exception:
        return False
    return True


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
    candidates: set[str] = set(_SECRETS)
    for env_name in (DATABASE_URL_ENV, COMPAT_DATABASE_URL_ENV):
        env_val = os.environ.get(env_name, "").strip()
        if env_val:
            candidates.update(_extract_dsn_secrets(env_val))
    values = {value for value in candidates if value and value != _REDACTED}
    return sorted(values, key=len, reverse=True)


def redact_text(text: object, *, limit: int = MAX_MESSAGE_LENGTH) -> str:
    """Redact URLs/DSNs, bare userinfo and configured secrets before truncation."""
    cleaned = _URL_RE.sub(_redact_url, str(text))
    cleaned = _BARE_USERINFO_RE.sub(f"{_REDACTED}@", cleaned)
    for secret in _secret_values():
        cleaned = _mask_secret(cleaned, secret)
    return cleaned[:limit]
