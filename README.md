# whisper-turbo-mlx

**Fast, free, fully local audio & video transcription for Apple Silicon.**

Whisper `large-v3-turbo` on the GPU via [MLX](https://github.com/ml-explore/mlx), [Silero VAD](https://github.com/snakers4/silero-vad) to skip silence, ffmpeg for any input format. ~11x realtime on a Mac mini: a 50-minute recording becomes text in about 5 minutes — offline, no API keys, nothing uploaded anywhere.

Three interfaces, one engine:

| Interface | What it does |
|---|---|
| `trascrivi` | CLI → `.txt` + `.srt` next to the input |
| `watch.py` | Folder watcher: drop a file, get the transcript |
| `server.py` | Tiny web UI with upload (usable from a phone on the same network) |

## Why

Cloud transcription is paid per minute, rate-limited, or ships your audio to someone else's server — and it is often meeting recordings, interviews, lectures, personal voice notes. This does the same job on the machine you already own, with no quota.

## Requirements

- Apple Silicon Mac (M1 or newer), macOS 13+
- Python 3.10+
- ~2 GB of disk for the model (downloaded once on first run)
- ffmpeg is bundled automatically through `imageio-ffmpeg`

MLX is Apple-only, so this does not run on Intel Macs or Linux.

## Install

```bash
git clone https://github.com/<you>/whisper-turbo-mlx.git
cd whisper-turbo-mlx
./install.sh            # creates .venv and installs dependencies
./install.sh --link     # optional: symlink the CLI into ~/.local/bin
```

Then either use the symlink or add the folder to your `PATH`:

```bash
export PATH="$PWD:$PATH"
```

The first transcription downloads `mlx-community/whisper-large-v3-turbo` (~1.5 GB) and caches it.

## Usage

### CLI

```bash
trascrivi audio.mp3                      # auto language detection
trascrivi interview.m4a -l it            # force Italian
trascrivi lecture.mp4 talk.webm          # several files, one run
trascrivi memo.m4a --out ~/Desktop       # write output elsewhere
trascrivi podcast.mp3 --no-srt -q        # text only, quiet
trascrivi call.m4a --no-vad              # disable silence skipping
trascrivi big.mp4 --model mlx-community/whisper-small-mlx
trascrivi lecture.m4a --denoise         # quiet or noisy recording
trascrivi lab.mp4 --prompt "biomechanics, EMG, gait cycle"
```

| Flag | Meaning |
|---|---|
| `-l, --language` | Language code (`en`, `it`, ...) or `auto` (default) |
| `--model` | Any MLX Whisper model on Hugging Face |
| `--out DIR` | Output folder (default: next to the audio) |
| `--no-srt` | Skip subtitle generation |
| `--no-vad` | Disable Silero VAD (faster on dense speech, more hallucinations in silence) |
| `-q, --quiet` | No progress output |
| `--denoise` | High-pass + FFT denoise + loudness normalisation for quiet/noisy audio |
| `--enhance rnnoise` | Neural denoise (RNNoise) instead of `--denoise`; needs a model, see below |
| `--prompt TEXT` | Seed the decoder with technical vocabulary, names, jargon |
| `--temperature LIST` | Fallback schedule, e.g. `0.0,0.2,0.4` (default `0.0`) |
| `--condition` | Feed each chunk the previous text as context |

Each input `file.mp3` produces `file.txt` and `file.srt`. The final line reports measured speed:

```text
[interview.m4a] audio 00:51:12 (speech 00:44:03) time 00:04:41 = 10.9x -> interview.txt
```

### Quiet or noisy audio

A phone recording from the back of a room can sit around -35 dB with hiss on top.
Silero VAD then sees no speech at all and the output is empty. `--denoise` puts a
high-pass filter, FFT denoise, dynamic normalisation and a limiter in front of the
WAV conversion, which reliably rescues those files:

```bash
trascrivi lecture.m4a --denoise -l en
```

`--enhance rnnoise` uses the neural denoiser instead. It handles heavy broadband
noise better, but it also colours clean audio (in a test on the bundled sample it
turned "Mac" into "smack"), so try `--denoise` first. To enable it, drop any
RNNoise model at the default path (or point `RNNOISE_MODEL` somewhere else):

```bash
mkdir -p ~/.local/share/rnnoise
curl -L -o ~/.local/share/rnnoise/std.rnnn \
  https://raw.githubusercontent.com/GregorR/rnnoise-models/master/somnolent-hogwash-2018-09-01/sh.rnnn
```

For long technical lectures, `--prompt` is cheap and often worth more than either
denoiser: one line of domain vocabulary stops most of the "similar sounding word"
errors.

### Low-memory Macs (8 GB)

The full-precision model needs ~3 GB of weights, and the VAD process pulls PyTorch
next to it; on 8 GB machines that pushes the system into swap and turns a one-hour
file into a two-hour job. An 8-bit conversion keeps essentially the same output and
fits comfortably:

```bash
mkdir -p ~/.local/share/whisper-models/large-v3-8bit
cd ~/.local/share/whisper-models/large-v3-8bit
curl -LO https://huggingface.co/mlx-community/whisper-large-v3-8bit/resolve/main/config.json
curl -LO https://huggingface.co/mlx-community/whisper-large-v3-8bit/resolve/main/multilingual.tiktoken
curl -L -o weights.safetensors https://huggingface.co/mlx-community/whisper-large-v3-8bit/resolve/main/model.safetensors
trascrivi long.m4a --model ~/.local/share/whisper-models/large-v3-8bit
```

`mlx-whisper` looks for `weights.safetensors`, while the Hugging Face repo ships
`model.safetensors`; the last `curl` just saves it under the expected name.
Measured on an 8 GB M1: 76 minutes of speech in ~11 minutes (~6x realtime).

### Folder watcher

```bash
./watch.py                # watches ~/Downloads
./watch.py ~/Desktop      # or any folder
```

Every new audio/video file up to 400 MB is transcribed automatically (waiting 4 s so the copy can finish). Already-seen files are remembered in `~/.trascrivi-watch.json`, so nothing is processed twice. Log: `~/trascrizioni/watch.log`. Stop with Ctrl-C or `pkill -f trascrivi-watch`.

### Web UI

```bash
./server.py --token change-me --port 8790 --out ~/trascrizioni-web
```

Open `http://localhost:8790/t/change-me/` on the Mac, or the same URL with the Mac's LAN IP from a phone. Upload a file, pick a language, watch progress, download the `.txt`/`.srt`. The token is the only access control — use a long random one if the port is reachable outside your LAN.

## How it works

```text
any audio/video ──► ffmpeg ──► 16 kHz mono WAV  (optional --denoise here)
                                   │
                                   ▼
                        Silero VAD (speech intervals)
                                   │
                                   ▼
                 mlx-whisper large-v3-turbo, segment by segment
                                   │
                                   ▼
                        merge texts ──► .txt + .srt
```

- VAD runs in a **separate process** (it needs PyTorch): the speech detector's memory is released immediately instead of sitting next to MLX for the whole session.
- VAD thresholds are tuned slightly below the Silero defaults (`0.35`, 150 ms minimum speech) because short opening words like "Hello." otherwise get cut before the first detected interval.
- Only the spoken intervals are sent to the model, so silence costs nothing and produces no phantom text.
- Segments are padded around detected speech, then the model's own timestamps are used for the SRT.
- Long files are processed in chunks so memory stays flat.

## Performance

Measured on a Mac mini (Apple Silicon) with `whisper-large-v3-turbo`:

| Input length | Wall time | Speed |
|---|---|---|
| 50 min speech, English | ~5 min | ~11x realtime |
| 10 min speech, Italian | ~1 min | ~10x realtime |

Small models (`whisper-small-mlx`, `whisper-medium-mlx`) trade accuracy for roughly 2–3x more speed. Cloud services bill for this same job per minute; here the only cost is electricity.

## Project layout

```text
trascrivi      launcher: runs trascrivi.py with the repo's virtualenv
trascrivi.py   CLI entry point (argparse, ffmpeg conversion, SRT writing)
vad.py         Silero VAD helper, prints JSON speech intervals
watch.py       folder watcher with dedupe state
server.py      stdlib HTTP server + single-page upload UI
install.sh     venv + dependencies (+ optional CLI symlink)
examples/      generate a sample clip and transcribe it
```

No dependencies beyond MLX, mlx-whisper, silero-vad, numpy and imageio-ffmpeg.

## Limitations

- Apple Silicon only (MLX has no other backend).
- No speaker diarization (who spoke when).
- No word-level timestamps yet.
- SRT lines follow Whisper's segment boundaries: readable subtitles, not broadcast-grade line breaking.

## License

MIT — see [LICENSE](LICENSE).
