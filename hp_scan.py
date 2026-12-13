#!/usr/bin/env python3
"""
HP ASP scanner client for HP LaserJet Professional M1212nf MFP
Reverse-engineered from Wireshark capture of "Scan To HP" on Windows.

Protocol: HP ASP (Application Services Protocol) on TCP port 8290
Usage:
    python3 hp_scan.py [--dpi 150] [--source auto|flatbed|adf] [--out scan.pdf]
"""

import socket
import struct
import argparse
import sys
import os
from dataclasses import dataclass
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

# Longest page the document feeder accepts, in 1/100 inch. Windows sends this
# as the scan length for feeder jobs; the printer stops at the end of the paper.
ADF_MAX_LENGTH = 1500

SOURCES = ("auto", "flatbed", "adf")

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

def recv_message(sock) -> tuple[int, bytes, bytes]:
    """Receive one ASP frame plus the payload it announces.

    Bytes 20-23 of every frame hold the length of the data that follows it:
    100 for parameter blocks, 24 + strip size for image strips, 0 otherwise.
    """
    cmd, frame = recv_asp(sock)
    length = struct.unpack('>I', frame[20:24])[0]
    payload = recv_exact(sock, length) if length else b''
    return cmd, frame, payload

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
#  [15]   2  (always 2, for flatbed and feeder alike)
#  [16-17] always 0
#  [18]   scan_length in 1/100-inch (flatbed: up to 1169; feeder: 1500)
#  [19]   scan_width  in 1/100-inch (850 = 8.50")
#  [20-21] always 0
#  [22]   1500  (feeder maximum length)
#  [23]   850   (maximum width)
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
        2,                 # [15]
        0, 0,              # [16-17]
        length_hundredths, # [18]  scan length (1/100 in)
        width_hundredths,  # [19]  scan width  (1/100 in)
        0, 0,              # [20-21]
        1500,              # [22]
        850,               # [23]
        1,                 # [24]
    ]
    return struct.pack('>25I', *fields)

# ── pages ─────────────────────────────────────────────────────────────────────

@dataclass
class Page:
    planes: tuple[bytes, bytes, bytes]  # (r, g, b), each width*height bytes
    width: int
    height: int


def decode_page(raw: bytes, stream_width: int, *, mirror: bool,
                max_width: int | None = None, max_height: int | None = None) -> Page:
    """Turn one page of planar rows into R, G, B planes.

    Each row is B[0..W-1], R[0..W-1], G[0..W-1] (not RGB). Verified by
    scanning a red/blue card and comparing against a photo of it.
    Feeder pages arrive mirrored left-to-right, so `mirror` flips each row.
    """
    W = stream_width
    if W == 0:
        raise RuntimeError("Printer sent no image data")
    H = len(raw) // (W * 3)
    cw = min(W, max_width) if max_width else W
    if max_height:
        H = min(H, max_height)

    def plane(offset: int) -> bytes:
        rows = []
        for row in range(H):
            start = row * W * 3 + offset
            line = raw[start:start + W]
            if mirror:
                line = line[::-1]
            rows.append(line[:cw])
        return b''.join(rows)

    b, r, g = plane(0), plane(W), plane(2 * W)
    return Page((r, g, b), cw, H)

# ── main scan routine ─────────────────────────────────────────────────────────

def scan(dpi=150, width_in=8.5, height_in=11.0, timeout=60, source="auto") -> list[Page]:
    """
    Connect to the printer, scan, and return a list of pages.

    source: "auto" uses the feeder when it has paper in it and the glass
    otherwise (the printer itself makes this choice). "flatbed" and "adf"
    insist on one or the other and raise if the feeder state doesn't match.

    width_in / height_in: flatbed scan area in inches (default: US Letter).
    Feeder scans are always full width and as long as each sheet of paper.
    """
    if source not in SOURCES:
        raise ValueError(f"source must be one of {', '.join(SOURCES)}")

    print(f"[scan] connecting to {PRINTER_IP}:{PRINTER_PORT}")
    with socket.create_connection((PRINTER_IP, PRINTER_PORT), timeout=10) as sock:
        print("[scan] connected")
        return _scan(sock, dpi, width_in, height_in, timeout, source)


def _scan(sock, dpi, width_in, height_in, timeout, source):

    # ── handshake ────────────────────────────────────────────────────────────
    print("[scan] step 1: hello (0x15)")
    sock.sendall(asp_frame(0x15))

    print("[scan] step 2: null exchange (0x00)")
    sock.sendall(asp_frame(0x00))
    cmd, _ = recv_asp(sock)
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}")

    # The printer's 0x0f reply has 1 in bytes 8-11 when paper is in the feeder.
    print("[scan] step 3: capability negotiation (0x0f)")
    sock.sendall(asp_frame(0x0f))
    cmd, frame = recv_asp(sock)
    feeder_loaded = struct.unpack('>I', frame[8:12])[0] == 1
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}  feeder {'loaded' if feeder_loaded else 'empty'}")

    if source == "adf" and not feeder_loaded:
        _close(sock)
        raise RuntimeError("The document feeder is empty — load the pages and try again.")
    if source == "flatbed" and feeder_loaded:
        _close(sock)
        raise RuntimeError("There is paper in the document feeder — remove it to scan from the glass.")

    print("[scan] step 4: version/session (0x08)")
    sock.sendall(asp_frame(0x08))
    cmd, _ = recv_asp(sock)
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}")

    print("[scan] step 5: request printer params (0x06)")
    sock.sendall(asp_frame(0x06))
    cmd, _, printer_params = recv_message(sock)
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}  params: {printer_params.hex()}")

    if feeder_loaded:
        length, width = ADF_MAX_LENGTH, 850
    else:
        length, width = round(height_in * 100), round(width_in * 100)

    print("[scan] step 6: send our params (0x07)")
    sock.sendall(asp_frame(0x07, pos20=0x64))
    sock.sendall(param_block(dpi, length_hundredths=length, width_hundredths=width))
    cmd, _ = recv_asp(sock)
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}")

    print("[scan] step 7: start scan (0x02)")
    sock.sendall(asp_frame(0x02))
    cmd, _ = recv_asp(sock)
    print(f"[scan]   printer ack: cmd=0x{cmd:02x}")

    if feeder_loaded:
        print(f"[scan] scanning from the feeder @ {dpi} dpi…")
    else:
        print(f"[scan] scanning the glass ({width_in}\" × {height_in}\" @ {dpi} dpi)…")
    sock.settimeout(timeout)

    # ── image stream ──────────────────────────────────────────────────────────
    # Per page:  0x0a, 0x0b, then strips (0x05 + 24-byte header + pixels),
    #            then 0x0e, 0x0d.
    # After the last page: 0x0c.
    raw_pages: list[tuple[int, bytes]] = []
    current: bytearray | None = None
    stream_width = 0

    while True:
        cmd, frame, payload = recv_message(sock)
        if cmd == 0x0b:                         # page starts
            current, stream_width = bytearray(), 0
            print(f"[scan] page {len(raw_pages) + 1}: receiving…")
        elif cmd == 0x05:                       # one strip of ~15 rows
            if current is None:
                current = bytearray()
            # strip header: [12, row offset×3, row count×3, 1, width, width]
            stream_width = struct.unpack('>I', payload[16:20])[0]
            current += payload[24:]
        elif cmd == 0x0d:                       # page ends
            if current is not None:
                raw_pages.append((stream_width, bytes(current)))
                print(f"[scan] page {len(raw_pages)}: {len(current):,} bytes")
            current = None
        elif cmd == 0x0c:                       # job ends
            if current:                         # page with no 0x0d, just in case
                raw_pages.append((stream_width, bytes(current)))
            break
        elif cmd in (0x09, 0x0a, 0x0e):
            pass                                # param echo / page header / data end
        else:
            print(f"[scan]   unexpected frame cmd=0x{cmd:02x}: {frame.hex()}")

    _close(sock)

    if not raw_pages:
        raise RuntimeError("Printer sent no image data")

    if feeder_loaded:
        pages = [decode_page(raw, w, mirror=True) for w, raw in raw_pages]
    else:
        pages = [decode_page(raw, w, mirror=False,
                             max_width=round(width_in * dpi),
                             max_height=round(height_in * dpi))
                 for w, raw in raw_pages]
    for n, p in enumerate(pages, 1):
        print(f"[scan] page {n}: {p.width} x {p.height} px")
    return pages


def _close(sock):
    sock.sendall(asp_frame(0x01))
    try:
        recv_asp(sock)  # 0x01 ack
    except Exception:
        pass


# ── output helpers ────────────────────────────────────────────────────────────

def planes_to_interleaved(planes, w: int, h: int) -> bytes:
    """Convert (r_bytes, g_bytes, b_bytes) planes to interleaved RGB bytes."""
    r, g, b = planes
    out = bytearray(w * h * 3)
    out[0::3] = r[:w * h]
    out[1::3] = g[:w * h]
    out[2::3] = b[:w * h]
    return bytes(out)

def save_ppm(page: Page, path: str):
    """Save a page as a PPM file (no Pillow needed)."""
    with open(path, 'wb') as f:
        f.write(f"P6\n{page.width} {page.height}\n255\n".encode())
        f.write(planes_to_interleaved(page.planes, page.width, page.height))
    print(f"[save] {path}  ({page.width}x{page.height} px, PPM)")

def to_image(page: Page):
    """Return a Pillow RGB image for a page."""
    from PIL import Image
    w, h = page.width, page.height
    return Image.merge('RGB', [Image.frombytes('L', (w, h), p[:w * h]) for p in page.planes])

def page_paths(path: str, count: int) -> list[str]:
    """scan.png → [scan.png] for one page, [scan-001.png, scan-002.png, …] for more."""
    if count == 1:
        return [path]
    stem, dot, ext = path.rpartition('.')
    if not dot:
        stem, ext = path, ''
    return [f"{stem}-{n:03d}{dot}{ext}" for n in range(1, count + 1)]

def save_pages(pages: list[Page], path: str, dpi: int):
    """Save pages to `path`. PDF and TIFF hold every page in one file;
    other formats get one numbered file per page."""
    ext = path.rsplit('.', 1)[-1].lower() if '.' in path else ''
    if ext == 'ppm':
        for page, p in zip(pages, page_paths(path, len(pages))):
            save_ppm(page, p)
        return
    try:
        images = [to_image(p) for p in pages]
    except ImportError:
        print("[warn] Pillow not installed -- saving as PPM instead")
        base = path.rsplit('.', 1)[0] + '.ppm'
        for page, p in zip(pages, page_paths(base, len(pages))):
            save_ppm(page, p)
        return
    if ext in ('pdf', 'tif', 'tiff'):
        opts = {"resolution": dpi} if ext == 'pdf' else {"compression": "tiff_lzw", "dpi": (dpi, dpi)}
        images[0].save(path, save_all=True, append_images=images[1:], **opts)
        print(f"[save] {path}  ({len(images)} page{'s' * (len(images) != 1)})")
        return
    for img, p in zip(images, page_paths(path, len(images))):
        img.save(p, dpi=(dpi, dpi))
        print(f"[save] {p}  ({img.width}x{img.height} px)")

# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description="Scan from HP M1212nf over the network")
    ap.add_argument('--dpi',    type=int,   default=150,       help='DPI (default 150)')
    ap.add_argument('--source', choices=SOURCES, default='auto',
                    help='auto (feeder if it has paper, else glass), flatbed, or adf')
    ap.add_argument('--width',  type=float, default=8.5,       help='Flatbed scan width in inches')
    ap.add_argument('--height', type=float, default=11.0,      help='Flatbed scan height in inches')
    ap.add_argument('--out',    type=str,   default='scan.pdf',
                    help='Output file (.png, .jpg, .pdf, .tiff or .ppm)')
    ap.add_argument('--timeout', type=int,  default=60,        help='Scan timeout seconds')
    args = ap.parse_args()

    try:
        pages = scan(dpi=args.dpi, width_in=args.width, height_in=args.height,
                     timeout=args.timeout, source=args.source)
    except ConnectionRefusedError:
        sys.exit(f"[error] Could not connect to {PRINTER_IP}:{PRINTER_PORT} — is the printer on?")
    except socket.timeout:
        sys.exit("[error] Timed out waiting for printer — is it on and idle?")
    except RuntimeError as exc:
        sys.exit(f"[error] {exc}")

    save_pages(pages, args.out, args.dpi)

if __name__ == '__main__':
    main()
