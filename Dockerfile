# Pinned Debian Bookworm slim Python 3.12 patch release.
# For air-gapped or internal registry mirrors, additionally pin by immutable digest:
#   FROM registry.internal/python:3.12.8-slim-bookworm@sha256:<digest>
FROM python:3.12.8-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8080 \
    WC_DB_PATH=/app/data/workcurriculum.db \
    WC_PACKS_CORE_DIR=/app/packs-core \
    WC_PACKS_LOCAL_DIR=/app/packs-local \
    WC_BACKUP_DIR=/app/backups \
    WC_REQUIRE_ENCRYPTION=1 \
    WC_DB_KEY_FILE=/run/secrets/wc_db_key \
    WC_BACKUP_KEY_FILE=/run/secrets/wc_backup_key \
    WC_ALLOW_PACK_SYNC=0

WORKDIR /app

# Deterministic non-root UID/GID (10001) so host-mounted 0400/0600 Docker Compose
# secret files can be chowned cleanly (`chown 10001:10001 secrets/*`).
RUN groupadd --system --gid 10001 appgroup \
    && useradd --system --uid 10001 --gid appgroup --create-home --shell /usr/sbin/nologin appuser

# Install sole third-party runtime dependency (SQLCipher AES-256 encryption at rest)
# and verify the native SQLCipher driver loads cleanly during image build.
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt \
    && python3 -c "import sqlcipher3"

COPY . /app

# Application code and core packs ship read-only (root-owned);
# only /app/data, /app/packs-local, and /app/backups are writable mount points.
RUN mv /app/packs /app/packs-core \
    && chown -R root:root /app \
    && chmod -R a+rX,go-w /app \
    && mkdir -p /app/data /app/packs-local /app/backups \
    && chown -R appuser:appgroup /app/data /app/packs-local /app/backups \
    && chmod 0700 /app/data /app/backups \
    && chmod 0750 /app/packs-local

VOLUME ["/app/data", "/app/packs-local", "/app/backups"]

EXPOSE 8080

USER appuser

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3)"]

CMD ["python3", "server.py"]
