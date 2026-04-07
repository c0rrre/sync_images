# Nutze offizielles, schlankes Python-Image
FROM python:3.11-slim

# Arbeitsverzeichnis festlegen
WORKDIR /app

# Abhängigkeiten installieren
# watchdog ist das einzige externe Paket, das wir brauchen
RUN pip install --no-cache-dir watchdog

# Skript kopieren
COPY sync_images.py /app/

# Ordner für DB und Mounts erstellen
RUN mkdir -p /watch /output /app/db

# Umgebungsvariablen definieren
ENV WATCH_DIR="/watch"
ENV OUTPUT_DIR="/output"
ENV DB_PATH="/app/db/images.db"

# Skript ausführen
CMD ["python", "sync_images.py"]