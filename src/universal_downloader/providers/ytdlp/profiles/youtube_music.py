from urllib.parse import urlparse

from universal_downloader.core.capabilities import Capability
from universal_downloader.core.models.probe import (
    InputRef,
    MatchResult,
    ProviderManifest,
)

YOUTUBE_MUSIC_MANIFEST = ProviderManifest(
    provider_id="ytdlp.youtube_music",
    display_name="YouTube Music",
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
    priority=300,
    required_tools=("ffmpeg", "ffprobe"),
)


def match_youtube_music(input_ref: InputRef) -> MatchResult:
    host = urlparse(input_ref.normalized_url).netloc.lower()
    if host == "music.youtube.com" or host.endswith(".music.youtube.com"):
        return MatchResult(
            provider_id=YOUTUBE_MUSIC_MANIFEST.provider_id,
            matched=True,
            confidence=0.95,
            reason="Matched YouTube Music domain.",
        )
    return MatchResult(
        provider_id=YOUTUBE_MUSIC_MANIFEST.provider_id,
        matched=False,
        confidence=0.0,
        reason="Not a YouTube Music URL.",
    )
