"""The one redaction module.

  redact_text(text, ...)  -> (clean text, [finding types])      a finding is a TYPE ("jwt", "password-assignment"); the value is never returned or logged
  redact_obj(obj, ...)    -> (clean obj, [finding types])       strings in nested dicts / lists; a dict value under a credential-looking key is replaced whole
  scan(text, ...)         -> [finding types]
  contains_secret(text)   -> bool
  mask(text)              -> clean text only

A secret becomes "[redacted: <type>]". For key/value text ("password=..", "pwd: ..", JSON, YAML, .env) the key and separator stay and only the value goes.

Tiers
  secret tier   always on: keys, tokens, private keys, passwords in connection strings and key/value pairs.
  pii tier      cards (Luhn) and SSN-like numbers. pii=True (default for prose), "grouped" (cards only when written with spaces or dashes, for tables
                and files whose IDs may be long numbers), or False. SO_REDACT_PII_TEXT=off switches the tier off.

Regex detection is not complete: a secret that looks like ordinary text ("the password is sunshine") is only caught in strict mode (used for what the person types).
"""
from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple, Union

MARK_RE = re.compile(r"\[redacted: ?[a-z0-9-]+\]|\[REDACTED:[a-z0-9-]+\]", re.I)
_NOT_MARK = r"(?!\[(?i:redacted))"

_SECRET_WORDS = r"(?:password|passwd|passphrase|passcode|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|private[_-]?key|secret[_-]?key|client[_-]?secret|credentials?|auth[_-]?key|signing[_-]?key|encryption[_-]?key|master[_-]?key|sas[_-]?token)"
_PASSWORD_WORDS = ("password", "passwd", "passphrase", "passcode", "pwd", "pass")
# a key name that ENDS with a secret word (DB_PASSWORD, my_api_key, clientSecret); token_count, max_tokens and password_policy do not
KEY_RE = re.compile(r"(?i)^[a-z0-9_.\-\[\] ]*?(?:" + _SECRET_WORDS + r"|pass)\s*$")
_STOP = {"null", "none", "true", "false", "required", "optional", "hidden", "masked", "string", "text", "value", "your", "the", "this", "that", "here", "yes", "no", "nil",
         "undefined", "empty", "unknown", "redacted", "secret", "password", "token", "xxxx", "n/a", "not", "set", "none)", "changeit_placeholder", "example", "placeholder",
         "missing", "invalid", "expired", "incorrect", "stored", "hashed", "encrypted", "provided", "supplied", "given", "entered", "wrong", "correct", "valid", "used", "shown",
         "visible", "available", "needed", "managed", "rotated", "reset", "changed", "unchanged", "unset", "disabled", "enabled", "default", "length", "policy", "rules", "field",
         "column", "type", "name", "which", "what", "with", "from", "will", "must", "should", "can", "cannot", "never", "always"}


def _plausible_value(v: str, key: str = "", strict: bool = False) -> bool:
    """False for placeholders, bind variables, masks and plain English words (so prose and SQL text are not mangled)."""
    s = v.strip().strip("\"'`")
    if len(s) < 3:
        return False
    if MARK_RE.search(s) or s.lower() in _STOP:
        return False
    if s[0] in "<{$:?%*(•…" or s.startswith(("...", "${", "{{", "%(")):
        return False
    if re.fullmatch(r"[xX*•.#\-_]+", s):
        return False
    if re.fullmatch(r"\d+", s) and not any(w in key.lower() for w in _PASSWORD_WORDS) and len(s) < 8:
        return False
    return True


# ------------------------------------------------------------------ detectors
class _Det:
    __slots__ = ("kind", "rx", "fn", "tier")

    def __init__(self, kind: str, rx: str, fn: Optional[Callable[["re.Match[str]"], Optional[str]]] = None, flags: int = 0, tier: str = "secret") -> None:
        self.kind, self.rx, self.fn, self.tier = kind, re.compile(rx, flags), fn, tier


def _whole(kind: str) -> Callable[["re.Match[str]"], str]:
    return lambda m: f"[redacted: {kind}]"


def _luhn(digits: str) -> bool:
    s, alt = 0, False
    for ch in reversed(digits):
        n = ord(ch) - 48
        if alt:
            n *= 2
            if n > 9:
                n -= 9
        s += n
        alt = not alt
    return s % 10 == 0


def _is_mixed_secret(s: str) -> bool:
    return bool(re.search(r"[a-z]", s) and re.search(r"[A-Z]", s) and re.search(r"\d", s)) or bool(re.search(r"[+/=_\-]", s) and re.search(r"[A-Za-z]", s) and re.search(r"\d", s))


def _assign(m: "re.Match[str]") -> Optional[str]:
    key, val = m.group("key"), m.group("val")
    if not KEY_RE.match(key) or not _plausible_value(val, key):
        return None
    return f"{m.group('pre')}[redacted: password-assignment]"


def _phrase_strict(m: "re.Match[str]") -> Optional[str]:
    v = m.group("val")
    if not _plausible_value(v, m.group("k")):
        return None
    return f"{m.group('pre')}[redacted: password-phrase]"


def _phrase_loose(m: "re.Match[str]") -> Optional[str]:
    v = m.group("val").strip("\"'`.,;:)")
    if not _plausible_value(v, m.group("k")) or not (re.search(r"\d", v) or re.search(r"[^A-Za-z0-9]", v)):
        return None
    return f"{m.group('pre')}[redacted: password-phrase]"


def _card(m: "re.Match[str]") -> Optional[str]:
    raw = m.group(0)
    digits = re.sub(r"\D", "", raw)
    if not 13 <= len(digits) <= 19 or not _luhn(digits):
        return None
    grouped = bool(re.search(r"[ -]", raw.strip()))
    if grouped or (len(digits) in (15, 16) and re.match(r"4|5[1-5]|2[2-7]|3[47]|6011|65|35", digits)):
        return "[redacted: card-number]"
    return None


def _card_grouped(m: "re.Match[str]") -> Optional[str]:
    return _card(m) if re.search(r"[ -]", m.group(0).strip()) else None


def _ssn(m: "re.Match[str]") -> Optional[str]:
    a, b, c = m.group(1), m.group(2), m.group(3)
    if a in ("000", "666") or a.startswith("9") or b == "00" or c == "0000":
        return None
    return "[redacted: ssn]"


def _long_secret(m: "re.Match[str]") -> Optional[str]:
    v = m.group("val")
    return f"{m.group('pre')}[redacted: long-secret]" if _is_mixed_secret(v) else None


_VAL = r"(?P<val>\"[^\"\n]{3,}\"|'[^'\n]{3,}'|`[^`\n]{3,}`|[^\s,;\"'<>)\]}]{3,})"
# order matters: specific shapes first, so a JWT inside "token=eyJ.." is named a jwt
_SECRET_DETECTORS: List[_Det] = [
    _Det("private-key", r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)", _whole("private-key"), re.S),
    _Det("pgp-private-key", r"-----BEGIN PGP PRIVATE KEY BLOCK-----.*?(?:-----END PGP PRIVATE KEY BLOCK-----|\Z)", _whole("private-key"), re.S),
    _Det("anthropic-key", r"\bsk-ant-[A-Za-z0-9_\-]{16,}", _whole("anthropic-key")),
    _Det("openai-key", r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}", _whole("openai-key")),
    _Det("github-token", r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})", _whole("github-token")),
    _Det("slack-token", r"\b(?:xox[abprso]-[A-Za-z0-9-]{10,}|xapp-[A-Za-z0-9-]{10,})", _whole("slack-token")),
    _Det("atlassian-token", r"\bAT(?:ATT|CTT)3x[A-Za-z0-9_\-=]{20,}", _whole("atlassian-token")),
    _Det("google-api-key", r"\bAIza[0-9A-Za-z_\-]{35}\b", _whole("google-api-key")),
    _Det("stripe-key", r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}", _whole("stripe-key")),
    _Det("aws-access-key", r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA)[0-9A-Z]{16}\b", _whole("aws-access-key")),
    _Det("aws-secret-key", r"(?i)\baws[\w ]{0,20}?secret[\w ]{0,20}?[\"'\s:=]{1,6}(?P<val>[A-Za-z0-9/+=]{40})\b", lambda m: m.group(0)[:m.start("val") - m.start()] + "[redacted: aws-secret-key]"),
    _Det("jwt", r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}", _whole("jwt")),
    _Det("fernet-token", r"\bgAAAAA[A-Za-z0-9_\-]{50,}={0,2}", _whole("fernet-token")),
    _Det("bearer-token", r"(?i)\b(?P<pre>bearer\s+)(?P<val>[A-Za-z0-9._~+/=\-]{16,})", lambda m: None if MARK_RE.search(m.group("val")) else f"{m.group('pre')}[redacted: bearer-token]"),
    _Det("basic-auth-header", r"(?i)\b(?P<pre>authorization\s*[:=]\s*basic\s+)(?P<val>[A-Za-z0-9+/=]{8,})", lambda m: f"{m.group('pre')}[redacted: basic-auth-header]"),
    _Det("url-credentials", r"\b(?P<pre>[a-z][a-z0-9+.\-]*://)(?P<user>[^\s/:@\"'<>]+):(?P<val>[^\s/@\"'<>]+)@", lambda m: None if MARK_RE.search(m.group("val")) else f"{m.group('pre')}{m.group('user')}:[redacted: url-credentials]@"),
    _Det("jdbc-password", r"(?i)(?P<pre>jdbc:[^\s;]+[;?&](?:password|pwd)=)(?!\[(?i:redacted))(?P<val>[^\s;&]+)", lambda m: None if MARK_RE.search(m.group("val")) else f"{m.group('pre')}[redacted: jdbc-password]"),
    _Det("oracle-dsn", r"\b(?P<user>[A-Za-z][\w$#]{0,29})/(?P<val>[^\s/@\"'<>]{1,60})@(?P<host>[\w.\-]+(?::\d+)?(?:/[\w.$\-]+)?)", lambda m: None if MARK_RE.search(m.group("val")) or not re.search(r"[A-Za-z]", m.group("host")) else f"{m.group('user')}/[redacted: oracle-dsn]@{m.group('host')}"),
    _Det("dsn-password", r"(?i)(?P<pre>[;(]\s*(?:pwd|password)\s*=\s*)(?!\[(?i:redacted))(?P<val>[^;\s\"')]{3,})", lambda m: None if not _plausible_value(m.group("val")) else f"{m.group('pre')}[redacted: dsn-password]"),
    # key = value / "key": "value" / KEY=value (env) / key: value (yaml)
    _Det("password-assignment", r"(?<![A-Za-z0-9])(?P<pre>(?P<key>[A-Za-z0-9_.\-]*?" + _SECRET_WORDS + r"|pass)[\"'`]?\s*(?::|=>|=)\s*)" + _NOT_MARK + _VAL, _assign, re.I),
    _Det("long-secret", r"(?i)(?P<pre>\b(?:secret|token|api[_ -]?key|private key|password)\b[^\n]{0,24}?[\s:=\"'`(]+)(?P<val>[A-Za-z0-9+/_\-]{40,}={0,2})(?![A-Za-z0-9+/_\-])", _long_secret),
]
_PHRASE_STRICT = _Det("password-phrase", r"(?i)(?P<pre>\b(?P<k>password|passwd|passphrase|passcode|pwd|pin|api key|secret|token)\s+(?:is|was|=|:)\s*)" + _NOT_MARK + r"(?P<val>\"[^\"\n]{3,}\"|'[^'\n]{3,}'|\S{4,})", _phrase_strict)
_PHRASE_LOOSE = _Det("password-phrase", r"(?i)(?P<pre>\b(?P<k>password|passwd|passphrase|passcode|pwd|api key|secret|token)\s+(?:is|was)\s+)" + _NOT_MARK + r"(?P<val>\"[^\"\n]{3,}\"|'[^'\n]{3,}'|\S{4,})", _phrase_loose)
_PII_DETECTORS: List[_Det] = [
    _Det("card-number", r"(?<![\d.\-])(?:\d[ -]?){12,18}\d(?![\d\-]|\.\d)", _card, tier="pii"),
    _Det("ssn", r"(?<![\d\-])(\d{3})-(\d{2})-(\d{4})(?![\d\-])", _ssn, tier="pii"),
]
_PII_GROUPED = _Det("card-number", _PII_DETECTORS[0].rx.pattern, _card_grouped, tier="pii")
STRONG_KINDS = {d.kind for d in _SECRET_DETECTORS if d.kind not in ("password-assignment", "long-secret", "dsn-password", "oracle-dsn")}
KINDS = [d.kind for d in _SECRET_DETECTORS] + ["password-phrase", "card-number", "ssn"]

Pii = Union[bool, str]


def pii_default() -> bool:
    return (os.environ.get("SO_REDACT_PII_TEXT") or "on").strip().lower() not in ("off", "0", "no", "false")


def _detectors(strict: bool, pii: Pii, strong_only: bool) -> List[_Det]:
    ds = [d for d in _SECRET_DETECTORS if not strong_only or d.kind in STRONG_KINDS]
    if not strong_only:
        ds.append(_PHRASE_STRICT if strict else _PHRASE_LOOSE)
    if pii and pii_default():
        ds += [_PII_GROUPED, _PII_DETECTORS[1]] if pii == "grouped" else list(_PII_DETECTORS)
    return ds


_HINT = re.compile(r"(?i)pass|pwd|secret|token|key|credential|bearer|authorization|://|jdbc|eyJ|AKIA|ASIA|sk-|gh[pousr]_|github_pat|xox|xapp|AT[AC]TT|AIza|gAAAAA|BEGIN|@|\d{3}-\d\d-\d{4}|\d{4}[ -]\d{4}|\d{13}")


def redact_text(text: Any, *, strict: bool = False, pii: Pii = True, strong_only: bool = False) -> Tuple[str, List[str]]:
    """(clean text, finding types). `strict` also catches 'my password is sunshine' (use it on what a person types). `strong_only` keeps only the
    unmistakable shapes (keys, tokens, private keys, URL credentials); use it on SQL text so SQL is not rewritten."""
    if text is None:
        return "", []
    if not isinstance(text, str):
        text = str(text)
    if len(text) < 6 or not _HINT.search(text):
        return text, []
    found: List[str] = []
    for d in _detectors(strict, pii, strong_only):
        def sub(m: "re.Match[str]", d: _Det = d) -> str:
            r = d.fn(m) if d.fn else f"[redacted: {d.kind}]"
            if r is None:
                return m.group(0)
            found.append(d.kind)
            return r
        text = d.rx.sub(sub, text)
    return text, found


def scan(text: Any, **kw: Any) -> List[str]:
    return redact_text(text, **kw)[1]


def contains_secret(text: Any, **kw: Any) -> bool:
    return bool(scan(text, **kw))


def mask(text: Any, **kw: Any) -> str:
    return redact_text(text, **kw)[0]


def summarize(findings: Iterable[str]) -> List[Dict[str, Any]]:
    out: Dict[str, int] = {}
    for f in findings:
        out[f] = out.get(f, 0) + 1
    return [{"kind": k, "count": n} for k, n in out.items()]


def redact_obj(obj: Any, *, strict: bool = False, pii: Pii = "grouped", skip_keys: Iterable[str] = (), strong_keys: Iterable[str] = ("sql", "executed_sql", "query", "sql_text"),
               _found: Optional[List[str]] = None) -> Tuple[Any, List[str]]:
    """Strings in nested dicts and lists. A string under a credential-looking key (password, api_key, ...) is replaced whole; a string under an SQL key
    only loses unmistakable secrets (so the SQL still runs). pii='grouped' keeps long numeric ids intact."""
    found: List[str] = _found if _found is not None else []
    skip = {s.lower() for s in skip_keys}
    strong = {s.lower() for s in strong_keys}

    def walk(v: Any, key: str = "") -> Any:
        if isinstance(v, str):
            if key and key.lower() in skip:
                return v
            if key and KEY_RE.match(key) and _plausible_value(v, key):
                found.append("credential-field")
                return "[redacted: credential-field]"
            t, f = redact_text(v, strict=strict, pii=pii, strong_only=key.lower() in strong)
            found.extend(f)
            return t
        if isinstance(v, list):
            return [walk(x, key) for x in v]
        if isinstance(v, tuple):
            return tuple(walk(x, key) for x in v)
        if isinstance(v, dict):
            return {k: walk(x, str(k)) for k, x in v.items()}
        return v
    return walk(obj), found


# ------------------------------------------------------------------ injection-ish and misc helpers used by several chokepoints
def finding_types(findings: Iterable[str]) -> str:
    return ",".join(sorted(set(findings)))
