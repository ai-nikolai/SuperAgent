# Generated app assets

This directory holds platform assets generated at build time (for example the
compiled macOS `SuperAgentShell` binary staged into `bin/` by
`scripts/build_app.py`).

The mini-code runtime is no longer vendored here: SuperAgent depends on the
pinned `mini-code-cli` distribution declared in `pyproject.toml`, and the
PyInstaller build bundles that installed package.
