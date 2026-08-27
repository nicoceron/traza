"""Safe archive inventory and selected-member extraction."""

from __future__ import annotations

import mimetypes
import shutil
import stat
import tarfile
import zipfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

import pyarrow as pa

from cpdi_contracts import (
    ArchiveMemberInspection,
    LocalArtifact,
    ParsedBatch,
    ParseInspection,
    ParserPlan,
    ResourceLimitExceeded,
    UnsupportedResource,
)
from cpdi_parsers.base import BaseParser

_ARCHIVE_SUFFIXES = {".zip", ".tar", ".tgz", ".gz", ".bz2", ".xz"}


def _path_rejection(name: str, maximum_depth: int) -> str | None:
    if "\x00" in name or "\\" in name:
        return "ARCHIVE_PATH_UNSAFE"
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts:
        return "ARCHIVE_PATH_TRAVERSAL"
    if len([part for part in path.parts if part not in {"", "."}]) > maximum_depth:
        return "ARCHIVE_PATH_DEPTH_EXCEEDED"
    return None


def _limits(plan: ParserPlan) -> tuple[int, int, float, int]:
    options = plan.format_options
    return (
        int(options.get("max_archive_members", 1000)),
        int(options.get("max_expanded_bytes", 1_000_000_000)),
        float(options.get("max_compression_ratio", 100.0)),
        int(options.get("max_archive_path_depth", 16)),
    )


class ArchiveParser(BaseParser):
    parser_id = "archive"
    supported_media_types = frozenset(
        {"application/zip", "application/x-tar", "application/gzip", "application/x-gzip"}
    )
    supported_extensions = frozenset(_ARCHIVE_SUFFIXES)

    @staticmethod
    def _zip_inventory(
        path: Path, max_members: int, max_bytes: int, max_ratio: float, max_depth: int
    ) -> list[ArchiveMemberInspection]:
        inspections: list[ArchiveMemberInspection] = []
        total = 0
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > max_members:
                raise ResourceLimitExceeded(
                    "Archive member count exceeded its limit.", code="ARCHIVE_MEMBER_LIMIT"
                )
            for info in infos:
                total += info.file_size
                rejection = _path_rejection(info.filename, max_depth)
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode):
                    rejection = rejection or "ARCHIVE_LINK_FORBIDDEN"
                ratio = info.file_size / max(1, info.compress_size)
                if ratio > max_ratio:
                    rejection = rejection or "ARCHIVE_COMPRESSION_RATIO_EXCEEDED"
                if total > max_bytes:
                    rejection = rejection or "ARCHIVE_EXPANDED_BYTES_EXCEEDED"
                inspections.append(
                    ArchiveMemberInspection(
                        member_path=info.filename,
                        compressed_size=info.compress_size,
                        uncompressed_size=info.file_size,
                        media_type=mimetypes.guess_type(info.filename)[0],
                        safe=rejection is None and not info.is_dir(),
                        rejection_code=rejection,
                    )
                )
        return inspections

    @staticmethod
    def _tar_inventory(
        path: Path, max_members: int, max_bytes: int, max_ratio: float, max_depth: int
    ) -> list[ArchiveMemberInspection]:
        inspections: list[ArchiveMemberInspection] = []
        total = 0
        with tarfile.open(path, mode="r:*") as archive:
            members = archive.getmembers()
            if len(members) > max_members:
                raise ResourceLimitExceeded(
                    "Archive member count exceeded its limit.", code="ARCHIVE_MEMBER_LIMIT"
                )
            for member in members:
                total += member.size
                rejection = _path_rejection(member.name, max_depth)
                if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                    rejection = rejection or "ARCHIVE_SPECIAL_FILE_FORBIDDEN"
                if total > max_bytes:
                    rejection = rejection or "ARCHIVE_EXPANDED_BYTES_EXCEEDED"
                inspections.append(
                    ArchiveMemberInspection(
                        member_path=member.name,
                        compressed_size=None,
                        uncompressed_size=member.size,
                        media_type=mimetypes.guess_type(member.name)[0],
                        safe=rejection is None and member.isfile(),
                        rejection_code=rejection,
                    )
                )
        if path.stat().st_size and total / path.stat().st_size > max_ratio:
            return [
                item.model_copy(
                    update={
                        "safe": False,
                        "rejection_code": item.rejection_code
                        or "ARCHIVE_COMPRESSION_RATIO_EXCEEDED",
                    }
                )
                for item in inspections
            ]
        return inspections

    def inventory(self, artifact: LocalArtifact, plan: ParserPlan) -> list[ArchiveMemberInspection]:
        limits = _limits(plan)
        try:
            if zipfile.is_zipfile(artifact.local_path):
                return self._zip_inventory(artifact.local_path, *limits)
            if tarfile.is_tarfile(artifact.local_path):
                return self._tar_inventory(artifact.local_path, *limits)
        except (zipfile.BadZipFile, tarfile.TarError, OSError) as error:
            raise UnsupportedResource(
                "Archive could not be inventoried.", code="ARCHIVE_INVALID"
            ) from error
        raise UnsupportedResource("Archive format is unsupported.", code="ARCHIVE_UNSUPPORTED")

    def inspect(self, artifact: LocalArtifact) -> ParseInspection:
        confidence = 0.0
        try:
            if zipfile.is_zipfile(artifact.local_path):
                with zipfile.ZipFile(artifact.local_path) as archive:
                    names = set(archive.namelist())
                    office_package = "xl/workbook.xml" in names
                    if "mimetype" in names:
                        with archive.open("mimetype") as stream:
                            office_package = office_package or (
                                stream.read(128)
                                == b"application/vnd.oasis.opendocument.spreadsheet"
                            )
                confidence = 0.6 if office_package else 0.99
            elif tarfile.is_tarfile(artifact.local_path):
                confidence = 0.99
        except OSError:
            pass
        if (
            not confidence
            and Path(artifact.filename).suffix.casefold() in self.supported_extensions
        ):
            confidence = 0.4
        return ParseInspection(
            parser_id=self.parser_id,
            confidence=confidence,
            detected_media_type=artifact.media_type,
            detected_encoding=None,
        )

    def parse(self, artifact: LocalArtifact, plan: ParserPlan) -> Iterator[ParsedBatch]:
        self._reset_metrics()
        inventory = self.inventory(artifact, plan)
        rejected = [item for item in inventory if item.rejection_code]
        self.metrics.rows_quarantined = len(rejected)
        if rejected:
            self.metrics.warning_codes.append("ARCHIVE_MEMBERS_REJECTED")
        rows = [item.model_dump(mode="json") for item in inventory]
        table = pa.Table.from_pylist(rows)
        yield from self._emit(artifact, plan, table.to_batches(max_chunksize=plan.batch_rows))

    def extract_selected(
        self,
        artifact: LocalArtifact,
        plan: ParserPlan,
        destination: Path,
    ) -> tuple[Path, ...]:
        destination = Path(destination).resolve(strict=False)
        destination.mkdir(parents=True, exist_ok=True)
        inventory = {item.member_path: item for item in self.inventory(artifact, plan)}
        selected = plan.selected_members
        if not selected:
            return ()
        for name in selected:
            if name not in inventory:
                raise UnsupportedResource(
                    "Selected archive member is missing.", code="MEMBER_NOT_FOUND"
                )
            if not inventory[name].safe:
                raise UnsupportedResource(
                    "Selected archive member is unsafe.", code="MEMBER_UNSAFE"
                )
        extracted: list[Path] = []
        if zipfile.is_zipfile(artifact.local_path):
            with zipfile.ZipFile(artifact.local_path) as archive:
                for name in selected:
                    target = (destination / PurePosixPath(name)).resolve(strict=False)
                    if not target.is_relative_to(destination):
                        raise UnsupportedResource(
                            "Archive target escaped workspace.", code="MEMBER_UNSAFE"
                        )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(name) as source, target.open("xb") as output:
                        shutil.copyfileobj(source, output, length=1024 * 1024)
                    extracted.append(target)
        else:
            with tarfile.open(artifact.local_path, mode="r:*") as archive:
                for name in selected:
                    member = archive.getmember(name)
                    source = archive.extractfile(member)
                    if source is None:
                        raise UnsupportedResource(
                            "Archive member has no bytes.", code="MEMBER_UNSAFE"
                        )
                    target = (destination / PurePosixPath(name)).resolve(strict=False)
                    if not target.is_relative_to(destination):
                        raise UnsupportedResource(
                            "Archive target escaped workspace.", code="MEMBER_UNSAFE"
                        )
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with source, target.open("xb") as output:
                        shutil.copyfileobj(source, output, length=1024 * 1024)
                    extracted.append(target)
        return tuple(extracted)


__all__ = ["ArchiveParser"]
