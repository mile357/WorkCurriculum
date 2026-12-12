FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8080 \
    WC_DB_PATH=/app/data/workcurriculum.db \
    WC_PACKS_CORE_DIR=/app/packs-core \
    WC_PACKS_LOCAL_DIR=/app/packs-local

WORKDIR /app

RUN groupadd --system appgroup && useradd --system --gid appgroup --create-home appuser

COPY . /app

# Core packs ship read-only with the image (root-owned); local packs + data live on writable volumes.
RUN mv /app/packs /app/packs-core \
    && chown -R root:root /app/packs-core \
    && chmod -R a+rX,go-w /app/packs-core \
    && mkdir -p /app/data /app/packs-local \
    && chown -R appuser:appgroup /app/data /app/packs-local

VOLUME ["/app/data", "/app/packs-local"]

EXPOSE 8080

USER appuser

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3)"]

CMD ["python3", "server.py"]
