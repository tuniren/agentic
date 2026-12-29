#!/usr/bin/env python3
"""Build and run the local backend, forwarding cluster-only embeddings over SSH when needed."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit, urlunsplit

from deployment import ROOT, remote, settings


def available_port(port):
    with socket.socket() as connection:
        connection.bind(("127.0.0.1", port))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings-file", type=Path, default=ROOT / ".tools/local/settings.json")
    parser.add_argument("--skip-build", action="store_true", help="Run the installed Python application without verification")
    parser.add_argument("--port", type=int, help="Override SERVER_PORT")
    parser.add_argument("--ssh-host", default="root@192.168.6.162")
    parser.add_argument("--embedding-port", type=int, default=11434, help="Local loopback port for the SSH tunnel")
    parser.add_argument("--no-tunnel", action="store_true", help="Use EMBEDDING_BASE_URL directly")
    args = parser.parse_args(argv)
    if sys.version_info < (3, 12):
        parser.error("Python 3.12+ is required; use the project .venv Python")
    if args.settings_file.is_file():
        values = settings(args.settings_file)
        overrides = json.loads(args.settings_file.read_text(encoding="utf-8"))
    elif args.settings_file == ROOT / ".tools/local/settings.json":
        values = settings()
        overrides = {}
    else:
        parser.error("Settings file not found: " + str(args.settings_file))
    # Deployment helpers force a public bind; local development has separate defaults.
    values["SERVER_ADDRESS"] = os.environ.get("SERVER_ADDRESS", overrides.get("SERVER_ADDRESS", "127.0.0.1"))
    values["SERVER_PORT"] = str(args.port if args.port is not None else os.environ.get("SERVER_PORT", overrides.get("SERVER_PORT", "8080")))
    values["DB_MIGRATE"] = os.environ.get("DB_MIGRATE", overrides.get("DB_MIGRATE", "false"))
    port = int(values["SERVER_PORT"])
    if not 1 <= port <= 65535 or not 1 <= args.embedding_port <= 65535:
        parser.error("Ports must be in 1..65535")
    available_port(port)
    if not args.skip_build:
        subprocess.run([sys.executable, "-m", "pip", "install", "-e", ".[test]"], cwd=ROOT, check=True)
        subprocess.run([sys.executable, "-m", "pytest"], cwd=ROOT, check=True)

    tunnel = None
    process = None
    try:
        url = urlsplit(values["EMBEDDING_BASE_URL"])
        cluster = re.fullmatch(r"([a-z0-9-]+)\.([a-z0-9-]+)\.svc\.cluster\.local", url.hostname or "")
        if cluster and not args.no_tunnel:
            available_port(args.embedding_port)
            service, namespace = cluster.groups()
            response = remote(args.ssh_host, ["kubectl", "-n", namespace, "get", "service", service,
                                            "-o", "jsonpath={.spec.clusterIP}"],
                              capture_output=True, text=True, timeout=30)
            address = response.stdout.strip()
            socket.inet_pton(socket.AF_INET, address)
            values["EMBEDDING_PROFILE_BASE_URL"] = values.get("EMBEDDING_PROFILE_BASE_URL") or values["EMBEDDING_BASE_URL"]
            values["EMBEDDING_BASE_URL"] = urlunsplit((url.scheme, "127.0.0.1:" + str(args.embedding_port), url.path, url.query, ""))
            tunnel = subprocess.Popen(["ssh", "-N", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
                                       "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=30",
                                       "-o", "ServerAliveCountMax=3", "-L",
                                       "127.0.0.1:" + str(args.embedding_port) + ":" + address + ":" + str(url.port or (443 if url.scheme == "https" else 80)), args.ssh_host])
            for attempt in range(100):
                if tunnel.poll() is not None:
                    raise RuntimeError("Embedding SSH tunnel failed; verify key-based access")
                try:
                    with socket.create_connection(("127.0.0.1", args.embedding_port), timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Embedding SSH tunnel did not become ready")
            print("Embedding SSH tunnel ready on 127.0.0.1:" + str(args.embedding_port), flush=True)
        print("Starting agentic: http://" + values["SERVER_ADDRESS"] + ":" + str(port) + "/mcp", flush=True)
        print("Health: http://127.0.0.1:" + str(port) + "/health; Ctrl+C to stop.", flush=True)
        process = subprocess.Popen([sys.executable, "-m", "agentic"], cwd=ROOT, env={**os.environ, **values})
        while process.poll() is None:
            if tunnel is not None and tunnel.poll() is not None:
                raise RuntimeError("Embedding SSH tunnel stopped")
            time.sleep(0.5)
        return process.returncode
    except KeyboardInterrupt:
        return 130
    finally:
        for child in (process, tunnel):
            if child is not None and child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


if __name__ == "__main__":
    def stop(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        raise SystemExit(main())
    except Exception as error:
        print("Local startup failed: " + str(error), file=sys.stderr)
        raise SystemExit(1)
