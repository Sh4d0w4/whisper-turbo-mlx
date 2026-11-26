#!/usr/bin/env python3
"""Mini web app: upload audio -> trascrizione (usa il CLI 'trascrivi' del Mac mini).

Avvio:  server.py --token SEGRETO --port 8790 --out ~/trascrizioni-web
Rotte (tutte sotto /t/<token>/):
  GET  /            pagina upload
  POST /api/upload?name=file.mp3&lang=en     body = bytes del file -> {id}
  GET  /api/job/<id>                          {state, elapsed, error}
  GET  /f/<id>/<txt|srt>                      download
"""
import argparse
import json
import mimetypes
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, quote

TRASCRIVI = Path(__file__).resolve().parent / "trascrivi"
JOBS = {}
LOCK = threading.Lock()
RUN = threading.Semaphore(1)   # un lavoro per volta: 8GB di RAM non reggono due whisper
CFG = None

PAGE = """<!doctype html>
<html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Trascrizione audio</title>
<style>
 :root{color-scheme:dark}
 body{font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;margin:0;
      background:#0d1117;color:#e6edf3;display:flex;min-height:100vh;align-items:center;justify-content:center}
 .card{width:min(560px,92vw);background:#161b22;border:1px solid #30363d;border-radius:14px;padding:26px}
 h1{font-size:20px;margin:0 0 6px}
 p.hint{color:#8b949e;font-size:14px;margin:0 0 18px}
 #drop{border:2px dashed #30363d;border-radius:12px;padding:34px 16px;text-align:center;color:#8b949e;cursor:pointer}
 #drop.over{border-color:#2f81f7;color:#e6edf3;background:#1c2128}
 #bar{height:8px;background:#21262d;border-radius:99px;overflow:hidden;margin-top:16px;display:none}
 #bar i{display:block;height:100%;width:0;background:#2f81f7;transition:width .3s}
 #msg{margin-top:14px;font-size:14px;color:#8b949e;white-space:pre-wrap}
 a.dl{display:block;margin-top:10px;color:#58a6ff;font-weight:600}
 select,button{font:inherit;background:#21262d;color:#e6edf3;border:1px solid #30363d;border-radius:8px;padding:8px 10px}
 .row{display:flex;gap:10px;align-items:center;margin-top:14px}
</style></head><body>
<div class="card">
 <h1>Trascrizione audio/video</h1>
 <p class="hint">Trascrizione privata, gira sul Mac di casa. Carica un file e scarica testo + sottotitoli.</p>
 <div id="drop">Trascina qui il file, o tocca per sceglierlo<br><small>mp3 · m4a · wav · ogg · mp4</small></div>
 <div class="row">
   <label>Lingua
   <select id="lang">
     <option value="auto">Rileva</option><option value="en">Inglese</option>
     <option value="it">Italiano</option><option value="de">Tedesco</option>
     <option value="fr">Francese</option><option value="es">Spagnolo</option>
   </select></label>
 </div>
 <div id="bar"><i></i></div>
 <div id="msg"></div>
</div>
<input type="file" id="file" hidden accept="audio/*,video/*,.m4a,.mp3,.wav,.aiff,.ogg,.flac,.mp4,.mov,.mkv,.webm">
<script>
const TOKEN = "__TOKEN__";
const base = "/t/" + TOKEN + "/";
const drop = document.getElementById("drop"), file = document.getElementById("file");
const msg = document.getElementById("msg"), bar = document.getElementById("bar"),
      fill = bar.querySelector("i");
drop.onclick = () => file.click();
drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); };
drop.ondragleave = () => drop.classList.remove("over");
drop.ondrop = e => { e.preventDefault(); drop.classList.remove("over");
  if (e.dataTransfer.files[0]) send(e.dataTransfer.files[0]); };
file.onchange = () => { if (file.files[0]) send(file.files[0]); };

function fmt(s){ s = Math.round(s); const m = Math.floor(s/60);
  return (m ? m + "m " : "") + (s % 60) + "s"; }

async function send(f){
  msg.textContent = "Carico " + f.name + " (" + (f.size/1048576).toFixed(1) + " MB)...";
  bar.style.display = "block"; fill.style.width = "15%";
  const lang = document.getElementById("lang").value;
  let r;
  try {
    r = await fetch(base + "api/upload?name=" + encodeURIComponent(f.name) + "&lang=" + lang,
                    { method: "POST", body: f });
  } catch (err) { msg.textContent = "Errore di rete."; return; }
  if (!r.ok) { msg.textContent = "Errore: " + (await r.text()); return; }
  const { id } = await r.json();
  fill.style.width = "25%";
  msg.textContent = "In coda...";
  const t0 = Date.now();
  while (true) {
    await new Promise(s => setTimeout(s, 2000));
    const j = await (await fetch(base + "api/job/" + id)).json();
    if (j.state === "running") { msg.textContent = "Trascrivo... " + fmt(j.elapsed); fill.style.width = "70%"; }
    else if (j.state === "error") { msg.textContent = "Errore: " + j.error; fill.style.width = "0"; return; }
    else if (j.state === "done") { break; }
    if (Date.now() - t0 > 4*3600*1000) { msg.textContent = "Timeout."; return; }
  }
  fill.style.width = "100%";
  msg.textContent = "Fatto in " + fmt((Date.now()-t0)/1000) + ".";
  msg.insertAdjacentHTML("beforeend",
    '<a class="dl" href="' + base + "f/" + id + '/txt">Scarica testo (.txt)</a>' +
    '<a class="dl" href="' + base + "f/" + id + '/srt">Scarica sottotitoli (.srt)</a>');
}
</script></body></html>"""


def safe_name(name: str) -> str:
    name = os.path.basename(name or "audio")
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name).strip() or "audio"
    return name[:120]


def run_job(job_id):
    RUN.acquire()
    try:
        _run_job(job_id)
    finally:
        RUN.release()


def _run_job(job_id):
    job = JOBS[job_id]
    job["state"] = "running"
    job["t0"] = time.time()
    cmd = [str(TRASCRIVI), str(job["src"]), "-q"]
    if job["lang"] and job["lang"] != "auto":
        cmd += ["-l", job["lang"]]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=4 * 3600)
        if p.returncode != 0:
            raise RuntimeError((p.stderr or p.stdout or "errore").strip().splitlines()[-1][:300])
        job["txt"] = str(Path(job["txt"]))
        job["state"] = "done"
        job["elapsed"] = time.time() - job["t0"]
    except Exception as e:
        job["state"] = "error"
        job["error"] = str(e)[:300]
    finally:
        try:
            job["src"].unlink()
        except Exception:
            pass


class Handler(BaseHTTPRequestHandler):
    server_version = "TrascriviWeb/1.0"

    def log_message(self, *a):
        pass

    def _send(self, code, body=b"", ctype="text/plain; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _authed_path(self):
        u = urlparse(self.path)
        prefix = f"/t/{CFG.token}"
        if not u.path.startswith(prefix):
            return None, u
        return u.path[len(prefix):] or "/", u

    def do_GET(self):
        path, u = self._authed_path()
        if path is None:
            return self._send(404, "not found")
        if path in ("/", ""):
            return self._send(200, PAGE.replace("__TOKEN__", CFG.token),
                              "text/html; charset=utf-8")
        if path.startswith("/api/job/"):
            jid = path.rsplit("/", 1)[-1]
            job = JOBS.get(jid)
            if not job:
                return self._send(404, json.dumps({"state": "error", "error": "job sconosciuto"}),
                                  "application/json")
            out = {"state": job["state"]}
            if job.get("t0"):
                out["elapsed"] = round(time.time() - job["t0"], 1)
            if job["state"] == "error":
                out["error"] = job.get("error", "errore")
            return self._send(200, json.dumps(out), "application/json")
        if path.startswith("/f/"):
            parts = path.split("/")
            if len(parts) >= 4:
                jid, kind = parts[2], parts[3]
                job = JOBS.get(jid)
                if job and job["state"] == "done":
                    f = job["txt"] if kind == "txt" else job.get("srt")
                    if f and Path(f).exists():
                        data = Path(f).read_bytes()
                        ctype = "text/plain; charset=utf-8" if kind == "txt" else "application/x-subrip"
                        dl = quote(Path(f).name)
                        return self._send(200, data, ctype,
                                          {"Content-Disposition": f"attachment; filename*=UTF-8''{dl}"})
            return self._send(404, "file non pronto")
        return self._send(404, "not found")

    def do_POST(self):
        path, u = self._authed_path()
        if path is None:
            return self._send(404, "not found")
        if path != "/api/upload":
            return self._send(404, "not found")
        q = parse_qs(u.query)
        name = safe_name((q.get("name") or ["audio"])[0])
        lang = (q.get("lang") or ["auto"])[0][:8]
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return self._send(400, "file vuoto")
        if length > 3 * 1024 ** 3:
            return self._send(413, "file troppo grande")
        job_id = uuid.uuid4().hex[:12]
        dst = CFG.out / job_id / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        remaining = length
        with open(dst, "wb") as fh:
            while remaining > 0:
                chunk = self.rfile.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                fh.write(chunk)
                remaining -= len(chunk)
        JOBS[job_id] = {"state": "queued", "src": dst, "lang": lang,
                        "txt": str(dst.with_suffix(".txt")),
                        "srt": str(dst.with_suffix(".srt"))}
        threading.Thread(target=run_job, args=(job_id,), daemon=True).start()
        return self._send(200, json.dumps({"id": job_id}), "application/json")


def main():
    global CFG
    ap = argparse.ArgumentParser()
    ap.add_argument("--token", required=True)
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--out", default=str(Path.home() / "trascrizioni-web"))
    ap.add_argument("--bind", default="127.0.0.1")
    CFG = ap.parse_args()
    CFG.out = Path(CFG.out).expanduser()
    CFG.out.mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer((CFG.bind, CFG.port), Handler)
    print(f"in ascolto su http://{CFG.bind}:{CFG.port}/t/{CFG.token}/", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
