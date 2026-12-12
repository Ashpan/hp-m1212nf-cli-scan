#!/usr/bin/env python3
"""
Browser-based UI for hp_scan.py.
Run: python3 hp_scan_ui.py
Then open http://localhost:5000
"""

import io
import os
import sys
import tempfile
import base64
import threading
import queue
import webbrowser
from flask import Flask, request, jsonify, send_file
from werkzeug.utils import secure_filename
from dotenv import load_dotenv

load_dotenv()

def _require_env(name: str) -> str:
    val = os.getenv(name)
    if not val:
        sys.exit(f"[error] {name} is not set — create a .env file or export the variable.")
    return val

_PRINTER_IP   = _require_env("PRINTER_IP")
_PRINTER_PORT = int(_require_env("PRINTER_PORT"))

app = Flask(__name__)

# Scans are written here, then downloaded from the browser. Mount a volume and set SCAN_DIR to keep them.
SCAN_DIR = os.getenv("SCAN_DIR") or tempfile.gettempdir()
_MIMES = {"png": "image/png", "pdf": "application/pdf", "tiff": "image/tiff", "jpeg": "image/jpeg", "ppm": "image/x-portable-pixmap"}

# Shared state
_scan_lock = threading.Lock()
_scan_state = {
    "running": False,
    "log": [],
    "result": None,   # path to saved file on success
    "error": None,
}
_log_queue: queue.Queue = queue.Queue()

# ── HTML page ─────────────────────────────────────────────────────────────────

HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>HP Scanner</title>
<style>
  *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

  :root {
    --bg:        #f0f2f5;
    --card:      #ffffff;
    --border:    #d1d5db;
    --text:      #1a1a1a;
    --muted:     #6b7280;
    --label:     #555;
    --accent:    #2563eb;
    --accent-hv: #1d4ed8;
    --prog-bg:   #e5e7eb;
    --ok:        #16a34a;
    --err:       #dc2626;
    --shadow:    0 2px 16px rgba(0,0,0,.1);
  }
  [data-theme="dark"] {
    --bg:        #0f172a;
    --card:      #1e293b;
    --border:    #334155;
    --text:      #e2e8f0;
    --muted:     #94a3b8;
    --label:     #94a3b8;
    --accent:    #3b82f6;
    --accent-hv: #2563eb;
    --prog-bg:   #334155;
    --ok:        #4ade80;
    --err:       #f87171;
    --shadow:    0 2px 16px rgba(0,0,0,.4);
  }

  body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         background: var(--bg); color: var(--text); display: flex;
         justify-content: center; padding: 32px 16px;
         transition: background .2s, color .2s; }
  .card { background: var(--card); border-radius: 12px; box-shadow: var(--shadow);
          padding: 28px; width: 100%; max-width: 560px;
          transition: background .2s, box-shadow .2s; }
  h1 { font-size: 1.4rem; font-weight: 700; margin-bottom: 20px;
       display: flex; align-items: center; gap: 8px; }
  h1 span.icon { font-size: 1.6rem; }
  .theme-btn { margin-left: auto; background: none; border: 1px solid var(--border);
               color: var(--text); padding: 4px 10px; font-size: .8rem;
               border-radius: 6px; cursor: pointer; }
  .theme-btn:hover { background: var(--border); }
  .section { margin-bottom: 20px; }
  .section label { display: block; font-size: .8rem; font-weight: 600;
                   color: var(--label); text-transform: uppercase; letter-spacing: .04em;
                   margin-bottom: 6px; }
  .row { display: flex; gap: 10px; flex-wrap: wrap; }
  .row .field { flex: 1; min-width: 120px; }
  input, select { width: 100%; padding: 8px 10px;
                  border: 1px solid var(--border); border-radius: 6px;
                  font-size: .95rem; outline: none;
                  background: var(--card); color: var(--text);
                  transition: border-color .15s, background .2s, color .2s; }
  input:focus, select:focus { border-color: var(--accent); }
  .out-row { display: flex; gap: 6px; }
  .out-row input { flex: 1; }
  .out-row button { padding: 8px 14px; }
  .hint { margin-top: 6px; font-size: .8rem; color: var(--muted); }
  button { padding: 10px 22px; border: none; border-radius: 6px;
           font-size: .95rem; font-weight: 600; cursor: pointer;
           transition: background .15s, opacity .15s; }
  #scanBtn { background: var(--accent); color: #fff; width: 100%; }
  #scanBtn:hover:not(:disabled) { background: var(--accent-hv); }
  #scanBtn:disabled { opacity: .5; cursor: default; }
  .progress-wrap { height: 6px; background: var(--prog-bg); border-radius: 99px;
                   overflow: hidden; margin: 14px 0 0; }
  .progress-bar { height: 100%; width: 0; background: var(--accent);
                  border-radius: 99px; transition: width .3s; }
  .progress-bar.indeterminate { animation: indeterminate 1.4s infinite; width: 40%; }
  @keyframes indeterminate { 0%   { transform: translateX(-150%); }
                              100% { transform: translateX(350%);  } }
  .log-box { background: #0f172a; color: #94a3b8; font-family: "Menlo","Courier New",monospace;
             font-size: .8rem; border-radius: 8px; padding: 12px; height: 180px;
             overflow-y: auto; white-space: pre-wrap; margin-top: 16px; }
  .log-box .ok  { color: #4ade80; }
  .log-box .err { color: #f87171; }
  #status { font-size: .85rem; margin-top: 8px; min-height: 1.2em; }
  #status.ok  { color: var(--ok); }
  #status.err { color: var(--err); }
  #preview { margin-top: 20px; text-align: center; }
  #preview img { max-width: 100%; border-radius: 8px;
                 box-shadow: 0 2px 12px rgba(0,0,0,.25); }
  .fmt-btn { flex: 1; padding: 7px 4px; font-size: .85rem; font-weight: 600;
             background: var(--card); color: var(--muted);
             border: 1px solid var(--border); border-radius: 6px; cursor: pointer; }
  .fmt-btn:hover { border-color: var(--accent); color: var(--accent); }
  .fmt-btn.active { background: var(--accent); color: #fff; border-color: var(--accent); }
</style>
</head>
<body>
<div class="card">
  <h1>
    <span class="icon">🖨️</span> HP Scanner
    <button class="theme-btn" onclick="toggleTheme()" id="themeBtn">Dark</button>
  </h1>

  <!-- Scan settings -->
  <div class="section">
    <label>Scan Settings</label>
    <div class="row">
      <div class="field">
        <select id="dpi">
          <option value="75">75 DPI</option>
          <option value="100">100 DPI</option>
          <option value="150" selected>150 DPI</option>
          <option value="200">200 DPI</option>
          <option value="300">300 DPI</option>
          <option value="600">600 DPI</option>
        </select>
      </div>
      <div class="field">
        <select id="paper" onchange="applyPaper()">
          <option value="letter">US Letter (8.5 × 11")</option>
          <option value="legal">US Legal (8.5 × 14")</option>
          <option value="a4">A4 (8.27 × 11.69")</option>
          <option value="a5">A5 (5.83 × 8.27")</option>
          <option value="b5">B5 (6.93 × 9.84")</option>
          <option value="photo4x6">Photo 4 × 6"</option>
          <option value="photo5x7">Photo 5 × 7"</option>
          <option value="photo8x10">Photo 8 × 10"</option>
          <option value="custom">Custom…</option>
        </select>
      </div>
    </div>
    <div class="row" id="customSize" style="margin-top:8px;display:none">
      <div class="field">
        <input id="width" placeholder='Width (in)' value="8.5">
      </div>
      <div class="field">
        <input id="height" placeholder='Height (in)' value="11.0">
      </div>
    </div>
  </div>

  <!-- Output -->
  <div class="section">
    <label>Output</label>
    <div class="row" style="margin-bottom:8px" id="fmtBtns"></div>
    <div class="out-row">
      <input id="outfile" value="scan.png" placeholder="e.g. scan.png">
    </div>
    <div class="hint">Download filename.</div>
  </div>

  <button id="scanBtn" onclick="startScan()">Scan</button>
  <div class="progress-wrap"><div id="bar" class="progress-bar"></div></div>
  <div id="status"></div>

  <div id="log" class="log-box"></div>
  <div id="preview"></div>
</div>

<script>
// ── dark mode ─────────────────────────────────────────────────────────────────
const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
let dark = prefersDark;
function applyTheme() {
  document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
  document.getElementById('themeBtn').textContent = dark ? 'Light' : 'Dark';
}
function toggleTheme() { dark = !dark; applyTheme(); }
applyTheme();

// ── format toggle ─────────────────────────────────────────────────────────────
const FORMATS = [
  { id: 'png',  label: 'PNG',  ext: '.png'  },
  { id: 'pdf',  label: 'PDF',  ext: '.pdf'  },
  { id: 'tiff', label: 'TIFF', ext: '.tiff' },
  { id: 'jpeg', label: 'JPEG', ext: '.jpg'  },
  { id: 'ppm',  label: 'PPM',  ext: '.ppm'  },
];
let activeFmt = 'png';

function buildFmtBtns() {
  const row = document.getElementById('fmtBtns');
  FORMATS.forEach(f => {
    const b = document.createElement('button');
    b.className = 'fmt-btn' + (f.id === activeFmt ? ' active' : '');
    b.textContent = f.label;
    b.onclick = () => setFormat(f.id);
    b.dataset.fmt = f.id;
    row.appendChild(b);
  });
}

function setFormat(id) {
  activeFmt = id;
  document.querySelectorAll('.fmt-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.fmt === id);
  });
  const ext = FORMATS.find(f => f.id === id).ext;
  const outEl = document.getElementById('outfile');
  outEl.value = outEl.value.replace(/\.[^.]+$/, '') + ext;
}

buildFmtBtns();

// ── paper presets ─────────────────────────────────────────────────────────────
const PAPER = {
  letter:   [8.5,  11.0],
  legal:    [8.5,  14.0],
  a4:       [8.27, 11.69],
  a5:       [5.83,  8.27],
  b5:       [6.93,  9.84],
  photo4x6: [4.0,   6.0],
  photo5x7: [5.0,   7.0],
  photo8x10:[8.0,  10.0],
};

function applyPaper() {
  const v = document.getElementById('paper').value;
  document.getElementById('customSize').style.display = v === 'custom' ? 'flex' : 'none';
  if (v !== 'custom') {
    document.getElementById('width').value  = PAPER[v][0];
    document.getElementById('height').value = PAPER[v][1];
  }
}
applyPaper();


// ── scan ──────────────────────────────────────────────────────────────────────
let polling = null;

function startScan() {
  const paper = document.getElementById('paper').value;
  const w = paper !== 'custom' ? PAPER[paper][0] : parseFloat(document.getElementById('width').value);
  const h = paper !== 'custom' ? PAPER[paper][1] : parseFloat(document.getElementById('height').value);

  const body = {
    dpi:    parseInt(document.getElementById('dpi').value),
    width:  w,
    height: h,
    fmt:    activeFmt,
    out:    document.getElementById('outfile').value.trim(),
  };

  clearLog();
  setStatus('', '');
  setBusy(true);

  fetch('/scan', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) })
    .then(r => r.json())
    .then(d => {
      if (d.error) { onError(d.error); return; }
      polling = setInterval(pollStatus, 800);
    })
    .catch(e => onError(e.toString()));
}

function pollStatus() {
  fetch('/status').then(r => r.json()).then(d => {
    updateLog(d.log);
    if (!d.running) {
      clearInterval(polling);
      polling = null;
      setBusy(false);
      if (d.error) {
        onError(d.error);
      } else if (d.result) {
        setStatus('✓  Scan complete — <a href="/download">Download</a>', 'ok');
        loadPreview();
      }
    }
  });
}

function loadPreview() {
  fetch('/preview').then(r => {
    if (!r.ok) return;
    return r.blob();
  }).then(blob => {
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    const img = document.createElement('img');
    img.src = url;
    const div = document.getElementById('preview');
    div.innerHTML = '';
    div.appendChild(img);
  });
}

// ── helpers ───────────────────────────────────────────────────────────────────
let _logSeen = 0;

function clearLog() {
  document.getElementById('log').innerHTML = '';
  _logSeen = 0;
}

function updateLog(lines) {
  const box = document.getElementById('log');
  for (let i = _logSeen; i < lines.length; i++) {
    const s = lines[i];
    const div = document.createElement('div');
    div.className = s.startsWith('ERROR') ? 'err' : s.startsWith('Saved') ? 'ok' : '';
    div.textContent = s;
    box.appendChild(div);
  }
  _logSeen = lines.length;
  box.scrollTop = box.scrollHeight;
}

function setBusy(busy) {
  document.getElementById('scanBtn').disabled = busy;
  const bar = document.getElementById('bar');
  bar.className = 'progress-bar' + (busy ? ' indeterminate' : '');
  if (!busy) bar.style.width = '0';
}

function setStatus(msg, cls) {
  const el = document.getElementById('status');
  el.textContent = msg;
  el.className = cls;
}

function onError(msg) {
  setBusy(false);
  setStatus('Error: ' + msg, 'err');
}
</script>
</body>
</html>
"""

# ── Flask routes ──────────────────────────────────────────────────────────────

@app.get("/")
def index():
    return HTML, 200, {"Content-Type": "text/html"}


@app.post("/scan")
def start_scan():
    if _scan_state["running"]:
        return jsonify(error="A scan is already in progress"), 409

    data = request.get_json(force=True)
    required = ("dpi", "width", "height", "fmt", "out")
    missing = [k for k in required if k not in data]
    if missing:
        return jsonify(error=f"Missing fields: {missing}"), 400

    fmt = data["fmt"]
    if fmt not in _MIMES:
        return jsonify(error=f"Unknown format: {fmt}"), 400
    # server picks the path; the client's name is only used for the download
    data["name"] = secure_filename(str(data["out"])) or f"scan.{fmt}"
    data["out"] = os.path.join(SCAN_DIR, f"scan.{fmt}")

    # reset state
    _scan_state.update(running=True, log=[], result=None, error=None, name=None)

    t = threading.Thread(target=_run_scan, kwargs=dict(data), daemon=True)
    t.start()
    return jsonify(ok=True)


@app.get("/status")
def get_status():
    return jsonify(
        running=_scan_state["running"],
        log=list(_scan_state["log"]),
        result=_scan_state["result"],
        error=_scan_state["error"],
    )


@app.get("/download")
def download():
    path = _scan_state.get("result")
    if not path or not os.path.exists(path):
        return "", 404
    return send_file(path, as_attachment=True, download_name=_scan_state["name"])


@app.get("/preview")
def preview():
    path = _scan_state.get("result")
    if not path or not os.path.exists(path):
        return "", 404
    try:
        from PIL import Image
        img = Image.open(path)
        img.thumbnail((600, 800))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return send_file(buf, mimetype="image/png")
    except Exception:
        return "", 404


# ── background scan worker ────────────────────────────────────────────────────

def _log(msg: str):
    _scan_state["log"].append(msg)


def _save(planes, w: int, h: int, fmt: str, out: str):
    """Save scanned planes to the requested format using Pillow."""
    from PIL import Image
    r, g, b = planes
    img = Image.merge('RGB', (
        Image.frombytes('L', (w, h), r[:w*h]),
        Image.frombytes('L', (w, h), g[:w*h]),
        Image.frombytes('L', (w, h), b[:w*h]),
    ))
    fmt_map = {
        'png':  ('PNG',  {}),
        'pdf':  ('PDF',  {'resolution': 150}),
        'tiff': ('TIFF', {'compression': 'tiff_lzw'}),
        'jpeg': ('JPEG', {'quality': 92}),
        'ppm':  ('PPM',  {}),
    }
    pil_fmt, kwargs = fmt_map.get(fmt, ('PNG', {}))
    img.save(out, format=pil_fmt, **kwargs)
    _log(f"Saved: {out}  ({w}×{h} px, {pil_fmt})")


def _run_scan(dpi, width, height, fmt, out, name, **_):
    import builtins, hp_scan

    original_print = builtins.print

    def patched_print(*args, **kwargs):
        _log(" ".join(str(a) for a in args))

    builtins.print = patched_print

    try:
        raw, w, h = hp_scan.scan(dpi=dpi, width_in=width, height_in=height)
        _save(raw, w, h, fmt, out)
        _scan_state["result"] = out
        _scan_state["name"] = name
    except Exception as exc:
        _scan_state["error"] = str(exc)
        _log(f"ERROR: {exc}")
    finally:
        builtins.print = original_print
        _scan_state["running"] = False


# ── entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    url = f"http://127.0.0.1:{port}"
    print(f"Starting HP Scanner UI → {url}")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    app.run(port=port, debug=False)
