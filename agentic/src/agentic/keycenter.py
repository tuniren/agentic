"""Credential vault, isolated from embeddings and memories. No credential execution."""
import ipaddress
import json
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from cryptography.fernet import Fernet, InvalidToken

from .keycenter_crypto import KEYCENTER_ENCRYPTION_KEY
from .domain import BadInput, ServiceError

KINDS = ('ssh', 'website', 'database', 'api', 'other')
FIELDS = ('name', 'kind', 'host', 'ip', 'url', 'port', 'username', 'tags')
SECRET_FIELDS = ('password', 'token', 'privateKey', 'passphrase', 'notes')
COLUMNS = 'id, name, kind, host, ip, url, port, username, tags, revision, created_at, updated_at'


class VaultError(ServiceError):
    def __init__(self, message: str, status: int = 503):
        super().__init__(message)
        self.status = status


def entry_id(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise BadInput('Invalid credential ID') from None


def string(value, field: str, maximum: int, required: bool = False) -> str:
    if (not isinstance(value, str) or len(value) > maximum or '\0' in value or
            any(0xD800 <= ord(c) <= 0xDFFF for c in value) or (required and not value.strip())):
        raise BadInput(f'Invalid {field} (maximum {maximum} characters)')
    return value


def validate(data: dict) -> dict:
    if not isinstance(data, dict) or set(data) - set(FIELDS) - {'secrets'}:
        raise BadInput('Unknown credential fields')
    result = {field: string(data.get(field, ''), field, maximum, field == 'name')
              for field, maximum in (('name', 200), ('host', 253), ('ip', 45), ('url', 2048), ('username', 256))}
    result['kind'] = data.get('kind', 'other')
    if result['kind'] not in KINDS:
        raise BadInput('Invalid credential kind')
    port = data.get('port')
    if port is not None and (type(port) is not int or not 1 <= port <= 65535):
        raise BadInput('port must be 1..65535')
    result['port'] = port
    if result['ip']:
        try:
            ipaddress.ip_address(result['ip'])
        except ValueError:
            raise BadInput('Invalid IP address') from None
    if result['host'] and any(c.isspace() or c in '/@?#\\' for c in result['host']):
        raise BadInput('host must be a hostname or IP address')
    if result['url']:
        try:
            url = urlsplit(result['url'])
            if (url.scheme not in ('http', 'https', 'ssh', 'postgresql', 'mysql', 'redis') or
                    not url.hostname or any(c.isspace() for c in result['url'])):
                raise ValueError()
            _ = url.port
        except ValueError:
            raise BadInput('Use a valid connection URL') from None
    tags = data.get('tags', [])
    if not isinstance(tags, list) or len(tags) > 20:
        raise BadInput('tags must be an array of at most 20 labels')
    result['tags'] = list(dict.fromkeys(string(t, 'tag', 64, True).strip() for t in tags))
    secrets = data.get('secrets', {})
    if not isinstance(secrets, dict) or set(secrets) - set(SECRET_FIELDS):
        raise BadInput('Invalid secret fields')
    result['secrets'] = {key: string(value, key, 65536) for key, value in secrets.items()}
    return result


def summary(row: dict) -> dict:
    return {**{field: row[field] for field in FIELDS}, 'id': str(row['id']), 'revision': row['revision'],
            'createdAt': row['created_at'].isoformat(), 'updatedAt': row['updated_at'].isoformat()}


class Keycenter:
    def __init__(self, db):
        self.db = db
        self.cipher = Fernet(KEYCENTER_ENCRYPTION_KEY)

    def encrypt(self, identity: str, secrets: dict) -> str:
        # Bind the authenticated ciphertext to its row to detect accidental row swaps.
        return self.cipher.encrypt(json.dumps({'id': identity, 'secrets': secrets}, ensure_ascii=False).encode()).decode()

    def decrypt(self, row: dict) -> dict:
        try:
            value = json.loads(self.cipher.decrypt(row['encrypted_secret'].encode()))
            if value['id'] != str(row['id']):
                raise ValueError()
            return value['secrets']
        except (InvalidToken, ValueError, KeyError, TypeError):
            raise VaultError('Credential decryption failed; check the fixed encryption key in the source') from None

    async def search(self, query='', kind=None, tag=None, limit=20, offset=0):
        string(query, 'query', 500)
        if kind is not None and kind not in KINDS:
            raise BadInput('Invalid credential kind')
        if tag is not None:
            string(tag, 'tag', 64, True)
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 100000:
            raise BadInput('Invalid pagination')
        # Literal substring matching; secrets and notes are never searchable.
        where = """WHERE (%s = '' OR strpos(lower(concat_ws(' ', name, host, ip, url, username,
                     array_to_string(tags, ' '))), lower(%s)) > 0)
                     AND (%s::text IS NULL OR kind=%s) AND (%s::text IS NULL OR %s=ANY(tags))"""
        params = (query, query, kind, kind, tag, tag)
        async with self.db.data_connection() as conn:
            total = (await (await conn.execute('SELECT count(*) AS total FROM keycenter_entry ' + where, params)).fetchone())['total']
            rows = await (await conn.execute('SELECT ' + COLUMNS + ' FROM keycenter_entry ' + where +
                         ' ORDER BY updated_at DESC, id LIMIT %s OFFSET %s', (*params, limit, offset))).fetchall()
        return {'items': [summary(row) for row in rows], 'total': total, 'limit': limit, 'offset': offset}

    async def get(self, identity: str):
        identity = entry_id(identity)
        async with self.db.data_connection() as conn:
            row = await (await conn.execute('SELECT * FROM keycenter_entry WHERE id=%s', (identity,))).fetchone()
            if row is None:
                raise VaultError('Credential not found', 404)
            secrets = self.decrypt(row)
            return {**summary(row), 'secrets': secrets,
                    'secretFields': [key for key, value in secrets.items() if value]}

    async def upsert(self, data: dict, identity=None):
        if not isinstance(data, dict) or set(data) - set(FIELDS) - {'secrets'}:
            raise BadInput('Unknown credential fields')
        updating = identity is not None
        identity = entry_id(identity) if updating else str(uuid4())
        async with self.db.data_connection() as conn:
            if updating:
                old = await (await conn.execute('SELECT * FROM keycenter_entry WHERE id=%s FOR UPDATE', (identity,))).fetchone()
                if old is None:
                    raise VaultError('Credential not found', 404)
                data = validate({field: old[field] for field in FIELDS} | data)
                # Omitted secrets are preserved; an explicit empty string clears one field.
                data['secrets'] = self.decrypt(old) | data['secrets']
                row = await (await conn.execute('UPDATE keycenter_entry SET ' +
                    ', '.join(field + '=%s' for field in FIELDS) +
                    ", encrypted_secret=%s, revision=nextval('keycenter_revision'), updated_at=now() WHERE id=%s RETURNING " + COLUMNS,
                    (*[data[f] for f in FIELDS], self.encrypt(identity, data['secrets']), identity))).fetchone()
            else:
                data = validate(data)
                row = await (await conn.execute('INSERT INTO keycenter_entry(id, ' + ', '.join(FIELDS) +
                    ', encrypted_secret) VALUES (' + ','.join(['%s'] * 10) + ') RETURNING ' + COLUMNS,
                    (identity, *[data[f] for f in FIELDS], self.encrypt(identity, data['secrets'])))).fetchone()
        return summary(row)

    async def delete(self, identity: str):
        identity = entry_id(identity)
        async with self.db.data_connection() as conn:
            row = await (await conn.execute('DELETE FROM keycenter_entry WHERE id=%s RETURNING id',
                                           (identity,))).fetchone()
            if not row:
                raise VaultError('Credential not found', 404)
        return {'deleted': True, 'id': identity}
