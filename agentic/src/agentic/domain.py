"""Pure validation, Unicode-safe chunking and stable index fingerprints."""
from bisect import bisect_right
from dataclasses import dataclass
import hashlib
import json
import math


class ServiceError(Exception):
    """An error safe to return to a caller."""


class BadInput(ServiceError):
    pass


class EmbeddingFailure(ServiceError):
    pass


class StorageFailure(ServiceError):
    def __init__(self):
        super().__init__("Database operation unavailable")


class MissingDocument(ServiceError):
    def __init__(self):
        super().__init__("Document not found in this namespace")


class MissingMemory(ServiceError):
    def __init__(self):
        super().__init__("Memory not found in this namespace")


class MemoryConflict(ServiceError):
    def __init__(self):
        super().__init__("Memory revision conflict. Read the current memory and reconcile before retrying; "
                         "use expectedRevision=0 only to create a new key.")


KINDS = ("preference", "fact", "decision", "procedure", "context")


def utf16len(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def text(value: str, maximum: int, field: str) -> None:
    if (not isinstance(value, str) or not value.strip() or "\0" in value or
            any(0xD800 <= ord(char) <= 0xDFFF for char in value) or utf16len(value) > maximum):
        raise BadInput(f"{field} must contain 1..{maximum} characters and no NUL")


def namespace(value: str | None) -> None:
    if value is not None:
        text(value, 128, "namespace")


def kind(value: str | None) -> None:
    if value is not None and value not in KINDS:
        raise BadInput("kind must be one of " + ", ".join(KINDS))


def revision(value: int, create: bool = True) -> None:
    if type(value) is not int or not (0 if create else 1) <= value < 9223372036854775807:
        raise BadInput("Invalid expectedRevision")


def pagination(scope: str | None, limit: int, offset: int) -> None:
    namespace(scope)
    if type(limit) is not int or type(offset) is not int or not 1 <= limit <= 100 or offset < 0:
        raise BadInput("limit must be 1..100 and offset >= 0")


def search(scope: str | None, query: str, top_k: int, min_score: float, mode: str, maximum: int = 30) -> None:
    namespace(scope)
    text(query, 8000, "query")
    if mode not in ("semantic", "keyword"):
        raise BadInput("mode must be semantic or keyword")
    if type(top_k) is not int or not 1 <= top_k <= maximum:
        raise BadInput(f"topK must be 1..{maximum}")
    if isinstance(min_score, bool) or not isinstance(min_score, (int, float)) or not math.isfinite(min_score) or not 0 <= min_score <= 1:
        raise BadInput("minScore must be finite and 0..1")
    if mode == "keyword" and min_score != 0:
        raise BadInput("minScore is only supported for semantic search")


def normalize(value: str) -> str:
    return value.replace("\r\n", "\n").replace("\r", "\n")


def metadata_json(value: dict) -> str:
    try:
        result = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise BadInput("Invalid metadata") from None
    if utf16len(result) > 16384 or "\\u0000" in result:
        raise BadInput("metadata exceeds 16384 characters or contains NUL")
    return result


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def take_utf16(value: str, size: int) -> str:
    return value.encode("utf-16-le")[:size * 2].decode("utf-16-le", errors="ignore")


@dataclass(frozen=True)
class TextChunk:
    ordinal: int
    content: str
    start_line: int
    end_line: int


def split_chunks(value: str, size: int = 1600, overlap: int = 200) -> list[TextChunk]:
    if not (128 <= size <= 8000 and 0 <= overlap < size):
        raise BadInput("chunk size must be 128..8000 and overlap smaller than size")
    # Window sizes use UTF-16 units to preserve existing index hashes and chunk boundaries.
    offsets = [0]
    lines = [1]
    for char in value:
        offsets.append(offsets[-1] + (2 if ord(char) > 0xFFFF else 1))
        lines.append(lines[-1] + (char == "\n"))
    start = 0
    result = []
    while start < len(value):
        limit = bisect_right(offsets, offsets[start] + size) - 1
        newline = value.rfind("\n", start, limit)
        end = newline + 1 if limit < len(value) and newline >= 0 and offsets[newline] >= offsets[start] + size // 2 else limit
        content = value[start:end]
        if content.strip():
            last = max(start, end - (2 if content.endswith("\n") else 1))
            result.append(TextChunk(len(result), content, lines[start], lines[last]))
        if end == len(value):
            break
        next_units = max(offsets[start] + 1, offsets[end] - overlap)
        start = bisect_right(offsets, next_units - 1)
    return result
