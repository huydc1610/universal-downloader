from urllib.parse import urlparse

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.probe import (
    InputRef,
    MatchResult,
    ProviderManifest,
)

GENERIC_YTDLP_MANIFEST = ProviderManifest(
    provider_id="ytdlp.generic",
    display_name="Media Extractor (Generic)",
    version="1.0.0",
    capabilities=frozenset(
        {
            Capability.SINGLE_ITEM,
            Capability.COLLECTION,
            Capability.AUDIO,
            Capability.VIDEO,
            Capability.THUMBNAIL,
            Capability.SUBTITLES,
            Capability.METADATA,
            Capability.LOGIN_REQUIRED,
        }
    ),
    priority=50,
    required_tools=("ffmpeg", "ffprobe"),
)

KNOWN_MEDIA_HOSTS = (
    "soundcloud.com",
    "vimeo.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
    "facebook.com",
    "fb.watch",
    "instagram.com",
    "twitch.tv",
    "dailymotion.com",
    "bandcamp.com",
)


def match_generic_ytdlp(input_ref: InputRef) -> MatchResult:
    host = urlparse(input_ref.normalized_url).netloc.lower()
    if any(host == h or host.endswith(f".{h}") for h in KNOWN_MEDIA_HOSTS):
        return MatchResult(
            provider_id=GENERIC_YTDLP_MANIFEST.provider_id,
            matched=True,
            confidence=0.75,
            reason="Matched supported media platform host.",
        )
    return MatchResult(
        provider_id=GENERIC_YTDLP_MANIFEST.provider_id,
        matched=True,
        confidence=0.25,
        reason="Generic media extractor fallback.",
    )
