#!/usr/bin/env bash
# Generate a short sample clip with the macOS speech synthesizer, then transcribe it.
set -euo pipefail
cd "$(dirname "$0")"

OUT="sample.aiff"
TEXT="Hello. This is a local transcription test. Whisper runs entirely on this Mac, and the audio never leaves the machine."

# Prefer an installed English voice; fall back to the system default.
VOICE="$(say -v '?' | awk '$0 ~ / en_/ {sub(/ +(en_[A-Za-z]+).*/, ""); print; exit}')"
if [ -n "$VOICE" ]; then
  say -v "$VOICE" -o "$OUT" "$TEXT"
else
  say -o "$OUT" "$TEXT"
fi

echo "created $PWD/$OUT"
echo "now run:  ./trascrivi $PWD/$OUT -l en"
