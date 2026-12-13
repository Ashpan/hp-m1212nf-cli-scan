#!/usr/bin/env python3
"""
Browser-based UI for hp_scan.py.
Run: python3 hp_scan_ui.py
Then open http://localhost:5000
"""

import io
import os
import tempfile
import threading
import webbrowser
import zipfile

from flask import Flask, request, jsonify, send_file
from werkzeug.utils import secure_filename

import hp_scan  # loads .env and exits if PRINTER_IP / PRINTER_PORT are missing

app = Flask(__name__)

# The latest scan is written here (overwritten by the next scan of the same format).
SCAN_DIR = os.getenv("SCAN_DIR") or tempfile.gettempdir()

# fmt -> (Pillow format, extension, save kwargs builder)
# PDF and TIFF hold every page in one file; other formats are zipped when a
# feeder scan returns more than one page.
FORMATS = {
    "png":  ("PNG",  ".png",  lambda dpi: {"dpi": (dpi, dpi)}),
    "pdf":  ("PDF",  ".pdf",  lambda dpi: {"resolution": dpi}),
    "tiff": ("TIFF", ".tiff", lambda dpi: {"compression": "tiff_lzw", "dpi": (dpi, dpi)}),
    "jpeg": ("JPEG", ".jpg",  lambda dpi: {"quality": 92, "dpi": (dpi, dpi)}),
    "ppm":  ("PPM",  ".ppm",  lambda dpi: {}),
}
MULTIPAGE = {"pdf", "tiff"}
DPIS = {75, 100, 150, 200, 300, 600}
MAX_W, MAX_H = 8.5, 11.69  # flatbed glass, inches

_lock = threading.Lock()  # held for the whole scan; one scan at a time
_state = {"running": False, "log": [], "result": None, "name": None, "preview": None,
          "error": None, "pages": 0}


def _log(*args, **_):
    _state["log"].append(" ".join(str(a) for a in args))


hp_scan.print = _log  # route hp_scan's progress output into the UI log


# ── routes ────────────────────────────────────────────────────────────────────

@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.post("/scan")
def start_scan():
    data = request.get_json(silent=True) or {}
    try:
        dpi = int(data["dpi"])
        width = float(data["width"])
        height = float(data["height"])
        fmt = str(data["fmt"])
        source = str(data.get("source") or "auto")
    except (KeyError, TypeError, ValueError):
        return jsonify(error="dpi, width, height and fmt are required"), 400
    if dpi not in DPIS:
        return jsonify(error=f"Unsupported DPI: {dpi}"), 400
    if not (0.5 <= width <= MAX_W and 0.5 <= height <= MAX_H):
        return jsonify(error=f'Scan area must be 0.5–{MAX_W}" wide and 0.5–{MAX_H}" tall'), 400
    if fmt not in FORMATS:
        return jsonify(error=f"Unknown format: {fmt}"), 400
    if source not in hp_scan.SOURCES:
        return jsonify(error=f"Unknown source: {source}"), 400

    if not _lock.acquire(blocking=False):
        return jsonify(error="A scan is already in progress"), 409

    name = secure_filename(str(data.get("name") or "")).rsplit(".", 1)[0] or "scan"
    _state.update(running=True, log=[], result=None, name=None, preview=None, error=None, pages=0)
    threading.Thread(target=_run_scan, args=(dpi, width, height, fmt, source, name),
                     daemon=True).start()
    return jsonify(ok=True)


@app.get("/status")
def get_status():
    return jsonify(
        running=_state["running"],
        log=list(_state["log"]),
        done=bool(_state["result"]),
        name=_state["name"],
        pages=_state["pages"],
        error=_state["error"],
    )


@app.get("/download")
def download():
    path = _state["result"]
    if not path or not os.path.exists(path):
        return "", 404
    return send_file(path, as_attachment=True, download_name=_state["name"])


@app.get("/preview")
def preview():
    if not _state["preview"]:
        return "", 404
    return send_file(io.BytesIO(_state["preview"]), mimetype="image/jpeg")


# ── background scan worker ────────────────────────────────────────────────────

def _run_scan(dpi, width, height, fmt, source, name):
    try:
        pages = hp_scan.scan(dpi=dpi, width_in=width, height_in=height, source=source)
        images = [hp_scan.to_image(p) for p in pages]

        pil_fmt, ext, kwargs = FORMATS[fmt]
        if len(images) == 1 or fmt in MULTIPAGE:
            out = os.path.join(SCAN_DIR, "scan" + ext)
            extra = {"save_all": True, "append_images": images[1:]} if len(images) > 1 else {}
            images[0].save(out, format=pil_fmt, **kwargs(dpi), **extra)
            download_name = name + ext
        else:
            out = os.path.join(SCAN_DIR, "scan.zip")
            with zipfile.ZipFile(out, "w") as zf:
                for n, img in enumerate(images, 1):
                    buf = io.BytesIO()
                    img.save(buf, format=pil_fmt, **kwargs(dpi))
                    zf.writestr(f"{name}-{n:03d}{ext}", buf.getvalue())
            download_name = name + ".zip"
        n = len(images)
        _log(f"Saved {n} page{'s' * (n != 1)} as {pil_fmt}" + (" (zipped)" if out.endswith(".zip") else ""))

        preview = images[0].copy()
        preview.thumbnail((1200, 1600))
        buf = io.BytesIO()
        preview.save(buf, format="JPEG", quality=85)
        _state.update(result=out, name=download_name, preview=buf.getvalue(), pages=n)
    except Exception as exc:
        _log(f"ERROR: {exc!r}")
        if isinstance(exc, TimeoutError):
            _state["error"] = "Timed out talking to the printer — is it on and idle?"
        elif isinstance(exc, OSError):
            _state["error"] = "Can't reach the printer — check it's on and PRINTER_IP is right."
        else:
            _state["error"] = str(exc) or type(exc).__name__
    finally:
        _state["running"] = False
        _lock.release()


# ── entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    url = f"http://127.0.0.1:{port}"
    print(f"Starting HP Scanner UI → {url}")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    app.run(port=port, debug=False)
