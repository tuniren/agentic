"""Shared local helpers for SSH deployment; never print credential values."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess

ROOT = Path(__file__).resolve().parent.parent


def run(arguments, **kwargs):
    return subprocess.run([str(a) for a in arguments], check=True, **kwargs)


def remote(host, arguments, **kwargs):
    command = " ".join(shlex.quote(str(a)) for a in arguments)
    return run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, command], **kwargs)


def upload(host, local, destination):
    run(["scp", "-q", local, host + ":" + destination])


def prepare_release(host, path):
    if not re.fullmatch(r"/[A-Za-z0-9_./-]+", path) or ".." in path.split("/"):
        raise ValueError("Remote release directory must be an absolute path without spaces or parent traversal")
    remote(host, ["python3", "-c", "from pathlib import Path; import os; p=Path(" + repr(path) +
                  "); p.mkdir(parents=True,exist_ok=True); os.chmod(str(p),0o700)"])


def verify_python(skip_build=False):
    import sys
    if not skip_build:
        run([sys.executable, "-m", "pytest"], cwd=ROOT)
        run([sys.executable, "-m", "ruff", "check", "src", "tests"], cwd=ROOT)
    run([sys.executable, "-m", "build", "--wheel"], cwd=ROOT)
    return sorted((ROOT / "dist").glob("agentic-*.whl"))[-1]


def normalize_settings(values):
    values = dict(values)
    for legacy in ("SELFAWARE_API_KEY", "TUAI_API_KEY"):
        if legacy in values:
            values.setdefault("AGENTIC_API_KEY", values.pop(legacy))
    return values


def live_settings(host, namespace):
    """Read the existing private configuration over SSH without logging its contents."""
    values = {}
    import base64
    for kind, suffix in (("configmap", "config"), ("secret", "credentials")):
        response = remote(host, ["kubectl", "-n", namespace, "get", kind, namespace + "-" + suffix, "-o", "json"],
                          capture_output=True, text=True, timeout=30)
        data = json.loads(response.stdout).get("data", {})
        values.update({key: base64.b64decode(value).decode() if kind == "secret" else value
                       for key, value in data.items()})
    return normalize_settings(values)


def settings(path=None, base=None):
    import sys
    sys.path.insert(0, str(ROOT / "src"))
    from agentic.config import DEFAULTS
    values = dict(DEFAULTS)
    # Match the current configuration precedence without dumping process environment or passwords.
    values = normalize_settings(values)
    values.setdefault("AGENTIC_API_KEY", "")
    if base:
        # A shared cluster Secret may contain credentials for unrelated applications.
        # Inherit only the settings this program consumes, preserving the original resource.
        values.update({key: value for key, value in normalize_settings(base).items() if key in values})
    environment = normalize_settings({key: value for key, value in os.environ.items()
                                      if key in values or key in ("SELFAWARE_API_KEY", "TUAI_API_KEY")})
    values.update(environment)
    if path:
        with Path(path).open(encoding="utf-8") as source_file:
            overrides = json.load(source_file)
        if isinstance(overrides, dict):
            overrides = normalize_settings(overrides)
        if not isinstance(overrides, dict) or set(overrides) - set(values):
            raise ValueError("Deployment settings must be an object containing known AppConfig keys only")
        if any(not isinstance(value, str) for value in overrides.values()):
            raise ValueError("Deployment setting values must be strings")
        values.update(overrides)
    values["SERVER_ADDRESS"] = "0.0.0.0"
    values["SERVER_PORT"] = "8080"
    required = {"DB_URL", "DB_USERNAME", "DB_PASSWORD", "EMBEDDING_MODEL", "EMBEDDING_DIMENSIONS"}
    if required - set(values):
        raise ValueError("Could not read required AppConfig defaults")
    if not values["DB_URL"].startswith(("jdbc:postgresql://", "postgresql://", "postgres://")):
        raise ValueError("DB_URL must point to PostgreSQL")
    return values
