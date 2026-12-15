import pytest

from opatek.docker_server import discard_stale_restore_uploads, deployment_settings
from opatek.persistence.database import StorageUnavailable
from opatek.services.ac_infinity import Connection, DockerSecretStore


def test_docker_ac_infinity_store_encrypts_and_authenticates_credentials(tmp_path):
    key = tmp_path / 'secret'
    key.write_bytes(b'a' * 32)
    store = DockerSecretStore(tmp_path / 'data', key)
    connection = Connection('private-token', 'controller', 'Fixture controller', 60)
    store.save(connection)
    ciphertext = store.path.read_bytes()
    assert b'private-token' not in ciphertext
    assert store.load() == connection

    wrong_key = tmp_path / 'wrong-secret'
    wrong_key.write_bytes(b'b' * 32)
    with pytest.raises(StorageUnavailable, match='cannot be decrypted'):
        DockerSecretStore(tmp_path / 'data', wrong_key).load()
    store.path.write_bytes(ciphertext[:-1] + bytes([ciphertext[-1] ^ 1]))
    with pytest.raises(StorageUnavailable, match='cannot be decrypted'):
        store.load()


def test_docker_startup_discards_only_generated_restore_uploads(tmp_path):
    upload = tmp_path / '.restore' / 'uploads'
    upload.mkdir(parents=True)
    stale = upload / ('A' * 32 + '.zip')
    stale.write_bytes(b'temporary upload')
    unrelated = upload / 'keep.txt'
    unrelated.write_text('keep')
    discard_stale_restore_uploads(tmp_path)
    assert not stale.exists()
    assert unrelated.read_text() == 'keep'


def test_docker_origin_settings_require_explicit_exact_hosts(monkeypatch, tmp_path):
    monkeypatch.setenv('OPATEK_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('OPATEK_PUBLIC_ORIGIN', 'http://opatek.test')
    monkeypatch.setenv('OPATEK_ALLOWED_HOSTS', 'opatek.test,192.168.1.20')
    root, origin, hosts = deployment_settings()
    assert root == (tmp_path / 'data').resolve()
    assert origin == 'http://opatek.test'
    assert hosts == ['opatek.test', '192.168.1.20']

    monkeypatch.setenv('OPATEK_ALLOWED_HOSTS', '*')
    with pytest.raises(RuntimeError, match='exact browser hostnames'):
        deployment_settings()
