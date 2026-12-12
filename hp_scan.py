#!/usr/bin/env python3
"""
HP ASP scanner client for HP LaserJet Professional M1212nf MFP
Reverse-engineered from Wireshark capture of "Scan To HP" on Windows.

Protocol: HP ASP (Application Services Protocol) on TCP port 8290
Usage:
    python3 hp_scan.py [--dpi 150] [--source flatbed] [--color] [--out scan.png]
"""

import socket
import struct
import argparse
import sys
import os
from dotenv import load_dotenv

load_dotenv()

def _require_env(name: str) -> str:
    val = os.getenv(name)
    if not val:
        sys.exit(f"[error] {name} is not set — create a .env file or export the variable.")
    return val

PRINTER_IP   = _require_env("PRINTER_IP")
PRINTER_PORT = int(_require_env("PRINTER_PORT"))
ASP_MAGIC    = b'\x41\x53\x50\x01'  # "ASP\x01"

# ── low-level helpers ─────────────────────────────────────────────────────────

def asp_frame(cmd: int, *, pos20: int = 0) -> bytes:
    """Build a 32-byte ASP control frame."""
    buf = bytearray(32)
    buf[0:4]  = ASP_MAGIC
    struct.pack_into('>I', buf, 4,  cmd)
    struct.pack_into('>I', buf, 20, pos20)
    return bytes(buf)

def recv_exact(sock, n: int) -> bytes:
    data = bytearray()
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("Connection closed by printer")
        data += chunk
    return bytes(data)

def recv_asp(sock) -> tuple[int, bytes]:
    """Receive one 32-byte ASP frame, return (cmd, raw_frame)."""
    frame = recv_exact(sock, 32)
    if frame[0:4] != ASP_MAGIC:
        raise ValueError(f"Bad magic: {frame[0:4].hex()}")
    cmd = struct.unpack('>I', frame[4:8])[0]
    return cmd, frame

# ── scan parameter block (100 bytes = 25 × uint32, big-endian) ───────────────
# Observed layout from Wireshark capture:
#  [0]  bits_per_pixel      (24 = RGB)
#  [1]  unknown_6a          (6)
#  [2]  unknown_6b          (6)
#  [3]  dpi
#  [4-7] always 1
#  [8-9]  always 0
#  [10]   always 8
#  [11-14] always 0
#  [15]   2  (scan source flag — must be 2, not 0)
#  [16-17] always 0
#  [18]   scan_length in 1/100-inch (along scanning direction: 1169 = full bed / A4)
#  [19]   scan_width  in 1/100-inch (perpendicular:            850  = 8.50")
#  [20-21] always 0
#  [22]   1500
#  [23]   850
#  [24]   1
# Values confirmed from Wireshark capture of original Windows software.

def param_block(dpi: int, length_hundredths: int = 1169, width_hundredths: int = 850) -> bytes:
    fields = [
        24,                # [0]  bpp
        6,                 # [1]
        6,                 # [2]
        dpi,               # [3]  DPI
        1, 1, 1, 1,        # [4-7]
        0, 0,              # [8-9]
        8,                 # [10]
        0, 0, 0, 0,        # [11-14]
        2,                 # [15]  scan source flag
        0, 0,              # [16-17]
        length_hundredths, # [18]  scan length (1/100 in) — 1169 ≈ A4/letter+ full bed
        width_hundredths,  # [19]  scan width  (1/100 in) — 850  = 8.5"
        0, 0,              # [20-21]
        1500,              # [22]
        850,               # [23]
        1,                 # [24]
    ]
    return struct.pack('>25I', *fields)

# ── main scan routine ─────────────────────────────────────────────────────────

def scan(dpi=150, width_in=8.5, height_in=11.0, timeout=60):
    """
    Connect to the printer, perform a flatbed scan, and return ((r, g, b) planes, width, height).

    width_in / height_in: paper size in inches (default: US Letter portrait)
    """

    w_units = round(width_in  * 100)   # convert to 1/100-inch
    h_units = round(height_in * 100)

    print(f"[scan] connecting to {PRINTER_IP}:{PRINTER_PORT}")
    with socket.create_connection((PRINTER_IP, PRINTER_PORT), timeout=10) as sock:
        print("[scan] connected")
        return _scan(sock, dpi, width_in, height_in, w_units, h_units, timeout)


def _scan(sock, dpi, width_in, height_in, w_units, h_units, timeout):

    # ── handshake ────────────────────────────────────────────────────────────
    # Step 1: hello
    print("[scan] step 1: hello (0x15)")
    sock.sendall(asp_frame(0x15))

    # Step 2: null exchange
    print("[scan] step 2: null exchange (0x00)")
    sock.sendall(asp_frame(0x00))
    cmd, _ = recv_asp(sock)
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}")

    # Step 3: capability negotiation
    print("[scan] step 3: capability negotiation (0x0f)")
    sock.sendall(asp_frame(0x0f))
    cmd, _ = recv_asp(sock)
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}")

    # Step 4: version/session
    print("[scan] step 4: version/session (0x08)")
    sock.sendall(asp_frame(0x08))
    cmd, _ = recv_asp(sock)
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}")

    # Step 5: request printer's default scan parameters
    print("[scan] step 5: request printer params (0x06)")
    sock.sendall(asp_frame(0x06))
    cmd, frame = recv_asp(sock)
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}  raw={frame.hex()}")
    _printer_params = recv_exact(sock, 100)
    print(f"[scan]   printer params: {_printer_params.hex()}")

    # Step 6: send our chosen scan parameters
    print("[scan] step 6: send our params (0x07)")
    sock.sendall(asp_frame(0x07, pos20=0x64))
    sock.sendall(param_block(dpi, length_hundredths=h_units, width_hundredths=w_units))
    cmd, _ = recv_asp(sock)
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}")

    # Step 7: start scan
    print("[scan] step 7: start scan (0x02)")
    sock.sendall(asp_frame(0x02))
    cmd, _ = recv_asp(sock)
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}")

    print(f"[scan] scanning ({width_in}\" × {height_in}\" @ {dpi} dpi)…")
    sock.settimeout(timeout)

    # ── wait for job info (cmds 0x09 / 0x0a / 0x0b) ──────────────────────────
    # Printer sends: [cmd 0x09 (32)] [100-byte params] [cmd 0x0a (32)] [cmd 0x0b (32)]
    cmd = None
    while cmd != 0x0b:
        cmd, _ = recv_asp(sock)
        if cmd == 0x09:
            recv_exact(sock, 100)  # confirmed scan params — discard for now

    print("[scan] job info received, waiting for data start…")

    # ── wait for printer's cmd 0x05 (data-start signal — sent BY printer, not PC) ──
    cmd, frame = recv_asp(sock)
    if cmd != 0x05:
        raise RuntimeError(f"Expected cmd 0x05 (data start), got 0x{cmd:02x}: {frame.hex()}")
    print(f"[scan] cmd 0x05 received, streaming image data…")

    # ── receive image stream ──────────────────────────────────────────────────
    # Layout: [24-byte image header] [raw RGB pixels...] [cmd 0x0c end-of-data]
    END_MARKER = bytes([0x41, 0x53, 0x50, 0x01, 0x00, 0x00, 0x00, 0x0c])
    img_stream = bytearray()

    while True:
        chunk = sock.recv(65536)
        if not chunk:
            break
        img_stream += chunk
        # Only search for end marker once we have a meaningful amount of data
        if len(img_stream) > 100_000 and END_MARKER in img_stream:
            idx = img_stream.index(END_MARKER)
            img_stream = img_stream[:idx]
            break

    print(f"[scan] stream received: {len(img_stream):,} bytes")

    # Parse 24-byte image-stream header → get pixel width
    stream_header = bytes(img_stream[:24])
    img_width_px  = struct.unpack('>I', stream_header[16:20])[0]
    raw_framed    = bytes(img_stream[24:])

    # The printer interleaves a 32-byte cmd-0x05 ASP frame + 24-byte strip header
    # after every ~15 rows of pixel data.  Strip these before reconstructing pixels.
    pure = bytearray()
    rpos = 0
    while rpos < len(raw_framed):
        asp_at = raw_framed.find(ASP_MAGIC, rpos)
        if asp_at == -1:
            pure += raw_framed[rpos:]
            break
        # Only skip genuine strip frames (cmd 0x05); leave other magic as pixel data
        if asp_at + 8 <= len(raw_framed):
            cmd_here = struct.unpack('>I', raw_framed[asp_at+4:asp_at+8])[0]
            if cmd_here != 0x05:
                pure += raw_framed[rpos:asp_at + 4]
                rpos = asp_at + 4
                continue
        pure += raw_framed[rpos:asp_at]
        rpos = asp_at + 32 + 24   # skip 32-byte ASP frame + 24-byte strip header

    W             = img_width_px
    if W == 0:
        raise RuntimeError("Printer sent no image data")
    raw_planar    = bytes(pure)
    img_height_px = len(raw_planar) // (W * 3)

    # The printer sends each row in planar order BLUE, RED, GREEN (not RGB):
    # B[0..W-1], R[0..W-1], G[0..W-1]. Verified by scanning a red/blue card
    # and comparing against a photo of it.
    # Crop to the requested area (from the top-left of the stream) in case the
    # printer returns more than asked for.
    cw = min(W, round(width_in * dpi))
    H  = min(img_height_px, round(height_in * dpi))
    b_data = b''.join(raw_planar[row*W*3      : row*W*3 +       cw] for row in range(H))
    r_data = b''.join(raw_planar[row*W*3 +  W : row*W*3 +   W + cw] for row in range(H))
    g_data = b''.join(raw_planar[row*W*3 + 2*W: row*W*3 + 2*W + cw] for row in range(H))

    raw           = bytes(r_data), bytes(g_data), bytes(b_data)  # planes for PIL merge
    print(f"[scan] image: {cw} x {H} px (printer sent {W} x {img_height_px})")
    img_width_px, img_height_px = cw, H

    # ── close session ─────────────────────────────────────────────────────────
    sock.sendall(asp_frame(0x01))
    try:
        recv_asp(sock)  # 0x01 ack
    except Exception:
        pass

    return raw, img_width_px, img_height_px   # raw is (r_bytes, g_bytes, b_bytes)


# ── output helpers ────────────────────────────────────────────────────────────

def planes_to_interleaved(planes, w: int, h: int) -> bytes:
    """Convert (r_bytes, g_bytes, b_bytes) planes to interleaved RGB bytes."""
    r, g, b = planes
    out = bytearray(w * h * 3)
    for i in range(w * h):
        out[i*3    ] = r[i]
        out[i*3 + 1] = g[i]
        out[i*3 + 2] = b[i]
    return bytes(out)

def save_ppm(planes, w: int, h: int, path: str):
    """Save planar RGB as a PPM file (no Pillow needed)."""
    interleaved = planes_to_interleaved(planes, w, h)
    with open(path, 'wb') as f:
        f.write(f"P6\n{w} {h}\n255\n".encode())
        f.write(interleaved)
    print(f"[save] {path}  ({w}x{h} px, PPM)")

def save_png(planes, w: int, h: int, path: str):
    try:
        from PIL import Image
        r, g, b = planes
        img = Image.merge('RGB', (
            Image.frombytes('L', (w, h), r[:w*h]),
            Image.frombytes('L', (w, h), g[:w*h]),
            Image.frombytes('L', (w, h), b[:w*h]),
        ))
        img.save(path)
        print(f"[save] {path}  ({w}x{h} px, PNG)")
    except ImportError:
        ppm = path.rsplit('.', 1)[0] + '.ppm'
        print("[warn] Pillow not installed -- saving as PPM instead")
        save_ppm(planes, w, h, ppm)

# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description="Scan from HP M1212nf over the network")
    ap.add_argument('--dpi',    type=int,   default=150,       help='DPI (default 150)')
    ap.add_argument('--width',  type=float, default=8.5,       help='Scan width in inches')
    ap.add_argument('--height', type=float, default=11.0,      help='Scan height in inches')
    ap.add_argument('--out',    type=str,   default='scan.png', help='Output filename')
    ap.add_argument('--timeout', type=int,  default=60,        help='Scan timeout seconds')
    args = ap.parse_args()

    try:
        raw, w, h = scan(dpi=args.dpi, width_in=args.width,
                         height_in=args.height, timeout=args.timeout)
    except ConnectionRefusedError:
        sys.exit(f"[error] Could not connect to {PRINTER_IP}:{PRINTER_PORT} — is the printer on?")
    except socket.timeout:
        sys.exit("[error] Timed out waiting for printer — make sure nothing is on the glass and try again")

    out = args.out
    if out.lower().endswith('.png'):
        save_png(raw, w, h, out)
    else:
        save_ppm(raw, w, h, out)

if __name__ == '__main__':
    main()
