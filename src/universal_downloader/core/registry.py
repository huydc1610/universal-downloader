from dataclasses import dataclass

from universal_downloader.core.errors import (
    AmbiguousProviderError,
    UnsupportedSourceError,
)
from universal_downloader.core.models.download import ResolvedResource
from universal_downloader.core.models.probe import InputRef, MatchResult
from universal_downloader.core.ports.processor import Processor
from universal_downloader.core.ports.provider import SourceProvider
from universal_downloader.core.ports.transport import Transport


@dataclass(frozen=True)
class ProviderMatchCandidate:
    provider: SourceProvider
    match: MatchResult
    effective_priority: int


class ComponentRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, SourceProvider] = {}
        self._transports: dict[str, Transport] = {}
        self._processors: dict[str, Processor] = {}
        self._disabled_providers: set[str] = set()
        self._priority_overrides: dict[str, int] = {}

    def register_provider(self, provider: SourceProvider) -> None:
        self._providers[provider.manifest.provider_id] = provider

    def register_transport(self, transport: Transport) -> None:
        self._transports[transport.manifest.transport_id] = transport

    def register_processor(self, processor: Processor) -> None:
        self._processors[processor.manifest.processor_id] = processor

    def configure_providers(
        self,
        disabled_providers: tuple[str, ...] = (),
        priority_overrides: dict[str, int] | None = None,
    ) -> None:
        self._disabled_providers = set(disabled_providers)
        self._priority_overrides = dict(priority_overrides or {})

    def list_providers(self, include_disabled: bool = False) -> list[SourceProvider]:
        providers = []
        for provider_id, provider in self._providers.items():
            enabled = provider.manifest.enabled and provider_id not in self._disabled_providers
            if include_disabled or enabled:
                providers.append(provider)
        providers.sort(
            key=lambda p: self._priority_overrides.get(
                p.manifest.provider_id, p.manifest.priority
            ),
            reverse=True,
        )
        return providers

    def get_provider(self, provider_id: str) -> SourceProvider | None:
        return self._providers.get(provider_id)

    def match_providers(self, input_ref: InputRef) -> list[ProviderMatchCandidate]:
        candidates: list[ProviderMatchCandidate] = []
        for provider in self.list_providers(include_disabled=False):
            result = provider.match(input_ref)
            if result.matched and result.confidence > 0.0:
                prio = self._priority_overrides.get(
                    provider.manifest.provider_id, provider.manifest.priority
                )
                candidates.append(
                    ProviderMatchCandidate(
                        provider=provider,
                        match=result,
                        effective_priority=prio,
                    )
                )
        candidates.sort(
            key=lambda c: (round(c.match.confidence, 4), c.effective_priority),
            reverse=True,
        )
        return candidates

    def select_provider(
        self, input_ref: InputRef, preferred_provider_id: str | None = None
    ) -> SourceProvider:
        if preferred_provider_id:
            chosen = self._providers.get(preferred_provider_id)
            if chosen is not None and preferred_provider_id not in self._disabled_providers:
                return chosen
        candidates = self.match_providers(input_ref)
        if not candidates:
            raise UnsupportedSourceError()
        top = candidates[0]
        tied = [
            c
            for c in candidates
            if round(c.match.confidence, 4) == round(top.match.confidence, 4)
            and c.effective_priority == top.effective_priority
        ]
        if len(tied) > 1:
            raise AmbiguousProviderError([c.provider.manifest.provider_id for c in tied])
        return top.provider

    def list_transports(self) -> list[Transport]:
        return list(self._transports.values())

    def get_transport_for(self, resource: ResolvedResource) -> Transport:
        explicit = self._transports.get(resource.transport_id)
        if explicit is not None and explicit.supports(resource):
            return explicit
        for transport in self._transports.values():
            if transport.supports(resource):
                return transport
        raise UnsupportedSourceError(f"No transport available for '{resource.transport_id}'.")

    def list_processors(self) -> list[Processor]:
        return list(self._processors.values())

    def get_processor(self, processor_id: str) -> Processor | None:
        return self._processors.get(processor_id)
