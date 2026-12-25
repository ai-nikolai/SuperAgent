#!/usr/bin/env python3
"""Package the built SuperAgent binary as a desktop app bundle.

Usage (after ``python scripts/build_app.py``):
    python scripts/package_desktop.py

Outputs go to ``dist/desktop/``:

* macOS: ``SuperAgent-{version}-macos-{arch}.zip`` / ``.dmg`` containing ``SuperAgent.app``
  with ``icon.icns`` and a proper ``Info.plist``.
* Linux: ``SuperAgent-{version}-linux-{arch}.tar.gz`` (binary + ``.desktop`` entry +
  PNG icon + ``install-desktop.sh``) and, when available, a ``.deb`` package.
* Windows: ``SuperAgent-{version}-windows-x64.zip`` with ``SuperAgent.exe`` (icon
  embedded by PyInstaller) plus ``SuperAgent.ico``.
"""
from __future__ import annotations

import argparse
import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "superagent" / "web"
DEFAULT_OUT = ROOT / "dist" / "desktop"
APP_ID = "io.github.ai-nikolai.superagent"


def _version():
    sys.path.insert(0, str(ROOT))
    try:
        from superagent import __version__
        return __version__
    except Exception:
        import re
        match = re.search(r'version\s*=\s*"([^"]+)"',
                          (ROOT / "pyproject.toml").read_text())
        return match.group(1) if match else "0.0.0"


def _cpu_arch():
    machine = platform.machine().lower()
    if machine in ("arm64", "aarch64"):
        return "arm64"
    return "x86_64"


def _copy_executable(source, target):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    target.chmod(0o755)


def _zip_directory(source_dir, archive_root, out_path):
    source_dir = Path(source_dir)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source_dir.rglob("*")):
            if path.is_dir():
                continue
            relative = path.relative_to(source_dir)
            arcname = str(Path(archive_root) / relative)
            info = zipfile.ZipInfo.from_file(path, arcname)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (path.stat().st_mode & 0xFFFF) << 16
            with open(path, "rb") as handle:
                archive.writestr(info, handle.read())


def _tar_directory(source_dir, archive_root, out_path):
    source_dir = Path(source_dir)
    with tarfile.open(out_path, "w:gz") as archive:
        archive.add(source_dir, arcname=archive_root)


def _find_signing_identity(explicit=None):
    candidate = explicit or os.environ.get("SUPERAGENT_SIGN_IDENTITY") or \
        os.environ.get("CODESIGN_IDENTITY")
    if candidate:
        return candidate
    if sys.platform != "darwin" or not shutil.which("security"):
        return None
    result = subprocess.run(
        ["security", "find-identity", "-v", "-p", "codesigning"],
        capture_output=True, text=True)
    for line in result.stdout.splitlines():
        if "Developer ID Application" in line:
            match = re.search(r'"([^"]+)"', line)
            if match:
                return match.group(1)
    return None


def _notarization_args():
    key_path = (os.environ.get("SUPERAGENT_NOTARY_KEY_PATH")
                or os.environ.get("APP_STORE_CONNECT_API_KEY_PATH"))
    key_id = (os.environ.get("SUPERAGENT_NOTARY_KEY_ID")
              or os.environ.get("APP_STORE_CONNECT_KEY_ID"))
    issuer = (os.environ.get("SUPERAGENT_NOTARY_ISSUER_ID")
              or os.environ.get("APP_STORE_CONNECT_ISSUER_ID"))
    if key_path and key_id and issuer and os.path.isfile(key_path):
        return ["--key", key_path, "--key-id", key_id, "--issuer", issuer]
    apple_id = os.environ.get("APPLE_ID") or os.environ.get("SUPERAGENT_NOTARY_APPLE_ID")
    password = (os.environ.get("APPLE_APP_PASSWORD")
                or os.environ.get("APPLE_ID_PASSWORD")
                or os.environ.get("SUPERAGENT_NOTARY_PASSWORD"))
    team_id = os.environ.get("APPLE_TEAM_ID") or os.environ.get("SUPERAGENT_NOTARY_TEAM_ID")
    if apple_id and password and team_id:
        return ["--apple-id", apple_id, "--password", password,
                "--team-id", team_id]
    profile = os.environ.get("SUPERAGENT_NOTARY_PROFILE")
    if profile:
        return ["--keychain-profile", profile]
    return None


def _notarize(path, notary_args):
    if not shutil.which("xcrun"):
        raise RuntimeError("xcrun is required for notarization")
    result = subprocess.run(
        ["xcrun", "notarytool", "submit", str(path), *notary_args, "--wait"],
        capture_output=True, text=True)
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    if result.returncode != 0 or "status: Accepted" not in output:
        tail = output.strip()[-1200:]
        raise RuntimeError(f"notarization failed for {path}:\n{tail}")
    subprocess.run(["xcrun", "stapler", "staple", str(path)],
                   capture_output=True, text=True, check=False)


def sign_executable(path, identity=None, entitlements=None):
    """Developer ID sign the standalone single-file binary itself.

    The ``.app`` bundle is signed by :func:`package_macos`, but the curl
    installer downloads the *bare* executable, so it needs its own signature --
    otherwise it stays ad-hoc signed while the DMG is not.
    """
    identity = identity or _find_signing_identity()
    if not identity or not shutil.which("codesign"):
        return None
    entitlements = Path(entitlements or (ROOT / "scripts" / "entitlements.plist"))
    command = ["codesign", "--force", "--options", "runtime", "--timestamp",
               "--sign", identity]
    if entitlements.is_file():
        command += ["--entitlements", str(entitlements)]
    command.append(str(path))
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError("codesign failed:\n" + (result.stderr or result.stdout))
    verify = subprocess.run(
        ["codesign", "--verify", "--strict", "--verbose=2", str(path)],
        capture_output=True, text=True)
    if verify.returncode != 0:
        raise RuntimeError("codesign verification failed:\n"
                           + (verify.stderr or verify.stdout))
    return identity


def _info_plist(version):
    return {
        "CFBundleName": "SuperAgent",
        "CFBundleDisplayName": "SuperAgent",
        "CFBundleIdentifier": APP_ID,
        "CFBundleExecutable": "SuperAgent",
        "CFBundleIconFile": "icon.icns",
        "CFBundlePackageType": "APPL",
        "CFBundleSignature": "????",
        "CFBundleVersion": str(version),
        "CFBundleShortVersionString": str(version),
        "LSMinimumSystemVersion": "10.13",
        "NSHighResolutionCapable": True,
        "LSApplicationCategoryType": "public.app-category.developer-tools",
    }


def package_macos(binary, out_dir, version, make_dmg=True,
                  sign_identity=None, notarize=True, arch=None):
    arch = arch or _cpu_arch()
    outputs = []
    staging = Path(tempfile.mkdtemp(prefix="superagent-macos-"))
    try:
        app = staging / "SuperAgent.app"
        contents = app / "Contents"
        macos = contents / "MacOS"
        resources = contents / "Resources"
        macos.mkdir(parents=True)
        resources.mkdir(parents=True)
        _copy_executable(binary, macos / "SuperAgent")
        shutil.copy2(WEB / "icon.icns", resources / "icon.icns")
        shutil.copy2(WEB / "icon.png", resources / "icon.png")
        with open(contents / "Info.plist", "wb") as handle:
            plistlib.dump(_info_plist(version), handle)

        identity = _find_signing_identity(sign_identity)
        notary_args = _notarization_args() if notarize else None
        if identity and shutil.which("codesign"):
            entitlements = ROOT / "scripts" / "entitlements.plist"
            sign_cmd = [
                "codesign", "--force", "--deep", "--options", "runtime",
                "--timestamp", "--sign", identity,
            ]
            if entitlements.is_file():
                sign_cmd += ["--entitlements", str(entitlements)]
            sign_cmd.append(str(app))
            result = subprocess.run(sign_cmd, capture_output=True, text=True)
            if result.returncode != 0:
                raise RuntimeError(
                    "codesign failed:\n" + (result.stderr or result.stdout))
            verify = subprocess.run(
                ["codesign", "--verify", "--deep", "--strict", "--verbose=2",
                 str(app)],
                capture_output=True, text=True)
            if verify.returncode != 0:
                raise RuntimeError(
                    "codesign verification failed:\n"
                    + (verify.stderr or verify.stdout))
            print(f"Signed SuperAgent.app with: {identity}")
            if notary_args:
                notary_zip = staging / "SuperAgent-notarize.zip"
                subprocess.run(
                    ["ditto", "-c", "-k", "--keepParent", str(app),
                     str(notary_zip)], check=True)
                _notarize(notary_zip, notary_args)
                subprocess.run(
                    ["xcrun", "stapler", "staple", str(app)],
                    capture_output=True, text=True, check=False)
                print("Notarized and stapled SuperAgent.app")
            else:
                print("No notarization credentials configured; "
                      "the app is Developer ID signed but not notarized.")
        elif shutil.which("codesign"):
            subprocess.run(
                ["codesign", "--force", "--deep", "--sign", "-", str(app)],
                capture_output=True, check=False)
            print("Built with ad-hoc signature (no Developer ID identity).")
            if notary_args:
                sys.stderr.write(
                    "Warning: notarization skipped without a Developer ID "
                    "signing identity.\n")

        zip_path = out_dir / f"SuperAgent-{version}-macos-{arch}.zip"
        _zip_directory(app, "SuperAgent.app", zip_path)
        outputs.append(zip_path)

        if make_dmg and sys.platform == "darwin" and shutil.which("hdiutil"):
            dmg_src = staging / "dmg"
            dmg_src.mkdir()
            shutil.copytree(app, dmg_src / "SuperAgent.app",
                            symlinks=True)
            try:
                os.symlink("/Applications", dmg_src / "Applications")
            except OSError:
                pass
            dmg_path = out_dir / f"SuperAgent-{version}-macos-{arch}.dmg"
            result = subprocess.run(
                ["hdiutil", "create", "-volname", f"SuperAgent {version}",
                 "-srcfolder", str(dmg_src), "-ov", "-format", "UDZO",
                 str(dmg_path)],
                capture_output=True, text=True)
            if result.returncode == 0 and dmg_path.is_file():
                if identity and shutil.which("codesign"):
                    subprocess.run(
                        ["codesign", "--force", "--timestamp", "--sign",
                         identity, str(dmg_path)],
                        capture_output=True, check=False)
                if notary_args and identity:
                    _notarize(dmg_path, notary_args)
                    print("Notarized and stapled DMG")
                outputs.append(dmg_path)
            else:
                sys.stderr.write(
                    f"Warning: could not create DMG: {result.stderr.strip()}\n")
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return outputs


def _desktop_entry(superagent_path="superagent"):
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Name=SuperAgent",
        "Comment=Local-first desktop shell for mini-code",
        f"Exec={superagent_path}",
        "Icon=superagent",
        "Terminal=false",
        "Categories=Development;",
        "StartupWMClass=SuperAgent",
        "",
    ])


def _linux_install_script():
    return """#!/bin/sh
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
PREFIX="${PREFIX:-$HOME/.local}"
mkdir -p "$PREFIX/bin" "$PREFIX/share/applications" \
  "$PREFIX/share/icons/hicolor/256x256/apps"
install -m 755 "$HERE/superagent" "$PREFIX/bin/superagent"
install -m 644 "$HERE/superagent.png" \
  "$PREFIX/share/icons/hicolor/256x256/apps/superagent.png"
sed "s|^Exec=.*|Exec=$PREFIX/bin/superagent|" \
  "$HERE/superagent.desktop" > "$PREFIX/share/applications/superagent.desktop"
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$PREFIX/share/applications" >/dev/null 2>&1 || true
fi
echo "SuperAgent installed in $PREFIX. Run 'superagent' or open SuperAgent from your app menu."
"""


def package_linux(binary, out_dir, version):
    arch = _cpu_arch()
    outputs = []
    staging = Path(tempfile.mkdtemp(prefix="superagent-linux-"))
    try:
        bundle = staging / "SuperAgent"
        bundle.mkdir()
        _copy_executable(binary, bundle / "superagent")
        shutil.copy2(WEB / "icon.png", bundle / "superagent.png")
        (bundle / "superagent.desktop").write_text(
            _desktop_entry("superagent"), encoding="utf-8")
        install_script = bundle / "install-desktop.sh"
        install_script.write_text(_linux_install_script(), encoding="utf-8")
        install_script.chmod(0o755)
        (bundle / "README.txt").write_text(
            "SuperAgent desktop app\n\n"
            "Run ./superagent directly, or run ./install-desktop.sh to add\n"
            "SuperAgent to your applications menu with its icon.\n",
            encoding="utf-8")
        tar_path = out_dir / f"SuperAgent-{version}-linux-{arch}.tar.gz"
        _tar_directory(bundle, "SuperAgent", tar_path)
        outputs.append(tar_path)

        if shutil.which("dpkg-deb"):
            deb_root = staging / "deb"
            (deb_root / "DEBIAN").mkdir(parents=True)
            (deb_root / "usr" / "bin").mkdir(parents=True)
            (deb_root / "usr" / "share" / "applications").mkdir(
                parents=True)
            (deb_root / "usr" / "share" / "icons" / "hicolor" / "256x256"
             / "apps").mkdir(parents=True)
            _copy_executable(binary, deb_root / "usr" / "bin" / "superagent")
            (deb_root / "usr" / "share" / "applications"
             / "superagent.desktop").write_text(
                _desktop_entry("/usr/bin/superagent"), encoding="utf-8")
            shutil.copy2(
                WEB / "icon.png",
                deb_root / "usr" / "share" / "icons" / "hicolor" / "256x256"
                / "apps" / "superagent.png")
            deb_arch = "arm64" if arch == "arm64" else "amd64"
            (deb_root / "DEBIAN" / "control").write_text("\n".join([
                "Package: superagent",
                f"Version: {version}",
                "Section: utils",
                "Priority: optional",
                f"Architecture: {deb_arch}",
                "Depends: libc6",
                "Maintainer: Nikolai Rozanov <nikolai.rozanov@gmail.com>",
                "Description: SuperAgent - local-first desktop app for mini-code",
                " Native desktop shell for mini-code with local and SSH hosts,",
                " streaming chat, per-session settings and model providers.",
                "",
            ]), encoding="utf-8")
            deb_path = out_dir / f"SuperAgent-{version}-linux-{arch}.deb"
            result = subprocess.run(
                ["dpkg-deb", "--build", "--root-owner-group",
                 str(deb_root), str(deb_path)],
                capture_output=True, text=True)
            if result.returncode == 0 and deb_path.is_file():
                outputs.append(deb_path)
            else:
                sys.stderr.write(
                    f"Warning: could not build .deb: {result.stderr.strip()}\n")
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return outputs


def package_windows(binary, out_dir, version):
    outputs = []
    staging = Path(tempfile.mkdtemp(prefix="superagent-windows-"))
    try:
        bundle = staging / "SuperAgent"
        bundle.mkdir()
        shutil.copy2(binary, bundle / "SuperAgent.exe")
        shutil.copy2(WEB / "icon.ico", bundle / "SuperAgent.ico")
        (bundle / "README.txt").write_text(
            "SuperAgent desktop app\r\n\r\n"
            "Run SuperAgent.exe to start SuperAgent. No Python install is\r\n"
            "required; the app icon is embedded in the executable.\r\n\r\n"
            "Single-command install alternatives:\r\n"
            "  irm https://nikolairozanov.com/install.ps1 | iex\r\n",
            encoding="utf-8")
        zip_path = out_dir / f"SuperAgent-{version}-windows-x64.zip"
        _zip_directory(bundle, "SuperAgent", zip_path)
        outputs.append(zip_path)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return outputs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=None,
                        help="path to the single-file executable")
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT),
                        help="output directory (default: dist/desktop)")
    parser.add_argument("--version", default=None,
                        help="version to embed (default: package version)")
    parser.add_argument("--platform", choices=("macos", "linux", "windows"),
                        default=None, help="override platform detection")
    parser.add_argument("--no-dmg", action="store_true",
                        help="skip macOS DMG creation")
    parser.add_argument("--sign-identity", default=None,
                        help="macOS Developer ID identity "
                             "(default: env or auto-detect)")
    parser.add_argument("--no-notarize", action="store_true",
                        help="skip macOS notarization even if credentials exist")
    parser.add_argument("--arch", choices=("arm64", "x86_64"), default=None,
                        help="override output architecture name (macOS)")
    parser.add_argument("--sign-binary", action="store_true",
                        help="also Developer ID sign the single-file binary "
                             "(macOS; the curl installer downloads it directly)")
    args = parser.parse_args(argv)

    version = args.version or _version()
    platform_name = args.platform
    if platform_name is None:
        if sys.platform == "darwin":
            platform_name = "macos"
        elif os.name == "nt":
            platform_name = "windows"
        elif sys.platform.startswith("linux"):
            platform_name = "linux"
        else:
            sys.stderr.write(f"Unsupported platform: {sys.platform}\n")
            return 2

    binary = Path(args.binary or (
        ROOT / "dist" / ("superagent.exe" if os.name == "nt"
                         else "superagent")))
    if not binary.is_file():
        sys.stderr.write(
            f"Binary not found: {binary}\n"
            "Run 'python scripts/build_app.py' first.\n")
        return 1
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if platform_name == "macos":
        if args.sign_binary:
            signed_with = sign_executable(binary, args.sign_identity)
            if signed_with:
                print(f"Signed {binary.name} with: {signed_with}")
            else:
                print(f"No Developer ID identity; {binary.name} stays ad-hoc signed")
        outputs = package_macos(
            binary, out_dir, version, make_dmg=not args.no_dmg,
            sign_identity=args.sign_identity,
            notarize=not args.no_notarize, arch=args.arch)
    elif platform_name == "linux":
        outputs = package_linux(binary, out_dir, version)
    else:
        outputs = package_windows(binary, out_dir, version)

    for path in outputs:
        size_mb = path.stat().st_size / (1024 * 1024)
        print(f"Built {path} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
