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

PY="${PYTHON:-python3}"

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
