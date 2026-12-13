# hp-scan — project context for Claude

This project reverse-engineers the proprietary scan protocol used by HP LaserJet M1212nf MFP printers and reimplements it in Python so the printer can be used from macOS and Linux.

## Commands

```bash
# run a scan (uses the feeder automatically when it has paper in it)
python3 hp_scan.py --out scan.pdf
python3 hp_scan.py --source adf --out letters.pdf   # all feeder pages in one PDF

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
bytes  8-11: status word (printer's 0x0f reply: 1 = paper in the feeder, 0 = empty)
bytes 12-19: zeros
bytes 20-23: length of the payload that follows this frame (big-endian uint32):
             100 for param blocks (0x06 reply, 0x07, 0x09), 24 + strip size for
             0x05 strips, 0 for everything else
bytes 24-31: zeros
```

### Handshake sequence

```
PC → printer:  cmd 0x15  (hello)
PC → printer:  cmd 0x00
printer → PC:  cmd 0x00  (ack)
PC → printer:  cmd 0x0f  (capability negotiation)
printer → PC:  cmd 0x0f  (bytes 8-11 = 1 if paper is in the feeder)
PC → printer:  cmd 0x08  (version/session)
printer → PC:  cmd 0x08
PC → printer:  cmd 0x06  (request printer defaults)
printer → PC:  cmd 0x06 + 100-byte param block
PC → printer:  cmd 0x07 + 100-byte param block  (send our params; frame has pos20=0x64)
printer → PC:  cmd 0x07
PC → printer:  cmd 0x02  (start scan)
printer → PC:  cmd 0x02
printer → PC:  cmd 0x09 + 100-byte param echo
  ┌ for each page (one for the glass, one per sheet from the feeder):
  │ printer → PC:  cmd 0x0a
  │ printer → PC:  cmd 0x0b  (page starts)
  │ printer → PC:  cmd 0x05 + strip, repeated  (see image stream below)
  │ printer → PC:  cmd 0x0e
  └ printer → PC:  cmd 0x0d  (page ends)
printer → PC:  cmd 0x0c  (job ends, after the last page)
PC → printer:  cmd 0x01  (close session)
printer → PC:  cmd 0x01
```

The **cmd 0x05 direction** is a common trap: the printer sends it, not the PC.

### Document feeder (ADF)

Confirmed from a 2-page Wireshark capture of Scan To HP (2026-12-13):

- **The printer picks the source itself.** If the feeder has paper it feeds it; otherwise it scans the glass. There's no source field: param [15] stays 2 either way.
- The only param difference Windows sends for the feeder is **[18] = 1500** (15", the feeder maximum). The printer stops at the end of each sheet, so page height is the paper's length.
- Before scanning, Windows opens two short `0x00 → 0x0f → 0x01` sessions to read the feeder flag. We read it from the `0x0f` reply in the main session instead.
- **Feeder pages arrive mirrored left-to-right**; flip each row. Glass scans aren't mirrored.
- All pages arrive in one session; the PC sends nothing between pages.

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
| 15 | **2** | always 2 for glass and feeder (0 fails) |
| 16–17 | 0 | |
| 18 | 1169 | scan length in 1/100-inch (11.69" = full bed; 1500 for feeder jobs) |
| 19 | 850 | scan width in 1/100-inch (8.5") |
| 20–21 | 0 | |
| 22 | 1500 | probably the feeder's maximum length (15") |
| 23 | 850 | probably the maximum width (8.5") |
| 24 | 1 | unknown |

### Image stream format

Each page's pixels arrive as **strips**. Every strip, including the first, is a `0x05` frame whose bytes 20-23 give the length of what follows:

```
[ASP frame cmd 0x05: 32 bytes, pos20 = 24 + rows × width × 3]
[strip header: 24 bytes]
[pixels: rows × width × 3 bytes]   ← usually 15 rows; the last strip is shorter
[ASP frame cmd 0x05 …]
...
[ASP frame cmd 0x0e] [ASP frame cmd 0x0d]   ← end of page
```

The strip header is 6 × big-endian `uint32`: `[12, row_offset × 3, row_count × 3, 1, width_px, width_px]` (the first field was 10 in an older capture). Field `[4]` = pixel width.

Read the stream frame by frame using the length field. Never search for `ASP\x01` inside pixel data: that's how the old parser worked, and it breaks as soon as a page's pixels happen to contain those bytes.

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
hp_scan.py       — main script; scan() → list[Page], save_pages(), to_image()
probe_adf.py     — read-only handshake probe; diffs printer replies between runs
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
- The scan area defaults (8.5" × 11.0") match US Letter. For A4 use `--width 8.27 --height 11.69`. Width and height only apply to the glass; feeder pages are full width and as long as the paper.
- With `--source auto`, paper left in the feeder means the feeder gets scanned, not the glass. `--source flatbed` refuses to scan in that case rather than feeding the paper.
- Planar B, R, G order is confirmed on the glass only. The feeder capture was of black-and-white pages, so colour order from the feeder is assumed, not checked.
- To capture Scan To HP traffic on the Windows PC, check which interface Windows routes the printer through (`Find-NetRoute -RemoteIPAddress <ip>`); it may be Tailscale, not Ethernet.
