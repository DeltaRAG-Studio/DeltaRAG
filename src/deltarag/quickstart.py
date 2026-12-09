"""Start a local DeltaRAG with SQLite and the built Studio.

    deltarag

Uses ``~/.deltarag`` when the working directory has no ``deltarag.yaml``.
An existing config file or ``DELTARAG_*`` environment variable keeps its own
storage and port settings.
"""

from __future__ import annotations

import os
import threading
import webbrowser
from pathlib import Path

import uvicorn

from deltarag.config import load_config
from deltarag.engine.service import DeltaRAGService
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


def main() -> None:
    prepare_local_environment()
    cfg = load_config()
    configure_container_startup(cfg)
    url = f"http://{cfg.server.host}:{cfg.server.port}"
    studio = resolve_studio_dist()
    print(f"DeltaRAG {url}")
    if studio is None:
        print("Studio assets were not found. The API is available; build frontend/dist to serve the interface.")
    else:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    uvicorn.run(
        create_app(DeltaRAGService(cfg)),
        host=cfg.server.host,
        port=cfg.server.port,
        reload=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
