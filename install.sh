#!/usr/bin/env bash
# Install whisper-turbo-mlx: create .venv, install dependencies.
# Usage: ./install.sh [--link]
#   --link   also symlink ./trascrivi into ~/.local/bin
set -euo pipefail

cd "$(dirname "$0")"

LINK=0
for arg in "$@"; do
  case "$arg" in
    --link) LINK=1 ;;
    -h|--help) echo "usage: ./install.sh [--link]"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

# Find a Python >= 3.10: macOS ships 3.9 as /usr/bin/python3, so plain
# "python3" is often too old. $PYTHON overrides the search.
PY=""
for cand in "${PYTHON:-}" python3.13 python3.12 python3.11 python3.10 python3; do
  [ -n "$cand" ] || continue
  if command -v "$cand" >/dev/null 2>&1 &&
     "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PY="$cand"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "error: Python 3.10+ not found (tried python3.13 .. python3)." >&2
  echo "       Set PYTHON=/path/to/python3.12 and run again." >&2
  exit 1
fi
echo "using $PY ($("$PY" --version 2>&1))"

"$PY" - <<'PYCHECK'
import platform, sys
if platform.system() != "Darwin" or platform.machine() != "arm64":
    sys.exit(
        "whisper-turbo-mlx requires Apple Silicon (MLX). "
        "Detected: %s %s" % (platform.system(), platform.machine())
    )
if sys.version_info < (3, 10):
    sys.exit("Python 3.10 or newer is required")
PYCHECK

"$PY" -m venv .venv
./.venv/bin/python -m pip install --upgrade pip >/dev/null
./.venv/bin/python -m pip install -r requirements.txt

if [ "$LINK" = 1 ]; then
  mkdir -p "$HOME/.local/bin"
  ln -sf "$PWD/trascrivi" "$HOME/.local/bin/trascrivi"
  echo "linked: $HOME/.local/bin/trascrivi"
fi

printf '\ndone. Try:\n\n  ./trascrivi --help\n\n'
printf 'Or put this folder on your PATH:\n\n  export PATH="%s:$PATH"\n\n' "$PWD"
