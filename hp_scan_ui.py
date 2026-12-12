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

# ── Frontend lives in static/


# ── Flask routes ──────────────────────────────────────────────────────────────

@app.get("/")
def index():
    return app.send_static_file("index.html")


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
