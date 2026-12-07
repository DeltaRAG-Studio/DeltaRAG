"""Interactive initializer for DeltaRAG.

Examples:
  uv run deltarag-setup
  uv run deltarag-setup --yes --profile local
  uv run deltarag-setup --yes --profile enterprise --start
  uv run deltarag-setup --yes --profile vllm --probe-vllm
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]

PROFILES = ("local", "enterprise", "vllm")


@dataclass(frozen=True)
class HostFacts:
    system: str
    machine: str
    accelerator: str  # nvidia | apple | cpu
    disk_free_gb: float
    docker: bool
    uv: bool
    pnpm: bool
    nvidia_smi: bool

    @property
    def can_run_cuda_vllm(self) -> bool:
        return self.accelerator == "nvidia" and self.docker


def disk_free_gb(path: Path = ROOT) -> float:
    usage = shutil.disk_usage(path)
    return round(usage.free / (1024**3), 1)


def classify_accelerator() -> str:
    if shutil.which("nvidia-smi"):
        return "nvidia"
    if platform.system() == "Darwin" and platform.machine() in {"arm64", "aarch64"}:
        return "apple"
    return "cpu"


def collect_host() -> HostFacts:
    return HostFacts(
        system=platform.system(),
        machine=platform.machine(),
        accelerator=classify_accelerator(),
        disk_free_gb=disk_free_gb(),
        docker=shutil.which("docker") is not None,
        uv=shutil.which("uv") is not None,
        pnpm=shutil.which("pnpm") is not None,
        nvidia_smi=shutil.which("nvidia-smi") is not None,
    )


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((host, port)) == 0


def vllm_models(accelerator: str) -> dict[str, str | bool]:
    """Model ids and endpoints the running process should call.

    CUDA uses the official Qwen3-VL pooling models. Apple Silicon vllm-metal can
    serve text pooling only, so the Apple profile points at a small MLX embedding
    model and leaves rerank / chat disabled until a server is actually up.
    """
    if accelerator == "apple":
        # PyPI vllm-metal 0.1.x can serve chat completions, not pooling embeddings.
        return {
            "embedding_provider": "mock",
            "embedding_model": "mock-qwen3-vl-embedding",
            "embedding_url": "local://mock",
            "embedding_vision": True,
            "reranker_provider": "none",
            "reranker_model": "disabled",
            "reranker_url": "local://none",
            "llm_provider": "vllm",
            "llm_model": "mlx-community/Qwen2.5-0.5B-Instruct-4bit",
            "llm_url": "http://127.0.0.1:8003/v1",
        }
    embed_port = os.getenv("VLLM_EMBED_PORT") or "18001"
    rerank_port = os.getenv("VLLM_RERANK_PORT") or "18002"
    llm_port = os.getenv("VLLM_LLM_PORT") or "18003"
    return {
        "embedding_provider": "vllm",
        "embedding_model": os.getenv("VLLM_EMBED_MODEL", "Qwen/Qwen3-VL-Embedding-2B"),
        "embedding_url": f"http://127.0.0.1:{embed_port}/v1",
        "embedding_vision": True,
        "reranker_provider": "vllm",
        "reranker_model": os.getenv("VLLM_RERANK_MODEL", "Qwen/Qwen3-VL-Reranker-2B"),
        "reranker_url": f"http://127.0.0.1:{rerank_port}/v1",
        "llm_provider": "vllm",
        "llm_model": os.getenv("VLLM_LLM_MODEL", "Qwen/Qwen2.5-7B-Instruct"),
        "llm_url": f"http://127.0.0.1:{llm_port}/v1",
    }


def render_config(profile: str, host: HostFacts) -> dict:
    if profile not in PROFILES:
        raise ValueError(f"Unknown profile {profile!r}. Choose one of {PROFILES}.")

    storage: dict = {
        "backend": "sqlite",
        "postgres_dsn": "postgresql://deltarag:deltarag@127.0.0.1:5432/deltarag",
        "sqlite_path": "./data/deltarag.db",
        "cas_dir": "./data/blobs",
        "default_embedding_dim": 1024,
        "object_store_backend": "local",
        "vector_backend": "embedded",
        "cache_backend": "memory",
        "redis_url": "redis://127.0.0.1:6379/0",
    }
    embedding: dict = {
        "provider": "mock",
        "model": "mock-qwen3-vl-embedding",
        "base_url": "local://mock",
        "dimensions": 1024,
        "supports_vision": True,
    }
    reranker: dict = {
        "provider": "mock",
        "model": "mock-qwen3-vl-rerank",
        "base_url": "local://mock",
        "supports_vision": True,
    }
    llm: dict = {
        "provider": "none",
        "model": "disabled",
        "base_url": "http://127.0.0.1:8003/v1",
    }

    if profile in {"enterprise", "vllm"}:
        postgres_port = os.getenv("POSTGRES_PORT") or "15432"
        redis_port = os.getenv("REDIS_PORT") or "16379"
        storage["backend"] = "postgres"
        storage["cache_backend"] = "redis"
        storage["postgres_dsn"] = f"postgresql://deltarag:deltarag@127.0.0.1:{postgres_port}/deltarag"
        storage["redis_url"] = f"redis://127.0.0.1:{redis_port}/0"

    if profile == "vllm":
        models = vllm_models(host.accelerator)
        embedding = {
            "provider": models["embedding_provider"],
            "model": models["embedding_model"],
            "base_url": models["embedding_url"],
            "dimensions": 1024,
            "supports_vision": models["embedding_vision"],
        }
        reranker = {
            "provider": models["reranker_provider"],
            "model": models["reranker_model"],
            "base_url": models["reranker_url"],
            "supports_vision": host.accelerator == "nvidia",
        }
        llm = {
            "provider": models["llm_provider"],
            "model": models["llm_model"],
            "base_url": models["llm_url"],
        }

    return {
        "storage": storage,
        "parser": {"backend": "docling", "enable_page_skip": True},
        "models": {"embedding": embedding, "reranker": reranker, "llm": llm},
        "server": {"host": "127.0.0.1", "port": 8000},
    }


def config_yaml(profile: str, host: HostFacts) -> str:
    header = (
        "# Generated by `uv run deltarag-setup`. Safe to edit.\n"
        f"# profile: {profile}  accelerator: {host.accelerator}\n"
    )
    body = yaml.safe_dump(render_config(profile, host), sort_keys=False, allow_unicode=True)
    return header + body


def vllm_launch_plan(host: HostFacts) -> list[str]:
    """Human-readable commands for the accelerator we actually detected."""
    if host.can_run_cuda_vllm:
        models = vllm_models(host.accelerator)
        return [
            "docker compose --profile vllm up -d vllm-embedding vllm-reranker vllm-llm",
            *(f"curl -sf {models[key]}/models" for key in ("embedding_url", "reranker_url", "llm_url")),
        ]
    if host.accelerator == "apple":
        return [
            "uv sync --extra metal",
            (
                "vllm-metal --model mlx-community/Qwen2.5-0.5B-Instruct-4bit "
                "--host 127.0.0.1 --port 8003"
            ),
            (
                "curl http://127.0.0.1:8003/v1/chat/completions "
                "-H 'Content-Type: application/json' "
                "-d '{\"model\":\"mlx-community/Qwen2.5-0.5B-Instruct-4bit\","
                "\"messages\":[{\"role\":\"user\",\"content\":\"ping\"}]}'"
            ),
            "PyPI vllm-metal 0.1.x is chat-only. It does not serve /v1/embeddings or /v1/rerank.",
            "Qwen3-VL-Embedding still needs NVIDIA vLLM: docker compose --profile vllm up -d",
        ]
    return [
        "No NVIDIA GPU and no Apple Silicon Metal backend detected.",
        "Point models.embedding.base_url at an existing vLLM server, or run this on a CUDA machine.",
    ]


def _run(cmd: list[str], *, cwd: Path = ROOT) -> int:
    print("+", " ".join(cmd), flush=True)
    return subprocess.call(cmd, cwd=cwd)


def _ask(prompt: str, default: str, *, assume_yes: bool) -> str:
    if assume_yes:
        print(f"{prompt} [{default}]")
        return default
    if not sys.stdin.isatty():
        return default
    raw = input(f"{prompt} [{default}]: ").strip()
    return raw or default


def _ask_yes(prompt: str, *, default: bool, assume_yes: bool) -> bool:
    if assume_yes:
        print(f"{prompt} [{'Y/n' if default else 'y/N'}] -> {'yes' if default else 'no'}")
        return default
    if not sys.stdin.isatty():
        return default
    hint = "Y/n" if default else "y/N"
    raw = input(f"{prompt} [{hint}]: ").strip().lower()
    if not raw:
        return default
    return raw in {"y", "yes", "1"}


def write_config(profile: str, host: HostFacts, *, force: bool, assume_yes: bool) -> Path:
    target = ROOT / "deltarag.yaml"
    if target.exists() and not force:
        replace = _ask_yes(f"{target.name} already exists. Overwrite?", default=False, assume_yes=assume_yes)
        if not replace:
            print(f"Kept existing {target}")
            return target
    target.write_text(config_yaml(profile, host), encoding="utf-8")
    print(f"Wrote {target}")
    return target


def start_enterprise_stack() -> int:
    return _run([
        "docker", "compose", "--profile", "enterprise", "up", "-d",
        "paradedb", "rustfs", "qdrant", "redis",
    ])


def probe_vllm(host: HostFacts, *, allow_download: bool) -> int:
    """Try to start vLLM on this machine and print why it stopped."""
    print("vLLM launch plan:")
    for line in vllm_launch_plan(host):
        print(f"  {line}")

    if host.can_run_cuda_vllm:
        if host.disk_free_gb < 20 and not allow_download:
            print(
                f"Refusing to pull the CUDA vLLM image: only {host.disk_free_gb} GB free. "
                "Re-run with --allow-download after freeing disk."
            )
            return 2
        code = _run(
            ["docker", "compose", "--profile", "vllm", "up", "-d", "vllm-embedding", "vllm-reranker", "vllm-llm"]
        )
        return code

    if host.accelerator == "apple":
        print(
            "This Mac is Apple Silicon. The official vllm/vllm-openai image needs NVIDIA CUDA "
            "and will not start under Docker Desktop here."
        )
        print(
            "The PyPI package vllm-metal 0.1.x speaks /v1/chat/completions only. "
            "It does not implement /v1/embeddings or /v1/rerank, so Qwen3-VL-Embedding "
            "and the VL reranker still need an NVIDIA GPU."
        )
        if host.disk_free_gb < 6:
            print(
                f"Not downloading a chat model: {host.disk_free_gb} GB free is too low "
                "(need about 6 GB of headroom for a 0.5B 4-bit MLX checkpoint)."
            )
            return 2
        if not allow_download:
            print(
                "Dry probe only. Re-run with --allow-download --start-vllm to install "
                "vllm-metal and serve a small chat model on :8003."
            )
            return 2
        if shutil.which("uv") is None:
            print("uv is not on PATH, so vllm-metal was not installed.")
            return 1
        code = _run(["uv", "sync", "--python", "3.12", "--extra", "metal"])
        if code != 0:
            print("vllm-metal install failed. The CUDA vLLM image is not usable on this Mac.")
            return code
        cmd = [
            sys.executable,
            "-m",
            "vllm_metal.server",
            "--model",
            "mlx-community/Qwen2.5-0.5B-Instruct-4bit",
            "--host",
            "127.0.0.1",
            "--port",
            "8003",
        ]
        print("+", " ".join(cmd))
        print("Starting the Metal chat server in the foreground. Stop it with Ctrl+C.")
        return subprocess.call(cmd, cwd=ROOT)

    print("No supported GPU backend. DeltaRAG can still call a remote vLLM base URL.")
    return 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deltarag-setup",
        description="Initialize DeltaRAG: write deltarag.yaml, start Docker, and optionally probe vLLM.",
    )
    parser.add_argument("--profile", choices=PROFILES, help="local, enterprise, or vllm")
    parser.add_argument("--yes", action="store_true", help="Accept defaults and do not prompt")
    parser.add_argument("--force-config", action="store_true", help="Overwrite deltarag.yaml")
    parser.add_argument("--sync", action="store_true", help="uv sync the matching extras")
    parser.add_argument("--start", action="store_true", help="Start the selected Docker services")
    parser.add_argument("--start-api", action="store_true", help="Start deltarag-api in the foreground")
    parser.add_argument("--start-ui", action="store_true", help="Start the Vite studio in the foreground")
    parser.add_argument("--probe-vllm", action="store_true", help="Print the vLLM plan and try to start it")
    parser.add_argument("--start-vllm", action="store_true", help="Alias of --probe-vllm")
    parser.add_argument(
        "--allow-download",
        action="store_true",
        help="Permit pulling the vLLM image or the Apple Metal model",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    host = collect_host()
    assume_yes = args.yes or not sys.stdin.isatty()

    print(
        f"DeltaRAG setup  {host.system} {host.machine}  "
        f"accelerator={host.accelerator}  disk_free={host.disk_free_gb}GB  "
        f"docker={'yes' if host.docker else 'no'}"
    )

    profile = args.profile or _ask("Profile (local / enterprise / vllm)", "local", assume_yes=assume_yes)
    if profile not in PROFILES:
        print(f"Unknown profile {profile!r}. Use local, enterprise, or vllm.")
        raise SystemExit(2)

    if profile == "vllm" and host.accelerator == "apple":
        print(
            "vLLM profile on Apple Silicon keeps mock embeddings and points chat at "
            "vllm-metal on :8003. Multimodal Qwen3-VL embedding still needs an NVIDIA GPU."
        )

    do_sync = args.sync or _ask_yes("Install Python dependencies with uv?", default=True, assume_yes=assume_yes)
    if do_sync:
        if not host.uv:
            print("uv was not found on PATH. Install it from https://docs.astral.sh/uv/ and re-run.")
            raise SystemExit(1)
        extras = ["--extra", "dev"]
        if profile in {"enterprise", "vllm"}:
            extras += ["--extra", "postgres", "--extra", "redis"]
        if profile == "vllm" and host.accelerator == "apple":
            extras += ["--extra", "metal"]
        code = _run(["uv", "sync", "--python", "3.12", *extras])
        if code != 0:
            raise SystemExit(code)

    write_config(profile, host, force=args.force_config, assume_yes=assume_yes)

    do_start = args.start or (
        profile in {"enterprise", "vllm"}
        and _ask_yes("Start ParadeDB / Redis / Qdrant / RustFS?", default=True, assume_yes=assume_yes)
    )
    if do_start:
        if not host.docker:
            print("Docker is not installed, so the enterprise containers were not started.")
            raise SystemExit(1)
        code = start_enterprise_stack()
        if code != 0:
            raise SystemExit(code)

    explicit_probe = args.probe_vllm or args.start_vllm
    if explicit_probe or (
        profile == "vllm" and _ask_yes("Probe / start vLLM now?", default=False, assume_yes=assume_yes)
    ):
        code = probe_vllm(host, allow_download=args.allow_download)
        if explicit_probe or code not in {0, 2}:
            raise SystemExit(code)

    if args.start_ui:
        if port_open(5173):
            print("Studio is already listening on http://127.0.0.1:5173/")
        else:
            raise SystemExit(_run(["pnpm", "--dir", "frontend", "dev", "--host", "127.0.0.1", "--port", "5173"]))

    if args.start_api:
        if port_open(8000):
            print("API is already listening on http://127.0.0.1:8000/")
        else:
            raise SystemExit(_run(["uv", "run", "deltarag-api"]))

    print("Done. Studio: http://127.0.0.1:5173/   API: http://127.0.0.1:8000/")


if __name__ == "__main__":
    main()
