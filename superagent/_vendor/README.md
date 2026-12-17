# Vendored mini-code runtime

`mini_code_cli/` is a copy of the mini-code package from
https://github.com/ai-nikolai/mini-code-cli (AGPL-3.0-only, see the root
`LICENSE`), including the `--protocol` mode and tool-registry support that
SuperAgent requires.

SuperAgent prefers a local checkout or an explicitly configured mini-code
(`MINI_CODE_PATH`, a host's `mini_code_source` / `mini_code_command`), and
falls back to this bundled copy so a plain `pip install superagent-desktop`
works without a separate mini-code install. Refresh it from a mini-code
checkout with:

```bash
rm -rf superagent/_vendor/mini_code_cli
cp -R ../mini-code-cli/mini_code_cli superagent/_vendor/mini_code_cli
find superagent/_vendor -name '__pycache__' -prune -exec rm -rf {} +
```
