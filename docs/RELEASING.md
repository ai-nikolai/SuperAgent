# Releasing SuperAgent

SuperAgent ships two things that have to stay in step:

| Package | Where it lives | Published by |
| --- | --- | --- |
| [`mini-code-cli`](https://github.com/ai-nikolai/mini-code-cli) | the agent itself | its own `Release` workflow (GitHub) + a manual PyPI upload |
| `superagent-desktop` | this repository (the app) | `scripts/release.py` run locally (GitHub release) + a manual PyPI upload |

`superagent-desktop` pins an **exact** mini-code version
(`dependencies = ["mini-code-cli==X.Y.Z.W"]` in `pyproject.toml`). That pin is
what SuperAgent's CI installs, and it is what `pip install superagent-desktop`
will resolve. Two consequences:

- **Release mini-code first.** SuperAgent's CI downloads the pinned wheel from
  the mini-code GitHub release (`releases/download/v<X>/mini_code_cli-<X>-py3-none-any.whl`,
  retried 30× with a 10 s sleep, PyPI as a fallback). A pin that has not been
  released yet makes every SuperAgent job fail.
- **On PyPI the order matters too.** Upload the mini-code release before the
  SuperAgent release that pins it, or `pip install superagent-desktop` resolves
  to a dependency that does not exist.

---

## 1. Cut the mini-code release

In the `mini-code-cli` checkout, on an up-to-date `main`:

```bash
# 1. bump the version (4 parts: major.minor.patch.micro)
$EDITOR pyproject.toml          # version = "0.3.13.0"

# 2. commit and push to main
git commit -am "release: 0.3.13.0"
git push origin main

# 3. tag + push through the project helper (safe to re-run)
python3 scripts/push_version_tag.py
```

`scripts/push_version_tag.py` reads the version from `pyproject.toml`, refuses
if `HEAD` is not exactly the tip of `origin/main`, refuses if `pyproject.toml`
has uncommitted changes, then creates the annotated `v<version>` tag and pushes
just that tag.

The `Release` workflow then: checks the tag is on `main`, checks the tag matches
`pyproject.toml`, builds the sdist + wheel, runs `twine check`, and creates the
GitHub release with the artifacts attached. It **does not** publish to PyPI
(see [§4](#4-publish-to-pypi)).

## 2. Bump the pin and the SuperAgent version

```bash
cd SuperAgent
$EDITOR pyproject.toml            # version = "0.1.42"
#                                 dependencies = ["mini-code-cli==0.3.13.0"]
$EDITOR superagent/__init__.py    # __version__ = "0.1.42"   <-- also this one!

python3 -m unittest discover -s tests        # needs the pinned mini-code importable
git commit -am "release: 0.1.42"             # with the pin bump
git push origin main
git tag -a v0.1.42 -m "release 0.1.42" && git push origin v0.1.42
```

**Bump both version strings.** `pyproject.toml` names the release; the printed
`superagent --version` reads `superagent/__init__.py:__version__`. 0.1.41 shipped
binaries that reported 0.1.40 because only the first was bumped. The release
workflow now fails when the tag, `pyproject.toml` and `__version__` disagree,
and `tests/test_superagent.py::VersionTest` catches it locally.

## 3. Build and publish the release locally

Releases are built on the machine that owns the signing identity, not on a
hosted runner: a runner has no Developer ID certificate, and GitHub's macOS
runners have repeatedly failed to be provisioned at all. CI runs the tests and
builds the sdist/wheel only.

```bash
cd SuperAgent
python3 scripts/release.py            # build, package, sign, checksum, publish
python3 scripts/release.py --dry-run  # print the plan, upload nothing
```

`scripts/release.py` refuses to run unless the tree is clean, the tag
`v<version>` is on `HEAD`, and `pyproject.toml` and `superagent/__init__.py`
agree. It then:

1. builds the single-file app (`scripts/build_app.py`);
2. packages this platform's bundle (`scripts/package_desktop.py`) — on macOS it
   signs the standalone binary, the `.app` and the DMG with the local Developer
   ID, and notarizes + staples when notary credentials are configured;
3. writes `SHA256SUMS.txt` over exactly the files it uploads;
4. creates the GitHub release (marked latest) or re-uploads the assets.

PyInstaller cannot cross-compile, so a Mac produces Mac (arm64) artifacts only.
Linux and Windows binaries come from the on-demand
`.github/workflows/build-other-platforms.yml` workflow — it never triggers on a
tag:

```bash
gh workflow run build-other-platforms.yml -R ai-nikolai/SuperAgent
python3 scripts/release.py --attach-ci     # download those artifacts and attach them
```

`--attach-ci` downloads the artifacts of the **most recent** `build-other-platforms`
run (`gh run download` has no workflow selector, so the script resolves the run id
first). Wait for that run to finish and make sure it was dispatched from the
release commit - a leftover `dist/other/` from a previous release would otherwise
be uploaded under the new version's name.

Artifacts built anywhere else can be dropped into `dist/other/` by hand; the
script uploads whatever is there.

Bundles carry the version and platform in their file name
(`SuperAgent-<version>-macos-arm64.dmg`); the single-file binaries keep a stable
name because `install.sh` resolves them from `releases/latest`. The website's
download links name the version explicitly, so update them (and the version it
displays) on every release:

| Platform | Asset |
| --- | --- |
| macOS arm64 / x86_64 | `SuperAgent-<version>-macos-arm64.dmg`, `…‑macos-x86_64.dmg` (+ `.zip`) |
| Linux x86_64 | `SuperAgent-<version>-linux-x86_64.tar.gz` (+ `.deb`) |
| Windows x64 | `SuperAgent-<version>-windows-x64.zip` |

Intel macOS (`SuperAgent-macos-x86_64.*`, `superagent-macos-x86_64`) needs an
Intel runner or an Intel machine; an arm64 Mac cannot produce it.

## 4. Publish to PyPI

Neither repository's CI publishes to PyPI today — it is a deliberate, one-way
manual step. For `mini-code-cli` the full instructions live in that repo's
`docs/README_DEV.md` (§ *Manual / PyPI upload*).

```bash
python3 -m build
python3 -m twine check dist/*
TWINE_USERNAME="__token__" TWINE_PASSWORD="$PYPI_API_KEY" \
  python3 -m twine upload dist/*
```

**Upload order: `mini-code-cli` first, then `superagent-desktop`.**

To make it automatic, use [trusted publishing](https://docs.pypi.org/trusted-publishers/)
(no token in secrets):

1. On PyPI → the project → **Publishing** → add a GitHub trusted publisher:
   owner `ai-nikolai`, the repository, workflow `release.yml`, environment `pypi`.
2. Add a job to `release.yml`:

```yaml
  pypi:
    needs: publish
    runs-on: ubuntu-latest
    environment: pypi
    permissions:
      id-token: write
    steps:
      - uses: actions/download-artifact@v4
        with: { path: release, merge-multiple: true }
      - uses: pypa/gh-action-pypi-publish@release/v1
        with: { packages-dir: release }
```

Add the same job to mini-code's `release.yml` and release that first.

## 5. Update the website (`ai-nikolai.github.io`)

The site is a Jekyll repo; pushing to `master` republishes
<https://nikolairozanov.com>.

1. **`_pages/projects.md`** — the download buttons already point at
   `.../releases/latest/download/<asset>`, so they follow the newest release
   automatically. Only edit this file if an asset *name* changed, or if the
   description/prose needs updating (for example the macOS signing note, which
   currently says "Developer ID signed locally (notarization pending)").
2. **`install.sh` / `install.ps1`** at the website root are the copies served as
   <https://nikolairozanov.com/install.sh> and `install.ps1`. They are mirrors of
   the files at the SuperAgent repository root — copy them over whenever they
   change:

   ```bash
   cp ../SuperAgent/install.sh  install.sh
   cp ../SuperAgent/install.ps1 install.ps1
   git add install.sh install.ps1 && git commit -m "chore: sync desktop installers"
   ```

3. **`_pages/about.md`** — the news list at the top; add a line only for a
   release worth announcing, not for every patch.
4. Push to `master` and let GitHub Pages rebuild.

## 6. macOS code signing and notarization

`scripts/package_desktop.py` already implements the whole chain; what it needs
is credentials.

| Env / secret | Purpose |
| --- | --- |
| `MACOS_CERTIFICATE_P12` | base64 of a **Developer ID Application** `.p12` (with its private key) |
| `MACOS_CERTIFICATE_PASSWORD` | the `.p12` password |
| `MACOS_KEYCHAIN_PASSWORD` | any password for the temporary build keychain |
| `APPLE_ID`, `APPLE_APP_PASSWORD`, `APPLE_TEAM_ID` | `notarytool` with an app-specific password |
| *or* `APP_STORE_CONNECT_API_KEY` (the `.p8` body), `..._KEY_ID`, `..._ISSUER_ID` | `notarytool` with an API key (preferred in CI) |
| `SUPERAGENT_SIGN_IDENTITY` | optional explicit identity instead of keychain auto-discovery |

**Current state (local releases):** the Developer ID Application identity lives
in the login keychain and an App Store Connect API key is stored there as the
`notarytool` profile **`superagent-notary`**. Notarization is therefore a flag
on the normal local build:

```bash
SUPERAGENT_NOTARY_PROFILE=superagent-notary \
  python3 scripts/package_desktop.py --binary dist/superagent \
  --version X.Y.Z --platform macos --arch arm64 --sign-binary
```

Without the profile the same command still signs (Developer ID + hardened
runtime) but prints *"No notarization credentials configured; the app is
Developer ID signed but not notarized."* — Gatekeeper then reports
`source=Unnotarized Developer ID` and the first launch needs right-click →
**Open**.

The equivalent environment variables, if a keychain profile is not wanted:

- `APP_STORE_CONNECT_API_KEY_PATH` (+ `..._KEY_ID`, `..._ISSUER_ID`) — the `.p8`
  on disk; or `SUPERAGENT_NOTARY_KEY_PATH` / `_KEY_ID` / `_ISSUER_ID`
- `APPLE_ID`, `APPLE_APP_PASSWORD`, `APPLE_TEAM_ID` — an app-specific password
- `SUPERAGENT_NOTARY_PROFILE` — a `notarytool` keychain profile (what is used here)

**CI signing is not configured and no longer needed** — releases are built
locally, and a hosted runner has no certificate. If that ever changes, the
secrets a runner would need are `MACOS_CERTIFICATE_P12` (base64 `.p12`),
`MACOS_CERTIFICATE_PASSWORD`, `MACOS_KEYCHAIN_PASSWORD` and an App Store Connect
key (`APP_STORE_CONNECT_API_KEY` = the `.p8` contents, `..._KEY_ID`,
`..._ISSUER_ID`); `APPLE_TEAM_ID` is already set.

Verify a published DMG locally:

```bash
codesign -dv --verbose=4 /Applications/SuperAgent.app        # Authority: Developer ID Application: ...
codesign --verify --deep --strict --verbose=2 /Applications/SuperAgent.app
spctl -a -vvv -t install /Applications/SuperAgent.app        # source=Notarized Developer ID
xcrun stapler validate /Applications/SuperAgent.app
spctl -a -vvv -t open --context context:primary-signature SuperAgent-<version>-macos-arm64.dmg
```

Notes that bite:

- The app is signed with `--options runtime` (hardened runtime) and
  `scripts/entitlements.plist`; PyInstaller needs the
  `allow-unsigned-executable-memory`, `allow-dyld-environment-variables` and
  `disable-library-validation` entitlements it already declares. Adding
  entitlements means re-signing *and* re-notarizing.
- `--deep` is convenient but Apple discourages it; signing is done inner-first
  here in practice because the bundle is a single executable plus resources.
- Notarization is asynchronous: the workflow uses `notarytool submit --wait`,
  then `stapler staple`. Staple the DMG as well as the `.app` if the DMG is what
  users download.
- A `.p12` without its intermediate certificate produces
  *"unable to build chain to self-signed root"* — import the Apple intermediate
  into the temporary keychain as well, or export the `.p12` with the chain
  included.
- Windows remains unverified by SmartScreen; an Authenticode certificate is a
  separate purchase.

## 7. Post-release checklist

```bash
gh release view v0.1.42 -R ai-nikolai/SuperAgent          # assets + SHA256SUMS.txt
gh run list -R ai-nikolai/SuperAgent --limit 5            # CI (tests) green on the tag
curl -fsSL https://nikolairozanov.com/install.sh | sh -s -- --version 0.1.42
superagent --version                                      # 0.1.42
cd /tmp && unzip -q ~/Downloads/SuperAgent-macos-arm64.zip
spctl -a -vvv -t exec SuperAgent.app                      # source=Notarized Developer ID
xcrun stapler validate SuperAgent.app                     # "The validate action worked!"
```

- [ ] `mini-code-cli` release exists and has the wheel attached
- [ ] SuperAgent release has DMG/ZIP/tar.gz + `SHA256SUMS.txt`, marked *latest*
- [ ] tag matches `pyproject.toml` **and** `superagent/__init__.py` `__version__`
- [ ] `superagent --version` reports the new version (not the previous one)
- [ ] macOS artifacts report `source=Notarized Developer ID` (built with
      `SUPERAGENT_NOTARY_PROFILE=superagent-notary`)
- [ ] PyPI uploaded (mini-code first) if this release is meant to be on PyPI
- [ ] website `install.sh` / `install.ps1` in sync
- [ ] `pip install -U superagent-desktop` (or the installer) reports the new version
