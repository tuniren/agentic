#!/usr/bin/env python3
"""Stage the legacy Kubernetes app under agentic, with a reversible NodePort handoff.

Runs on the deployment host. Database objects, knowledge namespaces and model files
are deliberately retained. No credentials or resource bodies are printed.
"""
import argparse
import copy
import json
from pathlib import Path
import subprocess

LEGACY = "selfaware"
CURRENT = "agentic"


def kubectl(*args, body=None):
    result = subprocess.run(["kubectl", *args], input=json.dumps(body) if body is not None else None,
                            capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("Kubernetes rename operation failed: " + " ".join(args[:4]))
    return json.loads(result.stdout) if result.stdout.strip().startswith("{") else None


def get(kind, name, namespace):
    return kubectl("-n", namespace, "get", kind, name, "--ignore-not-found", "-o", "json")


def apply(resource):
    kubectl("apply", "--server-side", "--force-conflicts", "--field-manager=agentic-rename", "-f", "-", body=resource)


def renamed_embedding(resource):
    """Rename resource identities and selectors; retain the image, volumes and model."""
    result = {"apiVersion": resource["apiVersion"], "kind": resource["kind"],
              "metadata": {"name": resource["metadata"]["name"].replace(LEGACY, CURRENT), "namespace": CURRENT},
              "spec": copy.deepcopy(resource["spec"])}
    def labels(value):
        if isinstance(value, dict):
            return {k: labels(v) for k, v in value.items()}
        if isinstance(value, list):
            return [labels(v) for v in value]
        return value.replace(LEGACY, CURRENT) if isinstance(value, str) and value in (LEGACY, LEGACY + "-embeddings") else value
    result["spec"] = labels(result["spec"])
    if result["kind"] == "Service":
        for key in ("clusterIP", "clusterIPs", "ipFamilies", "ipFamilyPolicy"):
            result["spec"].pop(key, None)
    return result


def service_patch(resource, node_port=None):
    ports = copy.deepcopy(resource["spec"]["ports"])
    if len(ports) != 1:
        raise RuntimeError("Expected a single application service port")
    ports[0]["nodePort"] = node_port
    return {"spec": {"type": "NodePort" if node_port is not None else "ClusterIP", "ports": ports,
                     "externalTrafficPolicy": "Cluster" if node_port is not None else None}}


def patch_service(resource, node_port=None):
    meta = resource["metadata"]
    kubectl("-n", meta["namespace"], "patch", "service", meta["name"], "--type=merge", "-p",
            json.dumps(service_patch(resource, node_port)))


def prepare(directory):
    snapshot = directory / "legacy.json"
    if snapshot.exists():
        raise RuntimeError("Rename snapshot already exists; use a new release directory")
    resources = []
    for kind, names in (("deployment", (LEGACY, LEGACY + "-embeddings")),
                        ("service", (LEGACY, LEGACY + "-ui", LEGACY + "-embeddings")),
                        ("networkpolicy", (LEGACY + "-embeddings-internal",))):
        for name in names:
            resource = get(kind, name, LEGACY)
            if resource:
                resources.append(resource)
    snapshot.write_text(json.dumps(resources))
    snapshot.chmod(0o600)
    apply({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": CURRENT}})
    # A prior failed handoff scales the staged app down without changing its manifest.
    if get("deployment", CURRENT, CURRENT):
        kubectl("-n", CURRENT, "scale", "deployment/" + CURRENT, "--replicas=1")
    for resource in resources:
        if "-embeddings" in resource["metadata"]["name"]:
            apply(renamed_embedding(resource))
    if any(r["kind"] == "Deployment" and r["metadata"]["name"] == LEGACY + "-embeddings" for r in resources):
        kubectl("-n", CURRENT, "rollout", "status", "deployment/" + CURRENT + "-embeddings", "--timeout=180s")
    print("Legacy app snapshot saved; embedding service staged with existing model files.", flush=True)


def activate(directory, backend_port, ui_port):
    resources = json.loads((directory / "legacy.json").read_text())
    # Validate ownership of both ports before releasing either one.
    for suffix, port in (("", backend_port), ("-ui", ui_port)):
        previous = next((r for r in resources if r["kind"] == "Service" and r["metadata"]["name"] == LEGACY + suffix), None)
        if not previous or previous["spec"].get("type") != "NodePort" or previous["spec"]["ports"][0].get("nodePort") != port:
            raise RuntimeError("Legacy NodePort does not match the requested handoff")
        staged = get("service", CURRENT + suffix, CURRENT)
        if not staged or staged["spec"].get("type") != "ClusterIP":
            raise RuntimeError("Renamed service must be staged as ClusterIP before handoff")
    for suffix, port in (("", backend_port), ("-ui", ui_port)):
        patch_service(get("service", LEGACY + suffix, LEGACY))
        patch_service(get("service", CURRENT + suffix, CURRENT), port)
    print("Both public ports now point to agentic.", flush=True)


def rollback(directory):
    snapshot = directory / "legacy.json"
    if not snapshot.exists():
        return
    resources = json.loads(snapshot.read_text())
    for resource in resources:
        if resource["kind"] == "Deployment":
            name = resource["metadata"]["name"]
            kubectl("-n", LEGACY, "scale", "deployment/" + name, "--replicas=" + str(resource["spec"].get("replicas", 1)))
            kubectl("-n", LEGACY, "rollout", "status", "deployment/" + name, "--timeout=180s")
    # Free both replacement ports before restoring their original owners.
    for suffix in ("", "-ui"):
        resource = get("service", CURRENT + suffix, CURRENT)
        if resource:
            patch_service(resource)
    for resource in resources:
        if resource["kind"] == "Service" and resource["metadata"]["name"] in (LEGACY, LEGACY + "-ui"):
            original = get("service", resource["metadata"]["name"], LEGACY)
            patch_service(original, resource["spec"]["ports"][0].get("nodePort"))
    for name in (CURRENT, CURRENT + "-embeddings"):
        if get("deployment", name, CURRENT):
            kubectl("-n", CURRENT, "scale", "deployment/" + name, "--replicas=0")
    print("Original public service ports restored; staged app stopped.", flush=True)


def complete(directory):
    # Keep old resources for rollback, but stop duplicate application/model processes.
    resources = json.loads((directory / "legacy.json").read_text())
    for resource in resources:
        if resource["kind"] == "Deployment":
            kubectl("-n", LEGACY, "scale", "deployment/" + resource["metadata"]["name"], "--replicas=0")
    print("Legacy app stopped; resources and persistent data retained for recovery.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "activate", "rollback", "complete"))
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--legacy", choices=("selfaware", "tuai"), default="selfaware")
    parser.add_argument("--backend-port", type=int, default=30881)
    parser.add_argument("--ui-port", type=int, default=30882)
    args = parser.parse_args()
    global LEGACY
    LEGACY = args.legacy
    if args.action == "activate":
        activate(args.directory, args.backend_port, args.ui_port)
    else:
        globals()[args.action](args.directory)


if __name__ == "__main__":
    main()
