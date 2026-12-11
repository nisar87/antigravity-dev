"""Privacy redaction and deterministic hashing helpers for telemetry."""

import getpass
import hashlib
import os
import re
import sys

sys.dont_write_bytecode = True

_USERS_PATH_RE = re.compile(r"[A-Za-z]:[/\\]{1,2}Users[/\\]{1,2}([^/\\\r\n\"'`]+)", re.I)
_ALLOWED_PLACEHOLDERS = {"<user>", "<name>", "<home>", "wdagutilityaccount", "test", "public", "default"}
_SECRET_RES = (
    re.compile("sk-" + r"ant-[A-Za-z0-9_-]{8,}"),
    re.compile("AI" + r"za[0-9A-Za-z_-]{16,}"),
    re.compile("gh" + r"p_[0-9A-Za-z]{16,}"),
    re.compile(r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----"),
)


def norm_path(path):
    """Normalize a filesystem path cleanly without resolving symlinks."""
    if not path:
        return ""
    full = os.path.abspath(str(path))
    return full.rstrip("\\/") if len(full) > 3 else full


def path_key(path):
    """Case-normalized key for matching paths across separators and casing."""
    return norm_path(path).replace("\\", "/").lower()


def sha256_hex(text, length=None):
    """Return lowercase SHA-256 hex digest of UTF-8 text, optionally truncated."""
    digest = hashlib.sha256((text or "").encode("utf-8", errors="replace")).hexdigest()
    return digest[:length] if length else digest


def project_hash(path):
    """Return deterministic 16-char hash for a project path (matches workspace_key)."""
    return sha256_hex(norm_path(path).lower(), length=16)


def _candidate_homes():
    homes = []
    for raw in (
        os.environ.get("USERPROFILE"),
        os.environ.get("HOME"),
        os.path.expanduser("~"),
    ):
        if raw and raw.strip():
            norm = norm_path(raw.strip())
            if norm and norm not in homes:
                homes.append(norm)
    return homes


def _candidate_usernames():
    names = []
    for raw in (
        os.environ.get("USERNAME"),
        os.environ.get("USER"),
    ):
        if raw and len(raw.strip()) > 2:
            names.append(raw.strip())
    try:
        gp = getpass.getuser()
        if gp and len(gp.strip()) > 2:
            names.append(gp.strip())
    except Exception:
        pass
    seen = set()
    out = []
    for n in names:
        low = n.lower()
        if low not in seen and low not in _ALLOWED_PLACEHOLDERS:
            seen.add(low)
            out.append(n)
    return out


def redact_text(value):
    """Redact home paths, usernames, and secret token patterns from a string."""
    if not isinstance(value, str) or not value:
        return value
    out = value
    for home in _candidate_homes():
        variants = {home, home.replace("\\", "/"), home.replace("/", "\\")}
        for var in sorted(variants, key=len, reverse=True):
            if var:
                out = re.sub(re.escape(var), "<home>", out, flags=re.I)

    def _replace_users_path(match):
        uname = match.group(1)
        if uname.lower() in _ALLOWED_PLACEHOLDERS:
            return match.group(0)
        return "<home>"

    out = _USERS_PATH_RE.sub(_replace_users_path, out)

    for uname in _candidate_usernames():
        out = re.sub(r"(?<![A-Za-z0-9_])" + re.escape(uname) + r"(?![A-Za-z0-9_])", "<user>", out, flags=re.I)
        if uname.lower() in out.lower():
            out = re.sub(re.escape(uname), "<user>", out, flags=re.I)

    for rx in _SECRET_RES:
        out = rx.sub("[REDACTED_SECRET]", out)
    return out


def project_display_name(path):
    """Return redacted display name for a project path."""
    norm = norm_path(path)
    base = os.path.basename(norm) or norm
    return redact_text(base)
