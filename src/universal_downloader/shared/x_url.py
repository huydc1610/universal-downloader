import re
from dataclasses import dataclass
from urllib.parse import urlparse

X_HOST_NAMES = frozenset(
    {
        "x.com",
        "www.x.com",
        "mobile.x.com",
        "twitter.com",
        "www.twitter.com",
        "mobile.twitter.com",
    }
)

_X_STATUS_RE = re.compile(
    r"^/(?:(?P<user>[A-Za-z0-9_]{1,30})/status|i(?:/web)?/status)/(?P<post_id>\d+)(?:/(?P<media_kind>photo|video)/(?P<media_index>\d+))?/?$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedXUrl:
    post_id: str
    username: str | None
    canonical_url: str
    media_type_hint: str | None = None
    media_index: int | None = None


def is_x_host(url: str) -> bool:
    parsed = urlparse(url.strip())
    return parsed.netloc.lower() in X_HOST_NAMES


def parse_x_post_url(raw_url: str) -> ParsedXUrl | None:
    parsed = urlparse(raw_url.strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    if parsed.netloc.lower() not in X_HOST_NAMES:
        return None
    match = _X_STATUS_RE.match(parsed.path)
    if not match:
        return None
    post_id = match.group("post_id")
    username_raw = match.group("user")
    username = username_raw if username_raw and username_raw.lower() != "i" else None
    media_kind_raw = match.group("media_kind")
    media_type_hint = media_kind_raw.lower() if media_kind_raw else None
    media_index_raw = match.group("media_index")
    media_index = int(media_index_raw) if media_index_raw and int(media_index_raw) >= 1 else None
    user_segment = username or "i"
    canonical_url = f"https://x.com/{user_segment}/status/{post_id}"
    return ParsedXUrl(
        post_id=post_id,
        username=username,
        canonical_url=canonical_url,
        media_type_hint=media_type_hint,
        media_index=media_index,
    )
