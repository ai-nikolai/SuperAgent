"""Check for and install SuperAgent updates from the UI."""
from __future__ import annotations

import json
import os
import re
import site
import ssl
import subprocess
import sys
import sysconfig
import threading
import time
import urllib.request

from . import __version__

PYPI_JSON_URL = "https://pypi.org/pypi/superagent-desktop/json"
PYPI_PROJECT_URL = "https://pypi.org/project/superagent-desktop/"
PACKAGE_NAME = "superagent-desktop"


class UpdaterError(RuntimeError):
    """A user-facing update failure."""


_SSL_CONTEXT = None


def _ssl_context():
    global _SSL_CONTEXT
    if _SSL_CONTEXT is not None:
        return _SSL_CONTEXT
    context = ssl.create_default_context()
    candidates = []
    for env in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        value = os.environ.get(env)
        if value:
            candidates.append(value)
    try:
        import certifi
        candidates.append(certifi.where())
    except Exception:
        pass
    try:
        paths = ssl.get_default_verify_paths()
        candidates.extend([paths.cafile, paths.capath])
    except Exception:
        pass
    candidates.extend([
        "/etc/ssl/cert.pem",
        "/etc/ssl/certs/ca-certificates.crt",
        "/etc/pki/tls/certs/ca-bundle.crt",
        "/etc/ssl/certs",
        "/opt/homebrew/etc/openssl@3/cert.pem",
        "/opt/homebrew/etc/ca-certificates/cert.pem",
        "/usr/local/etc/openssl@3/cert.pem",
        "/usr/local/etc/openssl@1.1/cert.pem",
        "/usr/local/etc/ca-certificates/cert.pem",
    ])
    seen = set()
    for candidate in candidates:
        if not candidate:
            continue
        candidate = os.path.expanduser(str(candidate))
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            if os.path.isfile(candidate):
                context.load_verify_locations(cafile=candidate)
            elif os.path.isdir(candidate):
                context.load_verify_locations(capath=candidate)
            else:
                continue
            if context.get_ca_certs():
                break
        except (OSError, ssl.SSLError):
            continue
    _SSL_CONTEXT = context
    return context


def version_tuple(value):
    """Return a comparable tuple of numeric version components."""
    parts = re.findall(r"\d+", str(value or ""))
    numbers = []
    for part in parts[:4]:
        try:
            numbers.append(int(part))
        except ValueError:
            numbers.append(0)
    while len(numbers) < 3:
        numbers.append(0)
    return tuple(numbers)


def is_newer(latest, current):
    return version_tuple(latest) > version_tuple(current)


class Updater:
    """PyPI-backed self-updater for the pip-installed SuperAgent.

    ``on_relaunch`` is called shortly after a successful install; the process
    entry point supplies a callback that re-executes the app on the same port
    and token so open windows can reload automatically.
    """

    def __init__(self, on_relaunch=None, *, pypi_url=PYPI_JSON_URL,
                 package_name=PACKAGE_NAME, current_version=__version__,
                 frozen=None, runner=None, relaunch_delay=1.0):
        if frozen is None:
            frozen = bool(getattr(sys, "frozen", False))
        self.on_relaunch = on_relaunch
        self.pypi_url = pypi_url
        self.package_name = package_name
        self.current_version = current_version
        self.frozen = bool(frozen)
        self._runner = runner or subprocess.run
        self.relaunch_delay = relaunch_delay
        self._lock = threading.Lock()
        self._installing = False
        self._cache_time = 0.0
        self._cache = None

    # -- checking ----------------------------------------------------------

    def check(self, refresh=False):
        now = time.time()
        if (not refresh and self._cache is not None
                and now - self._cache_time < 60):
            return dict(self._cache)
        result = {
            "current_version": self.current_version,
            "latest_version": None,
            "update_available": False,
            "can_update": not self.frozen,
            "frozen": self.frozen,
            "install_method": ("standalone single-file build" if self.frozen
                               else f"PyPI ({self.package_name})"),
            "project_url": PYPI_PROJECT_URL,
            "error": None,
        }
        try:
            request = urllib.request.Request(
                self.pypi_url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(
                    request, timeout=8,
                    context=(_ssl_context()
                             if str(self.pypi_url).lower().startswith("https://")
                             else None)) as response:
                payload = json.loads(response.read().decode("utf-8"))
            latest = str((payload.get("info") or {}).get("version") or "")
            if not latest:
                raise ValueError("PyPI response did not include a version")
            result["latest_version"] = latest
            result["update_available"] = is_newer(latest, self.current_version)
        except Exception as exc:  # noqa: BLE001 - shown in the update dialog
            result["error"] = f"Could not check PyPI: {exc}"
        self._cache = dict(result)
        self._cache_time = now
        return result

    # -- installing --------------------------------------------------------

    def _externally_managed(self):
        candidates = []
        try:
            stdlib = sysconfig.get_path("stdlib")
            if stdlib:
                candidates.append(os.path.join(stdlib, "EXTERNALLY-MANAGED"))
        except Exception:
            pass
        version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        for base in {sys.prefix, getattr(sys, "base_prefix", sys.prefix)}:
            candidates.extend([
                os.path.join(base, "EXTERNALLY-MANAGED"),
                os.path.join(base, "lib", version, "EXTERNALLY-MANAGED"),
                os.path.join(base, "lib", version, "site-packages",
                             "EXTERNALLY-MANAGED"),
            ])
        return any(os.path.exists(path) for path in candidates)

    def _in_venv(self):
        return sys.prefix != getattr(sys, "base_prefix", sys.prefix)

    def _installed_in_user_site(self):
        try:
            package_root = os.path.dirname(
                os.path.dirname(os.path.abspath(__file__)))
            user_site = os.path.abspath(site.getusersitepackages())
            return os.path.commonpath(
                [os.path.abspath(package_root), user_site]) == user_site
        except Exception:
            return False

    def pip_command(self, force_break=False):
        args = [
            sys.executable, "-m", "pip", "install", "--upgrade",
            "--disable-pip-version-check", "--no-input", self.package_name,
        ]
        if not self._in_venv() and self._installed_in_user_site():
            args.append("--user")
        if force_break or self._externally_managed():
            args.append("--break-system-packages")
        return args

    def install_latest(self):
        if not self._lock.acquire(blocking=False):
            raise UpdaterError("An update is already in progress.")
        self._installing = True
        try:
            if self.frozen:
                raise UpdaterError(
                    "This standalone single-file build cannot update through "
                    "pip. Download the latest release from "
                    "https://github.com/ai-nikolai/SuperAgent/releases instead.")
            info = self.check(refresh=True)
            if info.get("error"):
                raise UpdaterError(info["error"])
            if not info.get("update_available"):
                return {
                    "ok": True,
                    "updated": False,
                    "current_version": self.current_version,
                    "latest_version": info.get("latest_version"),
                    "message": "SuperAgent is already up to date.",
                }
            command = self.pip_command()
            completed = self._run_pip(command)
            output = ((completed.stdout or "") + "\n"
                      + (completed.stderr or "")).strip()
            if completed.returncode != 0 and (
                    "externally-managed-environment" in output.lower()
                    or "break-system-packages" in output.lower()):
                command = self.pip_command(force_break=True)
                completed = self._run_pip(command)
                output = ((completed.stdout or "") + "\n"
                          + (completed.stderr or "")).strip()
            if completed.returncode != 0:
                tail = "\n".join(output.splitlines()[-12:])
                raise UpdaterError(
                    "pip install failed"
                    + (f": {tail}" if tail else f" (exit {completed.returncode})"))
            if self.on_relaunch is not None:
                timer = threading.Timer(self.relaunch_delay, self.on_relaunch)
                timer.daemon = True
                timer.start()
            return {
                "ok": True,
                "updated": True,
                "current_version": self.current_version,
                "latest_version": info.get("latest_version"),
                "message": (f"Installed v{info.get('latest_version')}. "
                            "Relaunching…"),
                "log_tail": "\n".join(output.splitlines()[-6:]),
            }
        finally:
            self._installing = False
            self._lock.release()

    def _run_pip(self, command):
        try:
            return self._runner(
                command, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired as exc:
            raise UpdaterError("pip install timed out") from exc
        except OSError as exc:
            raise UpdaterError(f"Could not run pip: {exc}") from exc
