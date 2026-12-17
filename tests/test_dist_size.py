from pathlib import Path

from deltarag.dist_size import package_size_notes


def test_package_size_notes_lists_wheels_and_archives(tmp_path: Path) -> None:
    (tmp_path / "deltarag-0.3.8-py3-none-any.whl").write_bytes(b"abc")
    (tmp_path / "deltarag-0.3.8.tar.gz").write_bytes(b"abcd")
    (tmp_path / "notes.txt").write_text("skip", encoding="utf-8")
    text = package_size_notes(tmp_path)
    assert "`deltarag-0.3.8-py3-none-any.whl`: 3 bytes" in text
    assert "`deltarag-0.3.8.tar.gz`: 4 bytes" in text
    assert "notes.txt" not in text
    empty = tmp_path / "empty"
    empty.mkdir()
    assert package_size_notes(empty) == ""
