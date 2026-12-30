"""Functional profile tests: real RLS, concurrency, source lifecycle, retries and grounded outputs."""
import asyncio
from dataclasses import replace
import json
from unittest.mock import AsyncMock

import httpx
import pytest

from agentic.domain import BadInput
from agentic.identity import User, current_user
from agentic.mcp import call_tool
from agentic.profile import ProfileConflict, origin, source_chunks
from agentic.profile_model import ProfileError, ProfileModel


def claim(**extra):
    return dict(topic='answer_language', scope='global', category='collaboration', statement='用户希望默认使用中文回答。',
                certainty='explicit', status='active', core=True, expectedRevision=0) | extra


def observation(source):
    return dict(category='collaboration', topic='answer_language', scope='global', statement='用户希望默认使用中文回答。',
                certainty='explicit', evidence=dict(id='event1', sourceId=source['id'], fingerprint=source['fingerprint'],
                  source=source['source'], origin=source['origin'], quote=source['content'], startLine=1, endLine=1,
                  quoteHash='quote1', observedDate='2026-12-29'))


class FakeModel:
    def __init__(self):
        self.fail = False
        self.before_verify = None
        self.extractions = 0

    async def extract(self, source, suppressions, manual):
        self.extractions += 1
        if self.fail:
            raise ProfileError()
        return [observation(source)]

    async def consolidate(self, category, observations, suppressions, manual):
        if not observations:
            return []
        return [dict(category=category, topic='answer_language', scope='global', statement='用户希望默认使用中文回答。',
                     certainty='explicit', status='active', core=True, evidence=[observations[0]['evidence']])]

    async def verify(self, items, suppressions, manual):
        if self.before_verify:
            await self.before_verify()
        return [] if suppressions or manual else items

    async def generate(self, *args):
        return {'ids': []}


async def memory(services, key='language', content='用户明确要求以后默认用中文回答。', revision=0):
    return await services.upsert_memory(dict(key=key, title='语言', kind='preference', content=content,
                                             source='thread:language', expectedRevision=revision), None)


async def run(profile):
    job = await profile.claim()
    assert job
    await profile.process(job)
    return await profile.state()


def test_origin_and_chunk_line_provenance():
    assert origin('a', 'thread_id: 01a20907-4b3a-7ed0-ad76-b7e035a58a19') == 'thread:01a20907-4b3a-7ed0-ad76-b7e035a58a19'
    assert origin('codex-local/host/memories_v2/rollout_summaries/a.md#hash', '') == 'rollout_summaries/a.md'
    content = 'abc\n' * 12000
    chunks = list(source_chunks(dict(content=content)))
    assert ''.join(c['content'] for c in chunks) == content
    for c in chunks:
        assert c['content'].startswith(content.splitlines(keepends=True)[c['startLine'] - 1])
        assert len(c['content']) <= 14000


async def test_model_grounding_rejects_fabricated_quote(config):
    payload = {'observations': [dict(category='preferences', topic='answer_language', scope='global',
               statement='用户偏好中文回答。', certainty='explicit', quote='这一段并未出现在任何原文里面。', observedDate=None)]}
    async def handler(request):
        body = json.loads(request.content)
        assert body['store'] is False and body['text']['format']['strict'] is True
        return httpx.Response(200, json={'status': 'completed', 'output': [dict(type='message', content=[
            dict(type='output_text', text=json.dumps(payload))])]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model = ProfileModel(client, replace(config, profile_base_url='http://model.test/v1', profile_model='test'))
        with pytest.raises(ProfileError, match='原文'):
            await model.extract(dict(id='a', content='用户明确表示以后希望默认使用中文回答。', source='s',
                                     fingerprint='f', origin='o', startLine=10), [], [])
        payload['observations'][0]['quote'] = '以后希望默认使用中文回答。'
        result = await model.extract(dict(id='a', content='用户明确表示以后希望默认使用中文回答。', source='s',
                                         fingerprint='f', origin='o', startLine=10), [], [])
        assert result[0]['evidence']['startLine'] == 10
        payload['observations'][0]['quote'] = '以后希望默认使用中文回答。'


async def test_model_rejects_invalid_json_and_does_not_expose_provider_data(config):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500, text='private-token'))) as c:
        model = ProfileModel(c, replace(config, profile_base_url='http://model.test', profile_model='test'))
        with pytest.raises(ProfileError) as exc:
            await model.generate('test', {}, '', {})
        assert 'private-token' not in str(exc.value)


async def test_model_prevents_unearned_explicit_or_observed_certainty(config):
    model = ProfileModel(None, config)
    model.generate = AsyncMock(return_value={'items': [dict(category='collaboration', topic='answer_language',
        scope='global', statement='用户可能偏好中文回答。', certainty='explicit', status='active', core=True,
        evidenceIds=['event1'])]})
    o = observation(dict(id='s', fingerprint='f', source='s', origin='one-event', content='中文'))
    o['certainty'] = 'inferred'
    result = await model.consolidate('collaboration', [o], [], [])
    assert result[0]['certainty'] == 'inferred' and result[0]['status'] == 'tentative' and not result[0]['core']


@pytest.mark.integration
async def test_manual_correction_cas_forgetting_and_relearning(services):
    p = services.profile
    saved = await call_tool(services, 'profile_upsert', claim())
    assert saved['manual'] and saved['evidence'][0]['source'] == '用户直接编辑画像'
    results = await asyncio.gather(
        p.put(claim(expectedRevision=saved['revision'], statement='用户偏好简洁中文回答。'), str(saved['id'])),
        p.put(claim(expectedRevision=saved['revision'], statement='用户偏好详细中文回答。'), str(saved['id'])),
        return_exceptions=True)
    assert sum(isinstance(r, ProfileConflict) for r in results) == 1
    row = await p.read(str(saved['id']))
    result = await p.bootstrap('回答问题')
    assert len(result['core']) == 1
    assert len(json.dumps(result, ensure_ascii=False)) <= 6000
    await p.forget(str(row['id']), row['revision'])
    assert (await p.list())['total'] == 0
    exclusion = (await p.suppressions())['items'][0]
    assert not (await p.bootstrap('回答问题'))['core']
    await p.unsuppress(str(exclusion['id']))
    assert (await p.suppressions())['items'] == []


@pytest.mark.integration
async def test_worker_source_changes_withdraw_old_claims_and_cache(services):
    p = services.profile
    p.model = model = FakeModel()
    m = await memory(services)
    assert (await run(p))['status'] == 'ready'
    row = (await p.list())['items'][0]
    assert row['status'] == 'active' and not row['manual']
    assert model.extractions == 1
    await p.enqueue()
    await run(p)
    assert model.extractions == 1
    # A source update immediately withdraws automatic claims until the new snapshot is published.
    await memory(services, content='用户希望默认使用中文，必要时使用英文。', revision=m['summary']['revision'])
    assert not (await p.bootstrap('回答问题'))['core']
    assert (await p.list())['items'][0]['evidence'] == []
    await run(p)
    assert model.extractions == 2
    m = await services.read_memory(None, 'language')
    await services.delete_memory(None, 'language', m['summary']['revision'])
    await run(p)
    row = (await p.list())['items'][0]
    assert row['status'] == 'stale' and row['evidence'] == []


@pytest.mark.integration
async def test_failed_retry_and_generation_fence(services):
    p = services.profile
    p.model = model = FakeModel()
    await memory(services)
    model.fail = True
    assert (await run(p))['status'] == 'failed'
    assert (await p.list())['total'] == 0
    model.fail = False
    await p.enqueue()
    # New generation arrives while the old model result is in flight.
    model.before_verify = lambda: p.enqueue()
    result = await run(p)
    assert result['status'] == 'pending' and result['published_generation'] == 0
    assert (await p.list())['total'] == 0
    model.before_verify = None
    assert (await run(p))['status'] == 'ready'


@pytest.mark.integration
async def test_manual_boundaries_and_suppression_survive_old_sources(services):
    p = services.profile
    p.model = FakeModel()
    await memory(services)
    await run(p)
    row = (await p.list())['items'][0]
    await p.put(claim(expectedRevision=row['revision'], statement='用户希望根据问题选择回答语言。'), str(row['id']))
    await run(p)
    assert (await p.read(str(row['id'])))['statement'] == '用户希望根据问题选择回答语言。'
    row = await p.read(str(row['id']))
    await p.forget(str(row['id']), row['revision'])
    await run(p)
    assert (await p.list())['total'] == 0
    assert (await p.rows('SELECT * FROM agentic.profile_source'))[0]['observations'] == []
    # Cache is deleted on the forget operation; regenerated observations are filtered before publication.
    assert (await p.suppressions())['items']


@pytest.mark.integration
async def test_pause_blocks_work_and_cross_user_rls(services):
    from agentic.auth import hash_password
    p = services.profile
    p.model = FakeModel()
    await p.enqueue(False)
    assert await p.claim() is None
    await p.enqueue(True)
    await run(p)
    item = await p.put(claim())
    async with services.store.db.connection() as c:
        other = await (await c.execute('INSERT INTO agentic.app_user(id,username,password_hash) VALUES(gen_random_uuid(),%s,%s) RETURNING id',
                                      ('profile-other', hash_password('test-password')))).fetchone()
    token = current_user.set(User(str(other['id']), 'profile-other'))
    try:
        assert (await p.list())['total'] == 0
        with pytest.raises(BadInput):
            await p.read(str(item['id']))
        with pytest.raises(ProfileConflict):
            await p.forget(str(item['id']), item['revision'])
        assert not (await p.suppressions())['items']
    finally:
        current_user.reset(token)


@pytest.mark.integration
async def test_queue_leases_exclude_concurrent_workers_and_reclaim_expired(services):
    p = services.profile
    first = await p.claim()
    assert first and await p.claim() is None
    async with p.db.connection() as conn:
        await conn.execute("UPDATE agentic.profile_state SET lease_until=now()-interval '1 second'")
    second = await p.claim()
    assert second and second['lease'] != first['lease']
    p.model = FakeModel()
    await p.process(first)
    assert (await p.state())['status'] == 'running'
    await p.process(second)
    assert (await p.state())['status'] == 'ready'


@pytest.mark.integration
async def test_profile_http_mcp_endpoints_and_validation(client, services):
    assert (await client.get('/api/profile/state')).status_code == 200
    assert (await client.post('/api/profile/items', json=claim())).status_code == 200
    rows = (await client.get('/api/profile/items')).json()['items']
    assert len(rows) == 1
    item = rows[0]
    assert (await client.put('/api/profile/items/' + item['id'], json=claim())).status_code == 409
    for payload in ({}, {'task': ''}, {'task': 'test', 'maxChars': True}):
        assert (await client.post('/api/profile/context', json=payload)).status_code == 400
    assert (await client.post('/api/profile/distill', json={'enabled': 'yes'})).status_code == 400
    assert (await client.get('/api/profile/items?category=unknown')).status_code == 400
    assert (await client.get('/api/profile/state', auth=None, headers={'Authorization': ''})).status_code == 401
    response = await client.post('/mcp', json=dict(jsonrpc='2.0', id=1, method='tools/call',
        params=dict(name='context_bootstrap', arguments={'task': '回答问题'})))
    assert response.json()['result']['isError'] is False
    assert 'no-store' in response.headers['cache-control']


@pytest.mark.integration
async def test_document_trigger_preserves_exact_source_generation(services):
    p = services.profile
    p.model = FakeModel()
    args = dict(source='summary.md', title='总结', content='用户明确表示希望默认使用中文回答。',
                metadata={'profileSource': True})
    saved = await services.upsert_document(args, None)
    await run(p)
    assert (await p.list())['items'][0]['status'] == 'active'
    before = (await p.state())['generation']
    unchanged = await services.upsert_document(args, None)
    assert unchanged['unchanged']
    assert (await p.state())['generation'] == before
    await services.upsert_document(dict(args, content='用户表示现阶段只希望使用英文回答。'), None)
    assert (await p.state())['generation'] > before
    assert not (await p.bootstrap('回答问题'))['core']
    assert not (await p.list())['items'][0]['evidence']
    await services.delete_document(None, str(saved['documentId']))
    assert await p.sources() == []


@pytest.mark.integration
async def test_context_scopes_relevance_failure_and_budget(services):
    p = services.profile
    await p.put(claim())
    await p.put(claim(topic='project_style', scope='project:alpha', core=False))
    await p.put(claim(topic='project_style', scope='project:beta', core=False))
    await p.put(claim(topic='situation', scope='context:代码评审', core=False))
    calls = []
    class Ranker:
        async def generate(self, name, schema, instruction, data):
            calls.extend(data['items'])
            return {'ids': [r['id'] for r in data['items'] if r['scope']=='project:alpha']}
    p.model = Ranker()
    result = await p.bootstrap('修改 alpha 项目', 'alpha', 1000)
    assert len(json.dumps(result, ensure_ascii=False)) <= 1000
    assert not any(r['scope']=='project:beta' for r in calls)
    assert result['freshness']['pending'] is True
    class Failure:
        async def generate(self, *args):
            raise ProfileError()
    p.model = Failure()
    result = await p.bootstrap('修改 alpha 项目', 'alpha')
    assert result['warning'] and result['core'] and result['relevant']==[]
