#!/usr/bin/env python3
"""Sorveglia ~/Downloads: ogni nuovo audio/video lo trascrive da solo (locale).

Avvio:  nohup trascrivi-watch > /tmp/trascrivi-watch.log 2>&1 &
Stop:   pkill -f trascrivi-watch
Output: FILE.txt + FILE.srt accanto all'audio; log in ~/trascrizioni/watch.log
"""
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

WATCH = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else Path.home() / "Downloads"
STATE = Path.home() / ".trascrivi-watch.json"
LOG = Path.home() / "trascrizioni" / "watch.log"
TRASCRIVI = Path(__file__).resolve().parent / "trascrivi"
EXTS = {".m4a", ".mp3", ".wav", ".aiff", ".aif", ".ogg", ".oga", ".opus", ".flac",
        ".amr", ".aac", ".caf", ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".3gp"}
MIN_AGE = 4.0        # secondi: aspetta che il file finisca di copiarsi
MAX_MB = 400         # oltre questa dimensione non tocca nulla


def load_state():
    try:
        return set(json.loads(STATE.read_text()))
    except Exception:
        return set()


def save_state(done):
    try:
        STATE.write_text(json.dumps(sorted(list(done))[-500:]))
    except Exception:
        pass


def log(msg):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as fh:
        fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")


def main():
    done = load_state()
    # i file gia' presenti all'avvio non si toccano
    for p in WATCH.iterdir() if WATCH.exists() else []:
        done.add(p.name)
    save_state(done)
    log("watcher avviato")
    while True:
        try:
            for p in sorted(WATCH.iterdir()):
                if p.suffix.lower() not in EXTS or p.name in done:
                    continue
                st = p.stat()
                if st.st_size < 1000 or st.st_size > MAX_MB * 1024 * 1024:
                    continue
                if time.time() - st.st_mtime < MIN_AGE:
                    continue
                time.sleep(1)
                if p.stat().st_size != st.st_size:
                    continue
                done.add(p.name)
                save_state(done)
                log(f"trascrivo {p.name} ({st.st_size/1048576:.1f} MB)")
                r = subprocess.run([str(TRASCRIVI), str(p), "-q"],
                                   capture_output=True, text=True, timeout=6 * 3600)
                if r.returncode == 0:
                    log(f"fatto {p.name} -> {r.stdout.strip()}")
                else:
                    log(f"errore {p.name}: {(r.stderr or r.stdout).strip()[:200]}")
        except Exception as e:
            log(f"errore watcher: {e}")
        time.sleep(5)


if __name__ == "__main__":
    main()
