from fastapi.testclient import TestClient
from opatek.main import create_app
from opatek.persistence.database import Database


def test_appearance_session_validation_conflict_and_restart(tmp_path):
    database = Database(tmp_path)
    database.initialize()
    try:
        app = create_app(database=database)
        with TestClient(app, base_url='http://127.0.0.1') as client:
            path = '/api/v1/preferences/appearance'
            headers = {'X-OpaTEK-Client': 'web', 'Origin': 'http://127.0.0.1'}
            assert client.get(path).status_code == 403
            assert client.get('/api/v1/session').status_code == 403
            assert client.get('/api/v1/session', headers={**headers, 'Origin': 'https://evil.example'}).status_code == 403
            assert client.get('/api/v1/session', headers={**headers, 'Sec-Fetch-Site': 'cross-site'}).status_code == 403
            session = client.get('/api/v1/session', headers=headers)
            assert session.headers['cache-control'] == 'no-store'
            assert 'HttpOnly' in session.headers['set-cookie'] and 'SameSite=strict' in session.headers['set-cookie']
            assert client.get(path, headers=headers).json() == {'sidebar_collapsed': False, 'revision': 0}
            value = {'sidebar_collapsed': True, 'revision': 0}
            assert client.put(path, json=value, headers=headers).status_code == 403
            headers['X-OpaTEK-CSRF'] = session.json()['csrf_token']
            assert client.put(path, json=value, headers={**headers, 'Origin': 'http://localhost'}).status_code == 403
            for invalid in ({**value, 'sidebar_collapsed': 'true'}, {**value, 'revision': True}, {**value, 'revision': -1}, {**value, 'extra': 1}):
                assert client.put(path, json=invalid, headers=headers).status_code == 422
            response = client.put(path, json=value, headers=headers)
            assert response.json() == {'sidebar_collapsed': True, 'revision': 1}
            assert client.put(path, json=value, headers=headers).status_code == 409
            assert database.get_setting('appearance', 'sidebar_collapsed') == (True, 1)
            assert database.summary()['record_count'] == 0
            assert "frame-ancestors 'none'" in client.get('/').headers['content-security-policy']
            old_cookie = client.cookies.get('opatek_session')
        database.close()
        database.initialize()
        with TestClient(create_app(database=database), base_url='http://127.0.0.1') as restarted:
            restarted.cookies.set('opatek_session', old_cookie, domain='127.0.0.1', path='/api/v1')
            assert restarted.get(path, headers=headers).status_code == 403
            restarted.get('/api/v1/session', headers={'X-OpaTEK-Client': 'web'})
            assert restarted.get(path, headers={'X-OpaTEK-Client': 'web'}).json() == {'sidebar_collapsed': True, 'revision': 1}
    finally:
        database.close()
