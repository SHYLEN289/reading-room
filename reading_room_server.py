"""Reading Room voice server (runs on your Windows PC). See ../README.md"""
import os, re, json, uuid, queue, shutil, socket, subprocess, threading
from collections import Counter
from flask import Flask, request, jsonify, send_from_directory, abort, make_response

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LIB, VOICE = os.path.join(HERE, "library"), os.path.join(HERE, "voice.wav")
TOKEN = os.environ.get("READING_ROOM_TOKEN", "")
FFMPEG = shutil.which("ffmpeg")
EXT = "mp3" if FFMPEG else "wav"
SIZES, BIG = [1500, 4000], 12000   # first parts are short so you can start listening fast
app, Q = Flask(__name__), queue.Queue()
os.makedirs(LIB, exist_ok=True)


@app.before_request
def guard():
    if request.method == "OPTIONS": return make_response("", 204)
    if TOKEN and request.path.startswith("/api/") and request.headers.get("X-Token") != TOKEN: abort(401)


@app.after_request
def cors(r):
    r.headers["Access-Control-Allow-Origin"] = "*"
    r.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Token"
    r.headers["Access-Control-Allow-Methods"] = "GET,POST,DELETE,OPTIONS"
    r.headers["Access-Control-Allow-Private-Network"] = "true"
    return r


def D(j, f=""): return os.path.join(LIB, j, f)
def meta(j): return json.load(open(D(j, "meta.json"), encoding="utf-8"))
def save(j, m): json.dump(m, open(D(j, "meta.json"), "w", encoding="utf-8"))


def read_pages(path, kind):
    if kind == "pdf":
        from pypdf import PdfReader
        return [p.extract_text() or "" for p in PdfReader(path).pages]
    return [open(path, encoding="utf-8", errors="ignore").read()]


def clean(pages, o):
    if o.get("headers") and len(pages) > 3:       # repeated running headers / footers
        c = Counter(l.strip() for p in pages for l in set(p.splitlines()) if 0 < len(l.strip()) < 80)
        common = {l for l, n in c.items() if n >= len(pages) * 0.4}
        pages = ["\n".join(l for l in p.splitlines() if l.strip() not in common) for p in pages]
    t = "\n\n".join(pages)
    t = re.sub(r"(\w)-\n(\w)", r"\1\2", t)
    t = re.sub(r"^\s*(page\s+)?(\d{1,4}|[ivxlc]{1,6})\s*$", "", t, flags=re.M | re.I)
    if o.get("urls"): t = re.sub(r"https?://\S+|www\.\S+", "", t)
    if o.get("notes"): t = re.sub(r"\[\d+(?:[,–-]\s*\d+)*\]|[⁰¹²³⁴⁵⁶⁷⁸⁹]+", "", t)
    if o.get("tables"):
        t = "\n".join(l for l in t.splitlines() if len(l) < 4 or sum(c.isalpha() for c in l) / len(l) > 0.5)
    t = re.sub(r"(?<![.!?:\"”])\n(?!\n)", " ", t)
    return re.sub(r"[ \t]+", " ", t).strip()


def split_long(s):
    while len(s) > 320:
        k = max(s.rfind(x, 0, 320) for x in (", ", "; ", ": "))
        k = k + 1 if k > 80 else s.rfind(" ", 0, 320)
        if k <= 0: k = 320
        yield s[:k].strip(); s = s[k:].strip()
    yield s


def to_units(t):   # one unit = one highlighted sentence
    pieces = [p for s in re.split(r'(?<=[.!?]["”’)])\s+|(?<=[.!?])\s+|\n{2,}', t) if s.strip()
              for p in split_long(s.strip())]
    out, buf = [], ""
    for p in pieces:
        buf = (buf + " " + p).strip()
        if len(buf) >= 60: out.append(buf); buf = ""
    return out + ([buf] if buf else [])


def run_job(j, model):
    import torch, torchaudio as ta
    m = meta(j)
    src = [f for f in os.listdir(D(j)) if f.startswith("source.")][0]
    units = to_units(clean(read_pages(D(j, src), src.split(".")[-1]), m["opts"]))
    if not units: raise RuntimeError("No readable text (scanned PDF?)")
    parts, i = [], 0
    while i < len(units):
        size, chars, g = (SIZES[len(parts)] if len(parts) < len(SIZES) else BIG), 0, []
        while i < len(units) and chars < size:
            g.append(units[i]); chars += len(units[i]); i += 1
        parts.append(g)
    m.update(total=len(parts), status="working"); save(j, m)
    for k, g in enumerate(parts, 1):
        base = f"part-{k:02d}"
        if base in m["parts"]: continue
        pcs, tl, cur = [], [], 0.0
        for u in g:
            with torch.inference_mode():
                w = model.generate(u, audio_prompt_path=VOICE, exaggeration=0.5, cfg_weight=0.5).cpu()
            w = torch.cat([w, torch.zeros(1, int(model.sr * 0.2))], 1)
            dur = w.shape[1] / model.sr
            tl.append([round(cur, 2), round(cur + dur, 2), u]); cur += dur; pcs.append(w)
        audio, wav = D(j, f"{base}.{EXT}"), torch.cat(pcs, 1)
        if FFMPEG:
            tmp = audio + ".tmp.wav"; ta.save(tmp, wav, model.sr)
            subprocess.run([FFMPEG, "-y", "-i", tmp, "-b:a", "96k", audio], capture_output=True); os.remove(tmp)
        else:
            ta.save(audio, wav, model.sr)
        json.dump(tl, open(D(j, base + ".json"), "w", encoding="utf-8"))
        m["parts"].append(base); save(j, m)    # listed only when fully written
    m["status"] = "done"; save(j, m)


def worker():
    model = None
    while True:
        j = Q.get()
        try:
            if model is None:
                import torch
                from chatterbox.tts import ChatterboxTTS
                model = ChatterboxTTS.from_pretrained(device="cuda" if torch.cuda.is_available() else "cpu")
            run_job(j, model)
        except Exception as e:
            m = meta(j); m["status"] = "error: " + str(e)[:100]; save(j, m)


@app.post("/api/upload")
def upload():
    f, text = request.files.get("file"), request.form.get("text", "").strip()
    if not f and not text: abort(400)
    j = uuid.uuid4().hex[:8]; os.makedirs(D(j))
    if f:
        f.save(D(j, "source." + ("pdf" if f.filename.lower().endswith(".pdf") else "txt")))
        title = os.path.splitext(f.filename)[0]
    else:
        open(D(j, "source.txt"), "w", encoding="utf-8").write(text)
        title = request.form.get("title") or text[:40]
    opts = {k: request.form.get(k) == "1" for k in ("headers", "urls", "notes", "tables")}
    save(j, {"id": j, "title": title, "total": 0, "status": "queued", "parts": [], "ext": EXT, "opts": opts})
    Q.put(j)
    return jsonify(ok=True, id=j)


@app.get("/api/jobs")
def jobs():
    out = []
    for j in sorted(os.listdir(LIB)):
        if os.path.exists(D(j, "meta.json")):
            m = meta(j)
            m["pos"] = json.load(open(D(j, "pos.json"))) if os.path.exists(D(j, "pos.json")) else None
            out.append(m)
    return jsonify(out)


@app.post("/api/pos/<j>")
def setpos(j):
    p, f = request.get_json(force=True), D(j, "pos.json")
    if os.path.isdir(D(j)) and (not os.path.exists(f) or p["ts"] > json.load(open(f))["ts"]):
        json.dump(p, open(f, "w"))
    return jsonify(ok=True)


@app.delete("/api/jobs/<j>")
def remove(j):
    shutil.rmtree(D(j), ignore_errors=True)
    return jsonify(ok=True)


@app.get("/api/audio/<j>/<fn>")
def audio(j, fn): return send_from_directory(D(j), fn)


@app.get("/")
def home(): return send_from_directory(ROOT, "index.html")


@app.get("/<path:f>")
def static_files(f):
    if f in ("manifest.webmanifest", "sw.js", "icon-192.png", "icon-512.png"): return send_from_directory(ROOT, f)
    abort(404)


if __name__ == "__main__":
    if not os.path.exists(VOICE):
        raise SystemExit("Put your voice sample in the server folder as voice.wav, then run again.")
    for j in os.listdir(LIB):                    # resume unfinished books
        if os.path.exists(D(j, "meta.json")) and meta(j)["status"] != "done": Q.put(j)
    threading.Thread(target=worker, daemon=True).start()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: s.connect(("8.8.8.8", 80)); ip = s.getsockname()[0]
    except OSError: ip = "your-pc-ip"
    print(f"\nServer running. On your home Wi-Fi: http://{ip}:8000\nFor anywhere: see README step 3.\n")
    app.run(host="0.0.0.0", port=8000, threaded=True)
