from __future__ import annotations

import io
import os
import tarfile
from pathlib import Path

import pyarrow as pa
import pytest

from cpdi_contracts import IntegrityFailure
from cpdi_search import (
    create_deterministic_archive,
    extract_deterministic_archive,
)


def error_code(error: IntegrityFailure) -> str:
    return error.to_error_detail().code


def test_archive_bytes_are_deterministic(tmp_path: Path) -> None:
    source = tmp_path / "source"
    (source / "nested").mkdir(parents=True)
    (source / "b.txt").write_text("beta", encoding="utf-8")
    (source / "nested" / "a.txt").write_text("alpha", encoding="utf-8")
    first = create_deterministic_archive(source, tmp_path / "first.tar.zst")
    second = create_deterministic_archive(source, tmp_path / "second.tar.zst")
    assert first.sha256 == second.sha256
    assert (tmp_path / "first.tar.zst").read_bytes() == (tmp_path / "second.tar.zst").read_bytes()


def test_archive_round_trip_preserves_files(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "ñ.txt").write_text("contenido", encoding="utf-8")
    create_deterministic_archive(source, tmp_path / "snapshot.tar.zst")
    restored = extract_deterministic_archive(
        tmp_path / "snapshot.tar.zst",
        tmp_path / "restored",
        maximum_expanded_bytes=1_000_000,
    )
    assert (restored / "ñ.txt").read_text(encoding="utf-8") == "contenido"


def test_archive_rejects_path_traversal(tmp_path: Path) -> None:
    raw_tar = tmp_path / "unsafe.tar"
    payload = b"owned"
    with tarfile.open(raw_tar, "w") as archive:
        member = tarfile.TarInfo("snapshot/../../outside.txt")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))
    compressed = tmp_path / "unsafe.tar.zst"
    with raw_tar.open("rb") as reader, pa.output_stream(compressed, compression="zstd") as out:
        out.write(reader.read())
    with pytest.raises(IntegrityFailure) as raised:
        extract_deterministic_archive(
            compressed,
            tmp_path / "expanded",
            maximum_expanded_bytes=1_000_000,
        )
    assert error_code(raised.value) == "SEARCH_ARCHIVE_UNSAFE"
    assert not (tmp_path / "outside.txt").exists()


def test_archive_rejects_expansion_over_limit(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "large.bin").write_bytes(os.urandom(4096))
    create_deterministic_archive(source, tmp_path / "snapshot.tar.zst")
    with pytest.raises(IntegrityFailure) as raised:
        extract_deterministic_archive(
            tmp_path / "snapshot.tar.zst",
            tmp_path / "expanded",
            maximum_expanded_bytes=64,
        )
    assert error_code(raised.value) == "SEARCH_ARCHIVE_TOO_LARGE"
