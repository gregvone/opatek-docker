# Build the pinned React/TypeScript app.
FROM node:22-bookworm-slim AS frontend
WORKDIR /src/frontend
RUN corepack enable && corepack prepare pnpm@11.25.0 --activate
COPY frontend/package.json frontend/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY frontend/ ./
RUN pnpm build

# Runtime contains only Linux Python packages, static app files, migrations, and CUPS client tools.
FROM python:3.11-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/backend \
    OPATEK_DATA_DIR=/var/lib/opatek OPATEK_AC_INFINITY_KEY_FILE=/run/secrets/ac_infinity_key
RUN apt-get update && apt-get install -y --no-install-recommends cups-client ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 opatek \
    && useradd --system --uid 10001 --gid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin opatek \
    && install -d -o 10001 -g 10001 /app /var/lib/opatek
WORKDIR /app
COPY backend/requirements-runtime.lock ./requirements-runtime.lock
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements-runtime.lock
COPY --chown=10001:10001 backend/opatek ./backend/opatek
COPY --chown=10001:10001 backend/migrations ./backend/migrations
COPY --from=frontend --chown=10001:10001 /src/frontend/dist ./frontend/dist
USER 10001:10001
EXPOSE 8085
CMD ["python", "-m", "opatek.docker_server"]
