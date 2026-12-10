"""Error model of the single-source Finnhub package, with redacted messages.

Redaction contract (shared with the other ``openbb_*`` packages; reviewers check
exactly this):

- **URLs**: a URL starts at a real scheme token (the RFC 3986 grammar, or all
  digits as in upstream junk like ``123://``), so body text glued to ``://`` is
  never echoed back as a "scheme". ``http``/``https`` keep their name, any other
  scheme collapses to ``***``. The userinfo (even a password holding ``?`` or
  ``@``), the query and the fragment are stripped; ``scheme://host/path`` stays,
  including a path-less URL whose query carries an ``@``. A snippet cut through
  the userinfo (no ``@`` left) is masked as a whole, so the cut cannot echo a
  user name or half a password. Redaction runs on the **whole text** and
  truncation comes last, so a snippet cut cannot expose the middle of a URL or a
  key.
- **Secrets**: the configured token (environment and the constructor's explicit
  ``api_key``) and the configured base URL are masked wherever they appear,
  including a prefix of a long secret left behind by a message that was already
  truncated upstream. A short secret is masked where it stands as a whole token,
  so one weak credential cannot garble every other message of the process. A
  bare ``user:pass@host`` is masked too.
- **Configuration**: :func:`is_valid_base_url` and :func:`is_valid_api_key` are
  the shared predicates the source asks before using a configured value; a
  rejected value surfaces as :class:`FinnhubConfigError`, whose message names the
  environment variable and never repeats the value.
- **Exceptions**: messages thrown outward carry no original cause text; the
  transport error is reduced to its class name and the chain is cut
  (``from None``). ``httpx.InvalidURL`` and ``UnicodeEncodeError`` from a
  configured value surface as a redacted configuration error.
"""

from __future__ import annotations

import ipaddress
import os
import re
from urllib.parse import urlsplit

from pydantic import ValidationError

#: Environment variable carrying the API token (shared with ``source``).
API_KEY_ENV = "FINNHUB_API_KEY"

#: Statuses after which every further request with the same credentials cannot succeed.
FATAL_STATUSES = frozenset({401, 402, 429})


class FinnhubError(RuntimeError):
    """A Finnhub request failed (transport, shape or upstream status)."""

    def __init__(self, message: object) -> None:
        super().__init__(redact_text(message))


class FinnhubHttpError(FinnhubError):
    """A Finnhub endpoint answered with an error HTTP status."""

    def __init__(self, message: object, *, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code

    @property
    def fatal(self) -> bool:
        """True when the credentials or the budget are the problem (retrying cannot help)."""
        return self.status_code in FATAL_STATUSES


class FinnhubDisabledError(FinnhubError):
    """No API token is configured, so the source cannot be asked at all."""


class FinnhubConfigError(FinnhubError):
    """A configured value cannot be used (the message names the env var, never the value)."""


def parameter_error(loc: str, message: str) -> ValidationError:
    """A redacted pydantic ``ValidationError`` for a cross-field rejection.

    OpenBB renders a validation error as ``[Arg] <loc> -> input: <input> -> ...``;
    the ``input`` is the caller's raw value, so it is replaced by a placeholder
    here (the message never repeats the value either).
    """
    text = redact_text(message)
    return ValidationError.from_exception_data(
        "NewsParams",
        [
            {
                "type": "value_error",
                "loc": (loc,),
                "msg": f"Value error, {text}",
                "input": "***",
                "ctx": {"error": ValueError(text)},
            }
        ],
    )


#: Maximum characters kept from an upstream message before truncation.
MAX_MESSAGE_LENGTH = 300

#: Replacement text for every masked fragment (idempotent: it stays ``***``).
_REDACTED = "***"

#: A URL scheme token: the RFC 3986 grammar, or all digits (upstream junk such
#: as ``123://``). Text before ``://`` that is not a scheme is body text — often
#: a credential glued to a URL — and is masked instead of echoed as a scheme.
#: A URL ends at whitespace, a quote (a compact JSON body), or the next scheme,
#: so several glued URLs are redacted one by one instead of swallowing each
#: other's userinfo into one path. The scheme token is bounded because a
#: multi-megabyte upstream body must not turn the scan quadratic.
_URL_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9+.\-]{0,31}|[0-9]{1,32})://([^\s\"]*?)(?=[\s\"]|$|[A-Za-z][A-Za-z0-9+.\-]*://)"
)

#: Schemes kept verbatim; anything else collapses to ``***`` so no body text can
#: ride out as a "scheme".
_URL_SCHEMES = frozenset({"http", "https"})

#: ``user:password@`` with no scheme (an upstream-mangled credentials blob).
#: Both the user name and the password are credentials, so the whole userinfo
#: collapses to ``***`` and only the host stays so the message remains
#: triage-able.
_BARE_USERINFO_RE = re.compile(r"(?<![A-Za-z0-9_@/])([^\s/@:]+):([^\s/]+)@")

#: A secret at least this long is also masked where a message was truncated
#: inside it: the remaining prefix is still the secret.
_SECRET_PREFIX_LENGTH = 8

#: Upper bound of remembered constructor values; a long-lived process must not
#: accumulate credentials forever.
_MAX_REGISTERED_SECRETS = 32

#: Values that must never appear in a message (constructor key and base URL).
_SECRETS: list[str] = []

#: Compiled whole-token patterns of short secrets (bounded by ``_MAX_REGISTERED_SECRETS``).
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
    """True when *raw* is a usable http(s) base URL, checked exactly as given.

    Accepted: ``http``/``https``, a host (DNS name, IDN, IPv4, bracketed IPv6,
    ``localhost``), an optional port in ``1..65535`` and an optional path.
    Rejected: an empty host, any userinfo (``user:pass@`` or a bare ``@``), a
    query, a fragment, surrounding or embedded whitespace/control characters, a
    non-numeric or out-of-range port, and a host the IDNA standard rejects
    (underscore, hyphen at a label edge, over-long label, invalid punycode).
    The value is **not** stripped first: a padded value is not the configured
    URL, so it is not accepted.
    """
    if not isinstance(raw, str) or not raw:
        return False
    if raw != raw.strip():
        return False
    if any(character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F for character in raw):
        return False
    if "?" in raw or "#" in raw:
        # A bare trailing ``?``/``#`` is a malformed URL too, even though its
        # query/fragment text is empty.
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
    except Exception:  # idna.IDNAError and any codec error of a malformed host
        return False
    return True


def is_valid_api_key(raw: str) -> bool:
    """True when *raw* can travel as an HTTP header value.

    Header values are ASCII: a non-ASCII or control-character key raises a codec
    error deep in the transport, whose traceback would carry the key. An empty
    value is not a key (callers handle "unset" before validating).
    """
    if not isinstance(raw, str) or not raw:
        return False
    if not raw.isascii():
        return False
    return not any(character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F for character in raw)


def _is_port_text(text: str) -> bool:
    """True when *text* is the decimal text of a service port."""
    return text.isdigit() and 1 <= int(text) <= 65535


def _host_keeps_port(text: str) -> bool:
    """True when *text* is a host followed by nothing or by a plausible port."""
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
    """Index of the first ``/`` or ``?`` in *text* (-1 when there is none)."""
    positions = [text.find("/"), text.find("?")]
    found = [position for position in positions if position >= 0]
    return min(found) if found else -1


def _split_rest(rest: str) -> tuple[str, str]:
    """``(host, tail)`` of the part after ``scheme://``, userinfo removed.

    A ``?`` or ``/`` may sit inside the userinfo (passwords are not sanitized
    upstream), so a separator is read as the end of the authority only when the
    text before it carries no userinfo and it is not itself inside one: a ``:``
    before the first ``?``/``/`` with an ``@`` behind it means the separator
    belongs to the password, and the host is searched again after the last
    ``@``. A host-shaped fragment with no ``@`` that holds a ``:`` with a
    non-port tail is the middle of a userinfo cut by a snippet limit.
    """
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
    """Keep ``scheme://host/path``; strip userinfo (a ``?``/``@`` inside the
    password included), query and fragment."""
    scheme = match.group(1).lower()
    rest = match.group(2).split("#", 1)[0]
    host, tail = _split_rest(rest)
    if tail.startswith("?"):
        # A query on a path-less URL: nothing after it is kept.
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
    """Mask a short secret where it stands as a whole token.

    A one- or two-character credential cannot be masked as a substring without
    destroying every unrelated message of the process, so it is masked only
    where no ASCII letter or digit touches it.
    """
    pattern = _WEAK_SECRET_PATTERNS.get(secret)
    if pattern is None:
        pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(secret)}(?![A-Za-z0-9])")
        _WEAK_SECRET_PATTERNS[secret] = pattern
    return pattern.sub(_REDACTED, text)


def _mask_prefixes(text: str, secret: str) -> str:
    """Mask every maximal fragment of *text* that is a prefix of *secret*.

    A message cut upstream in the middle of a key leaves the first characters of
    the key in plain text; that prefix is still the credential.
    """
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
    """Mask one credential value (full, prefix, or whole token when short)."""
    if len(secret) < _SECRET_PREFIX_LENGTH:
        return _mask_weak_secret(text, secret)
    text = text.replace(secret, _REDACTED)
    if "://" in secret:
        # A configured URL is only masked as configured: masking prefixes of it
        # would garble every other URL that starts the same way.
        return text
    return _mask_prefixes(text, secret)


def _secret_values() -> list[str]:
    """The configured values that must not surface, longest first."""
    values = {value for value in (os.environ.get(API_KEY_ENV, "").strip(), *_SECRETS) if value and value != _REDACTED}
    return sorted(values, key=len, reverse=True)


def redact_text(text: object, *, limit: int = MAX_MESSAGE_LENGTH) -> str:
    """Redact the **complete** text, then truncate: URLs (userinfo, any real
    scheme, any case, CJK or ``_``-glued), configured secrets and their truncated
    prefixes, bare ``user:pass@host``. Masking is idempotent, so an existing
    ``***`` stays."""
    cleaned = _URL_RE.sub(_redact_url, str(text))
    cleaned = _BARE_USERINFO_RE.sub(f"{_REDACTED}@", cleaned)
    for secret in _secret_values():
        cleaned = _mask_secret(cleaned, secret)
    return cleaned[:limit]
