import os
import shutil
import hashlib
import sqlite3
import time
import logging
import requests
from watchdog.observers.polling import PollingObserver
from watchdog.events import FileSystemEventHandler

# --- Konfiguration via Environment Variables ---
WATCH_DIR = os.environ.get("WATCH_DIR", "/watch")
OUTPUT_DIR = os.environ.get("OUTPUT_DIR", "/output")
DB_PATH = os.environ.get("DB_PATH", "/app/db/images.db")
WEBHOOK_URL = os.environ.get("WEBHOOK_URL") 
IMAGE_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tiff', '.webp', '.raw', '.cr2', '.nef')

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS processed_files (
            md5_hash TEXT PRIMARY KEY,
            file_name TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.commit()
    return conn

def calculate_md5(filepath):
    hash_md5 = hashlib.md5()
    try:
        with open(filepath, "rb") as f:
            for chunk in iter(lambda: f.read(4096), b""):
                hash_md5.update(chunk)
        return hash_md5.hexdigest()
    except Exception as e:
        logging.error(f"Fehler beim Hashing von {filepath}: {e}")
        return None

def send_webhook(drive_name, copied, skipped):
    """Sendet ein JSON-Payload an die konfigurierte WEBHOOK_URL."""
    if not WEBHOOK_URL:
        return

    payload = {
        "drive": drive_name,
        "copied": copied,
        "skipped": skipped,
        "total": copied + skipped,
        "status": "finished"
    }

    try:
        response = requests.post(WEBHOOK_URL, json=payload, timeout=10)
        response.raise_for_status()
        logging.info(f"Webhook erfolgreich an Home Assistant gesendet.")
    except Exception as e:
        logging.error(f"Fehler beim Senden des Webhooks: {e}")

def process_drive(drive_path, drive_name, conn):
    logging.info(f"Starte Scan für Laufwerk: {drive_name} unter {drive_path}")
    
    time.sleep(5)
    
    cursor = conn.cursor()
    copied_count = 0
    skipped_count = 0

    for root, _, files in os.walk(drive_path):
        for file in files:
            if file.lower().endswith(IMAGE_EXTENSIONS):
                full_path = os.path.join(root, file)
                file_hash = calculate_md5(full_path)
                if not file_hash: continue

                cursor.execute("SELECT 1 FROM processed_files WHERE md5_hash = ?", (file_hash,))
                if not cursor.fetchone():
                    rel_path = os.path.relpath(full_path, drive_path)
                    dest_path = os.path.join(OUTPUT_DIR, drive_name, rel_path)
                    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
                    
                    try:
                        shutil.copy2(full_path, dest_path)
                        cursor.execute("INSERT INTO processed_files (md5_hash, file_name) VALUES (?, ?)", (file_hash, file))
                        conn.commit()
                        copied_count += 1
                    except Exception as e:
                        logging.error(f"Fehler beim Kopieren von {full_path}: {e}")
                else:
                    skipped_count += 1
                    
    logging.info(f"Scan beendet. {copied_count} kopiert, {skipped_count} übersprungen.")
    
    # Webhook triggern
    send_webhook(drive_name, copied_count, skipped_count)

class MountHandler(FileSystemEventHandler):
    def __init__(self, conn):
        self.conn = conn
    def on_created(self, event):
        if event.is_directory:
            drive_name = os.path.basename(event.src_path)
            process_drive(event.src_path, drive_name, self.conn)

if __name__ == "__main__":
    db_conn = init_db()
    event_handler = MountHandler(db_conn)
    observer = PollingObserver()
    observer.schedule(event_handler, WATCH_DIR, recursive=False)
    observer.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        observer.stop()
    observer.join()
    db_conn.close()
