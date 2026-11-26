#!/usr/bin/env python3
"""Audio/video -> text and subtitles, 100% local (MLX, Apple Silicon GPU).

Usage:
  trascrivi FILE [FILE...] [-l en] [--out DIR] [--model ...] [--prompt TEXT]
                 [--denoise | --enhance rnnoise] [--no-vad] [--no-srt] [-q]

- Engine: whisper large-v3-turbo on Metal via MLX (~10-15x realtime on M1)
- Silero VAD skips silence (faster, no hallucinations in empty audio)
- --denoise rescues quiet/noisy recordings; --enhance rnnoise uses a neural
  denoiser instead (needs a std.rnnn model, see README)
- --prompt biases decoding toward technical vocabulary / names
- Output: FILE.txt + FILE.srt next to the input (or in --out)
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

HERE = Path(__file__).resolve().parent
DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo"
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".oga", ".opus",
             ".wma", ".aiff", ".aif", ".amr", ".mp4", ".mov", ".mkv", ".webm", ".m4v", ".3gp"}
MAX_CHUNK = 90.0     # seconds of speech per Whisper chunk
PAD = 0.5            # context padding around each cut (Whisper needs it)


def hms(sec):
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def srt_time(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def ffmpeg_bin():
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


FFMPEG = ffmpeg_bin()
os.environ["PATH"] = str(Path(FFMPEG).parent) + os.pathsep + os.environ.get("PATH", "")


RNNOISE_MODEL = Path(os.environ.get("RNNOISE_MODEL")
                      or Path.home() / ".local/share/rnnoise/std.rnnn")
RNNOISE_AF = ("highpass=f=80,arnndn=m=" + str(RNNOISE_MODEL) + ","
              "dynaudnorm=p=0.95:f=400:g=15:m=12,alimiter=limit=0.97")
DENOISE_AF = ("highpass=f=100,afftdn=nf=-40,"
              "dynaudnorm=p=0.95:f=400:g=15:m=12,alimiter=limit=0.97")


def to_wav16k(src, dst, denoise=False, af=None):
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-vn"]
    if af:
        cmd += ["-af", af]
    elif denoise:
        cmd += ["-af", DENOISE_AF]
    cmd += ["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dst)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit(f"ffmpeg cannot decode {src}:\n{p.stderr.strip()[:600]}")


def vad_segments(wav):
    """Speech intervals via Silero VAD (separate process: PyTorch memory is released)."""
    p = subprocess.run([sys.executable, str(HERE / "vad.py"), str(wav)],
                       capture_output=True, text=True)
    if p.returncode != 0:
        print(f"!! VAD failed, transcribing everything: {p.stderr.strip()[:300]}", file=sys.stderr)
        return None
    data = json.loads(p.stdout.strip().splitlines()[-1])
    return [(a, b) for a, b in data["segments"]], data["duration"]


def chunks_from_segments(segs, duration):
    out, cur_start, cur_end = [], None, None
    for a, b in segs:
        if cur_start is None:
            cur_start, cur_end = a, b
        elif b - cur_start <= MAX_CHUNK and a - cur_end <= 2.0:
            cur_end = b
        else:
            out.append((cur_start, cur_end))
            cur_start, cur_end = a, b
    if cur_start is not None:
        out.append((cur_start, cur_end))
    return [(max(0.0, a - PAD), min(duration, b + PAD)) for a, b in out]


def main():
    ap = argparse.ArgumentParser(description="Transcribe audio to text and subtitles, offline.")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--language", "-l", default="auto", help="language code (en, it, ...) or 'auto'")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--out", default=None, help="output folder (default: next to the audio file)")
    ap.add_argument("--srt", dest="srt", action="store_true", default=True)
    ap.add_argument("--no-srt", dest="srt", action="store_false")
    ap.add_argument("--prompt", default=None,
                    help="context / technical vocabulary fed to the decoder")
    ap.add_argument("--temperature", default="0.0",
                    help="fallback schedule, e.g. 0.0,0.2,0.4")
    ap.add_argument("--condition", action="store_true",
                    help="use previous text as context for the next chunk")
    ap.add_argument("--enhance", default=None, choices=["rnnoise"],
                    help="neural denoise instead of the afftdn filter")
    ap.add_argument("--denoise", action="store_true",
                    help="noise reduction + normalisation for quiet/noisy audio")
    ap.add_argument("--no-vad", dest="vad", action="store_false", default=True)
    ap.add_argument("--quiet", "-q", action="store_true")
    a = ap.parse_args()
    a.temps = tuple(float(x) for x in str(a.temperature).split(",") if x.strip())
    if a.enhance == "rnnoise" and not RNNOISE_MODEL.exists():
        raise SystemExit(f"--enhance rnnoise needs an RNNoise model at {RNNOISE_MODEL} "
                         f"(or set RNNOISE_MODEL); see README")
    a.af = RNNOISE_AF if a.enhance == "rnnoise" else None

    import mlx_whisper

    outdir = Path(a.out).expanduser() if a.out else None
    if outdir:
        outdir.mkdir(parents=True, exist_ok=True)

    rc = 0
    for f in a.files:
        src = Path(f).expanduser()
        if not src.exists():
            print(f"!! not found: {src}", file=sys.stderr)
            rc = 1
            continue
        t0 = time.time()
        name = src.stem
        dest = outdir or src.parent
        with tempfile.TemporaryDirectory(prefix="trascrivi-") as td:
            wav = Path(td) / "full.wav"
            to_wav16k(src, wav, denoise=a.denoise, af=a.af)

            duration = 0.0
            limits = None
            if a.vad:
                res = vad_segments(wav)
                if res is not None:
                    segs, duration = res
                    if not segs:
                        (dest / f"{name}.txt").write_text("", encoding="utf-8")
                        print(f"[{src.name}] no speech detected -> {dest / (name + '.txt')}")
                        continue
                    limits = chunks_from_segments(segs, duration)

            if not limits:
                # no VAD: fixed-size MAX_CHUNK blocks
                dur_p = subprocess.run([FFMPEG, "-hide_banner", "-i", str(wav)],
                                       capture_output=True, text=True).stderr
                dm = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", dur_p)
                if dm:
                    duration = (int(dm.group(1)) * 3600 + int(dm.group(2)) * 60
                                + float(dm.group(3)))
                else:
                    duration = 0.0
                    print("!! cannot read duration from ffmpeg output", file=sys.stderr)
                limits = [(x, min(duration, x + MAX_CHUNK)) for x in
                          [i * MAX_CHUNK for i in range(int(duration // MAX_CHUNK) + 1)]
                          if x < duration]

            if not a.quiet:
                print(f"[{src.name}] audio {hms(duration)} in {len(limits)} speech chunks",
                      flush=True)

            all_segs = []
            for i, (start, end) in enumerate(limits, 1):
                piece = Path(td) / f"p{i:04d}.wav"
                subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                                "-ss", f"{start:.3f}", "-t", f"{max(0.2, end - start):.3f}",
                                "-i", str(wav), "-ac", "1", "-ar", "16000",
                                "-c:a", "pcm_s16le", str(piece)], check=False)
                if not piece.exists() or piece.stat().st_size < 1000:
                    continue
                r = mlx_whisper.transcribe(
                    str(piece), path_or_hf_repo=a.model,
                    language=None if a.language in ("auto", "") else a.language,
                    verbose=None, condition_on_previous_text=a.condition,
                    word_timestamps=False, temperature=a.temps,
                    initial_prompt=(a.prompt or None),
                )
                for s in r.get("segments") or []:
                    txt = (s.get("text") or "").strip()
                    if not txt:
                        continue
                    all_segs.append({"start": s["start"] + start, "end": s["end"] + start,
                                     "text": txt})
                if not a.quiet:
                    print(f"  {i}/{len(limits)}", end="\r", flush=True)

        all_segs.sort(key=lambda s: s["start"])
        # testo: paragrafi nuovi quando c'e' un buco > 2s
        parts, prev_end = [], None
        for s in all_segs:
            if prev_end is not None and s["start"] - prev_end > 2.0:
                parts.append("\n\n")
            elif parts:
                parts.append(" ")
            parts.append(s["text"])
            prev_end = s["end"]
        text = "".join(parts).strip()
        (dest / f"{name}.txt").write_text(text + ("\n" if text else ""), encoding="utf-8")

        if a.srt and all_segs:
            lines = []
            for i, s in enumerate(all_segs, 1):
                lines += [str(i), f"{srt_time(s['start'])} --> {srt_time(s['end'])}", s["text"], ""]
            (dest / f"{name}.srt").write_text("\n".join(lines), encoding="utf-8")

        dur = time.time() - t0
        if a.quiet:
            print(dest / f"{name}.txt")
        else:
            speech = sum(s["end"] - s["start"] for s in all_segs)
            speed = (duration / dur) if dur > 0 else 0
            print(f"\n[{src.name}] audio {hms(duration)} (speech {hms(speech)}) "
                  f"time {hms(dur)} = {speed:.1f}x -> {dest / (name + '.txt')}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
