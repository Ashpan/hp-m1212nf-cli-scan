# hp-scan

Scan from an **HP LaserJet Professional M1212nf MFP** over the network on any OS — macOS, Linux, or Windows — without HP's proprietary drivers.

HP dropped macOS support for this printer entirely. The official "Scan To HP" app is Windows-only, and third-party tools like VueScan can't locate the device because the printer predates eSCL/AirScan. This script reverse-engineers the binary protocol used by the Windows app and reimplements it in pure Python.

---

## Requirements

- Python 3.10+
- Printer on the same network (find its IP in the printer's network menu)

## Setup

```bash
git clone https://github.com/Ashpan/hp-m1212nf-cli-scan 
cd hp-m1212nf-cli-scan
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
# edit .env and set PRINTER_IP to your printer's IP address
```

## Usage

```bash
python3 hp_scan.py                          # scan to scan.pdf at 150 DPI
python3 hp_scan.py --dpi 300 --out doc.png  # higher resolution, as PNG
python3 hp_scan.py --width 5.5 --height 8.5 # custom scan area
python3 hp_scan.py --out doc.ppm            # PPM output (no Pillow needed)
python3 hp_scan.py --out letters.pdf        # feeder pages → one multi-page PDF
python3 hp_scan.py --out page.png           # feeder pages → page-001.png, page-002.png, …
```

### Document feeder

The printer decides the source itself: if there's paper in the document feeder, it scans every sheet in it; otherwise it scans the glass. `--source auto` (the default) goes along with that. `--source adf` stops with an error if the feeder is empty, and `--source flatbed` stops with an error if there's paper in it. Feeder pages are always full width and as long as each sheet, so `--width`/`--height` only apply to the glass.

PDF and TIFF output put all pages in one file. PNG, JPEG and PPM write one numbered file per page.

| Flag | Default | Description |
|------|---------|-------------|
| `--dpi` | `150` | Scan resolution |
| `--source` | `auto` | `auto`, `flatbed` or `adf` (document feeder) |
| `--width` | `8.5` | Glass scan width in inches |
| `--height` | `11.0` | Glass scan height in inches |
| `--out` | `scan.pdf` | Output file (`.png`, `.jpg`, `.pdf`, `.tiff` or `.ppm`) |
| `--timeout` | `60` | Seconds to wait for the printer |

## Web UI

```bash
python3 hp_scan_ui.py            # opens http://127.0.0.1:5000
```

Pick source (auto, glass or feeder), resolution, paper size and format (PDF by default, or PNG, JPEG, TIFF, PPM), then scan, preview and download. The glass scan area is at most 8.5 × 11.69″. Multi-page feeder scans download as one PDF or TIFF, or as a zip of images for the other formats.

Or run it in Docker (set `SCAN_DIR` and mount a volume if you want the last scan on disk):

```bash
docker build -t hp-scan .
docker run --env-file .env -p 5000:5000 hp-scan
```

## Configuration

Copy `.env.example` to `.env` and set your printer's IP:

```
PRINTER_IP=192.168.1.100
PRINTER_PORT=8290
```

## Supported hardware

Confirmed working on the **HP LaserJet Professional M1212nf MFP**. Other printers in the M1210 series likely work. This will not work on printers that support eSCL (port 9220) or WSD (port 5357) — those have better-supported open protocols already.

## How it works

The Windows "Scan To HP" app communicates with the printer on **TCP port 8290** using a binary framing protocol HP calls **ASP (Application Services Protocol)**. There is no public documentation for this protocol.

Key findings from Wireshark analysis of the Windows app's traffic:

- All messages are 32-byte frames: `ASP\x01` magic + 4-byte command + 24 bytes of parameters
- Bytes 20–23 of each frame give the length of the data that follows it
- The PC initiates the connection; the printer signals data-ready with a `cmd 0x05` frame (not the PC)
- Scan parameters are sent as a 100-byte block of 25 big-endian `uint32` fields
- Image data arrives as 15-row strips, each one a `cmd 0x05` frame, a 24-byte strip header and the pixels
- The printer's `cmd 0x0f` reply says whether the document feeder has paper. Feeder jobs send every page in one session, separated by `0x0e`/`0x0d` frames, and feeder pages arrive mirrored left-to-right
- Pixel data within each row is **planar** in **B, R, G** order (`B×width, R×width, G×width`), not the standard interleaved `RGBRGB…` layout

## License

MIT
