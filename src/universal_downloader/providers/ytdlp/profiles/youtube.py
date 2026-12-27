from urllib.parse import urlparse

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.probe import (
    InputRef,
    MatchResult,
    ProviderManifest,
)

YOUTUBE_MANIFEST = ProviderManifest(
    provider_id="ytdlp.youtube",
    display_name="YouTube",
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
            Capability.CHAPTERS,
            Capability.LIVESTREAM,
            Capability.LOGIN_REQUIRED,
        }
    ),
    priority=200,
    required_tools=("ffmpeg", "ffprobe"),
)

YOUTUBE_HOSTS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "youtu.be",
        "www.youtu.be",
        "youtube-nocookie.com",
    }
)


def match_youtube(input_ref: InputRef) -> MatchResult:
    host = urlparse(input_ref.normalized_url).netloc.lower()
    if host in YOUTUBE_HOSTS:
        return MatchResult(
            provider_id=YOUTUBE_MANIFEST.provider_id,
            matched=True,
            confidence=0.90,
            reason="Matched YouTube domain.",
        )
    return MatchResult(
        provider_id=YOUTUBE_MANIFEST.provider_id,
        matched=False,
        confidence=0.0,
        reason="Not a YouTube URL.",
    )
