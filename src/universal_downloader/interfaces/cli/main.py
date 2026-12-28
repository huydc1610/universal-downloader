import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from universal_downloader import __version__
from universal_downloader.bootstrap import AppContainer, create_app
from universal_downloader.core.errors import AppError
from universal_downloader.core.models.common import (
    ContentKind,
    JobState,
    LivestreamStatus,
    OutputKind,
)
from universal_downloader.core.models.download import DownloadPlan, SelectionConfig
from universal_downloader.interfaces.cli.interactive import (
    print_confirmation_summary,
    print_probe_preview,
    prompt_capability_gap,
    prompt_duplicate_decisions,
    prompt_selection_config,
    prompt_video_or_playlist,
)
from universal_downloader.shared.formatting import format_bytes


def _cmd_status(app: AppContainer) -> int:
    summary = app.api_dispatcher.handle_request(
        {"api_version": "1.0", "id": "cli", "method": "status", "params": {}}
    )
    result = summary.get("result", {})
    assert isinstance(result, dict)
    print(f"Universal Downloader v{__version__}")
    print(f"Data directory: {result.get('app_data_dir')}")
    print(f"Download directory: {result.get('default_download_dir')}")
    print(f"Queue concurrency: {result.get('max_concurrency')}")
    tools = result.get("tools", {})
    assert isinstance(tools, dict)
    for name in ("ffmpeg", "ffprobe"):
        info = tools.get(name, {})
        assert isinstance(info, dict)
        state = "OK" if info.get("available") else f"MISSING ({info.get('error')})"
        print(f"Tool {name}: {state}")
    providers = result.get("providers", [])
    assert isinstance(providers, list)
    print("Providers: " + ", ".join(str(p.get("provider_id")) for p in providers))
    return 0


def _cmd_probe(app: AppContainer, url: str, single_only: bool) -> int:
    res = app.probe_service.probe(url, include_entries=not single_only)
    print_probe_preview(res)
    return 0


def _cmd_download(
    app: AppContainer,
    url: str,
    preset_id: str | None,
    selection_expr: str | None,
    yes: bool,
) -> int:
    settings = app.settings_repo.load()
    probe = app.probe_service.probe(url, include_entries=True)
    if probe.has_video_and_playlist_ambiguity and not yes:
        download_playlist = prompt_video_or_playlist()
        if not download_playlist:
            probe = app.probe_service.probe(url, include_entries=False)

    print_probe_preview(probe)
    if (
        probe.uncertain
        and not yes
        and input("Classification is uncertain. Continue anyway? [y/N]: ").strip().lower() != "y"
    ):
        print("Cancelled.")
        return 0
    if not probe.items:
        print("No downloadable items found.")
        return 1

    if probe.content_kind == ContentKind.LIVESTREAM:
        item = probe.items[0]
        if item.livestream_status != LivestreamStatus.FINISHED_REPLAY:
            print(
                f"Livestream status '{item.livestream_status.value}' is not supported for download in MVP. Retry after the broadcast finishes."
            )
            return 1
        if not yes and input("Detected finished livestream replay. Download replay? [y/N]: ").strip().lower() != "y":
            print("Cancelled.")
            return 0

    chosen_preset = app.preset_service.get_preset(preset_id) if preset_id else None
    is_auto = bool(chosen_preset and chosen_preset.is_automatic) or settings.auto_download_enabled
    remembered = app.preset_service.get_remembered_config(probe.content_kind)
    base_config = (
        chosen_preset.config
        if chosen_preset
        else (
            remembered
            or SelectionConfig(
                output_kind=OutputKind.ORIGINAL_FILE
                if probe.content_kind == ContentKind.DIRECT_FILE
                else OutputKind.AUDIO,
                format_name="original"
                if probe.content_kind == ContentKind.DIRECT_FILE
                else "mp3",
                quality="best" if probe.content_kind == ContentKind.DIRECT_FILE else "320k",
                destination_dir=settings.default_download_dir,
            )
        )
    )

    if chosen_preset is not None:
        missing_caps = app.preset_service.check_capability_gaps(chosen_preset, probe)
        if missing_caps:
            if yes:
                base_config = app.preset_service.strip_unsupported_options(
                    base_config, missing_caps
                )
            else:
                action = prompt_capability_gap(missing_caps)
                if action == "cancel":
                    print("Cancelled.")
                    return 0
                if action == "strip":
                    base_config = app.preset_service.strip_unsupported_options(
                        base_config, missing_caps
                    )
                else:
                    base_config = prompt_selection_config(probe, base_config)
    elif not yes and not is_auto:
        base_config = prompt_selection_config(probe, base_config)

    expr = selection_expr or "all"
    if len(probe.items) > 1 and selection_expr is None and not yes:
        expr = input("Select items (all, range e.g. 1-5, or indices e.g. 1,3) [all]: ").strip() or "all"

    selected_items, _ = app.planning_service.select_items(probe, expr)
    duplicates = app.planning_service.check_duplicates(selected_items, base_config)
    dup_decisions = {}
    if duplicates and not yes:
        dup_decisions = prompt_duplicate_decisions(duplicates)

    plan = app.planning_service.build_plan(
        probe,
        base_config,
        selection_expr=expr,
        duplicate_decisions=dup_decisions,
        confirmed=yes or is_auto,
    )
    if not plan.confirmed:
        print_confirmation_summary(plan)
        if input("Proceed with download? [Y/n]: ").strip().lower() == "n":
            print("Cancelled.")
            return 0
        plan = DownloadPlan(
            plan_id=plan.plan_id,
            probe_provider_id=plan.probe_provider_id,
            selected_items=plan.selected_items,
            config=plan.config,
            duplicate_decisions=plan.duplicate_decisions,
            destination_dir=plan.destination_dir,
            estimated_total_bytes=plan.estimated_total_bytes,
            is_approximate_size=plan.is_approximate_size,
            warnings=plan.warnings,
            confirmed=True,
        )

    app.preset_service.remember_config(probe.content_kind, base_config)
    jobs = app.queue_service.enqueue_plan(plan, is_automatic_preset=is_auto)
    batch_id = jobs[0].batch_id if jobs else None
    finished = app.queue_service.process_pending(batch_id=batch_id)

    completed = [j for j in finished if j.state == JobState.COMPLETED]
    failed = [j for j in finished if j.state == JobState.FAILED]
    skipped = [j for j in finished if j.state == JobState.SKIPPED]
    print(
        f"Summary: {len(completed)} completed, {len(failed)} failed, {len(skipped)} skipped."
    )
    for j in completed:
        print(f"  [OK] {j.final_path}")
        for w in j.warnings:
            print(f"       Warning: {w}")
    for j in failed:
        print(f"  [FAILED] {j.item.title}: {j.error_message}")
    return 0 if not failed else 1


def _cmd_queue(app: AppContainer, args: argparse.Namespace) -> int:
    action = args.queue_action
    if action == "list":
        jobs = app.queue_service.list_jobs()
        if not jobs:
            print("Queue is empty.")
            return 0
        for j in jobs:
            print(
                f"{j.job_id} | {j.state.value} | {j.progress_percent:.1f}% | {j.item.title} -> {j.final_path}"
            )
        return 0
    if action == "run":
        app.queue_service.process_pending()
        return 0
    if action == "pause":
        app.queue_service.pause_job(args.job_id)
        return 0
    if action == "resume":
        app.queue_service.resume_job(args.job_id)
        return 0
    if action == "cancel":
        app.queue_service.cancel_job(args.job_id)
        return 0
    if action == "retry":
        requeued = app.queue_service.retry_jobs(job_id=args.job_id, failed_only=True)
        print(f"Re-queued {len(requeued)} failed job(s).")
        if requeued:
            app.queue_service.process_pending()
        return 0
    return 1


def _cmd_presets(app: AppContainer, args: argparse.Namespace) -> int:
    if args.presets_action == "list":
        for p in app.preset_service.list_presets():
            tag = "built-in" if p.is_builtin else "custom"
            print(
                f"{p.preset_id} ({tag}) | {p.name} | {p.config.output_kind.value} {p.config.format_name} {p.config.quality}"
            )
        return 0
    if args.presets_action == "delete":
        app.preset_service.delete_custom_preset(args.preset_id)
        return 0
    return 1


def _cmd_history(app: AppContainer, args: argparse.Namespace) -> int:
    if args.history_action == "list":
        entries = app.history_service.list_history(query=args.query)
        if not entries:
            print("History is empty.")
            return 0
        for e in entries:
            print(
                f"{e.completed_at} | {e.output_kind.value}:{e.format_name} | {e.title} ({format_bytes(e.file_size_bytes)}) -> {e.final_path}"
            )
        return 0
    if args.history_action == "clear":
        app.history_service.clear_history()
        return 0
    return 1


def _cmd_config(app: AppContainer, args: argparse.Namespace) -> int:
    settings = app.settings_repo.load()
    if args.config_action == "show":
        print(f"default_download_dir: {settings.default_download_dir}")
        print(f"max_concurrency: {settings.max_concurrency}")
        print(f"max_retries: {settings.max_retries}")
        print(f"collision_policy: {settings.collision_policy.value}")
        print(f"auto_download_enabled: {settings.auto_download_enabled}")
        print(f"active_cookie_profile_id: {settings.active_cookie_profile_id}")
        print(f"cookie_file_path: {'configured' if settings.cookie_file_path else None}")
        return 0
    if args.config_action == "set":
        if args.max_concurrency is not None:
            if args.max_concurrency < 1:
                print("Error: max_concurrency must be >= 1.")
                return 2
            settings.max_concurrency = args.max_concurrency
        if args.download_dir is not None:
            settings.default_download_dir = args.download_dir
        if args.cookie_file is not None:
            settings.cookie_file_path = args.cookie_file
        if args.browser_profile is not None:
            settings.active_cookie_profile_id = args.browser_profile
        app.settings_repo.save(settings)
        print("Settings updated.")
        return 0
    return 1


def _cmd_rpc(app: AppContainer) -> int:
    stdout_lock = threading.Lock()

    def on_event(event) -> None:
        with stdout_lock:
            print(json.dumps(event.to_envelope()), flush=True)

    unsubscribe = app.event_bus.subscribe(on_event)
    try:
        for line in sys.stdin:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                req = json.loads(stripped)
            except json.JSONDecodeError as exc:
                resp = {
                    "api_version": "1.0",
                    "id": None,
                    "error": {
                        "code": "ERR_INVALID_JSON",
                        "message": str(exc),
                        "retryable": False,
                        "details": {},
                    },
                }
            else:
                resp = app.api_dispatcher.handle_request(req)
            with stdout_lock:
                print(json.dumps(resp), flush=True)
    finally:
        unsubscribe()
    return 0


def _cmd_serve(app: AppContainer, host: str, port: int) -> int:
    class RpcHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return None

        def _send_cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self._send_cors()
            self.end_headers()

        def do_POST(self) -> None:
            if self.path.rstrip("/") != "/rpc":
                self.send_response(404)
                self._send_cors()
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or "0")
            body = self.rfile.read(length)
            try:
                req = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                resp: dict[str, object] = {
                    "api_version": "1.0",
                    "id": None,
                    "error": {
                        "code": "ERR_INVALID_JSON",
                        "message": str(exc),
                        "retryable": False,
                        "details": {},
                    },
                }
            else:
                resp = app.api_dispatcher.handle_request(req)
            encoded = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self._send_cors()
            self.end_headers()
            self.wfile.write(encoded)

    server = ThreadingHTTPServer((host, port), RpcHandler)
    actual_port = server.server_address[1]
    print(f"Local core RPC server listening on http://{host}:{actual_port}/rpc", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="universal-downloader",
        description="Universal Downloader CLI",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("status", help="Show application and dependency status")

    p_probe = sub.add_parser("probe", help="Probe a URL without downloading")
    p_probe.add_argument("url")
    p_probe.add_argument("--single", action="store_true")

    p_dl = sub.add_parser("download", help="Probe, select, and download a URL")
    p_dl.add_argument("url")
    p_dl.add_argument("--preset", dest="preset_id")
    p_dl.add_argument("--items", dest="selection_expr")
    p_dl.add_argument("--yes", action="store_true")

    p_queue = sub.add_parser("queue", help="Manage download queue")
    q_sub = p_queue.add_subparsers(dest="queue_action", required=True)
    q_sub.add_parser("list")
    q_sub.add_parser("run")
    for act in ("pause", "resume", "cancel"):
        p_act = q_sub.add_parser(act)
        p_act.add_argument("job_id")
    p_retry = q_sub.add_parser("retry")
    p_retry.add_argument("job_id", nargs="?")

    p_presets = sub.add_parser("presets", help="Manage output presets")
    pr_sub = p_presets.add_subparsers(dest="presets_action", required=True)
    pr_sub.add_parser("list")
    pr_del = pr_sub.add_parser("delete")
    pr_del.add_argument("preset_id")

    p_hist = sub.add_parser("history", help="Inspect download history")
    h_sub = p_hist.add_subparsers(dest="history_action", required=True)
    h_list = h_sub.add_parser("list")
    h_list.add_argument("--query")
    h_sub.add_parser("clear")

    p_cfg = sub.add_parser("config", help="View or update settings")
    c_sub = p_cfg.add_subparsers(dest="config_action", required=True)
    c_sub.add_parser("show")
    c_set = c_sub.add_parser("set")
    c_set.add_argument("--max-concurrency", type=int)
    c_set.add_argument("--download-dir")
    c_set.add_argument("--cookie-file")
    c_set.add_argument("--browser-profile")

    sub.add_parser("rpc", help="Run stdio JSON-RPC 1.0 local API loop")

    p_serve = sub.add_parser("serve", help="Run local HTTP JSON-RPC 1.0 bridge for desktop UI")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    return parser


def main(argv: list[str] | None = None, app: AppContainer | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0

    owns_app = app is None
    container = app or create_app()
    try:
        if args.command == "status":
            return _cmd_status(container)
        if args.command == "probe":
            return _cmd_probe(container, args.url, args.single)
        if args.command == "download":
            return _cmd_download(
                container, args.url, args.preset_id, args.selection_expr, args.yes
            )
        if args.command == "queue":
            return _cmd_queue(container, args)
        if args.command == "presets":
            return _cmd_presets(container, args)
        if args.command == "history":
            return _cmd_history(container, args)
        if args.command == "config":
            return _cmd_config(container, args)
        if args.command == "rpc":
            return _cmd_rpc(container)
        if args.command == "serve":
            return _cmd_serve(container, args.host, args.port)
        return 1
    except AppError as exc:
        print(f"Error [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    finally:
        if owns_app:
            container.close()
