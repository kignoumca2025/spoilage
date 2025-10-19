# Anaj Quantum Worker (ThingSpeak Field 7 Updater)

Reads latest ThingSpeak fields (1..4), computes Quantum Spoilage %, writes to Field 7 every N seconds.
Flask provides /health. Runs 24x7 on Render/Railway/Replit.

## Deploy (Render)
- Build: pip install -r requirements.txt
- Start: gunicorn app:app --preload --bind 0.0.0.0:$PORT
- Env: THINGSPEAK_CHANNEL_ID, THINGSPEAK_READ_KEY (optional), THINGSPEAK_WRITE_KEY, UPDATE_INTERVAL_SECONDS (>=15)

## Local
export THINGSPEAK_CHANNEL_ID=1234567
export THINGSPEAK_WRITE_KEY=YOUR_WRITE_KEY
python app.py
