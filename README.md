# Opa TEK Docker

Opa TEK is a single-user laboratory records app for a Linux home server. The Docker deployment starts with an empty database and local persistent volume. It keeps the React app, FastAPI services, SQLite/Alembic migrations, AC Infinity monitoring, and direct CUPS/Samba printing configuration. The Windows tray launcher, PyInstaller bundle, DPAPI credential store, and GDI printer client are not part of this Docker app.

## Run on a private LAN or VPN

1. Copy `.env.example` to `.env` and set `OPATEK_BIND_IP`, `OPATEK_PUBLIC_ORIGIN`, and `OPATEK_ALLOWED_HOSTS` to the Linux server's private LAN or VPN address. Use the same canonical URL in the browser. The service requires this configuration and rejects other Host values.
2. Create a separate encryption key for new AC Infinity credentials. Keep it outside Git and outside Opa TEK's data volume:

   ```sh
   mkdir -p secrets
   openssl rand -out secrets/ac-infinity.key 32
   chmod 600 secrets/ac-infinity.key
   ```

3. Build and start both services:

   ```sh
   docker compose up -d --build
   docker compose ps
   ```

4. Open `OPATEK_PUBLIC_ORIGIN` in a browser. The Docker volume starts empty. The shared app has no password, as requested; restrict the bind IP and firewall to your LAN/VPN. Do not forward port 8085 from the public Internet.

The app binds to one container port with one worker and acquires an exclusive advisory lock on the local Docker data volume. Keep the SQLite volume on local Linux storage, not a network filesystem. Compose publishes the app only on the selected `OPATEK_BIND_IP`; CUPS is private to the Compose network. `docker compose down` keeps volumes. `docker compose down -v` removes them and erases app data.

## Restore a Windows backup

Open **Settings → Data & Backups → Restore a backup**. Select the standard `.opatek.zip` file, review its creation date, schema, record/settings/file/photo counts, then use **Confirm restore**. Opa TEK validates the archive before showing the preview, rejects unsupported or unsafe archives, waits for active writes and monitoring to stop, and preserves the current Docker data in a safety copy or recovery generation. Restore replaces the current workspace; it does not merge records. Rescue archives are not accepted as normal backups.

Restored AC Infinity credentials cannot be decrypted from the Windows DPAPI file. Reconnect the controller in **Settings → Integrations**; the new Linux credential is encrypted with the mounted key. Keep that key stable. If it is lost, re-enter the AC Infinity account details.

## M100 printer

Compose configures a private CUPS queue for `smb://sunnyvale/M100` and includes Samba's `smbspool` backend. If `sunnyvale` does not resolve inside Docker, set `OPATEK_M100_URI` in `.env` to the server's LAN IP. A Linux PPD may be needed. The raw queue fallback is provisional and does not guarantee the shared Windows queue can render the submitted PDF. Review [the M100 setup notes](printer/README.md); do not call printing verified until a physical 40 × 30 mm label passes size, QR, orientation, offset, and queue-status checks.

## Development checks

- Frontend: `pnpm --dir frontend install --frozen-lockfile` then `pnpm --dir frontend build`.
- Backend: create a Python 3.11 environment, install `backend/requirements-test.lock`, then run `pytest backend/tests`.
- Linux deployment: `docker compose build` and `docker compose up -d` on a Linux host. Use isolated volumes and a test host/port for acceptance checks.

See [Docker deployment and operations](docs/DOCKER-DEPLOYMENT.md) for configuration and recovery details. This independent Docker repository was prepared from source commit `ff9e72bcd047b723c6ab65cfb93e23cd94c0cca0`; it does not contain the Windows repository history or Windows packaging code.
