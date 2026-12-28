import logging
import threading
import time
from dataclasses import replace
from urllib.parse import parse_qs, urlparse, urlunparse

from universal_downloader.core.errors import (
    AppError,
    InvalidUrlError,
    UnsupportedSourceError,
)
from universal_downloader.core.events import (
    EventBus,
    ProbeCompleted,
    ProbeStarted,
    SelectionRequired,
)
from universal_downloader.core.models.common import ContentKind
from universal_downloader.core.models.probe import (
    InputRef,
    ProbeRequest,
    ProbeResult,
    ProviderContext,
)
from universal_downloader.core.ports.environment import CredentialPort
from universal_downloader.core.ports.persistence import SettingsRepository
from universal_downloader.core.registry import ComponentRegistry
from universal_downloader.shared.x_url import parse_x_post_url


def normalize_url(raw_url: str) -> str:
    stripped = raw_url.strip()
    if not stripped:
        raise InvalidUrlError("URL cannot be empty.", raw_url)
    parsed = urlparse(stripped)
    scheme = parsed.scheme.lower()
    if scheme in {"magnet", "torrent"}:
        raise InvalidUrlError("Torrent and magnet links are out of scope for MVP.", stripped)
    if scheme not in {"http", "https"} or not parsed.netloc:
        raise InvalidUrlError(
            f"Unsupported or invalid URL: '{stripped}'. Only HTTP and HTTPS are supported.",
            stripped,
        )
    return urlunparse(parsed._replace(scheme=scheme))


def canonical_content_key(
    provider_id: str,
    normalized_url: str,
    include_entries: bool,
    playlist_start: int = 1,
    playlist_end: int | None = None,
) -> str:
    parsed = urlparse(normalized_url)
    host = parsed.netloc.lower()
    query = parse_qs(parsed.query)
    if "youtu.be" in host:
        vid = parsed.path.strip("/").split("/")[0]
        list_id = (query.get("list") or [None])[0]
        if include_entries and list_id and vid:
            return f"{provider_id}:vidlist:{vid}:{list_id}:{playlist_start}:{playlist_end}"
        if vid:
            return f"{provider_id}:video:{vid}"
    if "youtube.com" in host:
        list_id = (query.get("list") or [None])[0]
        vid = (query.get("v") or [None])[0]
        if not vid and parsed.path.startswith("/shorts/"):
            parts = parsed.path.strip("/").split("/")
            if len(parts) >= 2 and parts[1]:
                vid = parts[1]
        if include_entries and list_id and not vid:
            return f"{provider_id}:list:{list_id}:{playlist_start}:{playlist_end}"
        if include_entries and list_id and vid:
            return f"{provider_id}:vidlist:{vid}:{list_id}:{playlist_start}:{playlist_end}"
        if vid:
            return f"{provider_id}:video:{vid}"
    parsed_x = parse_x_post_url(normalized_url)
    if parsed_x is not None:
        return f"{provider_id}:post:{parsed_x.post_id}"
    if not include_entries:
        return f"{provider_id}:single:{normalized_url}"
    if playlist_end is None:
        return f"{provider_id}:url:{normalized_url}"
    return f"{provider_id}:url:{normalized_url}:{playlist_start}:{playlist_end}"


class ProbeService:
    def __init__(
        self,
        registry: ComponentRegistry,
        settings_repo: SettingsRepository,
        credential_port: CredentialPort,
        event_bus: EventBus,
        metadata_ttl_seconds: float = 1800.0,
        formats_ttl_seconds: float = 300.0,
    ) -> None:
        self._registry = registry
        self._settings_repo = settings_repo
        self._credentials = credential_port
        self._event_bus = event_bus
        self._metadata_ttl = metadata_ttl_seconds
        self._formats_ttl = formats_ttl_seconds
        self._cache_lock = threading.Lock()
        self._full_cache: dict[str, tuple[float, ProbeResult]] = {}
        self._preview_cache: dict[str, tuple[float, ProbeResult]] = {}
        self._logger = logging.getLogger("universal_downloader.probe")

    def get_cached_probe(
        self,
        raw_url: str,
        include_entries: bool = True,
        require_full: bool = True,
    ) -> ProbeResult | None:
        try:
            normalized = normalize_url(raw_url)
        except InvalidUrlError:
            return None
        input_ref = InputRef(raw_url=raw_url.strip(), normalized_url=normalized)
        try:
            provider = self._registry.select_provider(input_ref)
        except AppError:
            return None
        key = canonical_content_key(
            provider.manifest.provider_id,
            normalized,
            include_entries=include_entries,
        )
        now = time.monotonic()
        with self._cache_lock:
            full_hit = self._full_cache.get(key)
            if full_hit and (now - full_hit[0]) <= self._formats_ttl:
                return full_hit[1]
            if not require_full:
                prev_hit = self._preview_cache.get(key)
                if prev_hit and (now - prev_hit[0]) <= self._metadata_ttl:
                    return prev_hit[1]
        return None

    def probe(
        self,
        raw_url: str,
        credential_profile_id: str | None = None,
        preferred_provider_id: str | None = None,
        include_entries: bool = True,
        fast_preview: bool = False,
        playlist_start: int = 1,
        playlist_end: int | None = None,
        bypass_cache: bool = False,
    ) -> ProbeResult:
        cls_start = time.perf_counter()
        normalized = normalize_url(raw_url)
        settings = self._settings_repo.load()
        self._registry.configure_providers(
            disabled_providers=settings.disabled_providers,
            priority_overrides=settings.provider_priorities,
        )
        profile_id, cookie_file, browser_profile = self._credentials.resolve(
            credential_profile_id,
            settings.cookie_file_path,
            settings.active_cookie_profile_id,
        )
        cookies_used = bool(cookie_file or browser_profile)
        input_ref = InputRef(
            raw_url=raw_url.strip(),
            normalized_url=normalized,
            credential_profile_id=profile_id,
        )
        provider = self._registry.select_provider(
            input_ref, preferred_provider_id=preferred_provider_id
        )
        url_classification_ms = round((time.perf_counter() - cls_start) * 1000, 2)
        canon_start = time.perf_counter()
        cache_key = canonical_content_key(
            provider.manifest.provider_id,
            normalized,
            include_entries=include_entries,
            playlist_start=playlist_start,
            playlist_end=playlist_end,
        )
        canonicalization_ms = round((time.perf_counter() - canon_start) * 1000, 2)

        if not bypass_cache:
            cache_start = time.perf_counter()
            now = time.monotonic()
            cached_result: ProbeResult | None = None
            with self._cache_lock:
                full_entry = self._full_cache.get(cache_key)
                if full_entry and (now - full_entry[0]) <= self._formats_ttl:
                    cached_result = full_entry[1]
                elif fast_preview:
                    preview_entry = self._preview_cache.get(cache_key)
                    if preview_entry and (now - preview_entry[0]) <= self._metadata_ttl:
                        cached_result = preview_entry[1]
            cache_lookup_ms = round((time.perf_counter() - cache_start) * 1000, 2)
            if cached_result is not None:
                timings = dict(cached_result.extensions.get("timings") or {})
                timings.update(
                    {
                        "url_classification_ms": url_classification_ms,
                        "canonicalization_ms": canonicalization_ms,
                        "cache_lookup_ms": cache_lookup_ms,
                        "provider_probe_ms": 0.0,
                        "first_useful_preview_ms": round(url_classification_ms + canonicalization_ms + cache_lookup_ms, 2),
                        "cache_hit": True,
                        "cookies_used": cookies_used,
                    }
                )
                ext = dict(cached_result.extensions)
                ext["timings"] = timings
                parsed_x = parse_x_post_url(normalized)
                if parsed_x is not None and parsed_x.media_index is not None:
                    ext["highlighted_item_index"] = parsed_x.media_index
                return replace(cached_result, source_url=raw_url.strip(), extensions=ext)

        self._event_bus.publish(ProbeStarted(url=normalized))
        context = ProviderContext(
            credential_profile_id=profile_id,
            cookie_file_path=cookie_file,
            browser_profile=browser_profile,
        )
        probe_start = time.perf_counter()
        result = provider.probe(
            ProbeRequest(
                input_ref=input_ref,
                include_entries=include_entries,
                fast_preview=fast_preview,
                playlist_start=playlist_start,
                playlist_end=playlist_end,
            ),
            context,
        )
        provider_probe_ms = round((time.perf_counter() - probe_start) * 1000, 2)

        if (
            result.content_kind in {ContentKind.UNKNOWN, ContentKind.UNSUPPORTED}
            and not result.items
            and not result.uncertain
        ):
            raise UnsupportedSourceError()
        if result.uncertain:
            self._event_bus.publish(
                SelectionRequired(
                    url=normalized,
                    reason="Content classification is uncertain.",
                )
            )
        elif result.has_video_and_playlist_ambiguity:
            self._event_bus.publish(
                SelectionRequired(
                    url=normalized,
                    reason="Link contains both an individual item and a playlist.",
                )
            )

        is_partial = bool(result.extensions.get("is_partial_preview", False))
        norm_ms = float(result.extensions.get("metadata_normalization_ms") or 0.0)
        stage_timings = result.extensions.get("stage_timings")
        is_playlist = result.content_kind in {ContentKind.PLAYLIST, ContentKind.ALBUM}
        timings = {
            "url_classification_ms": url_classification_ms,
            "canonicalization_ms": canonicalization_ms,
            "provider_probe_ms": provider_probe_ms,
            "metadata_normalization_ms": norm_ms,
            "format_normalization_ms": norm_ms,
            "first_useful_preview_ms": round(url_classification_ms + canonicalization_ms + provider_probe_ms, 2),
            "format_options_ready_ms": None if is_partial else provider_probe_ms,
            "playlist_first_page_ready_ms": provider_probe_ms if (is_playlist and is_partial) else None,
            "playlist_complete_ms": provider_probe_ms if (is_playlist and not is_partial) else None,
            "provider": result.provider_id,
            "content_type": str(result.content_kind),
            "cache_hit": False,
            "item_count": len(result.items),
            "cookies_used": cookies_used,
        }
        if isinstance(stage_timings, dict):
            timings.update(stage_timings)
        ext = dict(result.extensions)
        ext["timings"] = timings
        enriched = replace(result, extensions=ext)

        now = time.monotonic()
        with self._cache_lock:
            if is_partial:
                self._preview_cache[cache_key] = (now, enriched)
            else:
                self._full_cache[cache_key] = (now, enriched)
                self._preview_cache[cache_key] = (now, enriched)
                if not is_playlist:
                    inspect_key = canonical_content_key(
                        provider.manifest.provider_id,
                        normalized,
                        include_entries=True,
                        playlist_start=1,
                        playlist_end=25,
                    )
                    if inspect_key != cache_key:
                        self._full_cache[inspect_key] = (now, enriched)
                        self._preview_cache[inspect_key] = (now, enriched)

        self._logger.info(
            "probe provider=%s content_type=%s items=%s cache_hit=%s cookies_used=%s probe_ms=%.2f",
            result.provider_id,
            result.content_kind,
            len(result.items),
            False,
            cookies_used,
            provider_probe_ms,
        )
        self._event_bus.publish(
            ProbeCompleted(
                url=normalized,
                provider_id=enriched.provider_id,
                content_kind=str(enriched.content_kind),
                item_count=len(enriched.items),
            )
        )
        return enriched
