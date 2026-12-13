#!/usr/bin/env python3
"""
Read-only probe for working out ADF (document feeder) support.

Runs the normal handshake up to cmd 0x06 (request printer defaults), records
every reply byte-for-byte, then closes the session with cmd 0x01. It never
sends 0x07 or 0x02, so no scan is started and no paper moves.

Typical use:
    python3 probe_adf.py --label empty      # feeder empty
    python3 probe_adf.py --label loaded     # paper in the feeder
    python3 probe_adf.py --diff probes/empty.json probes/loaded.json

Any byte that changes between the two runs is a candidate "paper in feeder"
bit or a feeder-related default.
"""

import argparse
import json
import os
import socket
import struct
import sys
from datetime import datetime, timezone

# ── capture ───────────────────────────────────────────────────────────────────

def _read_reply(sock, recv_exact, magic):
    """Read one 32-byte ASP frame, then whatever bytes follow it (e.g. the
    100-byte param block after 0x06). Bytes 20-23 are recorded but not trusted
    as a length."""
    frame = recv_exact(sock, 32)
    if frame[0:4] != magic:
        raise ValueError(f"Bad magic: {frame[0:4].hex()}")
    cmd = struct.unpack('>I', frame[4:8])[0]
    pos20 = struct.unpack('>I', frame[20:24])[0]
    payload = _drain(sock)
    sock.settimeout(10)
    return {"cmd": cmd, "frame": frame.hex(), "pos20": pos20, "payload": payload.hex()}


def _drain(sock, wait=1.0):
    """Collect bytes until the printer goes quiet for `wait` seconds."""
    sock.settimeout(wait)
    extra = bytearray()
    try:
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            extra += chunk
    except (socket.timeout, TimeoutError):
        pass
    return bytes(extra)


def probe(label):
    import hp_scan  # loads .env; exits if PRINTER_IP / PRINTER_PORT are missing

    steps = [
        (0x15, "hello", False),
        (0x00, "null exchange", True),
        (0x0f, "capability negotiation", True),
        (0x08, "version/session", True),
        (0x06, "request printer defaults", True),
    ]
    result = {
        "label": label,
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "printer": f"{hp_scan.PRINTER_IP}:{hp_scan.PRINTER_PORT}",
        "replies": [],
    }

    print(f"[probe] connecting to {result['printer']}")
    with socket.create_connection((hp_scan.PRINTER_IP, hp_scan.PRINTER_PORT), timeout=10) as sock:
        for cmd, name, expect_reply in steps:
            print(f"[probe] → 0x{cmd:02x} ({name})")
            sock.sendall(hp_scan.asp_frame(cmd))
            if not expect_reply:
                continue
            reply = _read_reply(sock, hp_scan.recv_exact, hp_scan.ASP_MAGIC)
            reply["sent"] = cmd
            result["replies"].append(reply)
            print(f"[probe] ← 0x{reply['cmd']:02x}  +{len(reply['payload']) // 2} B after frame")

        print("[probe] → 0x01 (close)")
        sock.sendall(hp_scan.asp_frame(0x01))
        try:
            result["close"] = _read_reply(sock, hp_scan.recv_exact, hp_scan.ASP_MAGIC)
        except Exception as exc:
            result["close"] = {"error": repr(exc)}

    return result


def _fields(hexstr):
    b = bytes.fromhex(hexstr)
    if len(b) % 4:
        return None
    return list(struct.unpack(f'>{len(b) // 4}I', b))


def show(result):
    for r in result["replies"]:
        print(f"\n0x{r['sent']:02x} → reply cmd 0x{r['cmd']:02x}")
        print(f"  frame:   {r['frame']}")
        if r["payload"]:
            f = _fields(r["payload"])
            print(f"  payload: {len(r['payload']) // 2} B   (frame pos20={r['pos20']})")
            if f:
                for i in range(0, len(f), 8):
                    row = "  ".join(f"[{j:2}]={v}" for j, v in enumerate(f[i:i + 8], start=i))
                    print(f"    {row}")


# ── diff ──────────────────────────────────────────────────────────────────────

def _byte_diff(a_hex, b_hex):
    a, b = bytes.fromhex(a_hex), bytes.fromhex(b_hex)
    out = [(i, a[i] if i < len(a) else None, b[i] if i < len(b) else None)
           for i in range(max(len(a), len(b)))
           if (a[i] if i < len(a) else None) != (b[i] if i < len(b) else None)]
    return out


def diff(path_a, path_b):
    with open(path_a) as f:
        a = json.load(f)
    with open(path_b) as f:
        b = json.load(f)
    print(f"A = {a['label']} ({a['time']})\nB = {b['label']} ({b['time']})")

    any_diff = False
    for ra, rb in zip(a["replies"], b["replies"]):
        tag = f"0x{ra['sent']:02x} reply"
        for part in ("frame", "payload"):
            d = _byte_diff(ra[part], rb[part])
            if not d:
                continue
            any_diff = True
            print(f"\n{tag} {part}: {len(d)} byte(s) differ")
            fa, fb = _fields(ra[part]), _fields(rb[part])
            if part == "payload" and fa and fb and len(fa) == len(fb):
                for i, (x, y) in enumerate(zip(fa, fb)):
                    if x != y:
                        print(f"  field [{i:2}]: A={x}  B={y}")
            else:
                for i, x, y in d:
                    xs = "--" if x is None else f"{x:02x}"
                    ys = "--" if y is None else f"{y:02x}"
                    print(f"  byte {i:3}: A={xs}  B={ys}")
    if len(a["replies"]) != len(b["replies"]):
        any_diff = True
        print(f"\nreply count differs: A={len(a['replies'])}  B={len(b['replies'])}")
    if not any_diff:
        print("\nNo differences.")


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description="Read-only handshake probe for ADF support")
    ap.add_argument("--label", default="probe", help="name for this run, e.g. empty / loaded")
    ap.add_argument("--out-dir", default="probes", help="where to write <label>.json")
    ap.add_argument("--diff", nargs=2, metavar=("A", "B"), help="compare two saved probe files")
    args = ap.parse_args()

    if args.diff:
        diff(*args.diff)
        return

    try:
        result = probe(args.label)
    except ConnectionRefusedError:
        sys.exit("[error] Connection refused — is the printer on?")
    except (socket.timeout, TimeoutError):
        sys.exit("[error] Timed out talking to the printer")

    show(result)
    os.makedirs(args.out_dir, exist_ok=True)
    path = os.path.join(args.out_dir, f"{args.label}.json")
    with open(path, "w") as f:
        json.dump(result, f, indent=2)
    print(f"\n[probe] saved {path}")


if __name__ == "__main__":
    main()
