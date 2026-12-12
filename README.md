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
python3 hp_scan.py                          # scan to scan.png at 150 DPI
python3 hp_scan.py --dpi 300 --out doc.png  # higher resolution
python3 hp_scan.py --width 5.5 --height 8.5 # custom scan area
python3 hp_scan.py --out doc.ppm            # PPM output (no Pillow needed)
```

| Flag | Default | Description |
|------|---------|-------------|
| `--dpi` | `150` | Scan resolution |
| `--width` | `8.5` | Scan width in inches |
| `--height` | `11.0` | Scan height in inches |
| `--out` | `scan.png` | Output file (`.png` or `.ppm`) |
| `--timeout` | `60` | Seconds to wait for the printer |

## Web UI

```bash
python3 hp_scan_ui.py            # opens http://127.0.0.1:5000
```

Pick resolution, paper size and format (PNG, PDF, JPEG, TIFF, PPM), scan, preview, download. Max scan area is the flatbed glass: 8.5 × 11.69″.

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
- The PC initiates the connection; the printer signals data-ready with a `cmd 0x05` frame (not the PC)
- Scan parameters are sent as a 100-byte block of 25 big-endian `uint32` fields
- Image data arrives as 15-row strips, each terminated by a `cmd 0x05` frame + 24-byte strip header that must be stripped before decoding
- Pixel data within each row is **planar** in **B, R, G** order (`B×width, R×width, G×width`), not the standard interleaved `RGBRGB…` layout

## License

MIT
