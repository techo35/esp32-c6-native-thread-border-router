# ESP32-C6 Native Thread Border Router + Matter — Complete Guide

> **Status:** ✅ Production — 3 IKEA Matter devices + 1 Thread Router mesh extender  
> **Hardware:** ESP32-C6-DevKitC-1 + ESP32-C6 Mini (both ESP32-C6FH4, 4MB flash)  
> **Software:** ESP-IDF v5.4.1 (stable), OpenThread Border Router (native, single-chip), ot_cli FTD Router  
> **Platform:** Raspberry Pi 5 + Docker (also works on any Linux with Docker)

**This is a different approach** from the popular [Make your own Thread Border Router for just $5](https://community.home-assistant.io/t/make-your-own-thread-border-router-for-just-5/962780) guide. Instead of using the ESP32-C6 as a USB RCP (Radio Co-Processor), this guide runs the ESP32-C6 as a **standalone native Border Router** — all Thread intelligence lives on the ESP32 itself. No OTBR add-on needed.

Read [Why Native BR instead of RCP?](#why-native-br-instead-of-rcp) for the comparison.

---

## Table of Contents

1. [Architecture](#1-architecture)
2. [How It Works](#2-how-it-works)
3. [Hardware Requirements](#3-hardware-requirements)
4. [Pi 5 / Server Setup](#4-pi-5--server-setup)
5. [ESP-IDF Setup & Firmware Build](#5-esp-idf-setup--firmware-build)
6. [Flashing the ESP32-C6](#6-flashing-the-esp32-c6)
7. [otbr-proxy Setup](#7-otbr-proxy-setup)
8. [Matter Server Setup](#8-matter-server-setup)
9. [Home Assistant Integration](#9-home-assistant-integration)
10. [Commissioning Matter Devices](#10-commissioning-matter-devices)
11. [Thread Network Management](#11-thread-network-management)
12. [Adding a Mesh Extender (Second ESP32-C6)](#12-adding-a-mesh-extender-second-esp32-c6)
13. [Troubleshooting](#13-troubleshooting)
14. [sdkconfig Reference](#14-sdkconfig-reference)
15. [Why Native BR instead of RCP?](#15-why-native-br-instead-of-rcp)
16. [Resources](#16-resources)

---

## 1. Architecture

### 1.1 System Diagram

```
┌──────────────────────────────────────────────────────────────┐
│                       Raspberry Pi 5                          │
│                       (or any Linux server)                   │
│                                                               │
│  ┌──────────────────────────────────────────────────────────┐ │
│  │  Home Assistant (Docker, host network)                    │ │
│  │  Thread Integration → http://127.0.0.1:8081 (otbr-proxy) │ │
│  │  Matter Integration → ws://localhost:5580/ws (matter-svr)│ │
│  └──────────────────────────────────────────────────────────┘ │
│                                                               │
│  ┌─────────────────────┐  ┌──────────────────────────────┐   │
│  │  otbr-proxy          │  │  matter-server               │   │
│  │  (Docker, host net)  │  │  (Docker, host net)          │   │
│  │  Python + pyserial   │  │  matter.js                    │   │
│  │  Port: 8081          │  │  Port: 5580                  │   │
│  │                     │  │  WebSocket + REST            │   │
│  │  Serial ↔ REST API   │  │  Storage: /data              │   │
│  └─────────┬───────────┘  └──────────────┬───────────────┘   │
│            │ USB                          │ Thread mesh        │
└────────────┼──────────────────────────────┼───────────────────┘
             │                              │
             │ USB-C                         │ IEEE 802.15.4
             │                              │ Channel 17
    ┌────────┴──────────┐          ┌────────┴──────────────┐
    │   ESP32-C6        │          │   Thread Mesh Network  │
    │   (ot_br fw)      │          │                        │
    │                    │          │  ┌─────────────────┐   │
    │  Thread: Leader    │          │  │ Matter Device 1  │   │
    │  WiFi:  Connected  │          │  │ Door Sensor      │   │
    │  NAT64: Active     │          │  └─────────────────┘   │
    │  DNS64: Active     │          │                        │
    └────────────────────┘          │  ┌─────────────────┐   │
                                    │  │ Matter Device 2  │   │
                                    │  │ Motion Sensor    │   │
                                    │  └─────────────────┘   │
                                    │                        │
                                    │  ┌─────────────────┐   │
                                    │  │ Matter Device 3  │   │
                                    │  │ Water Leak Sens. │   │
                                    │  └─────────────────┘   │
                                    └────────────────────────┘
```

### 1.2 Data Flow

```
Matter Device (e.g., IKEA sensor)
    │
    │ Thread (802.15.4)
    │ IPv6 over mesh
    ▼
ESP32-C6 (Thread Leader + Border Router)
    │
    │ Serial CLI (USB, 115200 baud)
    ▼
otbr-proxy (Python, Docker, :8081)
    │ Serial ↔ REST API bridge
    │ GET/PUT endpoints for HA Thread integration
    ▼
Home Assistant
    │ Thread Integration → gets network data from otbr-proxy
    │ Matter Integration → connects to Matter Server
    ▼
Matter Server (Node.js, Docker, :5580/ws)
    │ Matter protocol: commissioning, attributes, events
    ▼
HA Dashboard → Sensors, battery levels, status
```

### 1.3 Why Single-Chip Works

The ESP32-C6 has both **Wi-Fi 6** and **IEEE 802.15.4** (Thread/Zigbee) radios on a single chip. ESP-IDF's `ot_br` example with `CONFIG_OPENTHREAD_RADIO_NATIVE=y` uses both radios simultaneously. No external RCP (Radio Co-Processor) needed.

**Performance note:** WiFi and Thread share the same RF path, so they can't receive simultaneously. This is fine for low-traffic IoT devices (sensors, bulbs, switches).

---

## 2. How It Works

### The Critical Piece: NAT64 Route Advertisement

The ESP32-C6 connects to your WiFi and advertises a **NAT64 prefix** (e.g., `fdcb:efd9:3145:920d::/64`) onto your LAN via IPv6 Router Advertisement. Your server learns this route through its Ethernet interface. The Matter server reaches Thread devices through this NAT64 prefix.

```
Matter Device ←→ Thread mesh (fd65:c7cb:110f:743::/64)
                        ↕ NAT64 (inside ESP32)
            ←→ LAN (NAT64 prefix) ←→ Server Matter Server
```

**⚠️ WiFi is mandatory!** If the ESP32 loses WiFi, the NAT64 prefix disappears from your LAN → all Matter sensors go offline. Thread-internal communication continues, but external connectivity is lost.

### Container Roles

| Container | Purpose | Required |
|-----------|---------|----------|
| `matter-server` | Matter device management (commissioning, attributes, events) | ✅ |
| `otbr-proxy` | Serial→REST API bridge for ESP32 management | ✅ |
| `home-assistant` | HA with Thread + Matter integrations | ✅ |

The `openthread-border-router` Docker container is **NOT needed** — the ESP32 handles all Thread routing internally.

---

## 3. Hardware Requirements

| Item | Qty | Notes |
|------|-----|-------|
| ESP32-C6-DevKitC-1 | 1 | Or ESP32-C6 Mini. Must have USB port |
| USB-C cable (data!) | 1 | Many charging cables are power-only |
| Raspberry Pi 5 (or Linux server) | 1 | Running Docker |
| Thread/Matter devices | - | IKEA, Eve, Nanoleaf, etc. |

**No additional hardware needed.** No UART jumpers, USB dongles, or adapters.

Optional: A second ESP32-C6 for mesh extension (see section 12).

---

## 4. Pi 5 / Server Setup

### 4.1 System Packages

```bash
sudo apt-get update
sudo apt-get install -y python3-pip cmake screen avahi-daemon avahi-utils
pip3 install esptool --break-system-packages
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
```

### 4.2 Docker IPv6 Configuration

Thread is IPv6-only. Enable IPv6 in Docker:

```bash
sudo tee /etc/docker/daemon.json << 'EOF'
{
  "ipv6": true,
  "fixed-cidr-v6": "fd00:dead:beef::/48",
  "experimental": true,
  "ip6tables": true
}
EOF
sudo systemctl restart docker
```

Verify:
```bash
docker network inspect bridge --format '{{.EnableIPv6}}'
# should print: true
```

### 4.3 IPv6 Forwarding

```bash
sudo sysctl -w net.ipv6.conf.all.forwarding=1
echo 'net.ipv6.conf.all.forwarding=1' | sudo tee /etc/sysctl.d/99-thread.conf
sudo sysctl --system
```

### 4.4 USB Device Identification

```bash
ls -la /dev/ttyACM* /dev/ttyUSB*
# /dev/ttyACM0 = ESP32-C6 (USB Serial JTAG, ID 303a:1001 Espressif)
```

The ESP32-C6 uses native USB, appearing as `/dev/ttyACM0`.

---

## 5. ESP-IDF Setup & Firmware Build

### 5.1 Clone ESP-IDF

```bash
cd ~
git clone --depth 1 --branch v5.4.1 --recursive https://github.com/espressif/esp-idf.git esp-idf
```

**Important:** This guide uses **v5.4.1 (stable)**. The RCP approach requires a beta version — one advantage of the native BR approach.

### 5.2 Install Tools

```bash
cd ~/esp-idf
./install.sh esp32c6
```

### 5.3 Activate Environment

```bash
source ./export.sh
# Repeat in every new terminal
```

### 5.4 Set Target

```bash
cd ~/esp-idf/examples/openthread/ot_br
idf.py set-target esp32c6
```

**⚠️ CRITICAL:** `set-target` resets `sdkconfig`! Apply the changes below AFTER this step.

### 5.5 sdkconfig Configuration

```bash
# Single-chip mode (REQUIRED)
echo 'CONFIG_OPENTHREAD_RADIO_NATIVE=y' >> sdkconfig

# Border Router auto-start (REQUIRED)
echo 'CONFIG_OPENTHREAD_BR_AUTO_START=y' >> sdkconfig

# USB Serial JTAG CLI
echo 'CONFIG_OPENTHREAD_CONSOLE_TYPE_USB_SERIAL_JTAG=y' >> sdkconfig
echo 'CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y' >> sdkconfig
echo 'CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG_ENABLED=y' >> sdkconfig

# WiFi WPA2 (for encrypted networks)
echo 'CONFIG_EXAMPLE_WIFI_AUTH_WPA2_PSK=y' >> sdkconfig
echo 'CONFIG_EXAMPLE_WIFI_SSID="YOUR_WIFI_SSID"' >> sdkconfig
echo 'CONFIG_EXAMPLE_WIFI_PASSWORD="YOUR_WIFI_PASSWORD"' >> sdkconfig
```

**Replace `YOUR_WIFI_SSID` and `YOUR_WIFI_PASSWORD` with your actual WiFi credentials.**

### 5.6 Build

```bash
idf.py build
# Success: "Project build complete. BUILD_SUCCESS"
```

### 5.7 sdkconfig.defaults (Save for Rebuilds)

```bash
cat > sdkconfig.defaults << 'EOF'
CONFIG_OPENTHREAD_RADIO_NATIVE=y
CONFIG_OPENTHREAD_BR_AUTO_START=y
CONFIG_OPENTHREAD_CONSOLE_TYPE_USB_SERIAL_JTAG=y
CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y
CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG_ENABLED=y
CONFIG_EXAMPLE_WIFI_AUTH_WPA2_PSK=y
CONFIG_EXAMPLE_WIFI_SSID="YOUR_WIFI_SSID"
CONFIG_EXAMPLE_WIFI_PASSWORD="YOUR_WIFI_PASSWORD"
EOF
```

---

## 6. Flashing the ESP32-C6

### 6.1 Check Connection

```bash
ls -la /dev/ttyACM*
# crw-rw---- 1 root dialout 166, 0 ... /dev/ttyACM0

udevadm info /dev/ttyACM0 | grep ID_MODEL
# E: ID_MODEL=USB_JTAG_serial_debug_unit
```

### 6.2 Flash Command

```bash
export PATH="$HOME/.local/bin:$PATH"
esptool --chip esp32c6 --port /dev/ttyACM0 -b 460800 \
  --before default-reset --after hard-reset write-flash \
  --flash-mode dio --flash-size 4MB --flash-freq 80m \
  0x0 build/bootloader/bootloader.bin \
  0x8000 build/partition_table/partition-table.bin \
  0x10000 build/esp_ot_br.bin
```

### 6.3 "Chip Stopped Responding" Error

The ESP32-C6 uses USB Serial JTAG, so esptool can't connect while the app is running. Force bootloader mode:

```python
python3 -c "
import serial, time
s = serial.Serial('/dev/ttyACM0', 115200)
s.dtr = False; s.rts = True; time.sleep(0.1)
s.dtr = True; s.rts = False; time.sleep(0.5); s.dtr = False
s.close(); print('Bootloader mode')
"
```

Then re-run the flash command.

---

## 7. otbr-proxy Setup

The ESP32-C6 `ot_br` firmware exposes a Serial CLI, but Home Assistant's OTBR integration expects a REST API. otbr-proxy bridges the two.

### 7.1 Directory Structure

```
~/otbr-proxy/
├── docker-compose.yml
├── Dockerfile
└── proxy.py
```

### 7.2 docker-compose.yml

```yaml
services:
  otbr-proxy:
    build: .
    container_name: otbr-proxy
    restart: unless-stopped
    network_mode: host
    devices:
      - /dev/ttyACM0:/dev/ttyACM0
    user: root
```

### 7.3 Dockerfile

```dockerfile
FROM python:3.13-alpine
RUN pip install pyserial
COPY proxy.py /app/proxy.py
EXPOSE 8081
CMD ["python3","/app/proxy.py"]
```

### 7.4 proxy.py

The proxy script sends commands to the ESP32 serial CLI and exposes REST endpoints:

| Endpoint | Description |
|----------|-------------|
| `GET /` | Health check → `{"status":"ok"}` |
| `GET /node/state` | Thread state (leader, router, child) |
| `GET /node/ba-id` | Extended MAC address |
| `GET /node/ext-address` | Extended MAC address |
| `GET /node/dataset/active` | Active Thread dataset (JSON or TLV) |
| `GET /node/dataset/pending` | Always 204 No Content |
| `PUT /node/state` | `"enable"` or `"disable"` to start/stop Thread |

See the companion `proxy.py` in this repository for the full implementation.

### 7.5 Start

```bash
cd ~/otbr-proxy
docker compose up -d --build
```

### 7.6 Test

```bash
curl http://127.0.0.1:8081/node/state
# → "leader"

curl http://127.0.0.1:8081/node/ba-id
# → your extended MAC

curl -H "Accept: text/plain" http://127.0.0.1:8081/node/dataset/active
# → active dataset in TLV format
```

---

## 8. Matter Server Setup

### 8.1 Start Container

```bash
docker run -d \
  --name matter-server \
  --restart=unless-stopped \
  --network=host \
  -v ~/matter-server-data:/data \
  -v /run/dbus:/run/dbus:ro \
  ghcr.io/matter-js/matterjs-server:latest \
  --storage-path /data \
  --paa-root-cert-dir /data/credentials \
  --bluetooth-adapter 0 \
  --primary-interface eth0 \
  --port 5580 \
  --log-level info
```

**Note:** Replace `eth0` with your primary network interface. Use `debug` log level for troubleshooting.

### 8.2 Verify

```bash
# Check container
docker ps --filter name=matter-server

# Check port
ss -tlnp | grep 5580

# Web UI
curl -s http://localhost:5580/ | head -c 100
# Should return HTML

# Version
docker exec matter-server cat /app/package.json | grep matter-server
# e.g., "matter-server": "^1.1.2"
```

### 8.3 Web Interface

The Matter Server has a built-in web UI at `http://<your-server-ip>:5580/`. Here you can view:
- Thread network topology
- Connected devices and signal strengths (RSSI)
- Node details and attributes
- Binding and ACL management (v1.1.0+)

---

## 9. Home Assistant Integration

### 9.1 Thread Integration

1. Open HA web UI → **Settings** → **Devices & Services** → **Add Integration**
2. Search for **Thread** → add it
3. Search for **Open Thread Border Router** → add it
4. Enter URL: `http://127.0.0.1:8081` (otbr-proxy address)

### 9.2 Matter Integration

1. Open HA web UI → **Settings** → **Devices & Services** → **Add Integration**
2. Search for **Matter** → add it
3. **Uncheck** "Use the Matter Server add-on"
4. Enter WebSocket URL: `ws://localhost:5580/ws`

### 9.3 Expected HA Configuration

```yaml
thread:
  title: Thread

otbr:
  title: Open Thread Border Router
  data:
    url: "http://127.0.0.1:8081"

matter:
  title: Matter
  data:
    url: "ws://localhost:5580/ws"
    use_addon: false
    integration_created_addon: false
```

---

## 10. Commissioning Matter Devices

### 10.1 ⭐ Critical Step: Sync Thread Credentials to Your Phone

Before adding any Matter-over-Thread device, your phone MUST have the Thread network credentials. This step is **required** — commissioning will fail without it.

1. Install the **Home Assistant Companion App** on your phone (iOS/Android)
2. Log into your Home Assistant server (must be on the same WiFi network)
3. In the Companion App: **Settings** → **Companion App** → **Troubleshooting**
4. Tap **"Sync Thread credentials"**

**Why?** During Matter commissioning, your phone (acting as Commissioner) communicates with the device via Bluetooth LE and transfers the Thread network credentials. Your phone must have these credentials first.

**Alternative:** If the Companion App doesn't work, use manual commissioning codes instead of QR codes. The Matter Server will provide Thread credentials automatically.

### 10.2 Adding a Device

1. Sync Thread credentials on your phone (step above)
2. In HA: **Settings** → **Devices & Services** → **Matter** → **Add Device**
3. Scan the device's QR code with your phone camera
   - Or enter the manual commissioning code
4. Phone discovers the device via Bluetooth LE
5. Phone transfers Thread network credentials to the device
6. Device joins the Thread network and appears in HA

### 10.3 Commissioning Flow

```
Phone (HA Companion App)          ESP32-C6 (Border Router)       Matter Device
        │                                    │                        │
        │ ① Thread credentials synced        │                        │
        │    via Companion App                │                        │
        │                                    │                        │
        │ ② QR code scanned                  │                        │
        │────────────────────────────────────│                        │
        │                                    │                        │
        │ ③ Bluetooth LE (device discovery)  │                        │
        │───────────────────────────────────────────────────────────>│
        │                                    │                        │
        │ ④ Device info (BLE)                │                        │
        │<───────────────────────────────────────────────────────────│
        │                                    │                        │
        │ ⑤ Thread credentials (BLE)         │                        │
        │───────────────────────────────────────────────────────────>│
        │   Network Name, Channel, PAN ID,    │                        │
        │   Network Key, Mesh Prefix...       │                        │
        │                                    │                        │
        │                                    │ ⑥ Thread Join           │
        │                                    │<───────────────────────│
        │                                    │ ⑦ Child ID assigned     │
        │                                    │───────────────────────>│
        │                                    │                        │
        │ ⑧ HA → Matter Server → Device      │                        │
        │    (over Thread mesh)               │                        │
        │<───────────────────────────────────────────────────────────>│
        │                                    │                        │
        │ ✅ Device appears in HA dashboard  │                        │
```

---

## 11. Thread Network Management

### 11.1 Thread Network State

After commissioning, your Thread network is active. Key parameters:

```
Network Name:    OpenThread-XXXX (auto-generated, 4 hex chars from ext address)
Channel:         17
PAN ID:          0x19a6 (example — yours will differ)
Mesh Prefix:     fdXX:XXXX:XXXX:XXXX::/64  (Thread mesh internal)
NAT64 Prefix:    fdXX:XXXX:XXXX:XXXX::/64  (advertised to LAN)
```

The NAT64 prefix is advertised onto your LAN via IPv6 Router Advertisement. Your server learns this route on its Ethernet interface.

### 11.2 CLI Commands (via Serial)

```bash
# Thread state
printf "state\r\n" > /dev/ttyACM0 && sleep 0.5 && timeout 2 head -c 200 /dev/ttyACM0

# Active dataset (TLV format)
printf "dataset active -x\r\n" > /dev/ttyACM0 && sleep 0.5 && timeout 2 head -c 500 /dev/ttyACM0

# IP addresses
printf "ipaddr\r\n" > /dev/ttyACM0 && sleep 0.5 && timeout 2 head -c 300 /dev/ttyACM0

# Connected children
printf "child table\r\n" > /dev/ttyACM0 && sleep 1 && timeout 3 head -c 500 /dev/ttyACM0

# Neighbor signal strengths (RSSI)
printf "neighbor table\r\n" > /dev/ttyACM0 && sleep 1 && timeout 3 head -c 500 /dev/ttyACM0

# Channel
printf "channel\r\n" > /dev/ttyACM0 && sleep 0.5 && timeout 2 head -c 100 /dev/ttyACM0

# Network name
printf "networkname\r\n" > /dev/ttyACM0 && sleep 0.5 && timeout 2 head -c 200 /dev/ttyACM0
```

### 11.3 otbr-proxy REST API

```bash
# Status
curl http://127.0.0.1:8081/node/state
# → "leader"

# Extended Address
curl http://127.0.0.1:8081/node/ba-id

# Dataset (JSON)
curl http://127.0.0.1:8081/node/dataset/active

# Dataset (TLV text)
curl -H "Accept: text/plain" http://127.0.0.1:8081/node/dataset/active

# Health check
curl http://127.0.0.1:8081/
# → {"status":"ok"}
```

### 11.4 Matter Server API

```python
import asyncio, websockets, json

async def main():
    async with websockets.connect('ws://localhost:5580/ws') as ws:
        await ws.recv()  # hello message
        await ws.send(json.dumps({'message_id':'1','command':'get_nodes'}))
        resp = await ws.recv()
        data = json.loads(resp)
        for node in data.get('result', []):
            print(f"Node {node['node_id']}: {node['available']}")

asyncio.run(main())
```

---

## 12. Adding a Mesh Extender (Second ESP32-C6)

This is a **unique feature** not covered by the RCP approach. A second ESP32-C6 running `ot_cli` FTD firmware can join the network as a Router to extend mesh coverage.

### 12.1 Hardware

| Parameter | Value |
|-----------|-------|
| Device | ESP32-C6 Mini (ESP32-C6FH4, 4MB flash) |
| Power | Any USB charger (data not needed after setup) |
| Location | Where coverage extension is needed |

### 12.2 Firmware

```bash
cd ~/esp-idf/examples/openthread/ot_cli
idf.py set-target esp32c6
```

**sdkconfig changes:**
```
CONFIG_OPENTHREAD_FTD=y                    # Full Thread Device (can be Router)
CONFIG_OPENTHREAD_CONSOLE_TYPE_USB_SERIAL_JTAG=y
CONFIG_OPENTHREAD_AUTO_START=y            # Auto-join on boot
```

Build and flash (same process as section 5-6).

### 12.3 Joining the Network

1. Flash the `ot_cli` firmware
2. Connect via serial: `screen /dev/ttyACM0 115200` (or COM port on Windows)
3. Get the active dataset from the Border Router and apply it:

```
> dataset active -x
# Copy the TLV hex string from the Border Router

> dataset set active <TLV_HEX_STRING>
> dataset commit active
> ifconfig up
> thread start
> state
# Should transition: disabled → detached → child → router
```

4. Save credentials to NVS for auto-join on reboot:

```
> state
router    # Now a Router in the mesh!
```

With `CONFIG_OPENTHREAD_AUTO_START=y`, the device will automatically rejoin on power-up — no USB connection needed after initial setup. Just plug it into any USB power source.

### 12.4 Verification

On the Border Router:
```bash
printf "router table\r\n" > /dev/ttyACM0 && sleep 1 && timeout 3 head -c 300 /dev/ttyACM0
# Should show the new Router
```

### 12.5 Limitations

- Does NOT appear in HA Thread integration (otbr-proxy only reports border router state)
- Does NOT appear in Matter Server (it's infrastructure, not a Matter-commissioned device)
- Monitor via CLI or indirectly through sensor parent changes

---

## 13. Troubleshooting

### 13.1 🚨 All Matter Sensors Offline — ESP32 WiFi Disconnected

**Symptom:** All Matter sensors go "unavailable" simultaneously. Matter server logs show:
```
send ENETUNREACH <NAT64_prefix>:...:5540
```

**Cause:** ESP32-C6 WiFi connection dropped. The NAT64 prefix is advertised over WiFi — when WiFi drops, the route disappears from LAN.

**Diagnose:**
```bash
docker exec otbr-proxy python3 -c "
import serial, time
s=serial.Serial('/dev/ttyACM0',baudrate=460800,timeout=3)
s.write(b'wifi state\n'); time.sleep(1)
print(s.read(256).decode(errors='replace'))
"
# "disconnected" → this is the problem

ip -6 route show | grep -v fe80
# NAT64 prefix missing → route lost
```

**Fix:**
1. The ESP32 usually reconnects automatically (WiFi credentials are embedded in firmware)
2. If not: unplug USB, wait 10 seconds, plug back in
3. If still fails: reboot the server (`sudo reboot`) — resets USB controller, ESP32 gets clean boot
4. When ESP32 reconnects to WiFi, NAT64 prefix returns, Matter devices auto-recover

**Prevention:** Set up a watchdog automation in HA to alert on WiFi disconnection.

### 13.2 🔌 /dev/ttyACM0 Disappeared / USB Error -62

**Symptom:** `ls /dev/ttyACM*` is empty. `dmesg` shows `usb 1-1: can't set config #1, error -62`. OTBR proxy gives `I/O error`.

**Cause:** ESP32-C6 stuck in USB Serial JTAG mode. Usually happens after physical unplug/replug.

**Fix:** Reboot the server (`sudo reboot`). USB controller resets, ESP32 boots normally, `/dev/ttyACM0` returns.

**Note:** Existing Matter devices STILL WORK during this (Thread routing continues over WiFi). Only otbr-proxy is affected — new device commissioning won't work until fixed.

### 13.3 Matter Device Won't Commission / Can't Join Thread

**Symptom:** QR code scans, device found via Bluetooth, but commissioning fails.

**Fix:** Open HA Companion App → Settings → Troubleshooting → **"Sync Thread credentials"**. Then retry commissioning.

### 13.4 Spinel Timeout / RCP Connection Error

```
[W] P-SpinelDrive-: Wait for response timeout
```

**Cause:** `CONFIG_OPENTHREAD_RADIO_SPINEL_UART` still active despite `CONFIG_OPENTHREAD_RADIO_NATIVE` being set.

**Fix:** Disable `CONFIG_OPENTHREAD_RADIO_SPINEL_UART` in sdkconfig, rebuild, reflash.

### 13.5 Thread "disabled" State

**Cause:** `CONFIG_OPENTHREAD_BR_AUTO_START` is off.

**Fix:** Set `CONFIG_OPENTHREAD_BR_AUTO_START=y`, rebuild, reflash.

### 13.6 WiFi Won't Connect

**Cause:** `CONFIG_EXAMPLE_WIFI_AUTH_OPEN=y` on an encrypted network.

**Fix:** Change to `CONFIG_EXAMPLE_WIFI_AUTH_WPA2_PSK=y` with correct SSID and password.

### 13.7 CLI Not Responding (No USB Output)

**Cause:** `CONFIG_OPENTHREAD_CONSOLE_TYPE_UART=y` — CLI routed to UART pins, not USB.

**Fix:** Set `CONFIG_OPENTHREAD_CONSOLE_TYPE_USB_SERIAL_JTAG=y`.

### 13.8 sdkconfig Resets After `set-target`

`idf.py set-target esp32c6` resets `sdkconfig`.

**Fix:** Create `sdkconfig.defaults` (see section 5.7) so settings survive target changes.

---

## 14. sdkconfig Reference

### 14.1 Required Options

```
# Single-chip mode
CONFIG_OPENTHREAD_RADIO_NATIVE=y

# Border Router auto-start
CONFIG_OPENTHREAD_BR_AUTO_START=y

# WiFi + Thread coexistence
CONFIG_ESP_COEX_SW_COEXIST_ENABLE=y
CONFIG_ESP_WIFI_ENABLED=y

# WiFi settings
CONFIG_EXAMPLE_CONNECT_WIFI=y
CONFIG_EXAMPLE_WIFI_SSID="YOUR_SSID"
CONFIG_EXAMPLE_WIFI_PASSWORD="YOUR_PASSWORD"
CONFIG_EXAMPLE_WIFI_AUTH_WPA2_PSK=y
```

### 14.2 Recommended Options

```
# USB Serial JTAG CLI
CONFIG_OPENTHREAD_CONSOLE_TYPE_USB_SERIAL_JTAG=y
CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y
CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG_ENABLED=y
```

### 14.3 Must Be Disabled

```
# UART RCP mode (not used in single-chip mode)
# CONFIG_OPENTHREAD_RADIO_SPINEL_UART is not set

# UART CLI (we use USB CLI)
# CONFIG_OPENTHREAD_CONSOLE_TYPE_UART is not set
# CONFIG_ESP_CONSOLE_UART_DEFAULT is not set
```

---

## 15. Why Native BR instead of RCP?

This guide takes a different approach from the popular [Make your own Thread Border Router for just $5](https://community.home-assistant.io/t/make-your-own-thread-border-router-for-just-5/962780) by Parhelion. Here's the comparison:

### Architecture Difference

| Aspect | This Guide (Native BR) | Community Guide (RCP) |
|--------|----------------------|---------------------|
| **ESP32 firmware** | `ot_br` (native) | `ot_rcp` (radio only) |
| **Thread intelligence** | On the ESP32 | On the HA server (OTBR add-on) |
| **WiFi required on ESP32?** | Yes (NAT64 advertisement) | No (USB only) |
| **ESP-IDF version** | v5.4.1 (stable) | v6.0-beta1 (required for RCP stability) |
| **HA OTBR add-on** | Not needed | Required |
| **Serial protocol** | Text CLI → REST proxy | Spinel binary protocol |
| **Docker containers** | 3 (HA + proxy + matter-server) | 2 (HA + OTBR add-on) |
| **Mesh extender** | ✅ Supported (second ESP32) | ❌ Single RCP only |

### Advantages of Native BR

- **ESP-IDF stable** — No beta firmware. v5.4.1 works reliably
- **HA-independent mesh** — Thread mesh continues working even if HA restarts
- **Mesh extender** — Second ESP32-C6 can join as Router to extend coverage
- **No OTBR add-on** — Simpler Docker setup, one less component
- **Flexible Matter server** — Independent Docker container, updatable without HA restart

### Advantages of RCP Approach

- **WiFi-independent** — ESP32 doesn't need WiFi, eliminating a failure point
- **Native HA integration** — OTBR add-on is first-class in HA
- **Simpler commissioning** — No otbr-proxy to maintain
- **Industry standard** — Spinel protocol is the official OpenThread RCP interface

### The Trade-off

| Failure Mode | Native BR | RCP |
|-------------|-----------|-----|
| ESP32 WiFi drops | 🔴 All Matter offline | 🟢 Unaffected |
| USB disconnects | 🟡 CLI/proxy down, mesh survives | 🔴 All Thread offline |
| HA restart | 🟡 Mesh survives, recovers on reconnect | 🔴 OTBR restart, network rebuilds |
| Server restart | 🟡 ESP32 independent, mesh survives | 🔴 RCP + OTBR down, network gone |
| Router/modem restart | 🔴 ESP32 WiFi drops | 🟢 Unaffected |

**Choose Native BR if:** You want mesh survivability independent of HA, stable ESP-IDF, and mesh extension capability.

**Choose RCP if:** You prioritize simplicity, HA-native integration, and want no WiFi dependency on the ESP32.

Both approaches use the same ESP32-C6 hardware and cost ~$5. You can switch between them by reflashing firmware.

---

## 16. Resources

- [ESP-IDF OpenThread Examples](https://github.com/espressif/esp-idf/tree/master/examples/openthread)
- [ESP Thread Border Router](https://github.com/espressif/esp-thread-br)
- [OpenThread Documentation](https://openthread.io/)
- [Home Assistant Thread Integration](https://www.home-assistant.io/integrations/thread/)
- [Home Assistant Matter Integration](https://www.home-assistant.io/integrations/matter/)
- [matter.js (Node.js Matter SDK)](https://github.com/matter-js/matter.js)
- [matterjs-server Docker](https://github.com/matter-js/matterjs-server)
- [Community RCP Guide ($5 Thread BR)](https://community.home-assistant.io/t/make-your-own-thread-border-router-for-just-5/962780)
- [ESP32-C6 Datasheet](https://www.espressif.com/en/products/socs/esp32-c6)

---

## Companion Files

- `proxy.py` — otbr-proxy implementation (Serial CLI → REST API bridge)
- `README.tr.md` — Turkish version of this guide

## License

MIT — Use freely, attribution appreciated.

---

**Contributions welcome!** If you've built this with different hardware, found a fix, or have suggestions, please open an issue or PR.
