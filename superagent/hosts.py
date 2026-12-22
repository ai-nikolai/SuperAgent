"""Host transports for running ``mini-code --protocol`` locally or over SSH.

A host is just a recipe for spawning a bidirectional NDJSON stream to
mini-code.  Both transports expose the same abstraction - a subprocess whose
stdin is the command stream and whose stdout is the event stream - so the rest
of SuperAgent is completely transport-agnostic.

Remote SSH design
-----------------
* We use the system ``ssh`` binary with ``BatchMode=yes`` and connection
  liveness options, plus a ControlMaster socket (shared, short-lived) so
  multiple sessions to the same host reuse one TCP connection.
* The remote command runs from the configured working directory with
  ``--allowed-dir`` pointing at it.
* How to invoke mini-code remotely is auto-detected once per host: an installed
  ``mini-code`` script, an importable ``mini_code_cli`` module, or the uploaded
  zero-dependency zipapp at ``~/.local/share/superagent/mini_code.pyz``.
* Because mini-code has no runtime dependencies, installing it remotely is a
  single file upload (``install_remote_zipapp``).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading

from . import config as config_mod

WORKDIR_PLACEHOLDER = "__SUPERAGENT_WORKDIR__"
_MARKER_MINI_CODE = "mini-code"
_MARKER_NONE = "NONE"

# Common tool locations that GUI-launched macOS apps (and minimal remote
# non-interactive shells) do not inherit from a login shell.
_DEFAULT_PATH_ENTRIES = (
    "~/.local/bin",
    "~/bin",
    "~/.cargo/bin",
    "~/.pyenv/shims",
    "/opt/homebrew/bin",
    "/opt/homebrew/sbin",
    "/usr/local/bin",
    "/usr/local/sbin",
    "/opt/local/bin",
    "/opt/local/sbin",
)
_REMOTE_PATH_EXPORT = (
    'export PATH="$HOME/.local/bin:$HOME/bin:$HOME/.cargo/bin:'
    '$HOME/.pyenv/shims:/opt/homebrew/bin:/opt/homebrew/sbin:'
    '/usr/local/bin:/usr/local/sbin:/opt/local/bin:/opt/local/sbin:$PATH"'
)


def _augment_path(path_value=None):
    """Append common tool directories to PATH without replacing existing ones."""
    entries = [entry for entry in str(path_value or "").split(os.pathsep)
               if entry]
    seen = set(entries)
    for entry in _DEFAULT_PATH_ENTRIES:
        value = os.path.expanduser(entry)
        if value not in seen:
            entries.append(value)
            seen.add(value)
    return os.pathsep.join(entries)


class HostError(RuntimeError):
    """A host configuration, connection or remote bootstrap failure."""


# Active dynamic askpass broker (set by the local SuperAgent server).
_ASKPASS_BROKER = None


def set_askpass_broker(host, port, token):
    global _ASKPASS_BROKER
    _ASKPASS_BROKER = {
        "host": str(host),
        "port": int(port),
        "token": str(token),
    }


def clear_askpass_broker():
    global _ASKPASS_BROKER
    _ASKPASS_BROKER = None


# ---------------------------------------------------------------------------
# SSH password / passphrase support (SSH_ASKPASS)
# ---------------------------------------------------------------------------

def _cache_root():
    override = os.environ.get("SUPERAGENT_CACHE")
    path = override or os.path.join(os.path.expanduser("~"), ".cache",
                                    "superagent")
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        path = tempfile.gettempdir()
    return path


def _askpass_wrapper():
    """Create/return an executable askpass helper invoking SuperAgent."""
    if getattr(sys, "frozen", False):
        body = f"exec {shlex.quote(sys.executable)} --ssh-askpass \"$@\"\n"
        key = "frozen:" + sys.executable
    else:
        package_parent = os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))
        body = (f"cd {shlex.quote(package_parent)} || exit 1\n"
                f"exec {shlex.quote(sys.executable)} -m superagent "
                "--ssh-askpass \"$@\"\n")
        key = f"source:{sys.executable}:{package_parent}"
    content = "#!/bin/sh\n" + body
    digest = hashlib.sha1(content.encode("utf-8")).hexdigest()[:12]
    path = os.path.join(_cache_root(), f"ssh-askpass-{digest}.sh")
    if not os.path.isfile(path):
        tmp = path + f".tmp-{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp, 0o700)
        try:
            os.replace(tmp, path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return path


def _prepare_ssh_env(host):
    """Return ``(env, password_file)`` for password-authenticated SSH.

    A saved password is provided from a mode-0600 temporary file. When the
    dynamic broker is available, ssh can also ask the UI for passwords, key
    passphrases, OTPs and other keyboard-interactive challenges on demand.
    """
    password = str((host or {}).get("ssh_password") or "")
    broker = dict(_ASKPASS_BROKER) if _ASKPASS_BROKER else None
    if not password and not broker:
        return None, None
    pass_path = None
    try:
        if password:
            fd, pass_path = tempfile.mkstemp(
                prefix="ssh-pass-", suffix=".txt", dir=_cache_root())
            os.chmod(pass_path, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(password)
        wrapper = _askpass_wrapper()
    except Exception:
        if pass_path:
            try:
                os.unlink(pass_path)
            except OSError:
                pass
        raise
    env = dict(os.environ)
    env["SSH_ASKPASS"] = str(wrapper)
    env["SSH_ASKPASS_REQUIRE"] = "force"
    env.setdefault("DISPLAY", ":0")
    env["SUPERAGENT_SSH_ASKPASS_HOST_ID"] = str((host or {}).get("id") or "")
    if pass_path:
        env["SUPERAGENT_SSH_ASKPASS_FILE"] = pass_path
    if broker:
        env["SUPERAGENT_SSH_ASKPASS_BROKER_HOST"] = broker["host"]
        env["SUPERAGENT_SSH_ASKPASS_BROKER_PORT"] = str(broker["port"])
        env["SUPERAGENT_SSH_ASKPASS_BROKER_TOKEN"] = broker["token"]
    return env, pass_path


def _schedule_cleanup(path, delay=300.0):
    if not path:
        return
    def cleanup():
        try:
            os.unlink(path)
        except OSError:
            pass
    timer = threading.Timer(delay, cleanup)
    timer.daemon = True
    timer.start()


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------

def host_workdir(host, workdir=None):
    value = str(workdir or host.get("workdir")
                or host.get("remote_working_dir") or "").strip()
    if not value:
        value = "~" if host.get("kind") == "ssh" else os.path.expanduser("~")
    return value


def expand_local_path(path):
    return os.path.abspath(os.path.expanduser(str(path)))


def build_mc_args(workdir=None, resume_session=None, options=None,
                  host=None):
    """Build mini-code CLI arguments for a protocol session.

    ``workdir`` defaults to the placeholder token that the remote builder
    expands to the shell-resolved working directory.
    """
    options = options or {}
    args = ["--protocol", "--allowed-dir", workdir or WORKDIR_PLACEHOLDER]
    if resume_session:
        args += ["--restore-session", str(resume_session)]
    flag_map = [
        ("ask_permission", "--ask-permission"),
        ("sudo", "--sudo"),
        ("enable_shell", "--enable-shell"),
        ("full_file_access", "--full-file-access"),
        ("plan", "--plan"),
        ("enable_subagents", "--enable-subagents"),
        ("background", "--background"),
        ("dynamic_todo_tracking", "--dynamic-todo-tracking"),
        ("auto_mode", "--auto-mode"),
        ("scratchpad", "--scratchpad"),
        ("skills", "--skills"),
        ("strict_verify", "--strict-verify"),
        ("allow_nudge", "--allow-nudge"),
    ]
    for key, flag in flag_map:
        if options.get(key):
            args.append(flag)
    if options.get("plan_strategy"):
        args += ["--plan-strategy", str(options["plan_strategy"])]
    if options.get("compaction_strategy"):
        args += ["--compaction-strategy", str(options["compaction_strategy"])]
    if options.get("model"):
        args += ["--model", str(options["model"])]
    if options.get("url"):
        args += ["--url", str(options["url"])]
    if options.get("api_key"):
        args += ["--api-key", str(options["api_key"])]
    if options.get("max_tokens") not in (None, ""):
        args += ["--max-tokens", str(options["max_tokens"])]
    extra = str(options.get("extra_args") or "").strip()
    if extra:
        args += shlex.split(extra)
    host_extra = str((host or {}).get("extra_args") or "").strip()
    if host_extra:
        args += shlex.split(host_extra)
    return args


# ---------------------------------------------------------------------------
# local transport
# ---------------------------------------------------------------------------

_PYTHON_CACHE = {}


def _python_usable(path, min_version=(3, 10)):
    if not path:
        return False
    try:
        key = (path, min_version)
        if key in _PYTHON_CACHE:
            return _PYTHON_CACHE[key]
        out = subprocess.run(
            [path, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True, text=True, timeout=5)
        if out.returncode != 0:
            _PYTHON_CACHE[key] = False
            return False
        major, minor = (int(x) for x in out.stdout.strip().split("."))
        ok = (major, minor) >= min_version
        _PYTHON_CACHE[key] = ok
        return ok
    except Exception:
        _PYTHON_CACHE[key] = False
        return False


def pick_local_python(host=None):
    configured = str((host or {}).get("python") or "").strip()
    if configured:
        resolved = shutil.which(
            os.path.expanduser(configured),
            path=_augment_path(os.environ.get("PATH", ""))) or configured
        return resolved
    if sys.version_info >= (3, 10):
        return sys.executable
    for candidate in ("python3.13", "python3.12", "python3.11", "python3.10",
                      "python3"):
        found = shutil.which(candidate)
        if found and _python_usable(found):
            return found
    return sys.executable


def installed_mini_code_source():
    """Return the parent directory of the installed mini-code package.

    SuperAgent depends on the pinned ``mini-code-cli`` distribution, so the
    package is importable (or bundled by PyInstaller) in every install.
    """
    try:
        import mini_code_cli
        package = os.path.dirname(os.path.abspath(mini_code_cli.__file__))
    except Exception:
        return None
    if os.path.isfile(os.path.join(package, "protocol.py")):
        return os.path.dirname(package)
    return None


# Backwards-compatible name used by older callers/tests.
bundled_mini_code_source = installed_mini_code_source


def resolve_local_source(host=None, config=None):
    """Return a mini-code source directory when one is available locally.

    Explicit checkouts and the development sibling layout are preferred so a
    local checkout can be used during mini-code development; otherwise the
    installed pinned distribution is used.
    """
    candidates = []
    if host and host.get("mini_code_source"):
        candidates.append(host["mini_code_source"])
    candidates.append(os.environ.get("MINI_CODE_PATH", ""))
    if config:
        candidates.append(config.get("mini_code_source", ""))
    # Sibling checkout (development layout: .../SuperAgent + .../mini-code-cli)
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates.append(os.path.join(os.path.dirname(repo_root), "mini-code-cli"))
    for candidate in candidates:
        if not candidate:
            continue
        path = expand_local_path(candidate)
        package = os.path.join(path, "mini_code_cli")
        # SuperAgent requires the headless protocol runtime; an older checkout
        # without mini_code_cli/protocol.py must not shadow the installed one.
        if (os.path.isdir(package)
                and os.path.isfile(os.path.join(package, "protocol.py"))):
            return path
    return installed_mini_code_source()


def resolve_local_invocation(host, config=None):
    """Return ``(argv_prefix, extra_env)`` for invoking mini-code locally."""
    host = host or {}
    python = pick_local_python(host)
    env = {}
    command = str(host.get("mini_code_command") or "").strip()
    if command:
        return shlex.split(command), env
    if getattr(sys, "frozen", False):
        # PyInstaller single-file build: the executable hosts the bundled
        # mini-code runtime through its hidden worker mode.
        return [sys.executable, "--mini-code-worker"], env
    source = resolve_local_source(host, config)
    if source:
        # Explicit checkouts need PYTHONPATH; an installed distribution works
        # with a plain module invocation.
        installed = installed_mini_code_source()
        if installed is None or os.path.realpath(source) != os.path.realpath(installed):
            env["PYTHONPATH"] = source + (
                os.pathsep + os.environ["PYTHONPATH"]
                if os.environ.get("PYTHONPATH") else "")
        return [python, "-m", "mini_code_cli"], env
    found = shutil.which(
        "mini-code", path=_augment_path(os.environ.get("PATH", "")))
    if found:
        return [found], env
    # Last resort: let Python report a helpful ModuleNotFoundError if the
    # package happens to be importable from the interpreter's environment.
    return [python, "-m", "mini_code_cli"], env


def _local_env(host, config):
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.update({str(k): str(v)
                for k, v in (host.get("environment") or {}).items()})
    env["PATH"] = _augment_path(env.get("PATH", ""))
    command, extra = resolve_local_invocation(host, config)
    if extra.get("PYTHONPATH"):
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = extra["PYTHONPATH"] + (
            os.pathsep + existing if existing else "")
    return env


# ---------------------------------------------------------------------------
# SSH transport
# ---------------------------------------------------------------------------

_REMOTE_SPEC_CACHE = {}
_REMOTE_SPEC_LOCK = threading.Lock()


def remote_zipapp_rel(host):
    value = str((host or {}).get("remote_zipapp")
                or config_mod.DEFAULT_REMOTE_ZIPAPP).strip()
    if value.startswith("~/"):
        value = value[2:]
    elif value == "~":
        value = ""
    return value


def remote_path_expr(host):
    rel = remote_zipapp_rel(host)
    if os.path.isabs(rel):
        return shlex.quote(rel)
    if not rel:
        return '"$HOME"'
    return '"$HOME"/' + shlex.quote(rel)


def remote_workdir_expr(workdir):
    value = str(workdir or "").strip()
    if value == "~":
        return '"$HOME"'
    if value.startswith("~/"):
        return '"$HOME"/' + shlex.quote(value[2:])
    return shlex.quote(value)


def _ssh_control_path(host):
    target = str(host.get("ssh_target") or "")
    port = str(host.get("port") or "")
    identity = str(host.get("identity_file") or "")
    digest = hashlib.sha1(
        f"{target}|{port}|{identity}".encode("utf-8")).hexdigest()[:10]
    base = "/tmp" if os.path.isdir("/tmp") else tempfile.gettempdir()
    return os.path.join(base, f"superagent-ssh-{os.getuid()}-{digest}.sock")


def ssh_base_command(host):
    target = str(host.get("ssh_target") or "").strip()
    if not target:
        raise HostError("SSH host has no target (expected user@host or alias)")
    command = ["ssh", "-T"]
    has_saved_password = bool(str(host.get("ssh_password") or ""))
    if has_saved_password or _ASKPASS_BROKER is not None:
        # Password/passphrase or dynamic interactive auth needs the askpass
        # helper; BatchMode would refuse to ask at all.
        prompts = 3 if (_ASKPASS_BROKER is not None
                        and not has_saved_password) else 1
        command += ["-o", "BatchMode=no",
                    "-o", f"NumberOfPasswordPrompts={prompts}"]
    else:
        command += ["-o", "BatchMode=yes"]
    command += [
        "-o", "ConnectTimeout=10",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=3",
        "-o", "StrictHostKeyChecking=accept-new",
    ]
    control = _ssh_control_path(host)
    command += [
        "-o", "ControlMaster=auto",
        "-o", f"ControlPath={control}",
        "-o", "ControlPersist=60",
    ]
    port = host.get("port")
    if port:
        command += ["-p", str(int(port))]
    identity = str(host.get("identity_file") or "").strip()
    if identity:
        command += ["-i", os.path.expanduser(identity)]
    options = host.get("ssh_options") or ""
    if isinstance(options, str):
        command += shlex.split(options)
    elif isinstance(options, (list, tuple)):
        command += [str(item) for item in options]
    command.append(target)
    return command


def _remote_spec_key(host):
    return (
        host.get("ssh_target"), host.get("port"), host.get("identity_file"),
        host.get("ssh_options"), host.get("python"),
        host.get("mini_code_command"), host.get("remote_zipapp"),
    )


def clear_remote_cache(host_id=None):
    with _REMOTE_SPEC_LOCK:
        if host_id is None:
            _REMOTE_SPEC_CACHE.clear()
            return
        # Cache is keyed by fields; caller usually clears everything.
        _REMOTE_SPEC_CACHE.clear()


def _ssh_run(host, remote_script, timeout=20, input_data=None):
    command = ssh_base_command(host) + [remote_script]
    env, pass_file = _prepare_ssh_env(host)
    try:
        return subprocess.run(
            command, input=input_data, capture_output=True, timeout=timeout,
            env=env)
    except FileNotFoundError as exc:
        raise HostError("ssh executable not found on this machine") from exc
    except subprocess.TimeoutExpired as exc:
        raise HostError(
            f"ssh to {host.get('ssh_target')} timed out after {timeout}s"
        ) from exc
    finally:
        if pass_file:
            try:
                os.unlink(pass_file)
            except OSError:
                pass


def _probe_script(host):
    zip_expr = remote_path_expr(host)
    configured = str(host.get("python") or "").strip()
    if configured:
        pythons = shlex.quote(configured)
    else:
        pythons = "python3 python3.13 python3.12 python3.11 python3.10"
    return "\n".join([
        _REMOTE_PATH_EXPORT,
        'if command -v mini-code >/dev/null 2>&1; then echo mini-code; exit 0; fi',
        f"for py in {pythons}; do",
        '  if [ -x "$py" ] || command -v "$py" >/dev/null 2>&1; then',
        '    if "$py" -c "import mini_code_cli" >/dev/null 2>&1; then',
        '      printf "module:%s\\n" "$py"; exit 0',
        '    fi',
        f'    if [ -f {zip_expr} ]; then',
        '      printf "zipapp:%s\\n" "$py"; exit 0',
        '    fi',
        '  fi',
        'done',
        'echo NONE',
    ])


def resolve_remote_spec(host, timeout=15, refresh=False):
    """Determine how to invoke mini-code on an SSH host (cached)."""
    custom = str(host.get("mini_code_command") or "").strip()
    if custom:
        return {"type": "custom", "command": custom}
    key = _remote_spec_key(host)
    with _REMOTE_SPEC_LOCK:
        cached = _REMOTE_SPEC_CACHE.get(key)
    if cached and not refresh:
        return dict(cached)
    result = _ssh_run(host, _probe_script(host), timeout=timeout)
    output = (result.stdout or b"").decode("utf-8", "replace")
    error = (result.stderr or b"").decode("utf-8", "replace")
    if result.returncode != 0 and not output.strip():
        detail = (error or "no output").strip()
        if "Permission denied" in detail:
            if str(host.get("ssh_password") or ""):
                detail += ("\nHint: the saved SSH password was rejected; check it "
                           "or use an SSH key/agent for this host.")
            else:
                detail += ("\nHint: no SSH password is saved for this host. Edit "
                           "the host (Hosts panel) and enter the password, or "
                           "configure an SSH key/agent.")
        raise HostError(
            f"ssh probe failed ({result.returncode}): {detail[:700]}")
    marker = ""
    for line in output.splitlines():
        line = line.strip()
        if line:
            marker = line
    if marker == _MARKER_NONE or not marker:
        raise HostError(
            f"mini-code was not found on {host.get('ssh_target')}. "
            "Install it on the remote host or use 'Install mini-code' in "
            "SuperAgent's Hosts panel.")
    if marker == _MARKER_MINI_CODE:
        spec = {"type": "mini-code", "command": "mini-code"}
    elif marker.startswith("module:"):
        spec = {"type": "module", "python": marker.split(":", 1)[1]}
    elif marker.startswith("zipapp:"):
        spec = {"type": "zipapp", "python": marker.split(":", 1)[1]}
    else:
        raise HostError(f"unexpected remote probe output: {marker[:200]}")
    with _REMOTE_SPEC_LOCK:
        _REMOTE_SPEC_CACHE[key] = dict(spec)
    return spec


def remote_spec_command(spec, host, args):
    """Render the remote command + quoted args as a shell fragment."""
    def quoted_args():
        parts = []
        for arg in args:
            if arg == WORKDIR_PLACEHOLDER:
                parts.append('"$WD"')
            else:
                parts.append(shlex.quote(str(arg)))
        return " ".join(parts)
    suffix = quoted_args()
    if spec.get("type") in ("custom", "mini-code"):
        base = spec.get("command") or "mini-code"
        return f"{base} {suffix}".strip()
    python = shlex.quote(spec.get("python") or "python3")
    if spec.get("type") == "module":
        return f"{python} -m mini_code_cli {suffix}".strip()
    if spec.get("type") == "zipapp":
        return f"{python} {remote_path_expr(host)} {suffix}".strip()
    raise HostError(f"unknown remote mini-code invocation {spec!r}")


def _remote_env_prefix(host):
    parts = []
    for key, value in (host.get("environment") or {}).items():
        parts.append(f"export {key}={shlex.quote(str(value))}")
    return "; ".join(parts)


def _remote_script(host, spec, workdir, mc_args):
    expr = remote_workdir_expr(workdir)
    lines = [
        f"WD={expr}",
        'cd "$WD" || exit 1',
        _REMOTE_PATH_EXPORT,
    ]
    env_prefix = _remote_env_prefix(host)
    if env_prefix:
        lines.append(env_prefix)
    lines.append(f"exec {remote_spec_command(spec, host, mc_args)}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# unified spawn / probe / session listing
# ---------------------------------------------------------------------------

def spawn_spec(host, config, workdir=None, resume_session=None, options=None):
    """Return subprocess spec for a protocol session on ``host``."""
    workdir = host_workdir(host, workdir)
    if host.get("kind") == "local":
        resolved_workdir = expand_local_path(workdir)
        argv, _extra = resolve_local_invocation(host, config)
        args = build_mc_args(resolved_workdir, resume_session=resume_session,
                             options=options, host=host)
        cmd = list(argv) + args
        return {
            "kind": "local",
            "cmd": cmd,
            "env": _local_env(host, config),
            "cwd": resolved_workdir,
            "workdir": resolved_workdir,
            "display": " ".join(shlex.quote(x) for x in cmd),
            "remote_spec": None,
        }
    if host.get("kind") == "ssh":
        spec = resolve_remote_spec(host)
        args = build_mc_args(WORKDIR_PLACEHOLDER,
                             resume_session=resume_session,
                             options=options, host=host)
        script = _remote_script(host, spec, workdir, args)
        cmd = ssh_base_command(host) + [script]
        env, pass_file = _prepare_ssh_env(host)
        if pass_file:
            _schedule_cleanup(pass_file)
        return {
            "kind": "ssh",
            "cmd": cmd,
            "env": env,
            "cwd": None,
            "workdir": workdir,
            "display": f"ssh {host.get('ssh_target')} ({spec.get('type')})",
            "remote_spec": spec,
        }
    raise HostError(f"unknown host kind {host.get('kind')!r}")


def probe_host(host, config, timeout=20):
    """Test a host and return a diagnostic dict ``{ok, detail, command}``."""
    try:
        workdir = host_workdir(host)
        if host.get("kind") == "local":
            resolved_workdir = expand_local_path(workdir)
            argv, _ = resolve_local_invocation(host, config)
            if not os.path.isdir(resolved_workdir):
                return {"ok": False,
                        "detail": f"working directory does not exist: {resolved_workdir}"}
            executable = argv[0]
            if os.path.sep in executable:
                if not os.path.isfile(executable):
                    return {"ok": False, "detail": f"interpreter not found: {executable}"}
            elif shutil.which(
                    executable,
                    path=_augment_path(os.environ.get("PATH", ""))) is None:
                return {"ok": False, "detail": f"command not found: {executable}"}
            command = " ".join(shlex.quote(x) for x in argv)
            result = subprocess.run(
                argv + ["--help"], capture_output=True, text=True,
                env=_local_env(host, config), cwd=resolved_workdir, timeout=timeout)
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or "").strip()[:400]
                return {"ok": False,
                        "detail": f"mini-code failed to start: {detail or result.returncode}"}
            return {"ok": True,
                    "detail": f"local mini-code ready in {resolved_workdir}",
                    "command": command}
        if host.get("kind") == "ssh":
            spec = resolve_remote_spec(host, timeout=timeout, refresh=True)
            script = "\n".join([
                f"WD={remote_workdir_expr(workdir)}",
                'cd "$WD" || exit 1',
                _REMOTE_PATH_EXPORT,
                f"exec {remote_spec_command(spec, host, ['--help'])}",
            ])
            result = _ssh_run(host, script, timeout=timeout)
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or b"").decode(
                    "utf-8", "replace").strip()[:400]
                return {"ok": False,
                        "detail": f"mini-code failed on remote host: {detail or result.returncode}"}
            if spec.get("type") == "custom":
                command = spec.get("command")
            elif spec.get("type") == "mini-code":
                command = "mini-code"
            elif spec.get("type") == "module":
                command = f"{spec.get('python')} -m mini_code_cli"
            else:
                command = f"{spec.get('python')} {remote_path_expr(host)}"
            return {"ok": True,
                    "detail": f"connected to {host.get('ssh_target')}; mini-code ready",
                    "command": command}
        return {"ok": False, "detail": "unknown host kind"}
    except HostError as exc:
        return {"ok": False, "detail": str(exc)}
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": f"timed out after {timeout}s"}
    except Exception as exc:  # noqa: BLE001 - diagnostics should not crash
        return {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}


def list_host_sessions(host, config, workdir=None, timeout=25):
    """Run ``mini-code --list-sessions`` on a host and return sessions."""
    workdir = host_workdir(host, workdir)
    extra_args = shlex.split(str(host.get("extra_args") or "").strip())
    if host.get("kind") == "local":
        resolved_workdir = expand_local_path(workdir)
        argv, _ = resolve_local_invocation(host, config)
        cmd = argv + ["--list-sessions", "--allowed-dir", resolved_workdir] + extra_args
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True,
                env=_local_env(host, config), cwd=resolved_workdir,
                timeout=timeout)
        except FileNotFoundError as exc:
            raise HostError(f"mini-code command not found: {argv[0]}") from exc
        except subprocess.TimeoutExpired as exc:
            raise HostError("listing sessions timed out") from exc
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()[:500]
            raise HostError(f"could not list sessions: {detail or result.returncode}")
        return _parse_session_list(result.stdout)
    if host.get("kind") == "ssh":
        spec = resolve_remote_spec(host)
        args = ["--list-sessions", "--allowed-dir", WORKDIR_PLACEHOLDER] + extra_args
        script = _remote_script(host, spec, workdir, args)
        result = _ssh_run(host, script, timeout=timeout)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or b"").decode(
                "utf-8", "replace").strip()[:500]
            raise HostError(f"could not list remote sessions: {detail or result.returncode}")
        return _parse_session_list(result.stdout.decode("utf-8", "replace"))
    raise HostError("unknown host kind")


def _parse_session_list(output):
    text = (output or "").strip()
    if not text:
        return []
    # The CLI prints one JSON object; tolerate stray preceding log lines by
    # taking the last line that parses as JSON.
    data = None
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
            break
        except ValueError:
            continue
    if not isinstance(data, dict):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise HostError("could not parse session list from mini-code") from exc
    if not isinstance(data, dict):
        raise HostError("unexpected session list payload")
    sessions = data.get("sessions")
    return sessions if isinstance(sessions, list) else []


def _clear_local_last_session_pointer(allowed_dir, session_path):
    if not allowed_dir:
        return
    pointer = os.path.join(os.path.expanduser(str(allowed_dir)),
                           ".mini", "last_session.json")
    try:
        with open(pointer, "r", encoding="utf-8") as handle:
            recorded = json.load(handle).get("session_dir")
    except (OSError, ValueError, AttributeError):
        return
    if not recorded:
        return
    try:
        if os.path.abspath(os.path.expanduser(str(recorded))) != os.path.abspath(session_path):
            return
        os.unlink(pointer)
    except OSError:
        pass


def delete_host_session(host, config, session_id, workdir=None, timeout=25):
    """Delete one saved mini-code session directory on a host."""
    session_id = str(session_id or "").strip()
    if not session_id:
        raise HostError("session id is required")
    sessions = list_host_sessions(host, config, workdir=workdir,
                                  timeout=timeout)
    row = next((item for item in sessions
                if isinstance(item, dict)
                and str(item.get("id") or "") == session_id), None)
    if row is None:
        raise HostError(f"session {session_id!r} was not found on this host")
    path = str(row.get("path") or "").strip()
    if not path or os.path.basename(os.path.normpath(path)) != session_id:
        raise HostError("refusing to delete an invalid session path")
    allowed = str(row.get("allowed_dir") or "")
    if host.get("kind") == "local":
        if not os.path.isdir(path):
            raise HostError(f"session directory not found: {path}")
        try:
            shutil.rmtree(path)
        except OSError as exc:
            raise HostError(f"could not delete session: {exc}") from exc
        _clear_local_last_session_pointer(allowed, path)
        return {"ok": True, "id": session_id}
    if host.get("kind") == "ssh":
        lines = [
            f"target={shlex.quote(path)}",
            f'case "$target" in */{shlex.quote(session_id)}) ;; '
            '*) echo "invalid session path" >&2; exit 3 ;; esac',
            'if [ ! -d "$target" ]; then '
            'echo "session directory not found" >&2; exit 4; fi',
            'rm -rf -- "$target"',
        ]
        if allowed:
            pointer = os.path.join(allowed, ".mini", "last_session.json")
            lines += [
                f"ptr={shlex.quote(pointer)}",
                'if [ -f "$ptr" ] && grep -F -- "$target" "$ptr" '
                '>/dev/null 2>&1; then rm -f -- "$ptr"; fi',
            ]
        result = _ssh_run(host, "\n".join(lines), timeout=timeout)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or b"").decode(
                "utf-8", "replace").strip()[:400]
            raise HostError(
                f"could not delete remote session: {detail or result.returncode}")
        return {"ok": True, "id": session_id}
    raise HostError("unknown host kind")


def _extract_exported_session(payload, temp_root, session_id):
    import io
    import tarfile
    try:
        archive = tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz")
    except tarfile.TarError as exc:
        raise HostError(f"remote session archive is unreadable: {exc}") from exc
    with archive:
        for member in archive.getmembers():
            name = str(member.name or "").replace("\\", "/")
            parts = [part for part in name.split("/")
                     if part not in ("", ".")]
            if not parts or parts[0] != session_id or ".." in parts:
                continue
            target = os.path.join(temp_root, *parts)
            if member.isdir():
                os.makedirs(target, exist_ok=True)
            elif member.isfile():
                os.makedirs(os.path.dirname(target), exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    continue
                with open(target, "wb") as handle:
                    shutil.copyfileobj(source, handle)
    return os.path.join(temp_root, session_id)


def export_host_session(host, config, session_id, local_workdir, timeout=120):
    """Copy a remote SSH session's files into the local session cache."""
    import time
    if host.get("kind") != "ssh":
        raise HostError("only SSH sessions can be exported to Local")
    session_id = str(session_id or "").strip()
    if not session_id:
        raise HostError("session id is required")
    sessions = list_host_sessions(host, config, timeout=timeout)
    row = next((item for item in sessions
                if isinstance(item, dict)
                and str(item.get("id") or "") == session_id), None)
    if row is None:
        raise HostError(f"remote session {session_id!r} was not found")
    path = str(row.get("path") or "").strip().rstrip("/")
    if not path or os.path.basename(path) != session_id:
        raise HostError("refusing to export an invalid session path")
    parent = os.path.dirname(path)
    script = f"tar -czf - -C {shlex.quote(parent)} -- {shlex.quote(session_id)}"
    result = _ssh_run(host, script, timeout=timeout)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or b"").decode(
            "utf-8", "replace").strip()[:500]
        raise HostError(
            f"could not read remote session archive: {detail or result.returncode}")
    if not result.stdout:
        raise HostError("remote session archive was empty")
    cache_root = os.path.expanduser("~/.cache/mini/sessions")
    safe_host = re.sub(r"[^A-Za-z0-9._-]+", "-",
                       str(host.get("id") or "host")).strip("-") or "host"
    local_root = os.path.join(cache_root, "hosts", safe_host)
    os.makedirs(local_root, exist_ok=True)
    target = os.path.join(local_root, session_id)
    temp_root = tempfile.mkdtemp(prefix=f".export-{session_id}-", dir=local_root)
    try:
        session_dir = _extract_exported_session(
            result.stdout, temp_root, session_id)
        if not os.path.isdir(session_dir):
            raise HostError("remote session archive had no session folder")
        if not os.path.isfile(os.path.join(session_dir, "summary_history.json")):
            raise HostError("remote session is missing summary_history.json")
        provided_workdir = str(local_workdir or "").strip()
        if provided_workdir:
            workdir = os.path.abspath(os.path.expanduser(provided_workdir))
        else:
            workdir = os.path.join(local_root, "workspaces", session_id)
        info_path = os.path.join(session_dir, "session_info.json")
        info = {}
        try:
            with open(info_path, "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                info = loaded
        except (OSError, ValueError):
            info = {}
        info.update({
            "session_id": session_id,
            "allowed_dir": workdir,
            "model": info.get("model") or row.get("model") or "",
            "server_url": info.get("server_url") or row.get("server_url") or "",
            "updated_at": time.time(),
        })
        with open(info_path, "w", encoding="utf-8") as handle:
            json.dump(info, handle, indent=2, ensure_ascii=False)
        for filename in ("settings.json",):
            settings_path = os.path.join(session_dir, filename)
            if os.path.isfile(settings_path):
                try:
                    os.chmod(settings_path, 0o600)
                except OSError:
                    pass
        try:
            os.chmod(session_dir, 0o700)
        except OSError:
            pass
        if os.path.abspath(os.path.dirname(target)) != os.path.abspath(local_root):
            raise HostError("invalid export destination")
        if os.path.isdir(target):
            shutil.rmtree(target)
        elif os.path.exists(target):
            os.unlink(target)
        os.replace(session_dir, target)
        try:
            os.makedirs(workdir, exist_ok=True)
        except OSError as exc:
            raise HostError(f"could not create local working directory: {exc}") from exc
        return {
            "ok": True,
            "id": session_id,
            "host_id": "local",
            "source_host_id": host.get("id"),
            "local_root": local_root,
            "path": target,
            "workdir": workdir,
            "title": row.get("title") or "",
            "model": info.get("model") or "",
            "server_url": info.get("server_url") or "",
        }
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


# ---------------------------------------------------------------------------
# remote bootstrap: zero-dependency zipapp
# ---------------------------------------------------------------------------

def build_mini_code_zipapp(source_root):
    """Package a mini-code checkout into a runnable Python zipapp (bytes)."""
    source_root = os.path.abspath(os.path.expanduser(str(source_root)))
    package = os.path.join(source_root, "mini_code_cli")
    if not os.path.isdir(package):
        raise HostError(
            f"mini-code source package not found at {source_root} "
            "(set mini_code_source on the host or MINI_CODE_PATH)")
    import zipapp
    with tempfile.TemporaryDirectory(prefix="superagent-zipapp-") as tmp:
        staging = os.path.join(tmp, "app")
        os.makedirs(staging)
        shutil.copytree(
            package, os.path.join(staging, "mini_code_cli"),
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"))
        out = os.path.join(tmp, "mini_code.pyz")
        zipapp.create_archive(
            staging, target=out, interpreter="/usr/bin/env python3",
            main="mini_code_cli.agent_loop:main", compressed=True)
        with open(out, "rb") as handle:
            return handle.read()


def find_local_mini_code_source(host=None, config=None):
    return resolve_local_source(host, config)


def install_remote_zipapp(host, config, timeout=60):
    """Build the zipapp locally and upload it to an SSH host."""
    if host.get("kind") != "ssh":
        raise HostError("only SSH hosts need the remote zipapp")
    source = find_local_mini_code_source(host, config)
    if not source:
        raise HostError(
            "no local mini-code checkout found to package (set mini_code_source "
            "on the host or MINI_CODE_PATH)")
    payload = build_mini_code_zipapp(source)
    zip_expr = remote_path_expr(host)
    script = (
        f'ZIP={zip_expr}\n'
        'mkdir -p "$(dirname "$ZIP")" || exit 1\n'
        'cat > "$ZIP" || exit 1\n'
        'chmod 0644 "$ZIP" || true\n'
        'printf "uploaded %s bytes\\n" "$(wc -c < "$ZIP" | tr -d \' \')"\n'
    )
    result = _ssh_run(host, script, timeout=timeout, input_data=payload)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or b"").decode(
            "utf-8", "replace").strip()[:400]
        raise HostError(f"upload failed: {detail or result.returncode}")
    clear_remote_cache(host.get("id"))
    probe = probe_host(host, config)
    if not probe.get("ok"):
        raise HostError(
            "uploaded, but remote mini-code did not start: " + probe.get("detail", ""))
    return {"ok": True, "bytes": len(payload), "source": source,
            "detail": probe.get("detail", "uploaded"), "command": probe.get("command")}
