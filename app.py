import os
import time
import math
import threading
import requests
from datetime import datetime, timezone
from flask import Flask, jsonify

# -----------------------------
# Environment / configuration
# -----------------------------
CHANNEL_ID   = os.getenv("THINGSPEAK_CHANNEL_ID", "").strip()
READ_KEY     = os.getenv("THINGSPEAK_READ_KEY", "").strip()      # "" if public
WRITE_KEY    = os.getenv("THINGSPEAK_WRITE_KEY", "").strip()     # REQUIRED
INTERVAL_SEC = int(os.getenv("UPDATE_INTERVAL_SECONDS", "120"))  # >=15s; 120 is safe
RUN_MODE     = os.getenv("RUN_MODE", "web").lower()              # "web" or "worker"

if not CHANNEL_ID or not WRITE_KEY:
    print("[WARN] Set THINGSPEAK_CHANNEL_ID and THINGSPEAK_WRITE_KEY env vars!")

# -----------------------------
# Optional: Qiskit backend
# -----------------------------
USE_QISKIT = True
try:
    from qiskit import QuantumCircuit, transpile
    from qiskit_aer import Aer
except Exception as e:
    print("[INFO] Qiskit unavailable; using classical proxy.", e)
    USE_QISKIT = False

# -----------------------------
# Quantum / proxy calculators
# -----------------------------
def quantum_spoilage_qiskit(temp, hum, gas, pir=0.0):
    """Toy quantum sampler: encode 'risk_energy' in rotations and sample |111>."""
    t = float(temp) / 50.0
    h = float(hum)  / 100.0
    g = float(gas)  / 1023.0
    p = float(pir)
    risk_energy = 0.38*t + 0.50*h + 0.12*g + 0.05*p   # tune as you like

    qc = QuantumCircuit(3)
    qc.h([0, 1, 2])
    qc.rx(risk_energy * 3.14159, 0)
    qc.ry(risk_energy * 3.14159, 1)
    qc.rz(risk_energy * 3.14159, 2)
    qc.measure_all()

    backend = Aer.get_backend("aer_simulator")
    tqc = transpile(qc, backend)
    counts = backend.run(tqc, shots=1024).result().get_counts()
    spoil = 100.0 * (counts.get("111", 0) / 1024.0)
    return round(max(0.0, min(100.0, spoil)), 1)

def quantum_spoilage_proxy(temp, hum, gas, pir=0.0):
    """Fast classical proxy (works even if Qiskit is missing)."""
    t = float(temp); h = float(hum); g = float(gas); p = float(pir)
    val = 0.35*h + 0.20*t + 0.25*(100.0*g/1023.0) + 8.0*math.sin(0.08*t) + 10.0*p
    return round(max(0.0, min(100.0, val)), 1)

# -----------------------------
# ThingSpeak I/O
# -----------------------------
def read_latest_fields():
    """Return latest (temp, hum, gas, pir, created_at)."""
    params = {"results": 1}
    if READ_KEY:
        params["api_key"] = READ_KEY
    url = f"https://api.thingspeak.com/channels/{CHANNEL_ID}/feeds.json"
    r = requests.get(url, params=params, timeout=10)
    r.raise_for_status()
    feed = r.json()["feeds"][0]
    def as_float(x, default=0.0):
        try:
            return float(x)
        except:
            return default
    temp = as_float(feed.get("field1"))
    hum  = as_float(feed.get("field2"))
    gas  = as_float(feed.get("field3"))
    pir  = as_float(feed.get("field4"))
    ts   = feed.get("created_at")  # RFC3339, e.g. "2025-10-20T11:16:39Z"
    return temp, hum, gas, pir, ts

def _parse_ts(ts_str):
    return datetime.strptime(ts_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)

def _age_seconds(ts_str):
    try:
        return max(0.0, (datetime.now(timezone.utc) - _parse_ts(ts_str)).total_seconds())
    except Exception:
        # if parse fails, assume old enough
        return 9999.0

def write_field7_with_backoff(spoilage_pct, last_feed_ts, max_retries=4):
    """
    Respect ThingSpeak ~15s channel limit:
    1) Wait until >=16s since last update (any field).
    2) Try to write. If body == '0', backoff & retry with jitter.
    """
    # Step 1: align with channel cadence
    age = _age_seconds(last_feed_ts)
    wait = 16.0 - age
    if wait > 0:
        time.sleep(wait)

    url = "https://api.thingspeak.com/update"
    params = {"api_key": WRITE_KEY, "field7": round(float(spoilage_pct), 1)}

    for attempt in range(1, max_retries + 1):
        r = requests.get(url, params=params, timeout=10)
        body = (r.text or "").strip()
        if r.status_code == 200 and body.isdigit() and int(body) > 0:
            return True, int(body)
        # backoff: 6, 10, 14, 18 seconds (+ tiny jitter)
        time.sleep(6 + 4 * attempt + (attempt % 3))

    return False, 0

# -----------------------------
# Main loop
# -----------------------------
def run_once():
    try:
        temp, hum, gas, pir, ts = read_latest_fields()
        if USE_QISKIT:
            spoil = quantum_spoilage_qiskit(temp, hum, gas, pir)
            mode  = "qiskit"
        else:
            spoil = quantum_spoilage_proxy(temp, hum, gas, pir)
            mode  = "proxy"

        ok, entry_id = write_field7_with_backoff(spoil, ts)
        if ok:
            print(f"[{mode}] pushed spoilage={spoil:.1f}%  entry={entry_id}  src_ts={ts}")
        else:
            print(f"[{mode}] write throttled; will retry next loop  spoilage={spoil:.1f}%  src_ts={ts}")
        return ok
    except Exception as e:
        print("[ERR] run_once failed:", e)
        return False

def loop_worker():
    print(f"[loop] starting, interval={INTERVAL_SEC}s  run_mode={RUN_MODE}")
    while True:
        run_once()
        time.sleep(max(15, INTERVAL_SEC))

# -----------------------------
# Web app (health) + bootstrap
# -----------------------------
app = Flask(__name__)

@app.get("/health")
def health():
    return jsonify(ok=True, qiskit=USE_QISKIT, channel=CHANNEL_ID, interval=INTERVAL_SEC, mode=RUN_MODE), 200

def start_background_thread():
    th = threading.Thread(target=loop_worker, daemon=True)
    th.start()
    print("[loop] worker started")

# If running as web service, start the background thread now.
if RUN_MODE == "web":
    start_background_thread()

if __name__ == "__main__":
    if RUN_MODE == "worker":
        # Background worker: no HTTP server, just loop forever
        loop_worker()
    else:
        # Web mode: expose /health and run background thread
        app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
