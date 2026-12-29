"""Exercise the real database copy in disposable databases."""
import importlib.util
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

spec = importlib.util.spec_from_file_location('copy_database', Path(__file__).parents[1] / 'scripts/copy_database.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_target_url_preserves_connection_options_and_rejects_invalid_names():
    assert module.target_url('jdbc:postgresql://host:5432/old?sslmode=require', 'agentic') == 'jdbc:postgresql://host:5432/agentic?sslmode=require'
    for name in ('', '../bad', 'agentic;drop', 'a' * 64):
        with pytest.raises(ValueError):
            module.target_url('postgresql://host/old', name)


def test_copy_preserves_rows_sequences_and_source_and_refuses_existing_target():
    admin_url = os.environ.get('AGENTIC_TEST_POSTGRES_ADMIN_URL')
    if not admin_url:
        pytest.skip('Disposable PostgreSQL integration database required')
    admin_url = admin_url.removeprefix('jdbc:')
    username = os.environ.get('AGENTIC_TEST_POSTGRES_USERNAME', 'postgres')
    password = os.environ['AGENTIC_TEST_POSTGRES_PASSWORD']
    parsed = urlsplit(admin_url)
    source, target = ['agentic_copy_' + uuid4().hex for _ in range(2)]
    values = dict(DB_URL=urlunsplit(parsed._replace(path='/' + source)), DB_USERNAME=username, DB_PASSWORD=password)
    with psycopg.connect(urlunsplit(parsed._replace(path='/postgres')), user=username, password=password, autocommit=True) as admin:
        admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(source)))
        try:
            with psycopg.connect(values['DB_URL'], user=username, password=password) as conn:
                conn.execute('CREATE SCHEMA tuai')
                conn.execute('CREATE TABLE tuai.copy_probe (id bigserial PRIMARY KEY, value text)')
                conn.execute("INSERT INTO tuai.copy_probe(value) VALUES ('中文 copy')")
            destination = module.copy_database(values, target)
            for url, schema in ((values['DB_URL'], 'tuai'), (destination, 'agentic')):
                with psycopg.connect(url, user=username, password=password) as conn:
                    assert conn.execute(sql.SQL('SELECT * FROM {}.copy_probe').format(sql.Identifier(schema))).fetchall() == [(1, '中文 copy')]
                    assert conn.execute(sql.SQL('SELECT last_value FROM {}.copy_probe_id_seq').format(sql.Identifier(schema))).fetchone() == (1,)
            with pytest.raises(RuntimeError, match='refusing'):
                module.copy_database(values, target)
            assert admin.execute('SELECT datallowconn FROM pg_database WHERE datname=%s', (source,)).fetchone() == (True,)
        finally:
            for name in (target, source):
                admin.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))
