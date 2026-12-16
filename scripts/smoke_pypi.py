"""Run with the isolated install's Python (-I), outside the source tree."""

import argparse
import importlib.metadata
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def smoke(version: str) -> None:
    import deltarag

    if not Path(deltarag.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
        raise RuntimeError("package imported from outside the smoke environment")
    dist = importlib.metadata.distribution("deltarag")
    if not dist.version == deltarag.__version__ == version:
        raise RuntimeError("installed metadata / runtime version mismatch")
    commands = {ep.name: ep for ep in dist.entry_points if ep.group == "console_scripts"}
    for name in ("deltarag", "deltarag-api", "deltarag-setup", "deltarag-mcp"):
        if not callable(commands[name].load()):
            raise TypeError(f"invalid entry point: {name}")
    scripts = Path(sys.executable).parent
    for name in ("deltarag-setup", "deltarag-mcp"):
        subprocess.run(
            [scripts / name, "--help"], check=True, timeout=45, stdout=subprocess.DEVNULL
        )

    # The current bare command starts Studio, even for --help. Test the actual user path.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with subprocess.Popen(
        [scripts / "deltarag"],
        env={
            **os.environ,
            "DELTARAG_HOST": "127.0.0.1",
            "DELTARAG_PORT": str(port),
            "BROWSER": "/usr/bin/true %s",
        },
    ) as server:
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError("deltarag exited during startup")
                try:
                    with urllib.request.urlopen(url + "/api/v1/system/health", timeout=3) as resp:
                        if json.load(resp)["status"] == "ok":
                            break
                except (urllib.error.URLError, TimeoutError):
                    pass
                time.sleep(0.5)
            else:
                raise RuntimeError("deltarag did not become healthy")
            with urllib.request.urlopen(url + "/", timeout=5) as resp:
                if b'id="root"' not in resp.read():
                    raise RuntimeError("Studio not served")
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
    print(f"deltarag {version} on {sys.version.split()[0]}: entry points, CLI, health, Studio OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    args = parser.parse_args()
    os.environ["DELTARAG_HOME"] = str(Path.cwd() / "home")
    smoke(args.version)
