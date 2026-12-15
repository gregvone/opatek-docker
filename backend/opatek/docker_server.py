"""Single-worker Linux Docker entry point for the Opa TEK application."""
import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn

from opatek.main import FRONTEND_DIST, create_app
from opatek.persistence.backup import recover_pending
from opatek.persistence import backup as backup_store
from opatek.persistence.database import Database
from opatek.persistence.ownership import DataLock
from opatek.services.ac_infinity import DockerSecretStore, Monitor


def deployment_settings():
    data_root = Path(os.environ.get('OPATEK_DATA_DIR', '/var/lib/opatek')).resolve()
    canonical = os.environ.get('OPATEK_PUBLIC_ORIGIN', '').strip().rstrip('/')
    if not canonical:
        raise RuntimeError('Set OPATEK_PUBLIC_ORIGIN to the LAN/VPN URL used by browsers.')
    parsed = urlsplit(canonical)
    if (parsed.scheme != 'http' or not parsed.hostname or parsed.username or parsed.password or
            parsed.path or parsed.query or parsed.fragment or '*' in parsed.netloc):
        raise RuntimeError('OPATEK_PUBLIC_ORIGIN must be a plain HTTP origin with no path, query, credentials, or wildcard.')
    allowed = [host.strip().lower() for host in os.environ.get('OPATEK_ALLOWED_HOSTS', '').split(',') if host.strip()]
    if not allowed or any(host == '*' or '/' in host or '@' in host for host in allowed):
        raise RuntimeError('Set OPATEK_ALLOWED_HOSTS to the exact browser hostnames or IP addresses, separated by commas.')
    if parsed.hostname.lower() not in allowed:
        raise RuntimeError('The canonical URL hostname must also appear in OPATEK_ALLOWED_HOSTS.')
    return data_root, canonical, allowed


def discard_stale_restore_uploads(data_root):
    upload_root = data_root / '.restore' / 'uploads'
    if not upload_root.exists():
        return
    backup_store.no_link(upload_root)
    if not upload_root.is_dir():
        raise RuntimeError('The restore upload path is not a directory; preserve it for inspection.')
    for path in upload_root.iterdir():
        if not re.fullmatch(r'[A-Za-z0-9_-]{32}\.zip', path.name):
            continue
        backup_store.no_link(path)
        if path.is_file():
            path.unlink()


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    data_root, canonical, allowed = deployment_settings()
    data_root.mkdir(parents=True, exist_ok=True)
    with DataLock(data_root):
        recover_pending(data_root)
        discard_stale_restore_uploads(data_root)
        database = Database(data_root)
        database.initialize()
        monitor = Monitor(database, store=DockerSecretStore(
            data_root, os.environ.get('OPATEK_AC_INFINITY_KEY_FILE', '/run/secrets/ac_infinity_key')))
        app = create_app(database=database, monitor=monitor, allowed_hosts=allowed,
                         label_origin=canonical, browser_restore=True)
        try:
            uvicorn.run(app, host='0.0.0.0', port=8085, workers=1,
                        proxy_headers=False, access_log=False, log_config=None, timeout_graceful_shutdown=15)
        finally:
            if not monitor.thread.is_alive():
                monitor.close()
            database.close()


if __name__ == '__main__':
    main()
