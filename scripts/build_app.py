#!/usr/bin/env python3
"""Build SuperAgent as a single-file executable with PyInstaller.

Usage:
    python -m pip install pyinstaller
    python scripts/build_app.py

Output: ``dist/superagent`` (``dist/superagent.exe`` on Windows). The bundled
executable contains the Python runtime, the SuperAgent web UI, the vendored
mini-code runtime, and (on macOS, when ``swiftc`` is available) the prebuilt
WKWebView window shell, so it can be run directly without Python or pip.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="superagent",
                        help="output executable name (default: superagent)")
    parser.add_argument("--no-smoke-test", action="store_true",
                        help="skip running the built executable")
    args = parser.parse_args(argv)

    try:
        import PyInstaller.__main__ as pyinstaller
    except ImportError:
        sys.stderr.write(
            "PyInstaller is required to build the single-file app.\n"
            "Install it with: python -m pip install pyinstaller\n")
        return 2

    sys.path.insert(0, str(ROOT))
    from superagent import __version__, shell

    dist_dir = ROOT / "dist"
    build_dir = ROOT / "build" / "pyinstaller"
    spec_dir = ROOT / "build"
    staging = Path(tempfile.mkdtemp(prefix="superagent-build-"))
    add_data = [
        (ROOT / "superagent" / "web", "superagent/web"),
        (ROOT / "superagent" / "_vendor" / "mini_code_cli",
         "superagent/_vendor/mini_code_cli"),
        (ROOT / "LICENSE", "."),
    ]
    add_binary = []
    try:
        if sys.platform == "darwin":
            native_shell = shell._macos_webkit_binary()
            if native_shell and os.path.isfile(native_shell):
                staged_shell = staging / "SuperAgentShell"
                shutil.copy2(native_shell, staged_shell)
                os.chmod(staged_shell, 0o755)
                add_binary.append((staged_shell, "superagent/_vendor/bin"))
            else:
                sys.stderr.write(
                    "Warning: swiftc not available; the macOS build will fall "
                    "back to another window backend at runtime.\n")

        pyinstaller_args = [
            str(ROOT / "scripts" / "app_entry.py"),
            "--onefile",
            "--clean",
            "--noconfirm",
            "--name", args.name,
            "--distpath", str(dist_dir),
            "--workpath", str(build_dir),
            "--specpath", str(spec_dir),
            "--paths", str(ROOT),
            "--collect-submodules", "superagent._vendor.mini_code_cli",
            "--hidden-import", "superagent._vendor.mini_code_cli.agent_loop",
        ]
        icon = None
        if sys.platform == "darwin":
            icon = ROOT / "superagent" / "web" / "icon.icns"
        elif os.name == "nt":
            icon = ROOT / "superagent" / "web" / "icon.ico"
        if icon is not None and icon.is_file():
            pyinstaller_args += ["--icon", str(icon)]
        for src, dest in add_data:
            pyinstaller_args += [
                "--add-data", f"{src}{os.pathsep}{dest}"]
        for src, dest in add_binary:
            pyinstaller_args += [
                "--add-binary", f"{src}{os.pathsep}{dest}"]
        title = f"SuperAgent {__version__}"
        print(f"Building {title} single-file app...", flush=True)
        try:
            pyinstaller.run(pyinstaller_args)
        except SystemExit as exc:
            if exc.code not in (0, None):
                raise

        artifact = dist_dir / (args.name + (".exe" if os.name == "nt" else ""))
        if not artifact.is_file():
            sys.stderr.write(f"Build finished but {artifact} was not created.\n")
            return 1
        size_mb = artifact.stat().st_size / (1024 * 1024)
        print(f"Built {artifact} ({size_mb:.1f} MB)")

        if not args.no_smoke_test:
            version = subprocess.run(
                [str(artifact), "--version"], capture_output=True, text=True,
                timeout=120)
            if version.returncode != 0 or "SuperAgent" not in version.stdout:
                sys.stderr.write(
                    "Smoke test failed for --version:\n"
                    f"stdout: {version.stdout}\nstderr: {version.stderr}\n")
                return 1
            worker = subprocess.run(
                [str(artifact), "--mini-code-worker", "--help"],
                capture_output=True, text=True, timeout=120)
            if worker.returncode != 0 or "--protocol" not in worker.stdout:
                sys.stderr.write(
                    "Smoke test failed for bundled mini-code worker:\n"
                    f"stdout: {worker.stdout}\nstderr: {worker.stderr}\n")
                return 1
            print("Smoke tests passed (--version and bundled mini-code worker).")
        return 0
    finally:
        shutil.rmtree(staging, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
