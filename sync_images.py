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

# --- Datei- und Ordnerfilter ---
# Erweiterte Liste für Bilder (inkl. iPhone HEIC/HEIF)
IMAGE_EXTENSIONS = ('.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tiff', '.webp', '.raw', '.cr2', '.nef', '.heic', '.heif')
# Video-Liste ohne .mkv (inkl. iPhone/Android Standardformate)
VIDEO_EXTENSIONS = ('.mp4', '.mov', '.avi', '.m4v', '.wmv', '.flv', '.3gp', '.hevc')

# Ordnernamen, die komplett ignoriert werden sollen (Groß-/Kleinschreibung egal)
IGNORE_FOLDERS = ('filme', 'serien')

# Logging Setup
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

def init_db():
    """Initialisiert die SQLite-Datenbank mit Erlaubnis für Multi-Threading."""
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
    """Berechnet den MD5-Hash einer Datei (in Chunks für große Dateien)."""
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
    """Sendet ein JSON-Payload an die konfigurierte WEBHOOK_URL (z.B. Home Assistant)."""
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
        logging.info(f"Webhook erfolgreich an {WEBHOOK_URL} gesendet.")
    except Exception as e:
        logging.error(f"Fehler beim Senden des Webhooks: {e}")

def process_drive(drive_path, drive_name, conn):
    """Durchsucht das Laufwerk, ignoriert bestimmte Ordner und kopiert neue Medien."""
    logging.info(f"Starte Scan für Laufwerk: {drive_name} unter {drive_path}")
    
    # Pause, damit Unraid den Mount-Vorgang vollständig abschließen kann
    time.sleep(5) 
    
    cursor = conn.cursor()
    copied_count = 0
    skipped_count = 0
    
    # Alle erlaubten Endungen kombinieren
    allowed_extensions = IMAGE_EXTENSIONS + VIDEO_EXTENSIONS

    for root, dirs, files in os.walk(drive_path):
        # Pfad-Teile prüfen, um "Filme" oder "Serien" zu ignorieren
        path_parts = [p.lower() for p in os.path.normpath(root).split(os.sep)]
        if any(ignored in path_parts for ignored in IGNORE_FOLDERS):
            logging.info(f"Überspringe ignorierten Ordnerpfad: {root}")
            # Verhindert, dass os.walk tiefer in diesen Ordner geht
            dirs[:] = [] 
            continue

        for file in files:
            if file.lower().endswith(allowed_extensions):
                full_path = os.path.join(root, file)
                
                # MD5 Hash berechnen
                file_hash = calculate_md5(full_path)
                if not file_hash:
                    continue

                # Prüfen, ob Hash bereits in DB existiert
                cursor.execute("SELECT 1 FROM processed_files WHERE md5_hash = ?", (file_hash,))
                if not cursor.fetchone():
                    # Datei ist neu -> Kopieren
                    rel_path = os.path.relpath(full_path, drive_path)
                    dest_path = os.path.join(OUTPUT_DIR, drive_name, rel_path)
                    
                    # Ordnerstruktur im Ziel erstellen
                    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
                    
                    try:
                        shutil.copy2(full_path, dest_path)
                        # In DB eintragen
                        cursor.execute("INSERT INTO processed_files (md5_hash, file_name) VALUES (?, ?)", (file_hash, file))
                        conn.commit()
                        logging.info(f"Kopiert: {rel_path} -> {dest_path}")
                        copied_count += 1
                    except Exception as e:
                        logging.error(f"Fehler beim Kopieren von {full_path}: {e}")
                else:
                    skipped_count += 1
                    
    logging.info(f"Scan für {drive_name} beendet. {copied_count} kopiert, {skipped_count} übersprungen (bereits bekannt).")
    
    # Webhook am Ende des Scans triggern
    send_webhook(drive_name, copied_count, skipped_count)

class MountHandler(FileSystemEventHandler):
    def __init__(self, conn):
        self.conn = conn

    def on_created(self, event):
        # Wenn ein neuer Ordner in WATCH_DIR erstellt wird (Unraid Mount-Verhalten)
        if event.is_directory:
            drive_name = os.path.basename(event.src_path)
            logging.info(f"Neues Laufwerk erkannt: {drive_name}")
            process_drive(event.src_path, drive_name, self.conn)

if __name__ == "__main__":
    logging.info("Starte USB-Image-Sync Service...")
    
    # DB Initialisieren
    db_conn = init_db()
    
    # Catch-up: Prüfen, ob bei Container-Start bereits Laufwerke gemountet sind
    if os.path.exists(WATCH_DIR):
        for item in os.listdir(WATCH_DIR):
            item_path = os.path.join(WATCH_DIR, item)
            if os.path.isdir(item_path):
                logging.info(f"Bereits gemountetes Laufwerk gefunden: {item}")
                process_drive(item_path, item, db_conn)

    # Watchdog starten (PollingObserver zwingend für Unraid/Docker)
    event_handler = MountHandler(db_conn)
    observer = PollingObserver()
    observer.schedule(event_handler, WATCH_DIR, recursive=False)
    observer.start()
    
    logging.info(f"Überwache {WATCH_DIR} auf neue Mounts...")
    
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        observer.stop()
    observer.join()
    db_conn.close()
