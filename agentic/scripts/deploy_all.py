#!/usr/bin/env python3
"""Build, deploy and verify both agentic services with one command (Python 3.12+)."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from deployment import ROOT, live_settings, prepare_release, remote, settings, upload


def timestamp():
    try:
        return datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")
    except ZoneInfoNotFoundError:
        from datetime import timedelta, timezone
        return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def npm_runtime(ui):
    env = os.environ.copy()
    pathfile = ui / ".tools/node-path.txt"
    if os.name == "nt" and pathfile.is_file():
        directory = Path(pathfile.read_text(encoding="utf-8").strip())
        env["PATH"] = str(directory) + os.pathsep + env.get("PATH", "")
        command = [str(directory / "node.exe"), str(directory / "node_modules/npm/bin/npm-cli.js")]
    else:
        executable = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not executable:
            raise RuntimeError("Install Node.js 22.12+ and npm first")
        command = [executable]
    if not env.get("PLAYWRIGHT_CHANNEL") and os.name == "nt":
        candidates = [Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Google/Chrome/Application/chrome.exe",
                      Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe"]
        if any(path.is_file() for path in candidates):
            env["PLAYWRIGHT_CHANNEL"] = "chrome"
    elif not env.get("PLAYWRIGHT_CHANNEL") and sys.platform == "darwin":
        if Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome").is_file():
            env["PLAYWRIGHT_CHANNEL"] = "chrome"
    return command, env


def run_step(name, command, cwd, directory, env=None):
    print(f"\n[{name}]", flush=True)
    path = directory / (name + ".log")
    environment = (env or os.environ).copy()
    environment["PYTHONUNBUFFERED"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    with path.open("wb") as log:
        with subprocess.Popen([str(arg) for arg in command], cwd=cwd, env=environment,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
            for line in process.stdout:
                log.write(line)
                log.flush()
                print(line.decode("utf-8", errors="replace").rstrip(), flush=True)
            code = process.wait()
    if code:
        raise RuntimeError(f"{name} failed (exit {code}); log: {path}")


def deployment_namespace(host):
    response = remote(host, ["kubectl", "get", "services", "-A", "-o", "json"], capture_output=True, text=True, timeout=30)
    services = json.loads(response.stdout)["items"]
    for namespace in ("agentic", "selfaware", "tuai"):
        if any(item["metadata"].get("namespace") == namespace and item["metadata"]["name"] == namespace and
               item["spec"].get("type") == "NodePort" for item in services):
            return namespace
    return "agentic"


def current_images(host, namespace="agentic"):
    response = remote(host, ["kubectl", "-n", namespace, "get", "deployment", namespace, "--ignore-not-found", "-o", "json"],
                      capture_output=True, text=True, timeout=30)
    if not response.stdout.strip():
        return {}
    deployment = json.loads(response.stdout)
    return {container["name"]: container["image"]
            for container in deployment["spec"]["template"]["spec"]["containers"]}


def verify_endpoints(ui_url, backend_url, ui, values, namespace):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    from agentic.auth import DEFAULT_PASSWORD
    headers = {'X-Agentic-Username': os.environ.get('AGENTIC_USERNAME', 'liyd'),
               'X-Agentic-Password': os.environ.get('AGENTIC_PASSWORD', DEFAULT_PASSWORD)}

    def fetch(url, body=None, json_response=True):
        request_headers = dict(headers)
        if body is not None:
            request_headers.update({"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        request = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                         headers=request_headers)
        for attempt in range(4):
            try:
                with opener.open(request, timeout=100) as response:
                    content = response.read()
                    return json.loads(content) if json_response else content
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt == 3:
                    raise RuntimeError("Public endpoint verification failed: " + urllib.parse.urlsplit(url).path) from None
                print("Waiting for the public endpoint...", flush=True)
                time.sleep(2)

    if fetch(backend_url + "/health").get("status") != "UP":
        raise RuntimeError("Database health is not UP")
    for path in ('/api/documents', '/api/keycenter/entries', '/api/profile/state', '/mcp'):
        try:
            opener.open(backend_url + path, timeout=10)
            raise RuntimeError('Anonymous data access is still allowed')
        except urllib.error.HTTPError as error:
            if error.code != 401:
                raise RuntimeError('Unexpected anonymous response') from None
    if fetch(ui_url + '/api/auth/me')['user']['username'] != headers['X-Agentic-Username']:
        raise RuntimeError('Probe identity does not match')
    index = (ui / "dist/index.html").read_bytes()
    for route in ("/", "/read", "/documents", "/keycenter", "/profile"):
        if fetch(ui_url + route, json_response=False) != index:
            raise RuntimeError("Served UI differs from this build: " + route)
    # Check the immutable JavaScript asset too, not just SPA fallback HTML.
    asset = re.search(rb'<script[^>]+src="([^"]+)"', index)
    if asset is None:
        raise RuntimeError("UI entry script not found")
    asset_path = asset.group(1).decode()
    local_asset = (ui / "dist" / asset_path.lstrip("/")).read_bytes()
    if hashlib.sha256(fetch(ui_url + asset_path, json_response=False)).digest() != hashlib.sha256(local_asset).digest():
        raise RuntimeError("Served UI entry asset differs from this build")

    initialized = fetch(ui_url + "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "agentic-deploy-all", "version": "1"}}})
    if initialized.get("result", {}).get("serverInfo", {}).get("name") != "agentic-knowledge-base":
        raise RuntimeError("MCP initialization failed")
    listed = fetch(ui_url + "/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tools = {tool["name"] for tool in listed.get("result", {}).get("tools", [])}
    required = {"kb_list_namespaces", "kb_upsert_document", "kb_search", "kb_list_documents", "kb_read_document", "kb_delete_document",
                "memory_upsert", "memory_search", "memory_list", "memory_read", "memory_delete",
                "keycenter_search", "keycenter_get", "keycenter_upsert", "keycenter_delete",
                "context_bootstrap", "profile_list", "profile_read", "profile_upsert", "profile_forget",
                "profile_distill", "profile_state", "profile_suppressions", "profile_unsuppress"}
    if not required.issubset(tools):
        raise RuntimeError("The deployed MCP is missing knowledge or memory tools")
    definitions = listed["result"]["tools"]
    if any("namespace" in tool.get("inputSchema", {}).get("required", []) for tool in definitions):
        raise RuntimeError("The deployed MCP still requires namespace")

    def mcp_tool(name, arguments):
        response = fetch(ui_url + "/mcp", {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}})
        result = response.get("result", {})
        if "error" in response or result.get("isError") is not False:
            raise RuntimeError("MCP global verification failed: " + name)
        return json.loads(result["content"][0]["text"])

    profile_state = mcp_tool('profile_state', {})
    if not isinstance(profile_state.get('generation'), int):
        raise RuntimeError('Profile state verification failed')
    if not isinstance(mcp_tool('profile_list', {'limit': 1}).get('items'), list):
        raise RuntimeError('Profile list verification failed')
    if not isinstance(fetch(ui_url + '/api/profile/items?limit=1').get('items'), list):
        raise RuntimeError('Profile browser API verification failed')
    if not isinstance(mcp_tool('profile_suppressions', {}).get('items'), list):
        raise RuntimeError('Profile exclusions verification failed')
    context = mcp_tool('context_bootstrap', {'task': '检查当前任务适用的用户协作方式', 'maxChars': 3000})
    if not isinstance(context.get('core'), list) or not isinstance(context.get('relevant'), list):
        raise RuntimeError('Profile context verification failed')
    print('Verified profile state, items, exclusions and task context through HTTP/MCP', flush=True)
    groups = mcp_tool("kb_list_namespaces", {}).get("items")
    vault = mcp_tool('keycenter_search', {'limit': 1})
    if not isinstance(vault.get('items'), list) or any('secrets' in item for item in vault['items']):
        raise RuntimeError('Keycenter metadata search verification failed')
    if not isinstance(fetch(ui_url + '/api/keycenter/entries?limit=1').get('items'), list):
        raise RuntimeError('Keycenter browser API verification failed')
    if not isinstance(groups, list):
        raise RuntimeError("MCP legacy namespace discovery failed")
    global_documents = mcp_tool("kb_list_documents", {"limit": 2})["items"]
    global_memories = mcp_tool("memory_list", {"limit": 2})["items"]
    if global_documents:
        mcp_tool("kb_read_document", {"documentId": global_documents[0]["id"]})
    if global_memories:
        candidate = global_memories[0]
        # Legacy keys can collide; use a unique key when available, otherwise verify an explicitly disambiguated read.
        try:
            mcp_tool("memory_read", {"key": candidate["key"]})
        except RuntimeError:
            mcp_tool("memory_read", {"key": candidate["key"], "namespace": candidate["namespace"]})
    for name in ("kb_search", "memory_search"):
        for mode in ("semantic", "keyword"):
            result = mcp_tool(name, {"query": "数据库部署" if mode == "semantic" else "TuAI", "mode": mode, "topK": 3})
            if not isinstance(result.get("hits"), list) or len(result["hits"]) > 3:
                raise RuntimeError("MCP global search validation failed: " + name)
    print("Verified MCP discovery, namespace-free schemas, global lists, reads and both search modes", flush=True)
    stats = fetch(ui_url + "/api/documents/stats")
    if any(not isinstance(stats.get(key), int) for key in ("total", "markdownDocuments", "otherDocuments", "totalChunks")):
        raise RuntimeError("Document collection statistics validation failed")
    if stats["total"] != stats["markdownDocuments"] + stats["otherDocuments"]:
        raise RuntimeError("Document collection format counts do not add up")
    for sort in ("title", "source", "updatedAt", "chunks"):
        page = fetch(ui_url + "/api/documents?" + urllib.parse.urlencode({"limit": 2, "sort": sort, "order": "asc"}))
        items = page.get("items", [])
        if len(items) > 1 and items[0][sort] > items[1][sort]:
            raise RuntimeError("Document server sorting failed: " + sort)
    for document_format in ("markdown", "other"):
        result = fetch(ui_url + "/api/documents?" + urllib.parse.urlencode({"format": document_format, "limit": 2}))
        if any((item["source"].lower().endswith((".md", ".markdown"))) != (document_format == "markdown") for item in result["items"]):
            raise RuntimeError("Sidebar document format filter failed")
    library = fetch(ui_url + "/api/documents?limit=2")
    if not isinstance(library.get("items"), list) or not isinstance(library.get("total"), int):
        raise RuntimeError("Global reader pagination validation failed")
    if library["items"]:
        summary = library["items"][0]
        resolved = fetch(ui_url + "/api/documents/" + summary["id"])
        if resolved.get("id") != summary["id"]:
            raise RuntimeError("Global document ID resolution failed")
        adjacent = fetch(ui_url + "/api/documents/resolve?" + urllib.parse.urlencode({
            "source": summary["source"], "documentId": summary["id"]}))
        if adjacent.get("id") != summary["id"]:
            raise RuntimeError("Reader relative-link resolution failed")
    print("Verified collection statistics, document sorting, global pagination, ID reads and document-relative links", flush=True)
    semantic_page = fetch(ui_url + "/api/documents?" + urllib.parse.urlencode({"query": "数据库部署", "limit": 2}))
    semantic_items = semantic_page.get("items", [])
    if semantic_page.get("mode") != "semantic" or any(not isinstance(item.get("score"), (int, float)) for item in semantic_items):
        raise RuntimeError("Document list does not use semantic search by default")
    if semantic_items != sorted(semantic_items, key=lambda item: item["score"], reverse=True):
        raise RuntimeError("Semantic document list is not ordered by relevance")
    if len({item["id"] for item in semantic_items}) != len(semantic_items):
        raise RuntimeError("Semantic document list repeats documents")
    if stats["total"] > 0 and not semantic_items:
        raise RuntimeError("Semantic document list returned no evidence for a populated library")
    if semantic_page["total"] > 2:
        next_page = fetch(ui_url + "/api/documents?" + urllib.parse.urlencode({"query": "数据库部署", "limit": 2, "offset": 2}))
        if next_page["total"] != semantic_page["total"] or {item["id"] for item in next_page["items"]} & {item["id"] for item in semantic_items}:
            raise RuntimeError("Semantic document pagination is inconsistent")
    print("Verified semantic document list, relevance ranking and unique-document pagination", flush=True)
    namespaces = fetch(ui_url + "/api/namespaces")
    if not isinstance(namespaces, list):
        raise RuntimeError("Namespace proxy validation failed")
    search_namespaces = fetch(ui_url + "/api/search/namespaces")
    if not isinstance(search_namespaces, list) or any(not isinstance(value, str) for value in search_namespaces):
        raise RuntimeError("Search namespace selector validation failed")
    for category in ("documents", "memories"):
        recent = fetch(ui_url + "/api/search?" + urllib.parse.urlencode({"type": category, "limit": 3}))
        recent_items = recent.get("items")
        if not isinstance(recent_items, list) or len(recent_items) > 3 or any(
                item.get("score") is not None or not item.get("namespace") or not item.get("updatedAt") for item in recent_items):
            raise RuntimeError("Recent updates validation failed: " + category)
    counts = {}
    for scope in (namespace, None):
        for category, mode in (("documents", "keyword"), ("documents", "semantic"), ("memories", "keyword")):
            # Historical documents retain their original text and namespace after the program rename.
            params = {"q": "数据库部署" if mode == "semantic" else "TuAI", "type": category, "mode": mode, "limit": 3}
            if scope is not None:
                params["namespace"] = scope
            result = fetch(ui_url + "/api/search?" + urllib.parse.urlencode(params))
            if not isinstance(result.get("items"), list) or result.get("type") != category or result.get("mode") != mode:
                raise RuntimeError("Search response validation failed")
            if result.get("namespace") != scope or any(not item.get("namespace") or
                    (scope is not None and item["namespace"] != scope) for item in result["items"]):
                raise RuntimeError("Search result namespace does not match the selected scope")
            if mode == "semantic" and any(not isinstance(item.get("score"), (int, float)) for item in result["items"]):
                raise RuntimeError("Semantic search scores missing")
            if mode == "semantic" and not result["items"] and any(
                    (scope is None or item.get("namespace") == scope) and item.get("documents", 0) > 0 for item in namespaces):
                raise RuntimeError("Semantic search returned no evidence for the populated smoke-test scope")
            key = category + "/" + mode + ("/all" if scope is None else "/selected")
            counts[key] = len(result["items"])
            print(f"Verified {key}: {len(result['items'])} results", flush=True)
    # Reads only: do not insert or delete production documents/memories for a deployment probe.
    return {"health": "UP", "mcpTools": len(tools), "uiAssets": "matched", "searchResults": counts, 'keycenter': 'verified'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="root@192.168.6.162")
    parser.add_argument("--public-host", default="192.168.6.162")
    parser.add_argument("--ui-dir", type=Path, default=ROOT.parent / "agentic-ui")
    parser.add_argument("--settings-file", type=Path)
    parser.add_argument("--copy-database", help="Copy the current application database after both builds; preserves the source and refuses an existing destination")
    parser.add_argument("--backend-port", type=int, default=30881)
    parser.add_argument("--ui-port", type=int, default=30882)
    parser.add_argument("--namespace", default=None, help="Existing knowledge namespace for read-only deployment probes; independent of the application name")
    parser.add_argument("--skip-install", action="store_true", help="Skip npm ci when lockfile dependencies are already installed")
    parser.add_argument("--skip-browser-tests", action="store_true", help="Skip the final Playwright tests; HTTP probes still run")
    parser.add_argument("--dry-run", action="store_true", help="Print the plan without building or changing remote state")
    args = parser.parse_args(argv)
    if not all(30000 <= value <= 32767 for value in (args.backend_port, args.ui_port)) or args.backend_port == args.ui_port:
        parser.error("Supply two distinct NodePorts in 30000..32767")
    ui = args.ui_dir.resolve()
    for path in (ROOT / "scripts/build_image.py", ui / "scripts/build_image.py", ui / "package-lock.json"):
        if not path.is_file():
            parser.error("Required project file missing: " + str(path))
    ui_url = f"http://{args.public_host}:{args.ui_port}"
    backend_url = f"http://{args.public_host}:{args.backend_port}"
    print("agentic full deployment: " + args.host, flush=True)
    print("Plan: build/test backend -> build/test frontend -> deploy backend -> deploy frontend -> verify HTTP/MCP/search -> browser tests", flush=True)
    print("UI: " + ui_url, flush=True)
    if args.dry_run:
        return 0

    stamp = timestamp().replace("-", "").replace(":", "").replace("T", "-").split("+")[0]
    directory = ROOT / ".tools/releases" / (stamp + f"-{os.getpid()}")
    directory.mkdir(parents=True)
    receipt = {"startedAt": timestamp(), "status": "running", "host": args.host, "uiUrl": ui_url, "backendUrl": backend_url}
    record = directory / "deployment.json"
    def save():
        record.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    save()
    migration = None
    private_settings = directory / "settings.private.json"
    try:
        previous_namespace = deployment_namespace(args.host)
        receipt["beforeNamespace"] = previous_namespace
        receipt["beforeImages"] = current_images(args.host, previous_namespace)
        settings_file = args.settings_file or (ROOT / "deploy/settings.local.json" if (ROOT / "deploy/settings.local.json").is_file() else None)
        base = live_settings(args.host, previous_namespace) if receipt["beforeImages"] else None
        receipt["probeNamespace"] = args.namespace
        values = settings(settings_file, base=base)
        if previous_namespace != "agentic":
            values["EMBEDDING_PROFILE_BASE_URL"] = values["EMBEDDING_PROFILE_BASE_URL"] or values["EMBEDDING_BASE_URL"]
            values["EMBEDDING_BASE_URL"] = values["EMBEDDING_BASE_URL"].replace(
                previous_namespace + "-embeddings." + previous_namespace + ".svc", "agentic-embeddings.agentic.svc")
        descriptor = os.open(private_settings, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(values, stream)
        npm, browser_env = npm_runtime(ui)
        python = sys.executable
        # Finish both builds before the first production mutation.
        run_step("00-deployment-tests", [python, "-m", "unittest", "discover", "-s", ROOT / "scripts", "-p", "test_*.py"], ROOT, directory)
        run_step("00-backend-integration-tests", [python, ROOT / "scripts/test_backend.py", "--host", args.host,
                                                   "--settings-file", private_settings.resolve()], ROOT, directory)
        run_step("01-backend-build", [python, ROOT / "scripts/build_image.py", "--host", args.host], ROOT, directory)
        frontend_build = [python, ui / "scripts/build_image.py", "--host", args.host]
        if args.skip_install:
            frontend_build.append("--skip-install")
        run_step("02-frontend-build", frontend_build, ui, directory)
        for name, source in (("backend", ROOT), ("frontend", ui)):
            target = directory / (name + "-image.json")
            shutil.copyfile(source / ".tools/image.json", target)
            receipt[name] = json.loads(target.read_text(encoding="utf-8"))
        save()
        if args.copy_database:
            from copy_database import target_url, copy_database
            next_url = target_url(values['DB_URL'], args.copy_database)
            if next_url != values['DB_URL']:
                print('\n[02-database-copy] Stopping application connections for a consistent database copy', flush=True)
                remote(args.host, ['kubectl', '-n', previous_namespace, 'scale', 'deployment/' + previous_namespace, '--replicas=0'])
                remote(args.host, ['kubectl', '-n', previous_namespace, 'rollout', 'status', 'deployment/' + previous_namespace, '--timeout=80s'])
                try:
                    values['DB_URL'] = copy_database(values, args.copy_database)
                except Exception:
                    remote(args.host, ['kubectl', '-n', previous_namespace, 'scale', 'deployment/' + previous_namespace, '--replicas=1'])
                    raise
                with private_settings.open('w', encoding='utf-8') as stream:
                    json.dump(values, stream)
                receipt['databaseCopiedTo'] = args.copy_database
                save()
                print('Database copied; original retained; deploying with the new connection', flush=True)
        if previous_namespace != "agentic":
            migration = "/root/agentic/renames/" + directory.name
            prepare_release(args.host, migration)
            upload(args.host, ROOT / "scripts/rename_release.py", migration + "/rename_release.py")
            receipt["renameBackup"] = migration
            save()
            remote(args.host, ["python3", migration + "/rename_release.py", "prepare", "--directory", migration, "--legacy", previous_namespace])
        backend_deploy = [python, ROOT / "scripts/deploy_k8s.py", "--receipt", directory / "backend-image.json", "--node-port", args.backend_port]
        backend_deploy.extend(["--settings-file", private_settings.resolve()])
        if migration:
            backend_deploy.append("--stage")
        run_step("03-backend-deploy", backend_deploy, ROOT, directory)
        run_step("04-frontend-deploy", [python, ui / "scripts/deploy_k8s.py", "--receipt", directory / "frontend-image.json",
                                       "--node-port", args.ui_port] + (["--stage"] if migration else []), ui, directory)
        images = current_images(args.host)
        expected = {"agentic": receipt["backend"]["digest"], "agentic-ui": receipt["frontend"]["digest"]}
        if any(images.get(name) != digest for name, digest in expected.items()):
            raise RuntimeError("Running images do not match both release receipts")
        if migration:
            remote(args.host, ["python3", migration + "/rename_release.py", "activate", "--directory", migration,
                              "--legacy", previous_namespace,
                              "--backend-port", args.backend_port, "--ui-port", args.ui_port])
        print("\n[05-public-verification]", flush=True)
        receipt["verification"] = verify_endpoints(ui_url, backend_url, ui, values, args.namespace)
        receipt["afterImages"] = images
        save()
        if not args.skip_browser_tests:
            browser_env["PLAYWRIGHT_BASE_URL"] = ui_url
            run_step("06-browser-tests", [*npm, "run", "test:e2e"], ui, directory, browser_env)
        if receipt.get('databaseCopiedTo'):
            # Persist the explicit local override so later deployments cannot silently reconnect to the old database.
            overrides = json.loads(settings_file.read_text()) if settings_file else {}
            overrides['DB_URL'] = values['DB_URL']
            destination = settings_file or (ROOT / 'deploy/settings.local.json')
            descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                json.dump(overrides, stream, indent=2)
                stream.write('\n')
        if migration:
            remote(args.host, ["python3", migration + "/rename_release.py", "complete", "--directory", migration, "--legacy", previous_namespace])
        receipt.update({"status": "success", "completedAt": timestamp(), "browserTests": "skipped" if args.skip_browser_tests else "passed"})
        save()
        shutil.copyfile(record, ROOT / ".tools/deployment-latest.json")
        print("\nDeployment complete: " + ui_url, flush=True)
        print("MCP: " + backend_url + "/mcp", flush=True)
        print("Receipt and step logs: " + str(directory), flush=True)
        return 0
    except Exception as error:
        if migration:
            try:
                remote(args.host, ["python3", migration + "/rename_release.py", "rollback", "--directory", migration, "--legacy", previous_namespace])
                receipt["renameRollback"] = "restored"
            except Exception:
                receipt["renameRollback"] = "failed; inspect the remote rename snapshot"
        receipt.update({"status": "failed", "failedAt": timestamp(), "error": str(error)})
        save()
        print("\nDeployment stopped: " + str(error), file=sys.stderr, flush=True)
        print("Receipt and logs: " + str(directory), file=sys.stderr, flush=True)
        return 1
    finally:
        if private_settings.exists():
            private_settings.unlink()


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
