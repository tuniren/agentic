"""Account boundaries through real PostgreSQL, HTTP and MCP."""
import asyncio
from contextlib import contextmanager
from importlib.resources import files
import hashlib
import json

import httpx
import pytest

from agentic.app import create_app
from agentic.auth import DEFAULT_PASSWORD, hash_password, verify_password
from agentic.domain import MissingDocument, MissingMemory
from agentic.identity import current_user


@contextmanager
def as_user(user):
    token = current_user.set(user)
    try:
        yield
    finally:
        current_user.reset(token)


def test_password_hashes_are_salted_and_checked():
    first, second = hash_password('synthetic-password'), hash_password('synthetic-password')
    assert first != second
    assert verify_password('synthetic-password', first)
    assert not verify_password('wrong', first)
    assert not verify_password('synthetic-password', 'invalid')


async def test_session_login_logout_restart_and_explicit_credentials(services, config):
    app = create_app(config, services)
    auth = services.auth
    await auth.create_user('alice', 'synthetic-alice-password')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
        for path in ('/api/auth/me', '/api/documents', '/api/documents/stats', '/api/search',
                     '/api/keycenter/entries', '/mcp'):
            assert (await client.get(path)).status_code == 401
        assert (await client.post('/api/auth/login', json=[])).status_code == 400
        for username, password in [('admin', 'wrong'), ('unknown', 'wrong'), ('admin', 1)]:
            response = await client.post('/api/auth/login', json={'username': username, 'password': password})
            assert response.status_code == 401
        assert (await client.post('/api/auth/login', headers={'Origin': 'https://other.test'},
                                  json={'username': 'admin', 'password': DEFAULT_PASSWORD})).status_code == 403
        response = await client.post('/api/auth/login', json={'username': 'admin', 'password': DEFAULT_PASSWORD})
        assert response.status_code == 200
        assert response.json()['user']['username'] == 'admin'
        assert 'HttpOnly' in response.headers['set-cookie'] and 'SameSite=strict' in response.headers['set-cookie']
        assert response.headers['cache-control'] == 'no-store'
        assert DEFAULT_PASSWORD not in response.text and 'password_hash' not in response.text
        assert (await client.get('/api/auth/me')).json()['user']['username'] == 'admin'
        # Session lookup works in a newly-created service instance too (no process-local session key).
        from agentic.auth import Auth
        assert (await Auth(services.store.db).resolve({'cookie': 'agentic_session=' + client.cookies['agentic_session']})).username == 'admin'
        assert (await client.get('/api/auth/me', auth=('admin', 'wrong'))).status_code == 401
        assert (await client.get('/api/auth/me', headers={'Authorization': 'Bearer legacy-key'})).status_code == 401
        for authorization in ('Basic malformed', 'Basic !!!', 'Basic /w=='):
            assert (await client.get('/api/auth/me', headers={'Authorization': authorization})).status_code == 401
        response = await client.get('/api/auth/me', headers={
            'X-Agentic-Username': 'alice', 'X-Agentic-Password': 'synthetic-alice-password'})
        assert response.json()['user']['username'] == 'alice'
        assert (await client.get('/api/auth/me', headers={'X-Agentic-Username': 'alice'})).status_code == 401
        cookie = client.cookies['agentic_session']
        assert (await client.post('/api/auth/logout')).json()['loggedOut']
        assert (await client.get('/api/auth/me')).status_code == 401
        assert await auth.resolve({'cookie': 'agentic_session=' + cookie}) is None
        assert await auth.resolve({'cookie': 'agentic_session=unknown'}) is None


async def test_user_scoped_data_and_concurrent_connections(services):
    alice = await services.auth.create_user('alice', 'synthetic-alice-password')
    bob = await services.auth.create_user('bob', 'synthetic-bob-password')

    async def seed(user):
        with as_user(user):
            doc = await services.upsert_document({'source': 'shared.md', 'title': user.username,
                                                   'content': 'shared ' + user.username}, 'same')
            mem = await services.upsert_memory({'key': 'shared', 'title': user.username, 'kind': 'fact',
                'source': 'test', 'content': 'shared ' + user.username, 'expectedRevision': 0}, 'same')
            key = await services.keycenter.upsert({'name': 'shared', 'secrets': {'password': user.username}})
            return doc, mem, key

    a, b = await asyncio.gather(seed(alice), seed(bob))
    assert a[0]['documentId'] != b[0]['documentId']

    async def check(user, own, other):
        with as_user(user):
            assert (await services.store.document_stats())['total'] == 1
            assert (await services.store.document_stats())['totalChunks'] == 1
            assert (await services.list_documents(None, 20, 0))['items'][0]['title'] == user.username
            assert (await services.browse(None, '', 20, 0))['total'] == 1
            assert (await services.resolve(None, 'shared.md'))['id'] == own[0]['documentId']
            assert (await services.namespaces()) == [{'namespace': 'same', 'documents': 1, 'hasMemories': True}]
            for mode in ('keyword', 'semantic'):
                assert len((await services.search_documents(None, 'shared', mode))['hits']) == 1
                assert len((await services.search_memories(None, 'shared', mode))['hits']) == 1
            assert (await services.read_memory(None, 'shared'))['content'] == 'shared ' + user.username
            assert (await services.keycenter.search())['total'] == 1
            assert (await services.keycenter.get(own[2]['id']))['secrets']['password'] == user.username
            with pytest.raises(MissingDocument):
                await services.get_document(None, str(other[0]['documentId']))
            with pytest.raises(MissingDocument):
                await services.delete_document(None, str(other[0]['documentId']))
            from agentic.keycenter import VaultError
            for operation in (services.keycenter.get(other[2]['id']),
                              services.keycenter.upsert({'name': 'wrong'}, other[2]['id']),
                              services.keycenter.delete(other[2]['id'])):
                with pytest.raises(VaultError) as error:
                    await operation
                assert error.value.status == 404
            assert len(await services.store.rows('SELECT * FROM agentic.rag_document')) == 1
            assert len(await services.store.rows('SELECT * FROM agentic.rag_chunk')) == 1

    await asyncio.gather(*(check(user, own, other) for _ in range(3)
                           for user, own, other in ((alice, a, b), (bob, b, a))))
    with as_user(bob):
        await services.delete_memory('same', 'shared', b[1]['summary']['revision'])
        with pytest.raises(MissingMemory):
            await services.read_memory(None, 'shared')
    with as_user(alice):
        assert (await services.read_memory(None, 'shared'))['summary']['revision'] == a[1]['summary']['revision']
    with as_user(None):
        with pytest.raises(PermissionError):
            await services.store.document_stats()
    async with services.store.db.connection() as conn:
        row = await (await conn.execute("SELECT current_setting('agentic.user_id',true) AS value,current_user AS role")).fetchone()
        assert not row['value'] and row['role'] != 'agentic_data'


async def test_http_mcp_isolate_users_and_reject_owner_injection(services, config):
    await services.auth.create_user('alice', 'synthetic-alice-password')
    await services.auth.create_user('bob', 'synthetic-bob-password')
    app = create_app(config, services)
    headers = {'Accept': 'application/json, text/event-stream'}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test',
                                  headers=headers, auth=('alice', 'synthetic-alice-password')) as alice, \
               httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test',
                                  headers=headers, auth=('bob', 'synthetic-bob-password')) as bob:
        async def tool(client, name, args):
            response = await client.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                'params': {'name': name, 'arguments': args}})
            return response.json()['result']
        doc_result = await tool(alice, 'kb_upsert_document', {'source': 'alice.md', 'title': 'Alice', 'content': 'private'})
        doc = json.loads(doc_result['content'][0]['text'])
        credential = (await alice.post('/api/keycenter/entries', json={'entry': {'name': 'Alice'}})).json()
        assert (await bob.get('/api/documents/stats')).json()['total'] == 0
        assert (await bob.get('/api/documents')).json()['total'] == 0
        assert (await bob.get('/api/documents/' + doc['documentId'])).status_code == 404
        assert (await bob.get('/api/keycenter/entries/' + credential['id'])).status_code == 404
        assert (await bob.put('/api/keycenter/entries/' + credential['id'], json={'entry': {'name': 'stolen'}})).status_code == 404
        assert (await bob.delete('/api/keycenter/entries/' + credential['id'])).status_code == 404
        assert (await tool(bob, 'kb_read_document', {'documentId': doc['documentId']}))['isError']
        assert (await tool(bob, 'kb_delete_document', {'documentId': doc['documentId']}))['isError']
        assert (await tool(bob, 'keycenter_get', {'entryId': credential['id']}))['isError']
        assert (await bob.post('/api/keycenter/entries', json={'entry': {'name': 'bad', 'owner_id': 'other'}})).status_code == 400
        assert (await alice.get('/api/documents/' + doc['documentId'])).status_code == 200


async def test_legacy_migration_assigns_all_data_to_liyd_without_loss(database):
    # Rebuild only the disposable integration database as a genuine V4 installation.
    async with database.connection() as conn:
        await conn.execute('DROP SCHEMA agentic CASCADE; CREATE SCHEMA tuai; SET LOCAL search_path=tuai,public')
        await conn.execute('''CREATE TABLE agentic_schema_history(version integer PRIMARY KEY,checksum text NOT NULL,
            adopted boolean NOT NULL,installed_at timestamptz NOT NULL DEFAULT now())''')
        for version, filename in enumerate(('V1__rag.sql', 'V2__codex_memory.sql', 'V3__keycenter.sql',
                                             'V4__remove_keycenter_audit.sql'), 1):
            raw = files('agentic').joinpath('migrations', filename).read_bytes()
            await conn.execute(raw.decode().replace('${embeddingDimensions}', '3'))
            await conn.execute('INSERT INTO agentic_schema_history(version,checksum,adopted) VALUES (%s,%s,false)',
                               (version, hashlib.sha256(raw).hexdigest()))
        await conn.execute('''INSERT INTO rag_document(id,namespace,source,title,content,content_hash,embedding_model,embedding_profile)
            VALUES ('11111111-1111-1111-1111-111111111111','legacy','old.md','Old','old content','hash','test','test')''')
        await conn.execute('''INSERT INTO rag_chunk(id,document_id,ordinal,content,start_line,end_line,embedding)
            VALUES (gen_random_uuid(),'11111111-1111-1111-1111-111111111111',0,'old content',1,1,'[1,0,0]')''')
        await conn.execute('''INSERT INTO codex_memory(namespace,key,title,content,kind,source,embedding_profile,embedding)
            VALUES ('legacy','old','Old','old memory','fact','test','test','[1,0,0]')''')
        await conn.execute("INSERT INTO keycenter_entry(id,name,kind,encrypted_secret) VALUES(gen_random_uuid(),'Old','ssh','unchanged-ciphertext')")
    await database.migrate()
    from agentic.auth import Auth
    auth = Auth(database)
    admin = await auth.authenticate('admin', DEFAULT_PASSWORD)
    liyd = await auth.authenticate('liyd', DEFAULT_PASSWORD)
    assert admin and liyd and admin.id != liyd.id
    for user, expected in ((admin, 0), (liyd, 1)):
        with as_user(user):
            async with database.data_connection() as conn:
                for table in ('rag_document', 'rag_chunk', 'codex_memory', 'keycenter_entry'):
                    row = await (await conn.execute('SELECT count(*) AS total FROM agentic.' + table)).fetchone()
                    assert row['total'] == expected
    async with database.connection() as conn:
        assert (await (await conn.execute('SELECT content FROM agentic.rag_document')).fetchone())['content'] == 'old content'
        assert (await (await conn.execute('SELECT encrypted_secret FROM agentic.keycenter_entry')).fetchone())['encrypted_secret'] == 'unchanged-ciphertext'
        await conn.execute('UPDATE agentic.app_user SET password_hash=%s WHERE username=%s', (hash_password('changed'), 'liyd'))
    await database.migrate()
    assert await auth.authenticate('liyd', 'changed')
    assert await auth.authenticate('liyd', DEFAULT_PASSWORD) is None
