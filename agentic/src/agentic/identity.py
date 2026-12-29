"""Request-local identity shared by every data store operation."""
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class User:
    id: str
    username: str

    def public(self):
        return {'id': self.id, 'username': self.username}


current_user: ContextVar[User | None] = ContextVar('agentic_user', default=None)


def require_user() -> User:
    user = current_user.get()
    if user is None:
        raise PermissionError('Authentication required')
    return user
