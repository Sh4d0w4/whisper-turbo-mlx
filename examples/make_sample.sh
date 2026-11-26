#!/usr/bin/env bash
# Generate a short sample clip with the macOS speech synthesizer, then transcribe it.
set -euo pipefail
cd "$(dirname "$0")"

OUT="sample.aiff"
say -o "$OUT" "Hello. This is a local transcription test. Whisper runs entirely on this Mac, and the audio never leaves the machine."

echo "created $PWD/$OUT"
echo "now run:  ./trascrivi $PWD/$OUT"
