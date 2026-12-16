"""Start a local DeltaRAG with SQLite and the built Studio.

    deltarag
    deltarag serve

Uses ``~/.deltarag`` when the working directory has no ``deltarag.yaml``.
An existing config file or ``DELTARAG_*`` environment variable keeps its own
storage and port settings. Any other argument is a CLI subcommand.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import webbrowser
from pathlib import Path

import uvicorn

from deltarag.config import load_config
from deltarag.interfaces.api import create_app, resolve_studio_dist
from deltarag.interfaces.container_startup import configure_container_startup


def prepare_local_environment() -> Path | None:
    config = os.getenv("DELTARAG_CONFIG")
    configured = Path(config).expanduser().is_file() if config else Path("deltarag.yaml").is_file()
    if configured:
        return None
    home = Path(os.environ.get("DELTARAG_HOME", Path.home() / ".deltarag")).expanduser()
    home.mkdir(parents=True, exist_ok=True)
    (home / "blobs").mkdir(exist_ok=True)
    os.environ.setdefault("DELTARAG_SQLITE_PATH", str(home / "deltarag.db"))
    os.environ.setdefault("DELTARAG_CAS_DIR", str(home / "blobs"))
    os.environ.setdefault("DELTARAG_HOST", "127.0.0.1")
    return home


def _port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def serve_process(
    *, listen_host: str = "", port: int = 0, no_browser: bool = False, home: str = "",
) -> None:
    """Start the local API and Studio. ``listen_host`` and ``port`` override config."""
    if home:
        os.environ["DELTARAG_HOME"] = home
    if listen_host:
        os.environ["DELTARAG_HOST"] = listen_host
    if port:
        if not 1 <= port <= 65535:
            sys.stderr.write("error: invalid_argument: --port must be between 1 and 65535.\n")
            raise SystemExit(1)
        os.environ["DELTARAG_PORT"] = str(port)
    prepare_local_environment()
    cfg = load_config(apply_demo_lockdown=False)
    configure_container_startup(cfg)
    if port:
        cfg.server.port = port
    if listen_host == "0.0.0.0":
        sys.stderr.write("deltarag: listening on 0.0.0.0. This process is not limited to loopback.\n")
    previous_owner = os.environ.get("DELTARAG_LOOPBACK_OWNER")
    if cfg.server.is_loopback_bound():
        os.environ["DELTARAG_LOOPBACK_OWNER"] = "1"
    else:
        os.environ.pop("DELTARAG_LOOPBACK_OWNER", None)
    pid_path = Path(cfg.storage.sqlite_path).expanduser().resolve().parent / "serve.pid"
    pid_path.parent.mkdir(parents=True, exist_ok=True)
    pid_path.write_text(str(os.getpid()), encoding="utf-8")
    try:
        if not _port_available(cfg.server.host, cfg.server.port):
            sys.stderr.write(f"error: unavailable: Port {cfg.server.port} is already in use.\n")
            raise SystemExit(6)
        url = f"http://{cfg.server.host}:{cfg.server.port}"
        studio = resolve_studio_dist()
        print(f"DeltaRAG {url}")
        if studio is None:
            print("Studio assets were not found. The API is available; build frontend/dist to serve the interface.")
        elif not no_browser:
            threading.Timer(0.8, lambda: webbrowser.open(url)).start()
        uvicorn.run(
            create_app(config=cfg),
            host=cfg.server.host,
            port=cfg.server.port,
            reload=False,
            proxy_headers=False,
        )
    finally:
        if previous_owner is None:
            os.environ.pop("DELTARAG_LOOPBACK_OWNER", None)
        else:
            os.environ["DELTARAG_LOOPBACK_OWNER"] = previous_owner
        pid_path.unlink(missing_ok=True)


def main() -> None:
    if sys.argv[1:]:
        from deltarag.cli.main import main as cli_main

        raise SystemExit(cli_main(sys.argv[1:]))
    sys.stderr.write("deltarag: starting local Studio. `deltarag serve` is the same command.\n")
    serve_process()


if __name__ == "__main__":
    main()
