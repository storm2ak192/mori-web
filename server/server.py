#!/usr/bin/env python3
"""Mori Web server: yt-dlp + ffmpeg API and static host. Stdlib only."""
import json, os, re, shutil, subprocess, sys, tempfile, threading, time, uuid, ipaddress, socket
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "public"))
WORK = os.path.join(tempfile.gettempdir(), "mori-jobs")
os.makedirs(WORK, exist_ok=True)
MAX_MIN = int(os.environ.get("MAX_MINUTES", "30"))
MAX_BYTES = int(os.environ.get("MAX_MB", "400")) * 1024 * 1024
JOB_TTL = 3600
QUALITIES = [360, 480, 720, 1080]
JOBS = {}
LOCK = threading.Lock()
SLOTS = threading.BoundedSemaphore(int(os.environ.get("MAX_JOBS", "2")))
YTDLP = os.environ.get("YTDLP", "yt-dlp")
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".mjs": "text/javascript",
        ".css": "text/css", ".json": "application/json", ".wasm": "application/wasm",
        ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".ico": "image/x-icon"}

def safe_url(u):
    p = urlparse(u or "")
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    try:
        for info in socket.getaddrinfo(p.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
    except Exception:
        return False
    return True

def run_info(url):
    r = subprocess.run([YTDLP, "-J", "--no-playlist", "--no-warnings", url],
                       capture_output=True, text=True, timeout=90)
    if r.returncode != 0:
        raise RuntimeError((r.stderr.strip().splitlines() or ["Could not read this link."])[-1][:300])
    d = json.loads(r.stdout)
    vids = [f for f in d.get("formats", []) if f.get("vcodec") != "none" and f.get("ext") not in ("mhtml",)]
    heights = sorted({f.get("height") for f in vids if f.get("height")})
    has_video = bool(vids) or bool(d.get("height"))
    avail = []
    if heights:
        top = next((q for q in QUALITIES if q >= heights[-1]), QUALITIES[-1])
        avail = [q for q in QUALITIES if q <= top and heights[0] <= q]
    elif has_video:
        avail = [0]
    return {"title": d.get("title") or "video", "thumbnail": d.get("thumbnail"),
            "duration": d.get("duration"), "qualities": avail, "hasVideo": has_video,
            "uploader": d.get("uploader")}

def job_thread(job):
    with SLOTS:
        job["status"] = "downloading"
        d = os.path.join(WORK, job["id"]); os.makedirs(d, exist_ok=True)
        out = os.path.join(d, "out.%(ext)s")
        h = job.get("height")
        cmd = [YTDLP, "--no-playlist", "--no-warnings", "--newline", "--max-filesize", str(MAX_BYTES),
               "--match-filter", "duration<=%d" % (MAX_MIN * 60), "-o", out, "--progress-template",
               "download:PCT %(progress._percent_str)s"]
        if job["kind"] == "audio":
            cmd += ["-f", "ba/b", "-x", "--audio-format", "mp3", "--audio-quality", "0"]
        else:
            fmt = "bv*+ba/b" if not h else "bv*[height<=%d]+ba/b[height<=%d]/b" % (h, h)
            cmd += ["-f", fmt, "--merge-output-format", "mp4"]
        cmd.append(job["url"])
        try:
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            tail = []
            for line in p.stdout:
                tail.append(line.strip()); tail = tail[-8:]
                m = re.search(r"PCT\s+([\d.]+)%", line)
                if m: job["percent"] = min(99, float(m.group(1)))
            p.wait()
            files = [f for f in os.listdir(d) if f.startswith("out.")]
            if p.returncode != 0 or not files:
                msg = next((l for l in reversed(tail) if l.startswith("ERROR") or "does not pass filter" in l or "larger than" in l), "Download failed.")
                if "does not pass filter" in msg: msg = "الفيديو أطول من %d دقيقة." % MAX_MIN
                raise RuntimeError(msg[:300])
            path = os.path.join(d, files[0])
            ext = os.path.splitext(path)[1]
            job.update(path=path, size=os.path.getsize(path), ext=ext, percent=100, status="ready")
        except Exception as e:
            job.update(status="error", error=str(e))

def cleanup():
    while True:
        time.sleep(300)
        now = time.time()
        with LOCK:
            for k in [k for k, j in JOBS.items() if now - j["t"] > JOB_TTL]:
                shutil.rmtree(os.path.join(WORK, k), ignore_errors=True); JOBS.pop(k, None)

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "content-type")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
    def json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code); self.cors()
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_OPTIONS(self):
        self.send_response(204); self.cors(); self.send_header("Content-Length", "0"); self.end_headers()
    def send_file(self, path, ctype, name=None, download=False):
        size = os.path.getsize(path); start, end, code = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1): start = int(m.group(1))
                if m.group(2): end = min(size - 1, int(m.group(2)))
                if not m.group(1) and m.group(2): start = max(0, size - int(m.group(2))); end = size - 1
                code = 206
        self.send_response(code); self.cors()
        self.send_header("Content-Type", ctype); self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206: self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        if download and name:
            from urllib.parse import quote
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(name))
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start); left = end - start + 1
            while left > 0:
                c = f.read(min(1 << 20, left))
                if not c: break
                try: self.wfile.write(c)
                except Exception: break
                left -= len(c)
    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")
    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/health": return self.json({"ok": True})
            if u.path == "/api/info":
                if not safe_url(q.get("url")): return self.json({"error": "رابط غير صالح."}, 400)
                try: return self.json(run_info(q["url"]))
                except Exception as e: return self.json({"error": str(e)}, 422)
            if u.path == "/api/job":
                j = JOBS.get(q.get("id"))
                if not j: return self.json({"error": "انتهت صلاحية العملية، جرّب من جديد."}, 404)
                return self.json({k: j.get(k) for k in ("status", "percent", "error", "size", "ext")})
            if u.path == "/api/file":
                j = JOBS.get(q.get("id"))
                if not j or j.get("status") != "ready": return self.json({"error": "الملف غير جاهز."}, 404)
                ext = j["ext"]; ct = {"mp4": "video/mp4", ".mp4": "video/mp4", ".mp3": "audio/mpeg"}.get(ext, "application/octet-stream")
                name = re.sub(r'[\\/:*?"<>|]', "_", j.get("title") or "video") + ext
                return self.send_file(j["path"], ct, name, q.get("download") == "1")
            # static
            p = u.path.lstrip("/") or "index.html"
            full = os.path.abspath(os.path.join(ROOT, p))
            if not full.startswith(ROOT) or not os.path.isfile(full):
                self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers(); return
            return self.send_file(full, MIME.get(os.path.splitext(full)[1], "application/octet-stream"))
        except Exception as e:
            try: self.json({"error": str(e)}, 500)
            except Exception: pass
    def do_POST(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/start":
                b = self.body_json()
                if not safe_url(b.get("url")): return self.json({"error": "رابط غير صالح."}, 400)
                kind = "audio" if b.get("kind") == "audio" else "video"
                h = int(b.get("height") or 0)
                if h not in QUALITIES: h = 0
                with LOCK:
                    for j in JOBS.values():
                        if j["url"] == b["url"] and j["kind"] == kind and j.get("height") == (h if kind == "video" else None) and j["status"] != "error":
                            return self.json({"id": j["id"]})
                    jid = uuid.uuid4().hex[:16]
                    job = {"id": jid, "url": b["url"], "kind": kind, "height": h if kind == "video" else None,
                           "status": "queued", "percent": 0, "t": time.time(), "title": b.get("title")}
                    JOBS[jid] = job
                threading.Thread(target=job_thread, args=(job,), daemon=True).start()
                return self.json({"id": jid})
            if u.path == "/api/mux":
                j = JOBS.get(q.get("id"))
                if not j or j.get("status") != "ready" or j["kind"] != "video": return self.json({"error": "الفيديو غير جاهز."}, 404)
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > 300 * 1024 * 1024: return self.json({"error": "ملف الصوت غير صالح."}, 400)
                d = os.path.dirname(j["path"]); wav = os.path.join(d, "voice.wav"); out = os.path.join(d, "mux-%s.mp4" % uuid.uuid4().hex[:6])
                left = n
                with open(wav, "wb") as f:
                    while left > 0:
                        c = self.rfile.read(min(1 << 20, left))
                        if not c: break
                        f.write(c); left -= len(c)
                r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", j["path"], "-i", wav, "-map", "0:v:0", "-map", "1:a:0",
                                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", out],
                                   capture_output=True, text=True)
                if r.returncode != 0 or not os.path.exists(out): return self.json({"error": "فشل دمج الصوت."}, 500)
                jid = uuid.uuid4().hex[:16]
                with LOCK:
                    JOBS[jid] = {"id": jid, "url": "", "kind": "video", "status": "ready", "path": out, "ext": ".mp4",
                                 "size": os.path.getsize(out), "t": time.time(), "title": (j.get("title") or "video") + " (بدون موسيقى)"}
                return self.json({"id": jid})
            self.json({"error": "not found"}, 404)
        except Exception as e:
            try: self.json({"error": str(e)}, 500)
            except Exception: pass

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    threading.Thread(target=cleanup, daemon=True).start()
    print("Mori Web on", port, flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
