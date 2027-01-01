"""MeshCore Web-Bridge: BLE Companion Node <-> Web-Oberfläche im LAN."""
import asyncio, json, logging, socket, sqlite3, time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from bleak import BleakScanner
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from meshcore import MeshCore, EventType
from pydantic import BaseModel

BASE, PORT = Path(__file__).parent, 8080
NUS = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
log = logging.getLogger("bridge")

db = sqlite3.connect(BASE / "messages.db", check_same_thread=False)  # nur im Event-Loop benutzt
db.row_factory = sqlite3.Row
db.executescript("""
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, conv TEXT, out INT, sender TEXT,
  text TEXT, ts REAL, sender_ts INT, hops INT, snr REAL, rssi REAL, status TEXT);
CREATE TABLE IF NOT EXISTS nodes(key TEXT PRIMARY KEY, name TEXT, type INT, last_seen INT);
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
UPDATE messages SET status='unbestätigt' WHERE status IN ('sendet','wartet');
""")

if "path" not in [r[1] for r in db.execute("PRAGMA table_info(messages)")]:
    db.execute("ALTER TABLE messages ADD COLUMN path TEXT")  # ältere messages.db ergänzen

def q(sql, *args):
    with db:
        return [dict(r) for r in db.execute(sql, args)]

mc = None
wake = asyncio.Event()
refresh = asyncio.Event()
clients, channels, pending, early_acks, tasks = set(), {}, {}, set(), set()
row = q("SELECT v FROM settings WHERE k='address'")
state = {"status": "getrennt", "address": row[0]["v"] if row else None,
         "name": None, "battery_mv": None, "error": None}

def spawn(coro):
    t = asyncio.create_task(coro); tasks.add(t); t.add_done_callback(tasks.discard)

async def push(kind, data):
    for ws in list(clients):
        try:
            await asyncio.wait_for(ws.send_json({"type": kind, "data": data}), 3)
        except Exception:
            clients.discard(ws)

async def set_state(**kw):
    state.update(kw)
    await push("state", state)

# ---------- Pfade ----------
dm_log = deque(maxlen=50)  # zuletzt per Funk empfangene Direktnachrichten-Pakete

def format_path(path, hops):
    """Funkpfad als einzelne Hash-Präfixe anzeigen, z. B. '2c, a1, f4'."""
    if path is None or hops in (None, 0, 255, -1):
        return None
    try:
        if isinstance(path, str):
            raw = path.strip().replace(" ", "").replace(",", "").removeprefix("0x").lower()
        else:
            raw = bytes(path).hex()
        hops = int(hops)
        int(raw, 16)
    except (TypeError, ValueError):
        return None
    if not raw or len(raw) % 2 or hops <= 0 or len(raw) % (2 * hops):
        return None
    width = len(raw) // hops
    return ", ".join(raw[i:i + width] for i in range(0, len(raw), width))

async def on_rx_log(ev):
    if ev.payload.get("payload_type") == 2:  # TEXT_MSG
        dm_log.append((time.time(), ev.payload))

def dm_path(prefix, hops):
    """DM-Frames enthalten keinen Pfad: passendes Funkpaket über Absender, Ziel und Hop-Zahl suchen."""
    me = (mc.self_info.get("public_key", "") if mc else "")[:2]
    for item in reversed(dm_log):
        t, p = item
        head = bytes(p.get("pkt_payload", b""))[:2].hex()  # Ziel-Hash, Absender-Hash
        if time.time() - t < 60 and head == me + prefix[:2] and p.get("path_len") == hops:
            dm_log.remove(item)
            return p.get("path")

# ---------- Nachrichten und Nodes ----------
async def store(conv, out, sender, text, **kw):
    row = dict(conv=conv, out=out, sender=sender, text=text, ts=time.time(), **kw)
    with db:
        cur = db.execute(f"INSERT INTO messages({','.join(row)}) VALUES({','.join('?'*len(row))})",
                         list(row.values()))
    await push("message", q("SELECT * FROM messages WHERE id=?", cur.lastrowid)[0])
    return cur.lastrowid

async def set_status(mid, status):
    q("UPDATE messages SET status=? WHERE id=?", status, mid)
    await push("message", q("SELECT * FROM messages WHERE id=?", mid)[0])

def save_node(c, seen=None):
    key = c.get("public_key")
    if key:
        q("""INSERT INTO nodes VALUES(?,?,?,?) ON CONFLICT(key) DO UPDATE SET name=excluded.name,
          type=excluded.type, last_seen=max(last_seen,excluded.last_seen)""",
          key, c.get("adv_name") or key[:12], c.get("type", 0),
          seen or min(c.get("lastmod", 0), int(time.time())))

async def on_message(ev):
    p, text = ev.payload, ev.payload.get("text", "")
    if ev.type == EventType.CHANNEL_MSG_RECV:
        conv = f"c:{p['channel_idx']}"
        # Kanaltexte kommen als "Name: Nachricht"
        sender, sep, body = text.partition(": ")
        sender, text = (sender, body) if sep else ("Unbekannt", text)
    else:
        prefix = p["pubkey_prefix"]
        conv = f"d:{prefix}"
        found = q("SELECT name FROM nodes WHERE key LIKE ?", prefix + "%")
        sender = found[0]["name"] if found else prefix
        q("UPDATE nodes SET last_seen=? WHERE key LIKE ?", int(time.time()), prefix + "%")
    hops = p.get("path_len")
    path = p.get("path") if ev.type == EventType.CHANNEL_MSG_RECV else dm_path(p["pubkey_prefix"], hops)
    await store(conv, 0, sender, text, sender_ts=p.get("sender_timestamp"),
                hops=0 if hops in (255, -1) else hops, snr=p.get("SNR"), rssi=p.get("RSSI"),
                path=format_path(path, hops))
    log.info("Nachricht [%s] %s: %s", conv, sender, text)
    await push("nodes", None)

async def on_ack(ev):
    code = ev.payload.get("code")
    mid = pending.pop(code, None)
    if mid:
        await set_status(mid, "zugestellt")
    else:
        early_acks.add(code)

async def ack_timeout(code, seconds):
    await asyncio.sleep(seconds)
    mid = pending.pop(code, None)
    if mid:
        await set_status(mid, "kein ACK")

async def on_node(ev):
    if ev.type == EventType.NEW_CONTACT:
        save_node(ev.payload, int(time.time()))
    refresh.set()

async def on_disconnect(_):
    wake.set()

async def sync_contacts(m):
    res = await m.commands.get_contacts()
    if res.type == EventType.ERROR:
        log.warning("Kontakte nicht lesbar: %s", res.payload)
        return
    for c in res.payload.values():
        save_node(c)
    await push("nodes", None)

async def battery(m):
    res = await m.commands.get_bat()
    if res.type == EventType.ERROR:
        return False
    await set_state(battery_mv=res.payload.get("level"))
    return True

# ---------- BLE-Verbindung mit Auto-Reconnect ----------
async def session(address):
    """Eine Verbindung aufbauen und halten, bis sie abbricht oder das Ziel wechselt."""
    global mc
    await set_state(status="verbinde", error=None)
    if address.startswith("tcp:"):  # Node mit WLAN-Firmware
        host, port = address[4:].rsplit(":", 1)
        m = await asyncio.wait_for(MeshCore.create_tcp(host, int(port)), 15)
    else:
        device = await BleakScanner.find_device_by_address(address, timeout=8)
        m = await MeshCore.create_ble(address=address, device=device)
    if not m:
        raise ConnectionError("Node antwortet nicht")
    try:
        for kind, fn in ((EventType.CONTACT_MSG_RECV, on_message),
                         (EventType.CHANNEL_MSG_RECV, on_message), (EventType.ACK, on_ack),
                         (EventType.RX_LOG_DATA, on_rx_log),
                         (EventType.ADVERTISEMENT, on_node), (EventType.NEW_CONTACT, on_node),
                         (EventType.PATH_UPDATE, on_node), (EventType.DISCONNECTED, on_disconnect)):
            m.subscribe(kind, fn)
        await m.commands.set_time(int(time.time()))
        await sync_contacts(m)
        m.set_decrypt_channel_logs(True)  # liefert RSSI bei Kanalnachrichten
        channels.clear()
        for i in range(40):
            res = await m.commands.get_channel(i)
            if res.type == EventType.ERROR:
                break
            if res.payload.get("channel_name"):
                channels[i] = res.payload["channel_name"]
        mc = m
        await set_state(status="verbunden", name=m.self_info.get("name"))
        await push("channels", channels)
        log.info("Verbunden mit %s (%s)", state["name"], address)
        await m.start_auto_message_fetching()
        failures, next_bat = 0, 0
        while m.is_connected and state["address"] == address and not wake.is_set():
            if time.time() >= next_bat:
                failures = 0 if await battery(m) else failures + 1
                next_bat = time.time() + 30
                if failures >= 3:
                    raise ConnectionError("Node reagiert nicht mehr")
            if refresh.is_set():
                refresh.clear()
                await sync_contacts(m)
            try:
                await asyncio.wait_for(wake.wait(), 2)
            except asyncio.TimeoutError:
                pass
    finally:
        mc = None
        try:
            await asyncio.wait_for(m.disconnect(), 10)
        except Exception as e:
            log.debug("Trennen: %s", e)

async def ble_loop():
    delay = 2
    while True:
        wake.clear()
        address = state["address"]
        if not address:
            await wake.wait()
            continue
        try:
            await session(address)
            delay = 2
        except Exception as e:
            text = str(e) or type(e).__name__
            if not address.startswith("tcp:") and any(w in text.lower() for w in ("powered", "turned on", "radio", "not available")):
                text = "Bluetooth ist aus oder nicht verfügbar. Bitte einschalten."
            log.warning("Verbindungsfehler: %s", text)
            await set_state(error=text)
        await set_state(status="getrennt", battery_mv=None)
        if state["address"] == address:
            try:
                await asyncio.wait_for(wake.wait(), delay)
            except asyncio.TimeoutError:
                delay = min(delay * 2, 30)

# ---------- Web-API ----------
@asynccontextmanager
async def lifespan(_):
    task = asyncio.create_task(ble_loop())
    yield
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

app = FastAPI(lifespan=lifespan)

def same_origin(conn):
    origin = conn.headers.get("origin")
    return not origin or urlsplit(origin).netloc == conn.headers.get("host")

@app.middleware("http")
async def guard(request: Request, call_next):
    if request.method == "POST" and not same_origin(request):
        return JSONResponse({"detail": "Fremde Herkunft"}, 403)
    return await call_next(request)

class Connect(BaseModel):
    address: str | None = None

class Send(BaseModel):
    conv: str
    text: str

@app.get("/")
def index():
    return FileResponse(BASE / "index.html")

@app.get("/api/state")
async def get_state():
    return {"state": state, "channels": channels}

@app.get("/api/nodes")
async def nodes():
    return q("SELECT * FROM nodes ORDER BY last_seen DESC")

@app.get("/api/conversations")
async def conversations():
    return [r["conv"] for r in q("SELECT DISTINCT conv FROM messages")]

@app.get("/api/messages")
async def messages(conv: str):
    return q("SELECT * FROM (SELECT * FROM messages WHERE conv=? ORDER BY id DESC LIMIT 200) ORDER BY id", conv)

@app.get("/api/scan")
async def scan():
    try:
        found = await BleakScanner.discover(timeout=6, return_adv=True)
    except Exception as e:
        raise HTTPException(503, f"Scan fehlgeschlagen. Ist Bluetooth eingeschaltet? ({e})")
    return [{"address": d.address, "name": a.local_name or d.name or d.address, "rssi": a.rssi}
            for d, a in found.values()
            if NUS in a.service_uuids or (a.local_name or d.name or "").startswith("MeshCore")]

@app.post("/api/connect")
async def connect(body: Connect):
    state.update(address=body.address, error=None)
    q("INSERT OR REPLACE INTO settings VALUES('address',?)", body.address)
    wake.set()
    return {"ok": True}

@app.post("/api/send")
async def send(body: Send):
    m, text = mc, body.text.strip()
    kind, _, target = body.conv.partition(":")
    limit = 130 if kind == "c" else 150
    if not m:
        raise HTTPException(503, "Kein Node verbunden")
    if not text or len(text.encode()) > limit:
        raise HTTPException(400, f"Nachricht muss 1 bis {limit} Bytes lang sein")
    mid = await store(body.conv, 1, "Ich", text, status="sendet")
    try:
        if kind == "c":
            res = await m.commands.send_chan_msg(int(target), text)
        else:
            res = await m.commands.send_msg(target, text)
        if res.type == EventType.ERROR:
            raise RuntimeError(res.payload)
    except Exception as e:
        await set_status(mid, "Fehler")
        raise HTTPException(502, f"Senden fehlgeschlagen: {e}")
    if kind == "c":
        await set_status(mid, "gesendet")  # Kanäle haben kein ACK
    else:
        code = res.payload["expected_ack"].hex()
        if code in early_acks:
            early_acks.discard(code)
            await set_status(mid, "zugestellt")
        else:
            pending[code] = mid
            await set_status(mid, "wartet")
            spawn(ack_timeout(code, res.payload.get("suggested_timeout", 10000) / 1000 * 1.5 + 3))
    return {"id": mid}

@app.websocket("/ws")
async def websocket(ws: WebSocket):
    if not same_origin(ws):
        return await ws.close(1008)
    await ws.accept()
    clients.add(ws)
    try:
        await ws.send_json({"type": "state", "data": state})
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        clients.discard(ws)

def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))  # sendet nichts, wählt nur die Schnittstelle
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    log.info("Auf diesem PC:   http://localhost:%d", PORT)
    log.info("Handy/Tablet:    http://%s:%d", lan_ip(), PORT)
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")
