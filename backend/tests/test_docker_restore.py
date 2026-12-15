from opatek.main import create_app
from opatek.persistence.backup import create_backup
from opatek.persistence.database import Database
from fastapi.testclient import TestClient


def test_browser_restore_previews_and_replaces_workspace(tmp_path):
    source = Database(tmp_path / 'source')
    source.initialize()
    source.set_setting('appearance', 'sidebar_collapsed', True, 0)
    archive = tmp_path / 'source.opatek.zip'
    create_backup(source.root, archive)
    source.close()

    live = Database(tmp_path / 'live')
    live.initialize()
    live.set_setting('appearance', 'sidebar_collapsed', False, 0)
    app = create_app(database=live, allowed_hosts=['opatek.test'],
                     label_origin='http://opatek.test', browser_restore=True)
    try:
        with TestClient(app, base_url='http://opatek.test') as client:
            headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://opatek.test'}
            headers['X-OpaTEK-CSRF'] = client.get('/api/v1/session', headers=headers).json()['csrf_token']
            preview = client.post('/api/v1/backup/preview', content=archive.read_bytes(), headers=headers)
            assert preview.status_code == 200, preview.text
            contents = preview.json()
            assert contents['record_count'] == 0 and contents['setting_count'] >= 1
            restored = client.post('/api/v1/backup/restore', headers=headers, json={
                'preview_id': contents['preview_id'], 'sha256': contents['sha256'],
            })
            assert restored.status_code == 200, restored.text
            assert restored.json()['restored'] is True
            assert live.get_setting('appearance', 'sidebar_collapsed') == (True, 1)
            assert list((live.root / '.restore').glob('*/old'))
    finally:
        live.close()


def test_invalid_browser_restore_upload_does_not_change_workspace(tmp_path):
    live = Database(tmp_path / 'live')
    live.initialize()
    live.set_setting('appearance', 'sidebar_collapsed', False, 0)
    app = create_app(database=live, allowed_hosts=['opatek.test'], browser_restore=True)
    try:
        with TestClient(app, base_url='http://opatek.test') as client:
            headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://opatek.test'}
            headers['X-OpaTEK-CSRF'] = client.get('/api/v1/session', headers=headers).json()['csrf_token']
            response = client.post('/api/v1/backup/preview', content=b'not an Opa TEK backup', headers=headers)
            assert response.status_code == 422
            assert live.get_setting('appearance', 'sidebar_collapsed') == (False, 1)
    finally:
        live.close()
