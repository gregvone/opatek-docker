# Docker deployment and operations

## Configuration

| Variable | Purpose |
| --- | --- |
| `OPATEK_BIND_IP` | Host interface address published on port 8085. Use the Linux server's LAN or VPN address. |
| `OPATEK_PUBLIC_ORIGIN` | Canonical `http://host:8085` browser origin used for same-origin validation and record QR URLs. |
| `OPATEK_ALLOWED_HOSTS` | Exact accepted browser hostnames/IPs, comma-separated; no wildcard. |
| `OPATEK_AC_INFINITY_KEY_FILE` | Host path to a separate 32-byte key file mounted as a Docker secret. |
| `OPATEK_M100_URI` | CUPS destination; defaults to `smb://sunnyvale/M100`. |
| `OPATEK_M100_PPD` | Optional mounted Linux PPD path; defaults to `printer/M100.ppd`. |

The default deployment uses HTTP on the private interface. Keep the port behind LAN/VPN controls and firewall rules. The app does not trust forwarded Host or scheme headers. If a reverse proxy or HTTPS terminator is added later, configure and review its trusted-proxy boundary before exposing it.

## Storage and lifecycle

- `opatek-data` is a named local Docker volume mounted at `/var/lib/opatek`. It contains SQLite, original media, reference packages, restore staging/recovery generations, and encrypted AC Infinity configuration.
- The app runs one Uvicorn worker and holds one non-blocking Linux advisory lock for that volume. Do not add a second replica or mount this volume over NFS/SMB.
- Image rebuilds and container restarts preserve the named volume. `docker compose down` leaves volumes in place. `docker compose down -v` deletes them.
- The container filesystem is read-only except `/tmp`; request logs are disabled and app logs go to the container stream. Credentials are not written to the app's backup archive.

## Upgrading with harvest history

The application runs database migrations at startup. The harvest-history migration
preserves existing flushes, measurements, lineage links, and photo files, while
adding permanent harvest numbers and soft-delete history. Back up the current
`.opatek.zip` from **Backup & restore** before upgrading, then rebuild and restart
without removing the named volume:

```sh
docker compose up -d --build
docker compose logs --tail=100 opatek
```

Do not use `docker compose down -v` during an upgrade. A completed container can
be reopened from its status controls; if its physical container ID has already
been reused, Opa TEK detaches that ID from the reopened historical record.
Harvest edits and deletion update yield totals without rewriting lifecycle
history. Deleted harvests remain in the database as historical tombstones, and
their numbers remain reserved.

This repository currently has a CI workflow that builds the application and
printer images but no registry publishing workflow. A published image tag must
therefore be supplied by the deployment's configured registry process.

## Browser restore

The browser uploads a standard `.opatek.zip` as a bounded raw request. The archive is written with owner-only permissions under the temporary `.restore/uploads` folder. The preview runs the existing archive checks for path safety, duplicates, size and compression limits, manifest hashes, schema support, SQLite integrity/foreign keys, and original photo bytes. A 15-minute preview token binds the confirmation to the reviewed archive digest.

Confirming restore places the app into maintenance, drains in-flight mutation requests and database writes, closes the database engine, stops the AC Infinity monitor, and invokes the existing staged restore with `confirmed=True`. It then recovers the journal and reinitializes storage before returning success. Invalid/expired previews do not replace live data. If restart or power loss interrupts the swap, the existing restore journal is recovered during the next container startup. The app has no merge mode.

## AC Infinity key

Generate the key once, keep it in a protected host directory, and mount it using the Compose secret. Credentials are encrypted with AES-GCM into `/var/lib/opatek/runtime/ac-infinity.enc`; the key and ciphertext are excluded from `.opatek.zip` backups. The Windows DPAPI credential is not portable. Reconnect after restore. Replacing or losing the key prevents decryption of the saved controller connection; sign in again after mounting the original key or create a new connection with a new key.

## M100 over SMB

The separate `cups` service is not published on the host. It exposes IPP only to the app container and configures a CUPS `M100` queue using Samba's `smbspool` backend and the URI `smb://sunnyvale/M100`. The container must resolve and reach `sunnyvale`; if local NetBIOS name resolution is unavailable, use its LAN IP in the untracked `.env` file.

The printer was identified as a QuYin M100 from its Windows device driver details. The manufacturer offers a universal Linux driver download, but the correct Linux PPD/filter for this specific printer and the remote share path are not yet verified. If needed, mount the verified PPD/filter in `printer/`; do not add vendor binaries or credentials to the repository. Without a PPD the queue uses raw mode as a startup fallback, not a validated rendering path. CUPS acceptance means only that a job entered the Linux queue; share completion and physical output must still be checked. Queue disappearance is not proof of successful printing. Label raster resolution is currently fixed at 203 DPI.

To complete printer acceptance, confirm share connectivity and authentication, submit a test label, then physically check 40 × 30 mm size, upright QR readability, rotated text orientation, offsets, and the Windows-side queue result. No Windows agent is used.

## Useful commands

```sh
docker compose ps
docker compose logs --tail=100 opatek
docker compose logs --tail=100 cups
docker compose restart opatek
```

Do not use `docker compose down -v` for routine restart/update.
