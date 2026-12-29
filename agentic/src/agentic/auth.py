"""Account authentication and persistent browser sessions."""
import asyncio
import base64
import hashlib
import hmac
from http.cookies import SimpleCookie, CookieError
import secrets
from uuid import uuid4

from .identity import User

DEFAULT_PASSWORD = 'Admin@9527'
COOKIE = 'agentic_session'
SESSION_SECONDS = 30 * 24 * 60 * 60
ITERATIONS = 600_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), ITERATIONS).hex()
    return f'pbkdf2_sha256${ITERATIONS}${salt}${digest}'


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split('$')
        if algorithm != 'pbkdf2_sha256' or not 1 <= int(iterations) <= 2_000_000:
            return False
        actual = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), int(iterations)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def credentials(username, password):
    return (isinstance(username, str) and isinstance(password, str) and
            1 <= len(username) <= 128 and 1 <= len(password) <= 1024 and
            '\0' not in username and '\0' not in password)


def cookie_token(headers) -> str:
    try:
        cookie = SimpleCookie()
        cookie.load(headers.get('cookie', ''))
        return cookie[COOKIE].value if COOKIE in cookie else ''
    except CookieError:
        return ''


class Auth:
    def __init__(self, db):
        self.db = db
        self.dummy = hash_password('nonexistent-account-placeholder')

    async def authenticate(self, username, password) -> User | None:
        if not credentials(username, password):
            return None
        async with self.db.connection() as conn:
            row = await (await conn.execute('SELECT id, username, password_hash FROM agentic.app_user WHERE username=%s',
                                            (username,))).fetchone()
        valid = await asyncio.to_thread(verify_password, password, row['password_hash'] if row else self.dummy)
        return User(str(row['id']), row['username']) if row and valid else None

    async def resolve(self, headers) -> User | None:
        # Explicit credentials must never fall back to another logged-in account.
        if 'x-agentic-username' in headers or 'x-agentic-password' in headers:
            return await self.authenticate(headers.get('x-agentic-username'), headers.get('x-agentic-password'))
        authorization = headers.get('authorization', '')
        if authorization:
            try:
                scheme, encoded = authorization.split(' ', 1)
                if scheme.lower() != 'basic':
                    return None
                username, password = base64.b64decode(encoded, validate=True).decode().split(':', 1)
            except (ValueError, UnicodeError):
                return None
            return await self.authenticate(username, password)
        token = cookie_token(headers)
        if not token or len(token) > 256:
            return None
        async with self.db.connection() as conn:
            row = await (await conn.execute('''SELECT u.id, u.username FROM agentic.app_session s
                JOIN agentic.app_user u ON u.id=s.user_id
                WHERE s.token_hash=%s AND s.expires_at>now()''', (hashlib.sha256(token.encode()).hexdigest(),))).fetchone()
        return User(str(row['id']), row['username']) if row else None

    async def login(self, username, password):
        user = await self.authenticate(username, password)
        if user is None:
            return None
        token = secrets.token_urlsafe(32)
        async with self.db.connection() as conn:
            await conn.execute('DELETE FROM agentic.app_session WHERE expires_at<=now()')
            await conn.execute('''INSERT INTO agentic.app_session(token_hash,user_id,expires_at)
                VALUES (%s,%s,now()+interval '30 days')''', (hashlib.sha256(token.encode()).hexdigest(), user.id))
        return user, token

    async def logout(self, headers):
        token = cookie_token(headers)
        if token:
            async with self.db.connection() as conn:
                await conn.execute('DELETE FROM agentic.app_session WHERE token_hash=%s',
                                   (hashlib.sha256(token.encode()).hexdigest(),))

    async def create_user(self, username, password) -> User:
        if not credentials(username, password):
            raise ValueError('Invalid username or password')
        encoded = await asyncio.to_thread(hash_password, password)
        async with self.db.connection() as conn:
            row = await (await conn.execute('''INSERT INTO agentic.app_user(id,username,password_hash)
                VALUES (%s,%s,%s) RETURNING id,username''', (str(uuid4()), username, encoded))).fetchone()
        return User(str(row['id']), row['username'])
