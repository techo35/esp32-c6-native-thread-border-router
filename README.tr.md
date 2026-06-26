# ESP32-C6 Native Thread Border Router + Matter — Tam Kurulum Rehberi

> **Durum:** ✅ Production — 3 IKEA Matter cihazı + 1 Thread Router mesh genişletici  
> **Donanım:** ESP32-C6-DevKitC-1 + ESP32-C6 Mini (ikisi de ESP32-C6FH4, 4MB flash)  
> **Yazılım:** ESP-IDF v5.4.1 (stable), OpenThread Border Router (native, tek çip), ot_cli FTD Router  
> **Platform:** Raspberry Pi 5 + Docker (herhangi bir Linux sunucuda da çalışır)

**Bu rehber, popüler** [Make your own Thread Border Router for just $5](https://community.home-assistant.io/t/make-your-own-thread-border-router-for-just-5/962780) **rehberinden farklı bir yaklaşım sunar.** O rehber ESP32-C6'yı USB RCP (Radio Co-Processor) olarak kullanırken, bu rehber ESP32-C6'yı **bağımsız bir Border Router** olarak çalıştırır — tüm Thread zekası ESP32'nin içindedir. OTBR add-on'una gerek yoktur.

İki yaklaşımın karşılaştırması için: [Neden Native BR?](#15-neden-native-br)

---

## İçindekiler

1. [Mimari](#1-mimari)
2. [Sistem Nasıl Çalışıyor?](#2-sistem-nasıl-çalışıyor)
3. [Gerekli Donanım](#3-gerekli-donanım)
4. [Sunucu Hazırlığı](#4-sunucu-hazırlığı)
5. [ESP-IDF Kurulumu ve Firmware Derleme](#5-esp-idf-kurulumu-ve-firmware-derleme)
6. [ESP32-C6'ya Flash](#6-esp32-c6ya-flash)
7. [otbr-proxy Kurulumu](#7-otbr-proxy-kurulumu)
8. [Matter Server Kurulumu](#8-matter-server-kurulumu)
9. [Home Assistant Entegrasyonu](#9-home-assistant-entegrasyonu)
10. [Matter Cihaz Ekleme (Commissioning)](#10-matter-cihaz-ekleme-commissioning)
11. [Thread Ağı Yönetimi](#11-thread-ağı-yönetimi)
12. [Mesh Genişletici Ekleme (İkinci ESP32-C6)](#12-mesh-genişletici-ekleme-i̇kinci-esp32-c6)
13. [Sorun Giderme](#13-sorun-giderme)
14. [sdkconfig Referansı](#14-sdkconfig-referansı)
15. [Neden Native BR?](#15-neden-native-br)
16. [Kaynaklar](#16-kaynaklar)

---

## 1. Mimari

### 1.1 Sistem Diyagramı

```
┌──────────────────────────────────────────────────────────────┐
│                       Sunucu (Pi 5 / Linux)                   │
│                                                               │
│  ┌──────────────────────────────────────────────────────────┐ │
│  │  Home Assistant (Docker, host network)                    │ │
│  │  Thread Ent. → http://127.0.0.1:8081 (otbr-proxy)       │ │
│  │  Matter Ent. → ws://localhost:5580/ws (matter-server)    │ │
│  └──────────────────────────────────────────────────────────┘ │
│                                                               │
│  ┌─────────────────────┐  ┌──────────────────────────────┐   │
│  │  otbr-proxy          │  │  matter-server               │   │
│  │  (Docker, host net)  │  │  (Docker, host net)          │   │
│  │  Python + pyserial   │  │  matter.js                    │   │
│  │  Port: 8081          │  │  Port: 5580                  │   │
│  │                     │  │  WebSocket + REST            │   │
│  │  Seri ↔ REST API     │  │  Depolama: /data             │   │
│  └─────────┬───────────┘  └──────────────┬───────────────┘   │
│            │ USB                          │ Thread mesh        │
└────────────┼──────────────────────────────┼───────────────────┘
             │                              │
             │ USB-C                         │ IEEE 802.15.4
             │                              │ Kanal 17
    ┌────────┴──────────┐          ┌────────┴──────────────┐
    │   ESP32-C6        │          │   Thread Mesh Ağı      │
    │   (ot_br fw)      │          │                        │
    │                    │          │  ┌─────────────────┐   │
    │  Thread: Leader    │          │  │ Matter Cihaz 1   │   │
    │  WiFi:  Bağlı      │          │  │ Kapı Sensörü     │   │
    │  NAT64: Aktif      │          │  └─────────────────┘   │
    │  DNS64: Aktif      │          │                        │
    └────────────────────┘          │  ┌─────────────────┐   │
                                    │  │ Matter Cihaz 2   │   │
                                    │  │ Hareket Sensörü  │   │
                                    │  └─────────────────┘   │
                                    │                        │
                                    │  ┌─────────────────┐   │
                                    │  │ Matter Cihaz 3   │   │
                                    │  │ Su Kaçağı Sens.  │   │
                                    │  └─────────────────┘   │
                                    └────────────────────────┘
```

### 1.2 Veri Akışı

```
Matter Cihaz (örn. IKEA sensör)
    │
    │ Thread (802.15.4)
    │ IPv6 mesh üzerinden
    ▼
ESP32-C6 (Thread Leader + Border Router)
    │
    │ Seri CLI (USB, 115200 baud)
    ▼
otbr-proxy (Python, Docker, :8081)
    │ Seri ↔ REST API dönüşümü
    │
    ▼
Home Assistant
    │ Thread Ent. → otbr-proxy'den ağ bilgisi alır
    │ Matter Ent. → Matter Server'a bağlanır
    ▼
Matter Server (Node.js, Docker, :5580/ws)
    │ Commissioning, attribute okuma/yazma, event dinleme
    ▼
HA Dashboard → Sensör durumları, batarya seviyeleri
```

### 1.3 Neden Tek Çip Çalışıyor?

ESP32-C6 hem **Wi-Fi 6** hem de **IEEE 802.15.4** (Thread/Zigbee) radyolarına sahip tek çiptir. ESP-IDF'nin `ot_br` örneği `CONFIG_OPENTHREAD_RADIO_NATIVE=y` ile bu iki radyoyu aynı anda kullanır. Harici RCP (Radio Co-Processor) gerekmez.

**Performans Notu:** WiFi ve Thread aynı RF yolunu paylaştığı için aynı anda paket alamazlar. Düşük trafikli IoT cihazları (sensör, ampul, anahtar) için yeterlidir.

---

## 2. Sistem Nasıl Çalışıyor?

### Kritik Parça: NAT64 Route Advertisement

ESP32-C6 WiFi'ya bağlanır ve LAN'a **NAT64 prefix'i** (örn. `fdcb:efd9:3145:920d::/64`) IPv6 Router Advertisement ile duyurur. Sunucu bu route'u Ethernet arayüzü üzerinden öğrenir. Matter Server, Thread cihazlara bu NAT64 prefix üzerinden ulaşır.

```
Matter Cihaz ←→ Thread mesh (fd65:c7cb:110f:743::/64)
                        ↕ NAT64 (ESP32 içinde)
            ←→ LAN (NAT64 prefix) ←→ Sunucu Matter Server
```

**⚠️ WiFi zorunlu!** ESP32 WiFi'dan koparsa NAT64 prefix'i LAN'da kaybolur → tüm Matter sensörler offline olur. Thread mesh iç haberleşme devam eder ama dış dünyayla bağlantı kesilir.

### Container Rolleri

| Container | Görev | Zorunlu? |
|-----------|-------|----------|
| `matter-server` | Matter cihaz yönetimi (commissioning, attribute, event) | ✅ |
| `otbr-proxy` | Seri→REST API köprüsü (ESP32 yönetimi) | ✅ |
| `home-assistant` | HA + Thread/Matter entegrasyonları | ✅ |

`openthread-border-router` Docker konteynerine **GEREK YOKTUR** — Thread routing'i ESP32 kendi içinde yapar.

---

## 3. Gerekli Donanım

| Malzeme | Adet | Not |
|---------|------|-----|
| ESP32-C6-DevKitC-1 | 1 | veya ESP32-C6 Mini. USB portu olmalı |
| USB-C kablo (data!) | 1 | Sadece şarj kabloları çalışmaz |
| Raspberry Pi 5 (veya Linux sunucu) | 1 | Docker kurulu |
| Thread/Matter cihaz | - | IKEA, Eve, Nanoleaf vb. |

**Ek donanım gerekmez.** UART pin, jumper kablo, USB dongle, adaptör gerekmez.

Opsiyonel: Mesh genişletme için ikinci ESP32-C6 (bkz. bölüm 12).

---

## 4. Sunucu Hazırlığı

### 4.1 Sistem Paketleri

```bash
sudo apt-get update
sudo apt-get install -y python3-pip cmake screen avahi-daemon avahi-utils
pip3 install esptool --break-system-packages
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
```

### 4.2 Docker IPv6 Yapılandırması

Thread IPv6-only protokoldür. Docker'da IPv6 etkinleştirilmelidir:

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

Doğrulama:
```bash
docker network inspect bridge --format '{{.EnableIPv6}}'
# true yazmalı
```

### 4.3 IPv6 Forwarding

```bash
sudo sysctl -w net.ipv6.conf.all.forwarding=1
echo 'net.ipv6.conf.all.forwarding=1' | sudo tee /etc/sysctl.d/99-thread.conf
sudo sysctl --system
```

### 4.4 USB Cihazlarını Tanıma

```bash
ls -la /dev/ttyACM* /dev/ttyUSB*
# /dev/ttyACM0 = ESP32-C6 (USB Serial JTAG, ID 303a:1001 Espressif)
```

ESP32-C6 native USB kullanır, `/dev/ttyACM0` olarak görünür.

---

## 5. ESP-IDF Kurulumu ve Firmware Derleme

### 5.1 ESP-IDF Klonlama

```bash
cd ~
git clone --depth 1 --branch v5.4.1 --recursive https://github.com/espressif/esp-idf.git esp-idf
```

**Önemli:** Bu rehber **v5.4.1 (stable)** kullanır. RCP yaklaşımı beta sürüm gerektirir — native BR yaklaşımının bir avantajı.

### 5.2 Araç Kurulumu

```bash
cd ~/esp-idf
./install.sh esp32c6
```

### 5.3 Ortam Aktifleştirme

```bash
source ./export.sh
# Her yeni terminalde tekrarlanmalı
```

### 5.4 Hedef Ayarlama

```bash
cd ~/esp-idf/examples/openthread/ot_br
idf.py set-target esp32c6
```

**⚠️ KRİTİK:** `set-target` komutu `sdkconfig` dosyasını sıfırlar! Aşağıdaki değişiklikler SONRA yapılmalıdır.

### 5.5 sdkconfig Değişiklikleri

```bash
# Tek çip modu (ZORUNLU)
echo 'CONFIG_OPENTHREAD_RADIO_NATIVE=y' >> sdkconfig

# Border Router otomatik başlatma (ZORUNLU)
echo 'CONFIG_OPENTHREAD_BR_AUTO_START=y' >> sdkconfig

# USB Serial JTAG CLI
echo 'CONFIG_OPENTHREAD_CONSOLE_TYPE_USB_SERIAL_JTAG=y' >> sdkconfig
echo 'CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y' >> sdkconfig
echo 'CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG_ENABLED=y' >> sdkconfig

# WiFi WPA2 (şifreli ağ için)
echo 'CONFIG_EXAMPLE_WIFI_AUTH_WPA2_PSK=y' >> sdkconfig
echo 'CONFIG_EXAMPLE_WIFI_SSID="SENIN_WIFI_SSID"' >> sdkconfig
echo 'CONFIG_EXAMPLE_WIFI_PASSWORD="SENIN_WIFI_SIFRE"' >> sdkconfig
```

**`SENIN_WIFI_SSID` ve `SENIN_WIFI_SIFRE` yerine kendi WiFi bilgilerinizi yazın.**

### 5.6 Derleme

```bash
idf.py build
# Başarılı: "Project build complete. BUILD_SUCCESS"
```

### 5.7 sdkconfig.defaults (Tekrar Derlemeler İçin)

```bash
cat > sdkconfig.defaults << 'EOF'
CONFIG_OPENTHREAD_RADIO_NATIVE=y
CONFIG_OPENTHREAD_BR_AUTO_START=y
CONFIG_OPENTHREAD_CONSOLE_TYPE_USB_SERIAL_JTAG=y
CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y
CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG_ENABLED=y
CONFIG_EXAMPLE_WIFI_AUTH_WPA2_PSK=y
CONFIG_EXAMPLE_WIFI_SSID="SENIN_WIFI_SSID"
CONFIG_EXAMPLE_WIFI_PASSWORD="SENIN_WIFI_SIFRE"
EOF
```

---

## 6. ESP32-C6'ya Flash

### 6.1 Bağlantı Kontrolü

```bash
ls -la /dev/ttyACM*
# crw-rw---- 1 root dialout 166, 0 ... /dev/ttyACM0

udevadm info /dev/ttyACM0 | grep ID_MODEL
# E: ID_MODEL=USB_JTAG_serial_debug_unit
```

### 6.2 Flash Komutu

```bash
export PATH="$HOME/.local/bin:$PATH"
esptool --chip esp32c6 --port /dev/ttyACM0 -b 460800 \
  --before default-reset --after hard-reset write-flash \
  --flash-mode dio --flash-size 4MB --flash-freq 80m \
  0x0 build/bootloader/bootloader.bin \
  0x8000 build/partition_table/partition-table.bin \
  0x10000 build/esp_ot_br.bin
```

### 6.3 "Chip Stopped Responding" Hatası

ESP32-C6 USB Serial JTAG kullandığı için uygulama çalışırken esptool bağlanamaz. Bootloader moduna alın:

```python
python3 -c "
import serial, time
s = serial.Serial('/dev/ttyACM0', 115200)
s.dtr = False; s.rts = True; time.sleep(0.1)
s.dtr = True; s.rts = False; time.sleep(0.5); s.dtr = False
s.close(); print('Bootloader mode')
"
```

Sonra flash komutunu tekrar çalıştırın.

---

## 7. otbr-proxy Kurulumu

ESP32-C6 `ot_br` firmware'i Serial CLI sunar, ancak Home Assistant OTBR entegrasyonu REST API bekler. otbr-proxy bu ikisi arasında köprü kurar.

### 7.1 Dizin Yapısı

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

Proxy betiği ESP32 serial CLI'ye komut gönderir ve REST endpoint'leri sunar:

| Endpoint | Açıklama |
|----------|----------|
| `GET /` | Sağlık kontrolü → `{"status":"ok"}` |
| `GET /node/state` | Thread durumu (leader, router, child) |
| `GET /node/ba-id` | Extended MAC adresi |
| `GET /node/ext-address` | Extended MAC adresi |
| `GET /node/dataset/active` | Aktif Thread dataset (JSON veya TLV) |
| `GET /node/dataset/pending` | Her zaman 204 No Content |
| `PUT /node/state` | `"enable"` veya `"disable"` ile thread başlatma/durdurma |

Tam `proxy.py` kodu için bu repodaki dosyaya bakın.

### 7.5 Başlatma

```bash
cd ~/otbr-proxy
docker compose up -d --build
```

### 7.6 Test

```bash
curl http://127.0.0.1:8081/node/state
# → "leader"

curl http://127.0.0.1:8081/node/ba-id
# → sizin extended MAC

curl -H "Accept: text/plain" http://127.0.0.1:8081/node/dataset/active
# → aktif dataset TLV formatında
```

---

## 8. Matter Server Kurulumu

### 8.1 Konteyner Başlatma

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

**Not:** `eth0` yerine kendi ağ arayüzünüzü yazın. Sorun giderme için `--log-level debug` kullanabilirsiniz.

### 8.2 Doğrulama

```bash
# Konteyner durumu
docker ps --filter name=matter-server

# Port kontrolü
ss -tlnp | grep 5580

# Web arayüzü
curl -s http://localhost:5580/ | head -c 100
# HTML dönmeli

# Versiyon
docker exec matter-server cat /app/package.json | grep matter-server
# örn. "matter-server": "^1.1.2"
```

### 8.3 Web Arayüzü

Matter Server'ın kendi web arayüzü vardır: `http://<sunucu-ip>:5580/`. Buradan:
- Thread ağ topolojisi
- Bağlı cihazlar ve sinyal güçleri (RSSI)
- Node detayları ve attribute'ler
- Binding ve ACL yönetimi (v1.1.0+)

görüntülenebilir.

---

## 9. Home Assistant Entegrasyonu

### 9.1 Thread Entegrasyonu

1. HA web arayüzü → **Settings** → **Devices & Services** → **Add Integration**
2. **Thread** ara ve ekle
3. **Open Thread Border Router** ara ve ekle
4. URL olarak `http://127.0.0.1:8081` gir (otbr-proxy adresi)

### 9.2 Matter Entegrasyonu

1. HA web arayüzü → **Settings** → **Devices & Services** → **Add Integration**
2. **Matter** ara ve ekle
3. "Use the Matter Server add-on" seçeneğini **kapat**
4. WebSocket adresi olarak `ws://localhost:5580/ws` gir

### 9.3 Beklenen HA Yapılandırması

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

## 10. Matter Cihaz Ekleme (Commissioning)

### 10.1 ⭐ Kritik Adım: Thread Kimlik Bilgilerini Telefona Senkronize Etme

Matter-over-Thread cihazı eklemeden önce, telefonunuzun Thread ağ bilgilerine sahip olması **şarttır**. Bu adım olmadan commissioning çalışmaz.

1. **Home Assistant Companion App**'i telefonunuza yükleyin (iOS/Android)
2. Home Assistant sunucunuza giriş yapın (aynı WiFi ağında olun)
3. Companion App'te: **Settings** → **Companion App** → **Troubleshooting**
4. **"Sync Thread credentials"** butonuna basın

**Neden gerekli?** Matter commissioning sırasında telefon (Commissioner), Bluetooth LE üzerinden cihazla iletişim kurar ve Thread ağ bilgilerini cihaza aktarır. Telefonun bu bilgilere sahip olması gerekir.

**Alternatif:** Companion App çalışmazsa, QR kod yerine manuel commissioning kodu ile ekleme yapın. Bu durumda Thread ağ bilgileri Matter Server tarafından otomatik sağlanır.

### 10.2 Cihaz Ekleme Adımları

1. Telefonda Thread kimlik bilgilerini senkronize edin (yukarıdaki adım)
2. HA'da: **Settings** → **Devices & Services** → **Matter** → **Add Device**
3. Cihazın QR kodunu telefon kamerasıyla okutun
   - Veya manuel commissioning kodu girin
4. Telefon cihazı Bluetooth LE ile bulur
5. Telefon Thread ağ bilgilerini cihaza aktarır
6. Cihaz Thread ağına katılır ve HA'da görünür

### 10.3 Commissioning Akışı

```
Telefon (HA Companion App)          ESP32-C6 (Border Router)       Matter Cihaz
        │                                    │                        │
        │ ① Thread kimlik bilgileri          │                        │
        │    Companion App üzerinden          │                        │
        │    senkronize edilir                │                        │
        │                                    │                        │
        │ ② QR kod okutulur                  │                        │
        │────────────────────────────────────│                        │
        │                                    │                        │
        │ ③ Bluetooth LE (cihaz keşfi)       │                        │
        │───────────────────────────────────────────────────────────>│
        │                                    │                        │
        │ ④ Cihaz bilgileri (BLE)            │                        │
        │<───────────────────────────────────────────────────────────│
        │                                    │                        │
        │ ⑤ Thread ağ bilgileri (BLE)        │                        │
        │───────────────────────────────────────────────────────────>│
        │   Ağ Adı, Kanal, PAN ID,           │                        │
        │   Network Key, Mesh Prefix...       │                        │
        │                                    │                        │
        │                                    │ ⑥ Thread Join           │
        │                                    │<───────────────────────│
        │                                    │ ⑦ Child ID atanır       │
        │                                    │───────────────────────>│
        │                                    │                        │
        │ ⑧ HA → Matter Server → Cihaz       │                        │
        │    (Thread mesh üzerinden)          │                        │
        │<───────────────────────────────────────────────────────────>│
        │                                    │                        │
        │ ✅ Cihaz HA dashboard'da görünür    │                        │
```

---

## 11. Thread Ağı Yönetimi

### 11.1 Thread Ağ Durumu

Commissioning sonrası Thread ağınız aktiftir. Temel parametreler:

```
Network Name:    OpenThread-XXXX (otomatik, ext address'ten 4 hex)
Kanal:           17
PAN ID:          0x19a6 (örnek — sizinki farklı olacak)
Mesh Prefix:     fdXX:XXXX:XXXX:XXXX::/64  (Thread mesh içi)
NAT64 Prefix:    fdXX:XXXX:XXXX:XXXX::/64  (LAN'a duyurulan)
```

NAT64 prefix'i LAN'a IPv6 Router Advertisement ile duyurulur. Sunucu bu route'u Ethernet arayüzünde öğrenir.

### 11.2 CLI Komutları (Serial Üzerinden)

```bash
# Thread durumu
printf "state\r\n" > /dev/ttyACM0 && sleep 0.5 && timeout 2 head -c 200 /dev/ttyACM0

# Aktif dataset (TLV formatı)
printf "dataset active -x\r\n" > /dev/ttyACM0 && sleep 0.5 && timeout 2 head -c 500 /dev/ttyACM0

# IP adresleri
printf "ipaddr\r\n" > /dev/ttyACM0 && sleep 0.5 && timeout 2 head -c 300 /dev/ttyACM0

# Bağlı child cihazlar
printf "child table\r\n" > /dev/ttyACM0 && sleep 1 && timeout 3 head -c 500 /dev/ttyACM0

# Komşu sinyal güçleri (RSSI)
printf "neighbor table\r\n" > /dev/ttyACM0 && sleep 1 && timeout 3 head -c 500 /dev/ttyACM0

# Kanal
printf "channel\r\n" > /dev/ttyACM0 && sleep 0.5 && timeout 2 head -c 100 /dev/ttyACM0

# Ağ adı
printf "networkname\r\n" > /dev/ttyACM0 && sleep 0.5 && timeout 2 head -c 200 /dev/ttyACM0
```

### 11.3 otbr-proxy REST API

```bash
# Durum
curl http://127.0.0.1:8081/node/state
# → "leader"

# Extended Address
curl http://127.0.0.1:8081/node/ba-id

# Dataset (JSON)
curl http://127.0.0.1:8081/node/dataset/active

# Dataset (TLV text)
curl -H "Accept: text/plain" http://127.0.0.1:8081/node/dataset/active

# Sağlık kontrolü
curl http://127.0.0.1:8081/
# → {"status":"ok"}
```

### 11.4 Matter Server API

```python
import asyncio, websockets, json

async def main():
    async with websockets.connect('ws://localhost:5580/ws') as ws:
        await ws.recv()  # hello mesajı
        await ws.send(json.dumps({'message_id':'1','command':'get_nodes'}))
        resp = await ws.recv()
        data = json.loads(resp)
        for node in data.get('result', []):
            print(f"Node {node['node_id']}: {node['available']}")

asyncio.run(main())
```

---

## 12. Mesh Genişletici Ekleme (İkinci ESP32-C6)

Bu, RCP yaklaşımında **olmayan özgün bir özelliktir.** İkinci bir ESP32-C6, `ot_cli` FTD firmware ile Thread Router olarak ağa eklenebilir ve mesh kapsama alanını genişletir.

### 12.1 Donanım

| Parametre | Değer |
|-----------|-------|
| Cihaz | ESP32-C6 Mini (ESP32-C6FH4, 4MB flash) |
| Güç | Herhangi bir USB şarj cihazı (kurulum sonrası data gerekmez) |
| Konum | Kapsama genişletmesi istenen yer |

### 12.2 Firmware

```bash
cd ~/esp-idf/examples/openthread/ot_cli
idf.py set-target esp32c6
```

**sdkconfig değişiklikleri:**
```
CONFIG_OPENTHREAD_FTD=y                    # Full Thread Device (Router olabilir)
CONFIG_OPENTHREAD_CONSOLE_TYPE_USB_SERIAL_JTAG=y
CONFIG_OPENTHREAD_AUTO_START=y            # Boot'ta otomatik ağa katıl
```

Derleme ve flash (bölüm 5-6'daki gibi).

### 12.3 Ağa Katılma

1. `ot_cli` firmware'ini flash'layın
2. Seri bağlantı: `screen /dev/ttyACM0 115200`
3. Border Router'dan aktif dataset'i alın ve Router'a uygulayın:

```
> dataset active -x
# Border Router'dan TLV hex string'i kopyalayın

> dataset set active <TLV_HEX_STRING>
> dataset commit active
> ifconfig up
> thread start
> state
# Şu sırayla değişmeli: disabled → detached → child → router
```

4. NVS'ye kaydedin (reboot sonrası otomatik katılım için):

`CONFIG_OPENTHREAD_AUTO_START=y` ile cihaz her açılışta otomatik olarak ağa katılır — kurulum sonrası USB bağlantısı gerekmez. Sadece USB güç yeterlidir.

### 12.4 Doğrulama

Border Router'da:
```bash
printf "router table\r\n" > /dev/ttyACM0 && sleep 1 && timeout 3 head -c 300 /dev/ttyACM0
# Yeni Router görünmeli
```

### 12.5 Kısıtlar

- HA Thread entegrasyonunda **görünmez** (otbr-proxy sadece border router durumunu raporlar)
- Matter Server'da **görünmez** (Matter-commissioned cihaz değil, altyapı cihazı)
- CLI üzerinden veya dolaylı olarak (sensör parent değişimi) izlenebilir

---

## 13. Sorun Giderme

### 13.1 🚨 Tüm Matter Sensörler Offline — ESP32 WiFi Koptu

**Belirti:** Tüm Matter sensörler bir anda "unavailable". Matter server log'unda:
```
send ENETUNREACH <NAT64_prefix>:...:5540
```

**Sebep:** ESP32-C6 WiFi bağlantısı koptu. NAT64 prefix'i WiFi üzerinden advertise edilir — WiFi kopunca route kaybolur.

**Teşhis:**
```bash
docker exec otbr-proxy python3 -c "
import serial, time
s=serial.Serial('/dev/ttyACM0',baudrate=460800,timeout=3)
s.write(b'wifi state\n'); time.sleep(1)
print(s.read(256).decode(errors='replace'))
"
# "disconnected" → sorun bu

ip -6 route show | grep -v fe80
# NAT64 prefix'i yoksa route kaybolmuş
```

**Çözüm:**
1. ESP32 genelde kendi kendine WiFi'ya bağlanır (credentials firmware'de gömülü)
2. Bağlanmazsa: USB'den çıkarıp 10 sn bekle, geri tak
3. Hâlâ olmazsa: sunucuyu restart et (`sudo reboot`) — USB controller resetlenir, ESP32 temiz boot yapar
4. ESP32 WiFi'ya bağlanınca NAT64 prefix'i geri gelir, Matter cihazlar otomatik düzelir

**Önleme:** WiFi kopmasını izlemek için HA'da watchdog otomasyonu kurun.

### 13.2 🔌 /dev/ttyACM0 Kayboldu / USB Error -62

**Belirti:** `ls /dev/ttyACM*` boş. `dmesg`'de `usb 1-1: can't set config #1, error -62`. OTBR proxy `I/O error` veriyor.

**Sebep:** ESP32-C6 USB Serial JTAG modunda takılı kalmış. Genelde fiziksel çıkar/tak sonrası olur.

**Çözüm:** Sunucuyu restart edin (`sudo reboot`). USB controller resetlenir, ESP32 normal modda boot eder, `/dev/ttyACM0` geri gelir.

**Not:** Bu hata mevcut Matter cihazların çalışmasını ENGELLEMEZ (Thread routing WiFi üzerinden devam eder). Sadece otbr-proxy çalışmaz → yeni cihaz eklenemez.

### 13.3 Matter Cihaz Eklenemiyor / Thread Ağına Katılamıyor

**Belirti:** QR kod okutuluyor, cihaz Bluetooth ile bulunuyor, ama commissioning başarısız.

**Çözüm:** HA Companion App → Settings → Troubleshooting → **"Sync Thread credentials"** butonuna basın. Sonra tekrar deneyin.

### 13.4 Spinel Timeout / RCP Bağlantı Hatası

```
[W] P-SpinelDrive-: Wait for response timeout
```

**Sebep:** `CONFIG_OPENTHREAD_RADIO_SPINEL_UART` hâlâ aktif, `CONFIG_OPENTHREAD_RADIO_NATIVE` ile çakışıyor.

**Çözüm:** sdkconfig'te `CONFIG_OPENTHREAD_RADIO_SPINEL_UART`'ı kapatın, yeniden derleyin.

### 13.5 Thread "disabled" Durumu

**Sebep:** `CONFIG_OPENTHREAD_BR_AUTO_START` kapalı.

**Çözüm:** `CONFIG_OPENTHREAD_BR_AUTO_START=y` yapıp yeniden derleyin.

### 13.6 WiFi Bağlanmıyor

**Sebep:** `CONFIG_EXAMPLE_WIFI_AUTH_OPEN=y` (ağ şifreliyse).

**Çözüm:** `CONFIG_EXAMPLE_WIFI_AUTH_WPA2_PSK=y` yapın, SSID ve şifreyi doğru girin.

### 13.7 CLI Çalışmıyor (USB'de Yanıt Yok)

**Sebep:** `CONFIG_OPENTHREAD_CONSOLE_TYPE_UART=y` — CLI UART pinlerine yönlendirilmiş, USB değil.

**Çözüm:** `CONFIG_OPENTHREAD_CONSOLE_TYPE_USB_SERIAL_JTAG=y` yapın.

### 13.8 sdkconfig Sıfırlanması

`idf.py set-target esp32c6` sdkconfig'i sıfırlar.

**Çözüm:** `sdkconfig.defaults` dosyası oluşturun (bkz. bölüm 5.7).

---

## 14. sdkconfig Referansı

### 14.1 Zorunlu Seçenekler

```
# Tek çip modu
CONFIG_OPENTHREAD_RADIO_NATIVE=y

# Border Router otomatik başlatma
CONFIG_OPENTHREAD_BR_AUTO_START=y

# WiFi + Thread birlikte çalışma
CONFIG_ESP_COEX_SW_COEXIST_ENABLE=y
CONFIG_ESP_WIFI_ENABLED=y

# WiFi ayarları
CONFIG_EXAMPLE_CONNECT_WIFI=y
CONFIG_EXAMPLE_WIFI_SSID="SENIN_SSID"
CONFIG_EXAMPLE_WIFI_PASSWORD="SENIN_SIFRE"
CONFIG_EXAMPLE_WIFI_AUTH_WPA2_PSK=y
```

### 14.2 Önerilen Seçenekler

```
# USB Serial JTAG CLI
CONFIG_OPENTHREAD_CONSOLE_TYPE_USB_SERIAL_JTAG=y
CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y
CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG_ENABLED=y
```

### 14.3 Kapalı Olması Gerekenler

```
# UART RCP modu (tek çip modunda gerekmez)
# CONFIG_OPENTHREAD_RADIO_SPINEL_UART is not set

# UART CLI (USB CLI kullanıyoruz)
# CONFIG_OPENTHREAD_CONSOLE_TYPE_UART is not set
# CONFIG_ESP_CONSOLE_UART_DEFAULT is not set
```

---

## 15. Neden Native BR?

Bu rehber, Parhelion'ın popüler [Make your own Thread Border Router for just $5](https://community.home-assistant.io/t/make-your-own-thread-border-router-for-just-5/962780) rehberinden farklı bir mimari kullanır:

### Mimari Farkı

| Özellik | Bu Rehber (Native BR) | Topluluk Rehberi (RCP) |
|---------|----------------------|------------------------|
| **ESP32 firmware** | `ot_br` (native) | `ot_rcp` (sadece radyo) |
| **Thread zekası** | ESP32 içinde | HA sunucusunda (OTBR add-on) |
| **ESP32'de WiFi gerekli mi?** | Evet (NAT64 advertisement) | Hayır (sadece USB) |
| **ESP-IDF sürümü** | v5.4.1 (stable) | v6.0-beta1 (RCP stabilitesi için) |
| **HA OTBR add-on** | Gerekmez | Zorunlu |
| **Seri protokolü** | Text CLI → REST proxy | Spinel binary protokol |
| **Docker container** | 3 (HA + proxy + matter-server) | 2 (HA + OTBR add-on) |
| **Mesh genişletici** | ✅ Desteklenir (ikinci ESP32) | ❌ Tek RCP |

### Native BR Avantajları

- **Stable ESP-IDF** — Beta firmware yok. v5.4.1 güvenilir
- **HA'den bağımsız mesh** — HA restart olsa bile Thread mesh çalışmaya devam eder
- **Mesh genişletici** — İkinci ESP32-C6 Router olarak ağa eklenebilir
- **OTBR add-on yok** — Daha basit Docker kurulumu
- **Esnek Matter server** — Bağımsız Docker, HA restart etmeden güncellenebilir

### RCP Yaklaşımının Avantajları

- **WiFi bağımsız** — ESP32 WiFi gerektirmez, bir arıza noktası eksik
- **Native HA entegrasyonu** — OTBR add-on HA ile birinci sınıf entegrasyon
- **Daha basit commissioning** — otbr-proxy bakımı yok
- **Endüstri standardı** — Spinel resmi OpenThread RCP arayüzü

### Arıza Modu Karşılaştırması

| Arıza Modu | Native BR | RCP |
|-----------|-----------|-----|
| ESP32 WiFi kopması | 🔴 Tüm Matter offline | 🟢 Etkilenmez |
| USB bağlantı kopması | 🟡 CLI/proxy çalışmaz, mesh devam | 🔴 Tüm Thread offline |
| HA restart | 🟡 Mesh devam eder, toparlar | 🔴 OTBR restart, ağ yeniden kurulur |
| Sunucu restart | 🟡 ESP32 bağımsız, mesh devam | 🔴 RCP + OTBR durur, ağ çöker |
| Modem restart | 🔴 ESP32 WiFi kopar | 🟢 Etkilenmez |

**Native BR seçin eğer:** HA'den bağımsız mesh, stable ESP-IDF ve mesh genişletme istiyorsanız.

**RCP seçin eğer:** Basitlik, HA-native entegrasyon ve WiFi bağımsızlığı önceliğinizse.

Her iki yaklaşım da aynı ESP32-C6 donanımını kullanır (~$5). Firmware değiştirerek yaklaşımlar arasında geçiş yapabilirsiniz.

---

## 16. Kaynaklar

- [ESP-IDF OpenThread Examples](https://github.com/espressif/esp-idf/tree/master/examples/openthread)
- [ESP Thread Border Router](https://github.com/espressif/esp-thread-br)
- [OpenThread Dokümantasyonu](https://openthread.io/)
- [Home Assistant Thread Entegrasyonu](https://www.home-assistant.io/integrations/thread/)
- [Home Assistant Matter Entegrasyonu](https://www.home-assistant.io/integrations/matter/)
- [matter.js (Node.js Matter SDK)](https://github.com/matter-js/matter.js)
- [matterjs-server Docker](https://github.com/matter-js/matterjs-server)
- [Topluluk RCP Rehberi ($5 Thread BR)](https://community.home-assistant.io/t/make-your-own-thread-border-router-for-just-5/962780)
- [ESP32-C6 Datasheet](https://www.espressif.com/en/products/socs/esp32-c6)

---

## Ek Dosyalar

- `proxy.py` — otbr-proxy uygulaması (Serial CLI → REST API köprüsü)
- `README.md` — Bu rehberin İngilizce versiyonu

## Lisans

MIT — Serbestçe kullanabilirsiniz, atıf yapmanız yeterlidir.

---

**Katkılarınızı bekliyoruz!** Farklı donanımla denediniz, bir düzeltme buldunuz veya öneriniz mi var? Issue veya PR açın.
