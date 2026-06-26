#!/usr/bin/env python3
"""otbr-proxy: Serial CLI → REST API bridge for ESP32-C6 OpenThread Border Router.

Bridges the ESP32-C6 OpenThread serial CLI (USB Serial JTAG) to a REST API
that Home Assistant's OTBR integration can consume.

Endpoints:
  GET  /                      → {"status":"ok"}
  GET  /node/state            → Thread state (leader/router/child)
  GET  /node/ba-id            → Extended MAC address
  GET  /node/ext-address      → Extended MAC address
  GET  /node/dataset/active   → Active dataset (JSON or TLV via Accept header)
  GET  /node/dataset/pending  → 204 No Content
  PUT  /node/state            → "enable" or "disable"

Usage:
  python3 proxy.py
  # Listens on :8081, connects to /dev/ttyACM0 at 460800 baud
"""

import json, time, threading, re
from http.server import HTTPServer, BaseHTTPRequestHandler
import serial

SERIAL_PORT = "/dev/ttyACM0"
BAUDRATE = 460800
LISTEN_PORT = 8081

ser = None
lock = threading.Lock()


def gs():
    """Get or create serial connection."""
    global ser
    if ser is None or not ser.is_open:
        ser = serial.Serial(SERIAL_PORT, baudrate=BAUDRATE, timeout=2)
    return ser


def cli(cmd):
    """Send command to ESP32 serial CLI and return cleaned output."""
    with lock:
        s = gs()
        s.reset_input_buffer()
        s.reset_output_buffer()
        s.write(f"{cmd}\r\n".encode())
        s.flush()
        time.sleep(0.5)

        r = b""
        for _ in range(10):
            c = s.read(256)
            if not c:
                break
            r += c
            if b"Done" in r:
                break

        txt = r.decode(errors="replace")
        lines = [l.strip() for l in txt.split("\n") if l.strip()]
        lines = [l for l in lines if l != cmd and "Done" not in l and l != ">"]
        return lines[0] if lines else ""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[proxy] {args[0]}")

    def _json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(body))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _text(self, text, status=200):
        body = text.encode() if isinstance(text, str) else text
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", len(body))
        self.end_headers()
        self.wfile.write(body)

    def _no_body(self, status=204):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        p = self.path.rstrip("/")
        accept = self.headers.get("Accept", "")
        try:
            if p == "/node/ba-id":
                self._json(cli("extaddr"))
            elif p == "/node/state":
                self._json(cli("state"))
            elif p == "/node/ext-address":
                self._json(cli("extaddr"))
            elif p == "/node/dataset/active":
                if "text/plain" in accept:
                    self._text(cli("dataset active -x"))
                else:
                    ds = cli("dataset active -x")
                    self._json({"ActiveTimestamp": ds})
            elif p == "/node/dataset/pending":
                self._no_body(204)
            elif p == "/":
                self._json({"status": "ok"})
            else:
                self._json({"error": f"not found: {p}"}, 404)
        except Exception as e:
            self._json({"error": str(e)}, 500)

    def do_PUT(self):
        cl = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(cl) if cl else b""
        p = self.path.rstrip("/")
        try:
            if p == "/node/state":
                data = json.loads(body) if body else ""
                if data == "enable":
                    cli("ifconfig up")
                    cli("thread start")
                    self._json("enabled")
                elif data == "disable":
                    cli("ifconfig down")
                    self._json("disabled")
                else:
                    self._json({"error": "invalid state"}, 400)
            else:
                self._json({"error": f"not found: {p}"}, 404)
        except Exception as e:
            self._json({"error": str(e)}, 500)

    def do_DELETE(self):
        if self.path.rstrip("/") == "":
            self._no_body(200)
        else:
            self._json({"error": "not found"}, 404)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,PUT,POST,DELETE,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type,Accept")
        self.end_headers()


if __name__ == "__main__":
    print(f"[proxy] Listening on :{LISTEN_PORT} → {SERIAL_PORT}")
    srv = HTTPServer(("0.0.0.0", LISTEN_PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
