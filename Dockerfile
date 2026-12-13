# HE Manager backend API image. The Vue frontend is served by the separate
# nginx service, while this image serves Web and Android API traffic. Target
# arch: x86_64 / N100. Video thumbnails use cv2/OpenCV, not ffmpeg.
FROM python:3.12-slim-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends \
        libglib2.0-0 \
        libgomp1 \
        ca-certificates \
        git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv

# Install deps first so the layer caches across code changes.
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -i https://pypi.org/simple -r requirements.txt

# Short audio/video previews require ffmpeg.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# App package only — DB and media live on mounted volumes, never in the image.
COPY backend/app ./app
COPY deploy/assistant ./deploy/assistant
COPY scripts/prepare_assistant.py ./scripts/prepare_assistant.py

# Pre-create the mount targets so first boot works even before a bind exists.
# The app derives these from cwd=/srv: .thumbnails -> /srv/.thumbnails, and
# the external cover cache as abspath(cwd/../covers) -> /covers.
RUN chmod -R a+rX /srv/app /srv/deploy /srv/scripts \
    && mkdir -p /data /srv/.thumbnails /covers /srv/external_downloads /srv/x_archive_uploads /srv/backups \
    && chown -R 1000:1000 /data /srv/.thumbnails /covers /srv/external_downloads /srv/x_archive_uploads /srv/backups

ENV HE_DATABASE_URL=sqlite:////data/library.db \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONUTF8=1

EXPOSE 8010

# Owner-only defaults protect SQLite credentials and API configuration created
# on bind mounts. --no-access-log keeps binary URL tokens out of request logs.
CMD ["sh", "-c", "umask 077; exec uvicorn app.main:app --host 0.0.0.0 --port 8010 --no-access-log"]
