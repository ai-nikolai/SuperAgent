#!/bin/sh
# Install SuperAgent as a standalone command (no Python required).
#
# Usage:
#   curl -fsSL https://ai-nikolai.github.io/install.sh | sh
#   curl -fsSL https://ai-nikolai.github.io/install.sh | sh -s -- --version 0.1.12
#
# Environment variables:
#   SUPERAGENT_VERSION      release version without the leading "v" (default: latest)
#   SUPERAGENT_INSTALL_DIR  install directory (default: ~/.local/bin)
set -eu

REPO="ai-nikolai/SuperAgent"
INSTALL_DIR="${SUPERAGENT_INSTALL_DIR:-$HOME/.local/bin}"
VERSION="${SUPERAGENT_VERSION:-}"

usage() {
  cat <<'EOF'
Install SuperAgent as a standalone command.

Usage:
  curl -fsSL https://ai-nikolai.github.io/install.sh | sh
  curl -fsSL https://ai-nikolai.github.io/install.sh | sh -s -- [options]

Options:
  --version <x.y.z>   install a specific release (default: latest)
  --dir <path>        install directory (default: ~/.local/bin)
  -h, --help          show this help

Environment:
  SUPERAGENT_VERSION, SUPERAGENT_INSTALL_DIR
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --version)
      [ "$#" -ge 2 ] || { echo "error: --version needs a value" >&2; exit 2; }
      VERSION="${2#v}"
      shift 2
      ;;
    --version=*)
      VERSION="${1#--version=}"
      VERSION="${VERSION#v}"
      shift
      ;;
    --dir|--install-dir)
      [ "$#" -ge 2 ] || { echo "error: $1 needs a value" >&2; exit 2; }
      INSTALL_DIR="$2"
      shift 2
      ;;
    --dir=*|--install-dir=*)
      INSTALL_DIR="${1#*=}"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

os="$(uname -s)"
arch="$(uname -m)"
case "$os" in
  Darwin) platform="macos" ;;
  Linux) platform="linux" ;;
  *)
    echo "error: unsupported OS '$os'. Download a release or use: pipx install superagent-desktop" >&2
    exit 1
    ;;
esac
case "$arch" in
  x86_64|amd64) cpu="x86_64" ;;
  arm64|aarch64) cpu="arm64" ;;
  *)
    echo "error: unsupported architecture '$arch'. Download a release or use: pipx install superagent-desktop" >&2
    exit 1
    ;;
esac

asset="superagent-${platform}-${cpu}"
if [ -n "$VERSION" ]; then
  url="https://github.com/${REPO}/releases/download/v${VERSION}/${asset}"
else
  url="https://github.com/${REPO}/releases/latest/download/${asset}"
fi

tmp="${TMPDIR:-/tmp}/superagent-download.$$"
staged="$INSTALL_DIR/.superagent-download.$$"
cleanup() {
  rm -f "$tmp" "$staged"
}
trap cleanup EXIT HUP INT TERM

echo "Downloading SuperAgent (${platform}/${cpu})..."
if command -v curl >/dev/null 2>&1; then
  if ! curl -fL --retry 3 --connect-timeout 15 -o "$tmp" "$url"; then
    echo "error: could not download $url" >&2
    echo "Alternative: pipx install superagent-desktop" >&2
    exit 1
  fi
elif command -v wget >/dev/null 2>&1; then
  if ! wget -q -O "$tmp" "$url"; then
    echo "error: could not download $url" >&2
    echo "Alternative: pipx install superagent-desktop" >&2
    exit 1
  fi
else
  echo "error: curl or wget is required" >&2
  exit 1
fi

mkdir -p "$INSTALL_DIR"
cp "$tmp" "$staged"
chmod 0755 "$staged"
mv -f "$staged" "$INSTALL_DIR/superagent"
trap - EXIT HUP INT TERM
rm -f "$tmp"

echo "Installed $INSTALL_DIR/superagent"
"$INSTALL_DIR/superagent" --version

case ":${PATH:-}:" in
  *":$INSTALL_DIR:"*) ;;
  *)
    echo
    echo "Note: $INSTALL_DIR is not on your PATH yet. Add this to your shell profile:"
    echo "  export PATH=\"$INSTALL_DIR:\$PATH\""
    ;;
esac

echo
echo "Run 'superagent' to start."
