"""Check for and install SuperAgent updates from the UI."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import site
import ssl
import stat
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import urllib.request
import zipfile

from . import __version__

PYPI_JSON_URL = "https://pypi.org/pypi/superagent-desktop/json"
PYPI_PROJECT_URL = "https://pypi.org/project/superagent-desktop/"
GITHUB_RELEASES_URL = ("https://api.github.com/repos/ai-nikolai/SuperAgent/"
                       "releases/latest")
GITHUB_RELEASES_PAGE = "https://github.com/ai-nikolai/SuperAgent/releases"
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


def _normalise_platform(value=None):
    if value:
        return value
    if sys.platform == "darwin":
        return "macos"
    if os.name == "nt":
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    return sys.platform


def _machine_arch():
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    return "x86_64"


def _macos_app_bundle(executable=None):
    """Return the enclosing ``.app`` bundle for *executable*, if any."""
    path = os.path.abspath(executable or sys.executable)
    current = path if os.path.isdir(path) else os.path.dirname(path)
    while current:
        if current.lower().endswith(".app") and os.path.isdir(current):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return ""


def _frozen_asset_name(platform_name, arch, app_bundle):
    if platform_name == "macos":
        if app_bundle:
            return f"SuperAgent-macos-{arch}.zip"
        return f"superagent-macos-{arch}"
    if platform_name == "linux":
        return f"superagent-linux-{arch}"
    if platform_name == "windows":
        return "superagent-windows-x64.exe"
    raise UpdaterError(f"Self-update is not supported on {platform_name}.")


def _open_url(url, timeout=15, headers=None):
    request = urllib.request.Request(
        url, headers={"User-Agent": "SuperAgent", **(headers or {})})
    context = (_ssl_context()
               if str(url).lower().startswith("https://") else None)
    return urllib.request.urlopen(request, timeout=timeout, context=context)


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(128 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _clear_quarantine(path):
    if sys.platform != "darwin" or not shutil.which("xattr"):
        return
    try:
        subprocess.run(["xattr", "-dr", "com.apple.quarantine", path],
                       capture_output=True, check=False, timeout=20)
    except Exception:
        pass


def _extract_macos_app(archive_path, destination):
    destination = os.path.abspath(destination)
    os.makedirs(destination, exist_ok=True)
    try:
        with zipfile.ZipFile(archive_path) as archive:
            for info in archive.infolist():
                name = info.filename.replace("\\", "/")
                parts = [part for part in name.split("/")
                         if part and part not in (".",)]
                if not parts or any(part == ".." for part in parts):
                    raise UpdaterError("Update archive contains an unsafe path.")
                if parts[0] != "SuperAgent.app":
                    raise UpdaterError(
                        "Update archive does not contain SuperAgent.app.")
                mode = (info.external_attr >> 16) & 0o170000
                if stat.S_ISLNK(mode):
                    raise UpdaterError(
                        "Update archive contains an unexpected symlink.")
                target = os.path.join(destination, *parts)
                if info.is_dir() or name.endswith("/"):
                    os.makedirs(target, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with archive.open(info) as source, open(target, "wb") as out:
                    shutil.copyfileobj(source, out)
                permissions = (info.external_attr >> 16) & 0o777
                if permissions:
                    os.chmod(target, permissions)
    except zipfile.BadZipFile as exc:
        raise UpdaterError(f"Update archive is unreadable: {exc}") from exc
    source_app = os.path.join(destination, "SuperAgent.app")
    binary = os.path.join(source_app, "Contents", "MacOS", "SuperAgent")
    if not os.path.isfile(binary):
        raise UpdaterError("Update archive is missing SuperAgent.app/Contents/MacOS/SuperAgent.")
    if not os.access(binary, os.X_OK):
        os.chmod(binary, 0o755)
    return source_app


def _install_macos_app_bundle(archive_path, app_bundle, temp_dir):
    source_app = _extract_macos_app(
        archive_path, os.path.join(temp_dir, "extract"))
    app_bundle = os.path.abspath(app_bundle)
    parent = os.path.dirname(app_bundle)
    if not os.path.isdir(parent):
        raise UpdaterError(f"Could not find the folder containing {app_bundle}.")
    if not os.access(parent, os.W_OK):
        raise UpdaterError(
            f"Cannot update {app_bundle}: no write permission to {parent}. "
            "Move SuperAgent.app to your Applications folder and try again.")
    suffix = f".update-{os.getpid()}"
    staging = os.path.join(parent, f".{os.path.basename(app_bundle)}{suffix}")
    backup = os.path.join(parent, f".{os.path.basename(app_bundle)}.old-{os.getpid()}")
    for path in (staging, backup):
        if os.path.exists(path):
            shutil.rmtree(path, ignore_errors=True)
    try:
        shutil.copytree(source_app, staging, symlinks=True)
        os.chmod(os.path.join(staging, "Contents", "MacOS", "SuperAgent"),
                 0o755)
        os.rename(app_bundle, backup)
        try:
            os.rename(staging, app_bundle)
        except OSError:
            if not os.path.exists(app_bundle) and os.path.exists(backup):
                os.rename(backup, app_bundle)
            raise
    except OSError as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise UpdaterError(f"Could not replace {app_bundle}: {exc}") from exc
    shutil.rmtree(backup, ignore_errors=True)
    _clear_quarantine(app_bundle)


def _replace_executable(download_path, executable_path):
    target = os.path.realpath(executable_path)
    parent = os.path.dirname(target)
    if not os.path.isdir(parent):
        raise UpdaterError(f"Could not find the folder containing {target}.")
    if not os.access(parent, os.W_OK):
        raise UpdaterError(
            f"Cannot update {target}: no write permission to {parent}. "
            "Reinstall SuperAgent to a writable location and try again.")
    staging = os.path.join(
        parent, f".{os.path.basename(target)}.update-{os.getpid()}")
    try:
        shutil.copy2(download_path, staging)
        os.chmod(staging, 0o755)
        os.replace(staging, target)
    except OSError as exc:
        try:
            os.unlink(staging)
        except OSError:
            pass
        raise UpdaterError(f"Could not replace {target}: {exc}") from exc
    _clear_quarantine(target)


class Updater:
    """PyPI-backed self-updater for the pip-installed SuperAgent.

    ``on_relaunch`` is called shortly after a successful install; the process
    entry point supplies a callback that re-executes the app on the same port
    and token so open windows can reload automatically.
    """

    def __init__(self, on_relaunch=None, *, pypi_url=PYPI_JSON_URL,
                 package_name=PACKAGE_NAME, current_version=__version__,
                 frozen=None, runner=None, relaunch_delay=1.0,
                 github_url=GITHUB_RELEASES_URL, platform_name=None,
                 arch=None, executable_path=None, app_bundle=None,
                 popen=None):
        if frozen is None:
            frozen = bool(getattr(sys, "frozen", False))
        self.on_relaunch = on_relaunch
        self.pypi_url = pypi_url
        self.github_url = github_url
        self.package_name = package_name
        self.current_version = current_version
        self.frozen = bool(frozen)
        self.platform_name = _normalise_platform(platform_name)
        self.arch = arch or _machine_arch()
        self.executable_path = os.path.abspath(
            executable_path or sys.executable)
        if app_bundle is None:
            self.app_bundle = (_macos_app_bundle(self.executable_path)
                               if self.platform_name == "macos" else "")
        else:
            self.app_bundle = os.path.abspath(app_bundle) if app_bundle else ""
        self._runner = runner or subprocess.run
        self._popen = popen or subprocess.Popen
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
            "can_update": True,
            "frozen": self.frozen,
            "install_method": ("PyPI (superagent-desktop)"),
            "project_url": PYPI_PROJECT_URL,
            "error": None,
        }
        if self.frozen:
            result["install_method"] = (
                "desktop app (GitHub release)" if self.app_bundle
                else "standalone build (GitHub release)")
            result["project_url"] = GITHUB_RELEASES_PAGE
            try:
                asset_name = _frozen_asset_name(
                    self.platform_name, self.arch, bool(self.app_bundle))
                result["asset_name"] = asset_name
                with _open_url(
                        self.github_url, timeout=8,
                        headers={"Accept": "application/vnd.github+json"}) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                latest = str(payload.get("tag_name") or "").strip().lstrip("vV")
                if not latest:
                    raise ValueError("GitHub release response did not include a tag")
                assets = [item for item in (payload.get("assets") or [])
                          if isinstance(item, dict)]
                asset = next((item for item in assets
                              if str(item.get("name") or "") == asset_name), None)
                checksum = next((item for item in assets
                                 if str(item.get("name") or "") == "SHA256SUMS.txt"), None)
                if asset is None:
                    raise UpdaterError(
                        f"Release v{latest} does not include {asset_name}")
                if checksum is None:
                    raise UpdaterError(
                        f"Release v{latest} is missing SHA256SUMS.txt")
                result["latest_version"] = latest
                result["update_available"] = is_newer(
                    latest, self.current_version)
                result["asset_url"] = str(
                    asset.get("browser_download_url") or asset.get("url") or "")
                result["checksum_url"] = str(
                    checksum.get("browser_download_url")
                    or checksum.get("url") or "")
                result["asset_size"] = asset.get("size")
            except Exception as exc:  # noqa: BLE001 - shown in update dialog
                result["can_update"] = False
                result["error"] = f"Could not check GitHub releases: {exc}"
        else:
            try:
                with _open_url(
                        self.pypi_url, timeout=8,
                        headers={"Accept": "application/json"}) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                latest = str((payload.get("info") or {}).get("version") or "")
                if not latest:
                    raise ValueError("PyPI response did not include a version")
                result["latest_version"] = latest
                result["update_available"] = is_newer(
                    latest, self.current_version)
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
                return self._install_frozen()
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

    def _install_frozen(self):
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
        asset_name = info.get("asset_name") or ""
        asset_url = info.get("asset_url") or ""
        checksum_url = info.get("checksum_url") or ""
        if not asset_name or not asset_url or not checksum_url:
            raise UpdaterError(
                "No downloadable update asset was found for this build.")
        if (self.platform_name == "macos" and self.app_bundle
                and "/AppTranslocation/" in self.app_bundle):
            raise UpdaterError(
                "SuperAgent is running from macOS App Translocation. "
                "Move SuperAgent.app to Applications and try again.")
        temp_dir = tempfile.mkdtemp(prefix="superagent-update-")
        try:
            download_path = os.path.join(temp_dir, asset_name)
            self._download(asset_url, download_path)
            expected = self._fetch_checksum(checksum_url, asset_name)
            actual = _sha256_file(download_path)
            if actual.lower() != expected.lower():
                raise UpdaterError(
                    "Downloaded update failed SHA-256 verification.")
            if self.platform_name == "macos" and self.app_bundle:
                _install_macos_app_bundle(
                    download_path, self.app_bundle, temp_dir)
            elif self.platform_name == "windows":
                self._schedule_windows_replace(download_path)
            else:
                _replace_executable(download_path, self.executable_path)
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
                "log_tail": (f"Verified {asset_name} "
                             f"(SHA-256 {actual[:16]}…)"),
            }
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def _download(self, url, path):
        try:
            with _open_url(url, timeout=180) as response, open(path, "wb") as out:
                shutil.copyfileobj(response, out, length=128 * 1024)
        except Exception as exc:  # noqa: BLE001 - shown in update dialog
            raise UpdaterError(f"Could not download update: {exc}") from exc

    def _fetch_checksum(self, url, asset_name):
        try:
            with _open_url(url, timeout=15) as response:
                text = response.read().decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 - shown in update dialog
            raise UpdaterError(
                f"Could not download release checksums: {exc}") from exc
        for line in text.splitlines():
            parts = line.strip().split()
            if len(parts) < 2:
                continue
            if parts[-1].lstrip("*") != asset_name:
                continue
            digest = parts[0].strip().lower()
            if len(digest) != 64 or any(c not in "0123456789abcdef"
                                        for c in digest):
                raise UpdaterError(
                    "Invalid SHA-256 checksum in release metadata.")
            return digest
        raise UpdaterError(
            f"Release checksum file has no entry for {asset_name}.")

    def _schedule_windows_replace(self, download_path):
        target = os.path.realpath(self.executable_path)
        parent = os.path.dirname(target)
        new_path = os.path.join(
            parent, f".{os.path.basename(target)}.update-{os.getpid()}.exe")
        try:
            shutil.copy2(download_path, new_path)
        except OSError as exc:
            raise UpdaterError(
                f"Could not stage update in {parent}: {exc}") from exc
        script = os.path.join(
            tempfile.gettempdir(), f"superagent-update-{os.getpid()}.cmd")
        content = "\r\n".join([
            "@echo off",
            "setlocal",
            f"set \"PID={os.getpid()}\"",
            f"set \"TARGET={target}\"",
            f"set \"NEW={new_path}\"",
            "for /L %%i in (1,1,30) do (",
            "  tasklist /FI \"PID eq %PID%\" 2>nul | find \"%PID%\" >nul",
            "  if errorlevel 1 goto replace",
            "  timeout /t 1 /nobreak >nul",
            ")",
            "taskkill /F /PID %PID% >nul 2>&1",
            ":replace",
            "move /Y \"%NEW%\" \"%TARGET%\" >nul",
            "start \"\" \"%TARGET%\"",
            "del \"%~f0\"",
            "",
        ])
        try:
            with open(script, "w", encoding="utf-8", newline="") as handle:
                handle.write(content)
            creationflags = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                             | getattr(subprocess, "DETACHED_PROCESS", 0))
            self._popen(
                ["cmd.exe", "/c", script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
                close_fds=True)
        except OSError as exc:
            try:
                os.unlink(new_path)
            except OSError:
                pass
            raise UpdaterError(
                f"Could not schedule Windows update restart: {exc}") from exc

    def _run_pip(self, command):
        try:
            return self._runner(
                command, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired as exc:
            raise UpdaterError("pip install timed out") from exc
        except OSError as exc:
            raise UpdaterError(f"Could not run pip: {exc}") from exc
