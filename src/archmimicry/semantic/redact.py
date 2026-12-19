"""Secret-pattern redaction and secret-like file exclusion for context and logs."""
from __future__ import annotations

import re

REDACTED = "[REDACTED]"

_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
_URL_USERINFO = re.compile(
    r"(?i)(\b[A-Za-z][A-Za-z0-9+.-]*://)([^/\s:@]+:[^/\s:@]+)@"
)
_BEARER = re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]{8,}")
_ENV_ASSIGN = re.compile(
    r"(?i)(\b[A-Z0-9_]*(?:API[_-]?KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIALS)[A-Z0-9_]*"
    r"\b\s*[:=]\s*)(['\"]?)([^\s'\",;]{4,})\2"
)
_GENERIC_ASSIGN = re.compile(
    r"(?i)(\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|"
    r"password|passwd)\b\s*[:=]\s*)(['\"]?)([^\s'\",;]{4,})\2"
)
_KNOWN_TOKEN = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"xox[abprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b"
)
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")

_SECRET_EXTENSIONS = frozenset({".pem", ".key", ".p12", ".pfx", ".jks", ".keystore"})
_PRIVATE_KEY_NAMES = ("id_rsa", "id_ed25519", "id_dsa", "id_ecdsa")
_CREDENTIAL_CONFIG_NAMES = frozenset({
    ".npmrc", ".pypirc", ".netrc", ".git-credentials",
})
_CREDENTIAL_DATA_NAMES = frozenset({
    "credentials.json", "secrets.json", "secrets.yaml", "secrets.yml", "secrets.toml",
})


def redact_secrets(text: str) -> str:
    text = _PRIVATE_KEY.sub(REDACTED, text)
    text = _URL_USERINFO.sub(r"\1" + REDACTED + "@", text)
    text = _BEARER.sub(r"\1" + REDACTED, text)
    text = _ENV_ASSIGN.sub(
        lambda m: m.group(1) + m.group(2) + REDACTED + m.group(2), text,
    )
    text = _GENERIC_ASSIGN.sub(
        lambda m: m.group(1) + m.group(2) + REDACTED + m.group(2), text,
    )
    text = _KNOWN_TOKEN.sub(REDACTED, text)
    text = _JWT.sub(REDACTED, text)
    return text


def sanitize_object(value: object) -> object:
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        return {str(key): sanitize_object(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize_object(item) for item in value]
    return value


def secret_like_path_reason(path: str) -> str | None:
    normalized = path.replace("\\", "/")
    base = normalized.rsplit("/", 1)[-1].lower()
    if base == ".env" or base.startswith(".env."):
        return "dotenv_file"
    for name in _PRIVATE_KEY_NAMES:
        if base == name or base.startswith(name + "."):
            return "private_key_name"
    suffix = base[base.rfind("."):] if "." in base else ""
    if suffix in _SECRET_EXTENSIONS:
        return "secret_extension"
    if base in _CREDENTIAL_CONFIG_NAMES:
        return "credential_config_name"
    if base in _CREDENTIAL_DATA_NAMES or base.startswith(("credentials.", "secrets.")):
        return "credential_data_name"
    return None
