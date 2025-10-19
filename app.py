import os
import time
import math
import threading
import requests
from flask import Flask, jsonify

CHANNEL_ID   = os.getenv("THINGSPEAK_CHANNEL_ID", "").strip()
READ_KEY     = os.getenv("THINGSPEAK_READ_KEY", "").strip()
WRITE_KEY    = os.getenv("THINGSPEAK_WRITE_KEY", "").strip()
INTERVAL_SEC = int(os.getenv("UPDATE_INTERVAL_SECONDS", "60"))

if not CHANNEL_ID or not WRITE_KEY:
    print("[WARN] Set THINGSPEAK_CHANNEL_ID and THINGSPEAK_WRITE_KEY env vars!")

USE_QISKIT = True
try:
    from qiskit import QuantumCircuit, transpile
    from qiskit_aer import Aer
except Exception as e:
    print("[INFO] Qiskit unavailable; using classical proxy.", e)
    USE_QISKIT = False

def quantum_spoilage_qiskit(temp, hum, gas, pir=0.0):
    t = float(temp) / 50.0
    h = float(hum)  / 100.0
    g = float(gas)  / 1023.0
    p = float(pir)
    risk_energy = 0.38*t + 0.50*h + 0.12*g + 0.05*p

    qc = QuantumCircuit(3)
    qc.h([0,1,2])
    qc.rx(risk_energy*3.14159, 0)
    qc.ry(risk_energy*3.14159, 1)
    qc.rz(risk_energy*3.14159, 2)
    qc.measure_all()

    backend = Aer.get_backend("aer_simulator")
    tqc = transpile(qc, backend)
    counts = backend.run(tqc, shots=1024).result().get_counts()
    spoil = 100.0 * (counts.get("111", 0) / 1024.0)
    return round(max(0.0, min(100.0, spoil)), 1)

def quantum_spoilage_proxy(temp, hum, gas, pir=0.0):
    t = float(temp); h = float(hum); g = float(gas); p = float(pir)
    val = 0.35*h + 0.20*t + 0.25*(100.0*g/1023.0) + 8.0*math.sin(0.08*t) + 10.0*p
    return round(max(0.0, min(100.0, val)), 1)

def read_latest_fields():
    params = {"results": 1}
    if READ_KEY:
        params["api_key"] = READ_KEY
    url = f"https://api.thingspeak.com/channels/{CHANNEL_ID}/feeds.json"
    r = requests.get(url, params=params, timeout=10)
    r.raise_for_status()
    feed = r.json()["feeds"][0]
    def as_float(x, default=0.0):
        try: return float(x)
        except: return default
    temp = as_float(feed.get("field1"))
    hum  = as_float(feed.get("field2"))
    gas  = as_float(feed.get("field3"))
    pir  = as_float(feed.get("field4"))
    ts   = feed.get("created_at")
    return temp, hum, gas, pir, ts

def write_field7(spoilage_pct):
    url = "https://api.thingspeak.com/update"
    r = requests.get(url, params={
        "api_key": WRITE_KEY,
        "field7": round(float(spoilage_pct), 1),
    }, timeout=10)
    return r.status_code, r.text

def run_once():
    try:
        temp, hum, gas, pir, ts = read_latest_fields()
        if USE_QISKIT:
            spoil = quantum_spoilage_qiskit(temp, hum, gas, pir)
            mode  = "qiskit"
        else:
            spoil = quantum_spoilage_proxy(temp, hum, gas, pir)
            mode  = "proxy"
        code, msg = write_field7(spoil)
        print(f"[{mode}] pushed spoilage={spoil:.1f}%  status={code} entry={msg}  src_ts={ts}")
        return True
    except Exception as e:
        print("[ERR] run_once failed:", e)
        return False

def loop_worker():
    print(f"[loop] starting, interval={INTERVAL_SEC}s")
    while True:
        run_once()
        time.sleep(max(15, INTERVAL_SEC))

app = Flask(__name__)

@app.get("/health")
def health():
    return jsonify(ok=True, qiskit=USE_QISKIT, channel=CHANNEL_ID, interval=INTERVAL_SEC), 200

worker_started = False
def ensure_worker():
    global worker_started
    if not worker_started:
        th = threading.Thread(target=loop_worker, daemon=True)
        th.start()
        worker_started = True
        print("[loop] worker started")

ensure_worker()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
