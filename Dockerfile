FROM python:3.11-slim

WORKDIR /app

RUN pip install --no-cache-dir watchdog requests

COPY sync_images.py /app/

RUN mkdir -p /watch /output /app/db

ENV WATCH_DIR="/watch"
ENV OUTPUT_DIR="/output"
ENV DB_PATH="/app/db/images.db"
ENV WEBHOOK_URL=""

CMD ["python", "sync_images.py"]
