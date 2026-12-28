import uuid
from dataclasses import dataclass
from pathlib import Path

from universal_downloader.application.history_service import HistoryService
from universal_downloader.core.errors import LivestreamUnsupportedError
from universal_downloader.core.models.common import (
    DuplicateAction,
    LivestreamStatus,
    OutputKind,
)
from universal_downloader.core.models.download import (
    DownloadPlan,
    SelectionConfig,
)
from universal_downloader.core.models.probe import DownloadableItem, ProbeResult
from universal_downloader.core.ports.environment import FilesystemPort
from universal_downloader.shared.formatting import parse_selection_expression
from universal_downloader.shared.gif import estimate_gif_warning


@dataclass(frozen=True)
class DuplicateMatch:
    item_id: str
    title: str
    target_path: Path
    exists_on_disk: bool
    history_path: str | None


class PlanningService:
    def __init__(
        self,
        filesystem: FilesystemPort,
        history_service: HistoryService,
    ) -> None:
        self._filesystem = filesystem
        self._history = history_service

    def select_items(
        self,
        probe_result: ProbeResult,
        selection_expr: str = "all",
    ) -> tuple[list[DownloadableItem], list[DownloadableItem]]:
        if not probe_result.items:
            return [], []
        indices = parse_selection_expression(selection_expr, len(probe_result.items))
        chosen: list[DownloadableItem] = []
        unavailable: list[DownloadableItem] = []
        for idx in indices:
            item = probe_result.items[idx - 1]
            if item.available:
                chosen.append(item)
            else:
                unavailable.append(item)
        return chosen, unavailable

    def check_duplicates(
        self,
        items: list[DownloadableItem],
        config: SelectionConfig,
    ) -> list[DuplicateMatch]:
        matches: list[DuplicateMatch] = []
        for item in items:
            target = self._filesystem.render_output_path(item, config)
            exists_on_disk = target.exists()
            hist = self._history.find_duplicate(
                normalized_source_id=item.normalized_source_id,
                output_kind=config.output_kind,
                format_name=config.format_name,
            )
            if exists_on_disk or hist is not None:
                matches.append(
                    DuplicateMatch(
                        item_id=item.item_id,
                        title=item.title,
                        target_path=target,
                        exists_on_disk=exists_on_disk,
                        history_path=hist.final_path if hist else None,
                    )
                )
        return matches

    def build_plan(
        self,
        probe_result: ProbeResult,
        config: SelectionConfig,
        selection_expr: str = "all",
        duplicate_decisions: dict[str, DuplicateAction] | None = None,
        confirmed: bool = False,
    ) -> DownloadPlan:
        selected, unavailable = self.select_items(probe_result, selection_expr)
        for item in selected:
            if item.livestream_status in {
                LivestreamStatus.LIVE_ACTIVE,
                LivestreamStatus.SCHEDULED,
            }:
                raise LivestreamUnsupportedError(str(item.livestream_status))

        warnings: list[str] = list(probe_result.warnings)
        if unavailable:
            warnings.append(
                f"{len(unavailable)} unavailable item(s) in selection will be skipped."
            )
        if (
            config.output_kind == OutputKind.AUDIO
            and config.format_name.lower() in {"flac", "wav"}
            and any(
                any(f.is_lossy_source for f in item.formats)
                for item in selected
                if item.formats
            )
        ):
                warnings.append(
                    f"Converting lossy audio to {config.format_name.upper()} increases file size without increasing source quality."
                )

        if config.output_kind == OutputKind.GIF:
            raw_fps = config.provider_options.get("gif_fps", 30)
            fps = int(raw_fps) if str(raw_fps).isdigit() else 30
            raw_width = config.provider_options.get("gif_max_width", 720)
            max_width = int(raw_width) if str(raw_width).isdigit() else 720
            for item in selected:
                gif_warn = estimate_gif_warning(
                    item.duration_seconds,
                    width=item.extensions.get("width")
                    if isinstance(item.extensions.get("width"), int)
                    else None,
                    height=item.extensions.get("height")
                    if isinstance(item.extensions.get("height"), int)
                    else None,
                    fps=fps,
                    max_width=max_width,
                )
                if gif_warn and gif_warn not in warnings:
                    warnings.append(gif_warn)

        est_total = 0
        has_est = False
        is_approx = probe_result.is_approximate_size
        for item in selected:
            if item.formats:
                sizes = [
                    f.estimated_size_bytes
                    for f in item.formats
                    if f.estimated_size_bytes is not None
                ]
                if sizes:
                    est_total += max(sizes)
                    has_est = True
                if any(f.is_approximate_size for f in item.formats):
                    is_approx = True

        return DownloadPlan(
            plan_id=str(uuid.uuid4()),
            probe_provider_id=probe_result.provider_id,
            selected_items=tuple(selected),
            config=config,
            duplicate_decisions=dict(duplicate_decisions or {}),
            destination_dir=config.destination_dir,
            estimated_total_bytes=est_total if has_est else None,
            is_approximate_size=is_approx,
            warnings=tuple(warnings),
            confirmed=confirmed,
        )
