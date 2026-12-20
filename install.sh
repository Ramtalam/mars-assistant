#!/usr/bin/env bash
# One-shot installer for Aria on macOS.
set -euo pipefail
cd "$(dirname "$0")"

echo "==> Checking Python 3.10+"
PY=$(command -v python3.12 || command -v python3.11 || command -v python3 || true)
if [ -z "$PY" ] || ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)'; then
  echo "Python 3.10+ needed. Install with: brew install python@3.12"; exit 1
fi

echo "==> Creating virtual environment in .venv"
"$PY" -m venv .venv
source .venv/bin/activate
pip install --upgrade pip >/dev/null
pip install -e ".[dev]"

echo "==> Checking Google Chrome"
if [ ! -d "/Applications/Google Chrome.app" ]; then
  echo "   Chrome not found — installing Playwright's Chromium as a fallback."
  playwright install chromium
fi

echo "==> Checking Ollama (local AI)"
if command -v ollama >/dev/null 2>&1; then
  ollama pull qwen2.5:7b || true
  ollama pull nomic-embed-text || true
else
  echo "   Ollama not installed. Get it from https://ollama.com/download (or: brew install ollama),"
  echo "   then run: ollama pull qwen2.5:7b && ollama pull nomic-embed-text"
fi

mkdir -p "$HOME/.local/bin"
ln -sf "$(pwd)/.venv/bin/aria" "$HOME/.local/bin/aria"
echo
echo "==> Installed. Linked 'aria' into ~/.local/bin (add it to PATH if needed:"
echo "    echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.zshrc )"
echo
echo "Next: run  aria setup"
