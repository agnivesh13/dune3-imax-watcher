FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    DATA_DIR=/data \
    TZ=Asia/Kolkata

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

COPY dune3_watcher ./dune3_watcher

RUN useradd --create-home watcher \
    && mkdir -p /data && chown watcher /data
USER watcher
VOLUME ["/data"]

# Unhealthy if no check has completed in the last 30 minutes.
HEALTHCHECK --interval=5m --timeout=10s --start-period=5m \
    CMD python -c "import time,sys; sys.exit(time.time()-int(open('/data/heartbeat').read())>1800)"

ENTRYPOINT ["python", "-m", "dune3_watcher"]
