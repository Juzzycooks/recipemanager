# Base image pinned by digest (multi-arch index for python:3.13-alpine, Alpine 3.24);
# the tag is for readability. Dependabot bumps both.
# Build stage
FROM python:3.15-alpine@sha256:0f9552bb28711333da16915ec146f5e6bb44a7fdac9ced15dc17c2e0206346dd AS builder

WORKDIR /app

# Build deps (jpeg/zlib/webp only needed if no Pillow wheel is available)
RUN apk update && apk upgrade --no-cache \
    && apk add --no-cache gcc musl-dev libffi-dev jpeg-dev zlib-dev libwebp-dev

# requirements.lock pins every package (transitive ones too) with hashes; pip refuses anything
# that doesn't match. Regenerate it after editing requirements.txt (see README).
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes --prefix=/install -r requirements.lock

# Runtime stage
FROM python:3.15-alpine@sha256:0f9552bb28711333da16915ec146f5e6bb44a7fdac9ced15dc17c2e0206346dd

WORKDIR /app

# Upgrade all system packages and explicitly update vulnerable ones.
# su-exec: drop root after fixing volume permissions (see entrypoint.sh).
# libjpeg-turbo/zlib/libwebp: Pillow runtime libs (no-op if wheels are bundled).
RUN apk update && apk upgrade --no-cache \
    && apk add --no-cache --upgrade openssl libcrypto3 libssl3 sqlite-libs \
    && apk add --no-cache su-exec libjpeg-turbo zlib libwebp tesseract-ocr tesseract-ocr-data-eng

# The app never runs pip, and pip carries its own vendored urllib3, msgpack and
# setuptools that scanners flag, so leave it out of the shipped image.
RUN pip uninstall -y pip

COPY --from=builder /install /usr/local
COPY . .

# Compile bytecode now: at runtime the code is root-owned and the root filesystem can be read-only
RUN mkdir -p /app/data && chmod +x /app/entrypoint.sh \
    && python -m compileall -q /app

ENV DATA_DIR=/app/data
VOLUME /app/data
EXPOSE 5000

# Container reports unhealthy if the app stops responding
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:5000/login || exit 1

# Starts as root only to chown /app/data, then drops to PUID:PGID (default 99:100)
ENTRYPOINT ["/app/entrypoint.sh"]
# Worker heartbeat files go in /dev/shm (always a writable tmpfs, even with a read-only root)
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "2", "--timeout", "60", "--worker-tmp-dir", "/dev/shm", "app:create_app()"]
