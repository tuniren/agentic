"""Vault behavior against disposable PostgreSQL; synthetic credentials only."""
import asyncio
from dataclasses import replace
import json
from unittest.mock import AsyncMock

from cryptography.fernet import Fernet
import httpx
import pytest

from agentic.app import create_app
from agentic.config import AppConfig
from agentic.domain import BadInput
from agentic.keycenter import Keycenter, VaultError, validate
from agentic.mcp import call_tool
from agentic.services import Services
from agentic.auth import DEFAULT_PASSWORD
from agentic.identity import User


@pytest.fixture
def vault_config(config):
    return config


@pytest.fixture
def vault_services(services, vault_config):
    return Services(services.store, services.embeddings, vault_config)


def entry(**extra):
    return {'name': 'LAN GitLab', 'kind': 'website', 'url': 'https://gitlab.example.test',
            'host': 'gitlab.example.test', 'ip': '192.0.2.10', 'username': 'dev', 'port': 443,
            'tags': ['lan', 'gitlab'], 'secrets': {'password': 'synthetic-password-甲', 'notes': 'private-note-乙'}, **extra}


async def test_mcp_context_crud_encryption_preservation_and_isolation(vault_services):
    services = vault_services
    async def call(name, **args):
        return await call_tool(services, 'keycenter_' + name, args)
    created = await call('upsert', entry=entry())
    identity = created['id']
    assert 'secrets' not in created and 'password' not in json.dumps(created)
    async with services.store.db.connection() as conn:
        row = await (await conn.execute('SELECT * FROM keycenter_entry WHERE id=%s', (identity,))).fetchone()
        assert 'synthetic-password' not in row['encrypted_secret'] and 'private-note' not in row['encrypted_secret']
    assert services.keycenter.decrypt(row)['password'] == 'synthetic-password-甲'
    found = await call('search', query='GITLAB', tag='lan', kind='website')
    assert found['total'] == 1 and len(found['items']) == 1
    assert 'secrets' not in found['items'][0]
    assert (await call('search', query='synthetic-password'))['total'] == 0
    assert (await call('search', query='private-note'))['total'] == 0
    assert (await call('search', query='%'))['total'] == 0
    info = await call('get', entryId=identity)
    assert info['secrets']['password'] == 'synthetic-password-甲'
    updated = await call('upsert', entryId=identity, entry={'secrets': {'password': 'synthetic-new-password'}})
    assert updated['url'] == created['url'] and updated['username'] == created['username']
    assert (await call('get', entryId=identity))['secrets'] == {
        'password': 'synthetic-new-password', 'notes': 'private-note-乙'}
    await call('upsert', entryId=identity, entry={'secrets': {'password': ''}})
    assert (await call('get', entryId=identity))['secrets']['password'] == ''
    assert not (await services.store.list_documents(None, 20, 0))
    assert services.embeddings.calls == 0
    await call('delete', entryId=identity)
    assert (await call('search'))['total'] == 0
    with pytest.raises(VaultError) as error:
        await call('get', entryId=identity)
    assert error.value.status == 404


async def test_concurrent_partial_updates_preserve_fields_and_migration(vault_services):
    vault = vault_services.keycenter
    one = await vault.upsert(entry())
    await asyncio.gather(vault.upsert({'username': 'new-user'}, one['id']),
                         vault.upsert({'secrets': {'token': 'synthetic-added-token'}}, one['id']))
    saved = await vault.get(one['id'])
    assert saved['username'] == 'new-user'
    assert saved['secrets']['token'] == 'synthetic-added-token'
    assert saved['secrets']['password'] == 'synthetic-password-甲'
    async with vault.db.connection() as conn:
        row = await (await conn.execute('SELECT * FROM keycenter_entry WHERE id=%s', (one['id'],))).fetchone()
    wrong = Keycenter(vault.db)
    wrong.cipher = Fernet(Fernet.generate_key())
    with pytest.raises(VaultError, match='decryption failed'):
        wrong.decrypt(row)
    with pytest.raises(VaultError, match='decryption failed'):
        vault.decrypt(dict(row, id='00000000-0000-0000-0000-000000000000'))
    await vault.db.migrate()
    assert (await vault.get(one['id']))['secrets']['password'] == 'synthetic-password-甲'
    async with vault.db.connection() as conn:
        assert (await (await conn.execute("SELECT to_regclass('agentic.keycenter_audit') AS name")).fetchone())['name'] is None


@pytest.mark.parametrize('bad', [
    {'name': ''}, {'port': True}, {'port': 65536}, {'port': 0}, {'ip': 'not-an-ip'}, {'kind': 'bad'},
    {'url': 'not a url'}, {'host': 'user@host'}, {'secrets': {'unknown': 'x'}},
    {'tags': ['']}, {'tags': 'label'}, {'secrets': {'password': '\ud800'}}, {'unknown': 'x'},
])
def test_invalid_metadata_and_secret_inputs(bad):
    with pytest.raises(BadInput):
        validate(entry(**bad))


def test_fixed_key_needs_no_environment_or_external_secret():
    config = AppConfig.load({})
    assert not config.api_key
    original = Keycenter(None)
    payload = original.encrypt('fixed-entry', {'password': 'synthetic-restored-password'})
    restored = Keycenter(None)
    assert restored.decrypt({'id': 'fixed-entry', 'encrypted_secret': payload}) == {'password': 'synthetic-restored-password'}
    assert 'KEYCENTER_MASTER_KEY' not in __import__('agentic.config', fromlist=['DEFAULTS']).DEFAULTS


async def test_http_crud_no_additional_token_and_cache(vault_services, vault_config):
    app = create_app(vault_config, vault_services)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test', auth=('admin', DEFAULT_PASSWORD)) as client:
        created = await client.post('/api/keycenter/entries', json={'entry': entry()})
        assert created.status_code == 200 and created.headers['cache-control'] == 'no-store'
        identity = created.json()['id']
        response = await client.get('/api/keycenter/entries')
        assert response.status_code == 200 and 'synthetic-password' not in response.text
        assert response.headers['cache-control'] == 'no-store'
        detail = await client.get('/api/keycenter/entries/' + identity)
        assert detail.json()['secrets']['password'] == 'synthetic-password-甲'
        assert detail.headers['cache-control'] == 'no-store'
        assert (await client.post('/api/keycenter/entries', content='{')).status_code == 400
        updated = await client.put(f'/api/keycenter/entries/{identity}', json={'entry': {'username': 'new-user'}})
        assert updated.json()['host'] == created.json()['host']
        assert (await client.get('/api/keycenter/audit')).status_code == 404
        assert (await client.post(f'/api/keycenter/entries/{identity}/reveal', json={})).status_code == 404
        assert (await client.delete(f'/api/keycenter/entries/{identity}')).json()['deleted']
        assert (await client.get('/api/keycenter/entries/' + identity)).status_code == 404


async def test_http_inherits_app_auth_and_rejects_cross_origin(config, embeddings):
    services = Services(AsyncMock(), embeddings, config)
    services.auth.resolve = AsyncMock(side_effect=lambda h: User('00000000-0000-0000-0000-000000000001', 'test')
                                      if h.get('authorization') == 'Basic dGVzdDp0ZXN0' else None)
    services.keycenter.search = AsyncMock(return_value={'items': [], 'total': 0})
    app = create_app(replace(config, api_key='app-token'), services)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        assert (await client.get('/api/keycenter/entries')).status_code == 401
        response = await client.get('/api/keycenter/entries', headers={'Authorization': 'Basic dGVzdDp0ZXN0'})
        assert response.status_code == 200  # existing app auth is sufficient
        assert response.headers['cache-control'] == 'no-store'
        response = await client.post('/api/keycenter/entries', headers={'Origin': 'http://other.test'}, json={})
        assert response.status_code == 403
