from urllib.parse import urlparse, urlunparse

from universal_downloader.core.errors import InvalidUrlError, UnsupportedSourceError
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


def normalize_url(raw_url: str) -> str:
    stripped = raw_url.strip()
    if not stripped:
        raise InvalidUrlError("URL cannot be empty.", raw_url)
    parsed = urlparse(stripped)
    scheme = parsed.scheme.lower()
    if scheme in {"magnet", "torrent"}:
        raise InvalidUrlError("Torrent and magnet links are out of scope for MVP.", stripped)
    if scheme not in {"http", "https"} or not parsed.netloc:
        raise InvalidUrlError(f"Unsupported or invalid URL: '{stripped}'. Only HTTP and HTTPS are supported.", stripped)
    return urlunparse(parsed._replace(scheme=scheme))


class ProbeService:
    def __init__(
        self,
        registry: ComponentRegistry,
        settings_repo: SettingsRepository,
        credential_port: CredentialPort,
        event_bus: EventBus,
    ) -> None:
        self._registry = registry
        self._settings_repo = settings_repo
        self._credentials = credential_port
        self._event_bus = event_bus

    def probe(
        self,
        raw_url: str,
        credential_profile_id: str | None = None,
        preferred_provider_id: str | None = None,
        include_entries: bool = True,
    ) -> ProbeResult:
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
        input_ref = InputRef(
            raw_url=raw_url.strip(),
            normalized_url=normalized,
            credential_profile_id=profile_id,
        )
        self._event_bus.publish(ProbeStarted(url=normalized))
        provider = self._registry.select_provider(
            input_ref, preferred_provider_id=preferred_provider_id
        )
        context = ProviderContext(
            credential_profile_id=profile_id,
            cookie_file_path=cookie_file,
            browser_profile=browser_profile,
        )
        result = provider.probe(
            ProbeRequest(input_ref=input_ref, include_entries=include_entries),
            context,
        )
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
        self._event_bus.publish(
            ProbeCompleted(
                url=normalized,
                provider_id=result.provider_id,
                content_kind=str(result.content_kind),
                item_count=len(result.items),
            )
        )
        return result
