"""Command line entry point: ``superagent`` / ``python -m superagent``."""
from __future__ import annotations

import argparse
import signal
import sys
import threading

from . import __version__
from . import shell as shell_mod
from .manager import Manager
from .server import start_server


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog="superagent",
        description="SuperAgent - a local desktop frontend for mini-code.")
    parser.add_argument("--version", action="store_true",
                        help="print the version and exit")
    parser.add_argument("--port", type=int,
                        default=int(__import__("os").environ.get("SUPERAGENT_PORT", "0")),
                        help="local HTTP port (default: 0 = pick a free port)")
    parser.add_argument("--host", default="127.0.0.1",
                        help="bind address for the local UI server (default 127.0.0.1)")
    parser.add_argument("--server-only", action="store_true",
                        help="run the local server without opening a window")
    parser.add_argument("--shell", default="auto",
                        choices=("auto", "webkit", "pywebview", "chromium",
                                 "browser", "none"),
                        help="native shell backend (default: auto)")
    parser.add_argument("--token", default=None,
                        help="fixed API token (default: random per launch)")
    parser.add_argument("--ready-file", default=None,
                        help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def _run_mini_code_worker(argv):
    """Entry point for the frozen executable acting as its own Python host.

    A PyInstaller single-file build cannot run ``sys.executable -m
    mini_code_cli`` because ``sys.executable`` is the frozen SuperAgent binary
    itself.  Local sessions therefore spawn ``<superagent> --mini-code-worker
    ...``, which delegates to the bundled mini-code runtime in-process.
    """
    from ._vendor.mini_code_cli import agent_loop
    sys.argv = ["mini-code"] + list(argv)
    result = agent_loop.main()
    return int(result) if isinstance(result, int) else 0


def main(argv=None):
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "--mini-code-worker":
        return _run_mini_code_worker(raw_argv[1:])
    args = parse_args(raw_argv)
    if args.version:
        print(f"SuperAgent {__version__}")
        return 0
    manager = Manager()
    try:
        server = start_server(
            manager, host=args.host, port=args.port, token=args.token)
    except OSError as exc:
        sys.stderr.write(f"SuperAgent: could not start local server: {exc}\n")
        return 1
    port = server.server_address[1]
    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{display_host}:{port}/?token={server.token}"
    if args.ready_file:
        try:
            with open(args.ready_file, "w", encoding="utf-8") as handle:
                handle.write(url + "\n")
        except OSError:
            pass

    thread = threading.Thread(target=server.serve_forever,
                              name="superagent-http", daemon=True)
    thread.start()
    stream = sys.stdout if args.server_only else sys.stderr
    stream.write(f"SuperAgent {__version__} listening on {url}\n")
    stream.flush()

    def cleanup():
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
        manager.close_all()

    if args.server_only or args.shell == "none":
        try:
            while True:
                threading.Event().wait(1.0)
        except KeyboardInterrupt:
            pass
        cleanup()
        return 0

    try:
        code = shell_mod.launch_window(url, mode=args.shell)
    except KeyboardInterrupt:
        code = 0
        cleanup()
        return code
    if code is None:
        # No window backend available: keep serving until interrupted so the
        # user can still open the printed URL in a browser.
        stream.write("No native window backend found; press Ctrl+C to quit.\n")
        stream.flush()
        try:
            while True:
                threading.Event().wait(1.0)
        except KeyboardInterrupt:
            pass
    cleanup()
    return int(code or 0)


if __name__ == "__main__":
    raise SystemExit(main())
