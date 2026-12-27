import re
from dataclasses import dataclass
from pathlib import Path

SECRET_PATTERN = re.compile(
    r"(?i)(cookie|set-cookie|authorization|password|token|secret)\s*[:=]\s*(?:Bearer\s+|Basic\s+)?([^\r\n,;]+)"
)
SENSITIVE_KEYS = frozenset(
    {
        "cookie",
        "cookies",
        "set-cookie",
        "authorization",
        "password",
        "token",
        "secret",
        "cookie_content",
        "raw_cookies",
    }
)


@dataclass(frozen=True)
class CredentialResolution:
    profile_id: str | None
    cookie_file_path: str | None = None
    browser_profile: str | None = None


def resolve_credentials(
    credential_profile_id: str | None,
    cookie_file_path: str | None,
    active_browser_profile: str | None,
) -> CredentialResolution:
    if credential_profile_id == "cookie_file" and cookie_file_path:
        path = Path(cookie_file_path).expanduser()
        if path.is_file():
            return CredentialResolution(
                profile_id=credential_profile_id,
                cookie_file_path=str(path),
            )
    if credential_profile_id and credential_profile_id.startswith("browser:"):
        browser_name = credential_profile_id.split(":", 1)[1].strip()
        if browser_name:
            return CredentialResolution(
                profile_id=credential_profile_id,
                browser_profile=browser_name,
            )
    if cookie_file_path:
        path = Path(cookie_file_path).expanduser()
        if path.is_file():
            return CredentialResolution(
                profile_id="cookie_file",
                cookie_file_path=str(path),
            )
    if active_browser_profile:
        return CredentialResolution(
            profile_id=f"browser:{active_browser_profile}",
            browser_profile=active_browser_profile,
        )
    return CredentialResolution(profile_id=None)


def redact_secrets(text: str) -> str:
    return SECRET_PATTERN.sub(r"\1=[REDACTED]", text)


def redact_mapping(data: dict[str, object]) -> dict[str, object]:
    sanitized: dict[str, object] = {}
    for key, value in data.items():
        if key.lower() in SENSITIVE_KEYS:
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = redact_mapping(value)
        elif isinstance(value, str):
            sanitized[key] = redact_secrets(value)
        else:
            sanitized[key] = value
    return sanitized
