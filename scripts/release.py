#!/usr/bin/env python3
"""Build this platform's SuperAgent release locally and publish it to GitHub.

Releases are built on the machine that owns the signing identity instead of on
a hosted runner: macOS builds are signed with the local Developer ID and can be
notarized, and GitHub's macOS runners have repeatedly failed to be provisioned
at all. Linux and Windows cannot be cross-compiled by PyInstaller, so their
binaries come from the on-demand ``build-other-platforms`` workflow and are
attached with ``--attach-ci``.

What it does, in order:

1. checks the release preconditions (clean tree, tag ``v<version>`` on HEAD,
   ``pyproject.toml`` and ``superagent/__init__.py`` agreeing);
2. builds the single-file app (``scripts/build_app.py``);
3. packages the desktop bundle for this platform
   (``scripts/package_desktop.py`` -- on macOS that signs with the Developer ID
   identity, and notarizes + staples when notary credentials are configured);
4. stages the single-file binary under its release asset name;
5. writes ``SHA256SUMS.txt`` over everything that will be uploaded;
6. creates (or updates) the GitHub release, marked latest.

Everything it shells out to is what the docs describe, so ``--dry-run`` prints
the equivalent commands. Standard library only, like the other scripts here.

Usage::

    python3 scripts/release.py                 # build, package, publish
    python3 scripts/release.py --dry-run       # show the plan, upload nothing
    python3 scripts/release.py --no-build      # reuse an existing dist/
    python3 scripts/release.py --attach-ci     # also pull Linux/Windows artifacts
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
DESKTOP = DIST / "desktop"
OTHER_WORKFLOW = "build-other-platforms.yml"

REPO = "ai-nikolai/SuperAgent"


def run(command, *, check=True, capture=False, dry=False):
    if dry:
        print("  $ " + " ".join(str(part) for part in command))
        return ""
    result = subprocess.run(
        [str(part) for part in command],
        cwd=ROOT, text=True, capture_output=capture)
    if check and result.returncode != 0:
        sys.exit(f"command failed ({result.returncode}): {' '.join(map(str, command))}")
    return (result.stdout or "").strip() if capture else ""


def read_version():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'(?m)^version = "([^"]+)"', text)
    if not match:
        sys.exit("could not find a static version in pyproject.toml")
    return match.group(1)


def read_package_version():
    text = (ROOT / "superagent" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__ = "([^"]+)"', text)
    return match.group(1) if match else ""


def host_platform():
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "darwin":
        return "macos", ("arm64" if machine in ("arm64", "aarch64") else "x86_64"), \
               DIST / "superagent", f"superagent-macos-{'arm64' if machine in ('arm64', 'aarch64') else 'x86_64'}"
    if system == "linux":
        arch = "arm64" if machine in ("arm64", "aarch64") else "x86_64"
        return "linux", arch, DIST / "superagent", f"superagent-linux-{arch}"
    if os.name == "nt":
        return "windows", "x64", DIST / "superagent.exe", "superagent-windows-x64.exe"
    sys.exit(f"unsupported build platform: {system} {machine}")


def preflight(version, dry):
    """Fail before doing any work if the release would be wrong."""
    problems = []
    package_version = read_package_version()
    if package_version != version:
        problems.append(
            f"superagent/__init__.py says {package_version!r} but pyproject.toml "
            f"says {version!r} -- bump both")
    status = run(["git", "status", "--porcelain"], capture=True, dry=dry, check=False)
    if status and not dry:
        problems.append(f"working tree is dirty:\n{status}")
    tag = f"v{version}"
    tag_commit = run(["git", "rev-list", "-n", "1", tag], capture=True,
                     dry=dry, check=False)
    head = run(["git", "rev-parse", "HEAD"], capture=True, dry=dry, check=False)
    if tag_commit and head and tag_commit != head:
        problems.append(
            f"tag {tag} points at {tag_commit[:7]}, not HEAD ({head[:7]})")
    if not tag_commit and not dry:
        problems.append(f"tag {tag} does not exist yet -- "
                        f"run: git tag -a {tag} -m 'release {version}' && git push origin {tag}")
    if problems:
        sys.exit("release preflight failed:\n  - " + "\n  - ".join(problems))


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_uploads(version, asset_name, binary_path, attach_ci, dry):
    """Every file that goes into the release, as (path, asset name) pairs."""
    uploads = []
    if binary_path.is_file():
        staged = DIST / asset_name
        if staged != binary_path:
            if dry:
                print(f"  $ cp {binary_path} {staged}")
            else:
                shutil.copy2(binary_path, staged)
                staged.chmod(0o755)
        uploads.append(staged)
    else:
        sys.exit(f"missing built binary: {binary_path} (run without --no-build)")

    if DESKTOP.is_dir():
        uploads.extend(sorted(p for p in DESKTOP.iterdir() if p.is_file()))

    # Artifacts built on another machine (Linux/Windows bundles, an Intel macOS
    # build) are staged here by hand or by --attach-ci.
    other = DIST / "other"
    if other.is_dir():
        uploads.extend(sorted(p for p in other.iterdir() if p.is_file()))

    if attach_ci:
        ci_dir = DIST / "ci"
        # `gh run download` has no --workflow selector, so resolve the run id
        # of the most recent build-other-platforms dispatch first.
        run_id = run(["gh", "run", "list", "-R", REPO, "--workflow",
                      OTHER_WORKFLOW, "--limit", "1", "--json", "databaseId",
                      "--jq", ".[0].databaseId"], capture=True, dry=dry, check=False)
        if run_id:
            run(["gh", "run", "download", run_id, "-R", REPO, "-D", str(ci_dir)],
                dry=dry, check=False)
        if ci_dir.is_dir():
            for path in sorted(ci_dir.rglob("*")):
                if path.is_file():
                    target = DIST / path.name
                    if not dry:
                        shutil.copy2(path, target)
                    uploads.append(target)
            if not dry:
                shutil.rmtree(ci_dir, ignore_errors=True)
        elif not dry:
            print("  (no build-other-platforms artifacts found)")
    return uploads


def write_checksums(uploads, dry):
    lines = [f"{sha256(path)}  {path.name}" for path in uploads]
    checksum_file = DIST / "SHA256SUMS.txt"
    if dry:
        print(f"  would write {checksum_file.name} with {len(lines)} entries")
    else:
        checksum_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return checksum_file


def publish(version, assets, dry):
    tag = f"v{version}"
    exists = run(["gh", "release", "view", tag, "-R", REPO],
                 capture=True, dry=dry, check=False)
    if not exists and not dry:
        run(["gh", "release", "create", tag, *assets, "-R", REPO,
             "--title", f"SuperAgent {version}", "--generate-notes", "--latest"])
    else:
        run(["gh", "release", "upload", tag, *assets, "-R", REPO, "--clobber"],
            dry=dry)
    print(f"published {tag} with {len(assets)} asset(s)")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true",
                        help="print what would run, build and upload nothing")
    parser.add_argument("--no-build", action="store_true",
                        help="reuse the existing dist/ artifacts")
    parser.add_argument("--attach-ci", action="store_true",
                        help="also attach the Linux/Windows artifacts from the "
                             "build-other-platforms workflow")
    args = parser.parse_args(argv)

    version = read_version()
    plat, arch, binary, asset_name = host_platform()
    print(f"SuperAgent {version} -> {plat}/{arch}")

    preflight(version, args.dry_run)

    if not args.no_build:
        run([sys.executable, "scripts/build_app.py"], dry=args.dry_run)
    else:
        print("skipping build (--no-build)")

    if not args.no_build:
        # dist/desktop is a scratch directory: a leftover bundle from an earlier
        # version would otherwise be shipped alongside this release.
        if not args.dry_run and DESKTOP.is_dir():
            for stale in DESKTOP.iterdir():
                if stale.is_file():
                    stale.unlink()
        package = [sys.executable, "scripts/package_desktop.py",
                   "--binary", binary, "--version", version,
                   "--platform", plat, "--arch", arch]
        if plat == "macos":
            # The curl installer fetches the bare executable, so it is signed
            # separately from the .app bundle.
            package.append("--sign-binary")
        run(package, dry=args.dry_run)
    else:
        print("skipping packaging (--no-build); reusing dist/desktop")

    uploads = collect_uploads(version, asset_name, binary, args.attach_ci,
                              args.dry_run)
    checksum_file = write_checksums(uploads, args.dry_run)
    assets = [str(path) for path in uploads] + [str(checksum_file)]
    publish(version, assets, args.dry_run)

    print("\nNext:")
    print("  - upload to PyPI (mini-code-cli first): see docs/RELEASING.md")
    print("  - sync install.sh / install.ps1 into ai-nikolai.github.io if they changed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
