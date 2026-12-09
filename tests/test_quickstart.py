from pathlib import Path

from deltarag.interfaces.api import resolve_studio_dist
from deltarag.quickstart import prepare_local_environment


def test_local_start_uses_a_home_sqlite_database(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DELTARAG_CONFIG", raising=False)
    monkeypatch.delenv("DELTARAG_SQLITE_PATH", raising=False)
    monkeypatch.delenv("DELTARAG_CAS_DIR", raising=False)
    monkeypatch.setenv("DELTARAG_HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    home = prepare_local_environment()

    assert home == tmp_path
    assert Path(tmp_path / "deltarag.db").as_posix() in __import__("os").environ["DELTARAG_SQLITE_PATH"]
    assert (tmp_path / "blobs").is_dir()


def test_existing_config_keeps_the_caller_environment(monkeypatch, tmp_path: Path) -> None:
    config = tmp_path / "deltarag.yaml"
    config.write_text("storage:\n  backend: sqlite\n", encoding="utf-8")
    monkeypatch.setenv("DELTARAG_CONFIG", str(config))
    monkeypatch.delenv("DELTARAG_SQLITE_PATH", raising=False)

    assert prepare_local_environment() is None
    assert "DELTARAG_SQLITE_PATH" not in __import__("os").environ


def test_studio_dist_can_come_from_the_working_directory(monkeypatch, tmp_path: Path) -> None:
    studio = tmp_path / "frontend" / "dist"
    studio.mkdir(parents=True)
    (studio / "index.html").write_text("<!doctype html>", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert resolve_studio_dist() == studio.resolve()
