"""Command line entry point: ``superagent`` / ``python -m superagent``."""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time

from . import __version__
from . import shell as shell_mod
from .manager import Manager
from .server import start_server
from .updater import Updater


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        prog="superagent",
        description="SuperAgent - a local desktop frontend for mini-code.")
    parser.add_argument("--version", action="store_true",
                        help="print the version and exit")
    parser.add_argument("--port", type=int,
                        default=int(os.environ.get("SUPERAGENT_PORT", "0")),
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
    parser.add_argument("--relaunch", action="store_true",
                        help=argparse.SUPPRESS)
    parser.add_argument("--attach-window-pid", type=int, default=None,
                        help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def _run_mini_code_worker(argv):
    """Entry point for the frozen executable acting as its own Python host.

    A PyInstaller single-file build cannot run ``sys.executable -m
    mini_code_cli`` because ``sys.executable`` is the frozen SuperAgent binary
    itself.  Local sessions therefore spawn ``<superagent> --mini-code-worker
    ...``, which delegates to the bundled mini-code runtime in-process.
    """
    from mini_code_cli import agent_loop
    sys.argv = ["mini-code"] + list(argv)
    result = agent_loop.main()
    return int(result) if isinstance(result, int) else 0


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _relaunch_env():
    """Environment for a re-exec that must extract a fresh PyInstaller bundle."""
    env = dict(os.environ)
    for key in list(env):
        if (key.startswith("_PYI_") or key.startswith("_MEI")
                or key == "PYINSTALLER_RESET_ENVIRONMENT"):
            env.pop(key, None)
    return env


def _wait_for_pid(pid):
    """Wait until the shell/window process ``pid`` exits."""
    while True:
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
            if done == pid:
                return
        except ChildProcessError:
            if not _pid_alive(pid):
                return
        except OSError:
            return
        if not _pid_alive(pid):
            return
        time.sleep(0.5)


def _ask_broker_for_ssh_prompt(prompt):
    import json
    import socket
    host = os.environ.get("SUPERAGENT_SSH_ASKPASS_BROKER_HOST", "")
    port = os.environ.get("SUPERAGENT_SSH_ASKPASS_BROKER_PORT", "")
    token = os.environ.get("SUPERAGENT_SSH_ASKPASS_BROKER_TOKEN", "")
    host_id = os.environ.get("SUPERAGENT_SSH_ASKPASS_HOST_ID", "")
    if not host or not port or not token:
        return None
    try:
        with socket.create_connection((host, int(port)), timeout=15) as sock:
            payload = json.dumps({
                "token": token,
                "host_id": host_id,
                "prompt": prompt,
            }) + "\n"
            sock.sendall(payload.encode("utf-8"))
            sock.settimeout(310)
            data = b""
            while b"\n" not in data:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                data += chunk
            if not data:
                return None
            message = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
            if message.get("cancelled"):
                return None
            return str(message.get("value") or "")
    except Exception:
        return None


def _run_ssh_askpass(prompt_args=()):
    prompt = " ".join(str(item) for item in (prompt_args or ())
                      if str(item).strip()) or "Password:"
    lowered = prompt.lower()
    challenge = any(word in lowered for word in (
        "verification", "one-time", "one time", "otp", "passcode", "code",
        "token", "duo", "challenge", "2fa", "mfa"))
    saved = ""
    path = os.environ.get("SUPERAGENT_SSH_ASKPASS_FILE", "")
    if path:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                saved = handle.read()
        except OSError:
            saved = ""
    answer = None
    if saved and not challenge:
        answer = saved
    else:
        answer = _ask_broker_for_ssh_prompt(prompt)
        if answer is None and saved and not challenge:
            answer = saved
    if answer is None:
        return 1
    sys.stdout.write(answer)
    if not answer.endswith("\n"):
        sys.stdout.write("\n")
    sys.stdout.flush()
    return 0


def main(argv=None):
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "--ssh-askpass":
        return _run_ssh_askpass(raw_argv[1:])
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

    def write_ready_file():
        if not args.ready_file:
            return
        try:
            with open(args.ready_file, "w", encoding="utf-8") as handle:
                handle.write(url + "\n")
        except OSError:
            pass

    write_ready_file()

    def relaunch_process():
        """Re-exec the app on the same port/token after an update."""
        if sys.platform == "win32" and getattr(sys, "frozen", False):
            # The Windows updater helper waits for this process to exit, then
            # replaces the executable and starts the new build.
            try:
                sys.stdout.flush()
                sys.stderr.flush()
            except Exception:
                pass
            os._exit(0)
        window_pid = args.attach_window_pid
        if window_pid is None:
            try:
                window_pid = shell_mod.active_window_pid()
            except Exception:
                window_pid = None
        base = ([sys.executable] if getattr(sys, "frozen", False)
                else [sys.executable, "-m", "superagent"])
        common = ["--host", args.host, "--port", str(port),
                  "--token", server.token]
        if args.server_only or args.shell == "none":
            command = base + common + ["--server-only", "--relaunch"]
        elif window_pid:
            command = base + common + ["--relaunch", "--attach-window-pid",
                                       str(window_pid)]
        else:
            # In-process windows (pywebview) and browser fallback cannot
            # survive exec; start a fresh window on the same URL.
            command = base + common + ["--shell", args.shell]
        try:
            os.execve(command[0], command, _relaunch_env())
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write(
                f"SuperAgent: could not relaunch after update: {exc}\n")

    server.updater = Updater(on_relaunch=relaunch_process)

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

    if args.relaunch and args.attach_window_pid:
        # The existing window survived our exec and reloads on its own; keep
        # serving until the user closes it.
        try:
            _wait_for_pid(args.attach_window_pid)
        except KeyboardInterrupt:
            pass
        cleanup()
        return 0

    if args.server_only or args.shell == "none" or args.relaunch:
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
