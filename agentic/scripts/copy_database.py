"""Copy the stopped application's PostgreSQL database without changing its source."""
import re
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql


def target_url(value, target):
    if not re.fullmatch(r'[a-z][a-z0-9_]{0,62}', target):
        raise ValueError('Invalid target database name')
    prefix = 'jdbc:' if value.startswith('jdbc:') else ''
    parsed = urlsplit(value.removeprefix('jdbc:'))
    if not parsed.path.strip('/'):
        raise ValueError('Source database name is missing')
    return prefix + urlunsplit(parsed._replace(path='/' + target))


def copy_database(values, target):
    original = values['DB_URL']
    destination = target_url(original, target)
    source = urlsplit(original.removeprefix('jdbc:')).path.strip('/')
    if source == target:
        return destination
    if source in ('postgres', 'template0', 'template1'):
        raise ValueError('Cannot copy a system database for this deployment')
    parsed = urlsplit(original.removeprefix('jdbc:'))
    admin_url = urlunsplit(parsed._replace(path='/postgres'))
    with psycopg.connect(admin_url, user=values['DB_USERNAME'], password=values['DB_PASSWORD'],
                         autocommit=True, connect_timeout=10) as conn:
        names = {row[0] for row in conn.execute('SELECT datname FROM pg_database WHERE datname IN (%s,%s)',
                                               (source, target)).fetchall()}
        if source not in names or target in names:
            raise RuntimeError('Expected source database only; refusing to replace an existing destination')
        conn.execute(sql.SQL('ALTER DATABASE {} ALLOW_CONNECTIONS false').format(sql.Identifier(source)))
        try:
            conn.execute('SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s', (source,))
            conn.execute(sql.SQL('CREATE DATABASE {} WITH TEMPLATE {} OWNER {}').format(
                sql.Identifier(target), sql.Identifier(source), sql.Identifier(values['DB_USERNAME'])))
        finally:
            conn.execute(sql.SQL('ALTER DATABASE {} ALLOW_CONNECTIONS true').format(sql.Identifier(source)))
    # Explicit schema migration also supports deployments with DB_MIGRATE=false.
    with psycopg.connect(destination.removeprefix('jdbc:'), user=values['DB_USERNAME'],
                         password=values['DB_PASSWORD'], connect_timeout=10) as conn:
        legacy, current = conn.execute("SELECT to_regnamespace('tuai'), to_regnamespace('agentic')").fetchone()
        if legacy and current:
            raise RuntimeError('Both legacy and current schemas exist in the copied database')
        if legacy:
            conn.execute('ALTER SCHEMA tuai RENAME TO agentic')
    return destination
