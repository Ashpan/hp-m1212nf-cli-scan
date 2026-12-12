# hp-scan — project context for Claude

This project reverse-engineers the proprietary scan protocol used by HP LaserJet M1212nf MFP printers and reimplements it in Python so the printer can be used from macOS and Linux.

## Commands

```bash
# run a scan
python3 hp_scan.py --out scan.png

# install dependencies
pip install -r requirements.txt

# the venv is at .venv/
```

## Protocol — HP ASP on TCP 8290

All traffic goes to the printer on **TCP port 8290**. The PC always initiates the connection. There is no callback — the printer never connects back to the PC.

### Frame format

Every control message is a **32-byte ASP frame**:

```
bytes  0-3:  magic  = 0x41 0x53 0x50 0x01  ("ASP\x01")
bytes  4-7:  command (big-endian uint32)
bytes  8-19: zeros  (unused in observed traffic)
bytes 20-23: parameter slot (used in cmd 0x07 with value 0x64)
bytes 24-31: zeros
```

### Handshake sequence

```
PC → printer:  cmd 0x15  (hello)
PC → printer:  cmd 0x00
printer → PC:  cmd 0x00  (ack)
PC → printer:  cmd 0x0f  (capability negotiation)
printer → PC:  cmd 0x0f
PC → printer:  cmd 0x08  (version/session)
printer → PC:  cmd 0x08
PC → printer:  cmd 0x06  (request printer defaults)
printer → PC:  cmd 0x06 + 100-byte param block
PC → printer:  cmd 0x07 + 100-byte param block  (send our params; frame has pos20=0x64)
printer → PC:  cmd 0x07
PC → printer:  cmd 0x02  (start scan)
printer → PC:  cmd 0x02
printer → PC:  cmd 0x09 + 100-byte param echo
printer → PC:  cmd 0x0a
printer → PC:  cmd 0x0b  (scan started on device)
printer → PC:  cmd 0x05  (data start — printer sends this, PC does NOT)
[image stream]
printer → PC:  cmd 0x0c  (end of data)
PC → printer:  cmd 0x01  (close session)
printer → PC:  cmd 0x01
```

The **cmd 0x05 direction** is a common trap: the printer sends it, not the PC.

### Scan parameter block

100 bytes = 25 × big-endian `uint32`. Confirmed field layout from Wireshark capture of the original Windows software:

| Index | Value | Meaning |
|-------|-------|---------|
| 0 | 24 | bits per pixel |
| 1 | 6 | unknown |
| 2 | 6 | unknown |
| 3 | dpi | scan resolution |
| 4–7 | 1 | unknown, always 1 |
| 8–9 | 0 | |
| 10 | 8 | unknown, always 8 |
| 11–14 | 0 | |
| 15 | **2** | scan source flag — **must be 2**, not 0 |
| 16–17 | 0 | |
| 18 | 1169 | scan length in 1/100-inch (11.69" = full bed) |
| 19 | 850 | scan width in 1/100-inch (8.5") |
| 20–21 | 0 | |
| 22 | 1500 | unknown |
| 23 | 850 | unknown |
| 24 | 1 | unknown |

### Image stream format

After the 24-byte global image header, pixel data arrives in **strips**:

```
[global image header: 24 bytes]
[strip 0: 15 rows × width × 3 bytes]
[ASP frame cmd 0x05: 32 bytes]   ← strip terminator, NOT a data-start signal
[per-strip header: 24 bytes]     ← same structure as global header
[strip 1: 15 rows × width × 3 bytes]
[ASP frame cmd 0x05: 32 bytes]
[per-strip header: 24 bytes]
...
[final partial strip]
[ASP frame cmd 0x0c: 32 bytes]   ← end of image data
```

The global image header is 6 × big-endian `uint32`: `[10, 0, 45, 1, width_px, width_px]`. Field `[4]` = pixel width.

**The strip terminator frames must be removed** before reassembling the pixel data or the image will be corrupted.

### Pixel encoding: planar-per-row

Each row is **not** standard interleaved RGB. It is stored as:

```
B[0], B[1], ..., B[width-1],   ← all BLUE values for the row (first plane)
R[0], R[1], ..., R[width-1],   ← all RED values (second plane)
G[0], G[1], ..., G[width-1]    ← all GREEN values (third plane)
```

Decoding as interleaved `RGBRGB…` puts the three channels side by side horizontally, making the document appear three times. The fix in `save_png` uses `Image.merge()` to combine the planes correctly.

## File structure

```
hp_scan.py       — main script; scan(), save_png(), save_ppm()
hp_scan_ui.py    — Flask web UI (one scan at a time, state in-process)
static/          — web UI frontend (index.html, app.js, style.css)
Dockerfile       — gunicorn, single worker
requirements.txt — pillow, python-dotenv
.env             — PRINTER_IP, PRINTER_PORT (gitignored)
.env.example     — safe template to commit
.gitignore
```

## Known limitations / gotchas

- Only tested on the M1212nf. Other M1210-series printers probably work.
- Ports 9220 (eSCL) and 5357 (WSD) are closed on this printer — it predates those protocols.
- The `planes_to_interleaved()` helper in the script is slow (pure Python loop over every pixel). It is only used for PPM output; PNG output goes through PIL's `Image.merge()` which is fast.
- The scan area defaults (8.5" × 11.0") match US Letter. For A4 use `--width 8.27 --height 11.69`.
