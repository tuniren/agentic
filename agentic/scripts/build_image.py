#!/usr/bin/env python3
"""Verify the Python package locally, build/push a Linux Docker image on 6.162, and preload it into RKE2."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import subprocess
import tarfile

from deployment import ROOT, prepare_release, remote, run, upload, verify_python
from fetch_runtime import fetch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="root@192.168.6.162")
    parser.add_argument("--image", help="Full image tag; default uses the existing :5000 registry and a timestamp")
    parser.add_argument("--base-image", default="python:3.12-slim-bookworm")
    parser.add_argument("--runtime-archive", type=Path, help="Existing docker-load archive for the runtime image")
    parser.add_argument("--skip-build", action="store_true", help="Skip tests and rebuild the Python wheel")
    args = parser.parse_args()
    wheel = verify_python(args.skip_build)
    wheels = ROOT / ".tools/wheelhouse"
    shutil.rmtree(wheels, ignore_errors=True)
    wheels.mkdir(parents=True)
    run([sys.executable, "-m", "pip", "download", "--only-binary=:all:", "--platform", "manylinux2014_x86_64",
         "--python-version", "312", "--implementation", "cp", "--abi", "cp312", "--dest", wheels, "-c", ROOT / "requirements.lock", wheel], cwd=ROOT)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    image = args.image or "192.168.6.162:5000/agentic/knowledge-base:0.2.0-" + stamp
    if not re.fullmatch(r"[A-Za-z0-9._:/-]+", image) or "@" in image:
        raise ValueError("Supply a full Docker image tag")
    release = "/root/agentic/releases/" + stamp
    prepare_release(args.host, release + "/wheelhouse")
    for source, name in [(ROOT / "Dockerfile", "Dockerfile"),
                         (ROOT / ".dockerignore", ".dockerignore"), (ROOT / "scripts/remote_release.py", "remote_release.py")]:
        upload(args.host, source, release + "/" + name)

    bundle = ROOT / ".tools/wheelhouse.tar.gz"
    with tarfile.open(bundle, "w:gz") as archive_file:
        archive_file.add(wheels, arcname="wheelhouse")
    upload(args.host, bundle, release + "/wheelhouse.tar.gz")
    remote(args.host, ["tar", "-xzf", release + "/wheelhouse.tar.gz", "-C", release])

    archive = args.runtime_archive
    runtime_image = args.base_image
    if archive is None:
        try:
            remote(args.host, ["docker", "image", "inspect", runtime_image], capture_output=True)
        except subprocess.CalledProcessError:
            # The node caches an official Python image obtained through its internal registry mirror.
            cached = "192.168.6.162:8187/library/python@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76"
            try:
                if args.base_image != "python:3.12-slim-bookworm":
                    raise RuntimeError("Custom runtime requested")
                remote(args.host, ["docker", "run", "--rm", "--network", "none", "--entrypoint", "python", cached,
                                  "-c", "import sys,platform; assert sys.version_info[:2] == (3,12); "
                                        "assert platform.machine() == 'x86_64'"])
                runtime_image = cached
                print("Using verified cached official Python 3.12 runtime by immutable digest", flush=True)
            except (subprocess.CalledProcessError, RuntimeError):
                if args.base_image.startswith("python:"):
                    archive = ROOT / ".tools/python-312-amd64.tar"
                    metadata = archive.with_suffix(".json")
                    reusable = archive.is_file() and metadata.is_file()
                    if reusable:
                        info = json.loads(metadata.read_text(encoding="utf-8"))
                        reusable = (info.get("image") == args.base_image and
                                    info.get("sha256") == hashlib.sha256(archive.read_bytes()).hexdigest())
                    if not reusable:
                        fetch(archive, args.base_image)
                else:
                    remote(args.host, ["docker", "pull", args.base_image])
    if archive:
        upload(args.host, archive, release + "/runtime.tar")
        remote(args.host, ["docker", "load", "-i", release + "/runtime.tar"])
    remote(args.host, ["python3", release + "/remote_release.py", "build", "--release", release,
                      "--image", image, "--base-image", runtime_image])
    receipt = ROOT / ".tools/image.json"
    receipt.parent.mkdir(exist_ok=True)
    run(["scp", "-q", args.host + ":" + release + "/image.json", receipt])
    result = json.loads(receipt.read_text(encoding="utf-8"))
    result.update({"host": args.host, "release": release, "wheelSha256": hashlib.sha256(wheel.read_bytes()).hexdigest()})
    receipt.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("Image ready: " + result["digest"])
    print("Receipt: " + str(receipt))


if __name__ == "__main__":
    main()
