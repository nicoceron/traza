"""Portable retained-metadata closure; local POSIX files only, no source acquisition.

Export is an inventory for review, not privacy/semantic approval. Verify before
tests/builds; hydrate only into a quiescent checkout from a trusted local mount.
No archive extraction, network, SQLite execution, deletion or replacement.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

VERSION = "cpdi-retained-metadata/1"
ROOTS = ("source-foundation", "survey-discovery")
INDEXES = {
    "source-foundation/coverage-matrix/coverage-matrix.sqlite3",
    "survey-discovery/search.sqlite3",
}
REQUIRED = INDEXES | {
    "source-foundation/manifest.json",
    "source-foundation/resources.jsonl.gz",
    "source-foundation/coverage-matrix/manifest.json",
    "survey-discovery/manifest.json",
    "survey-discovery/studies.jsonl.gz",
}
TRANSIENT = "source-foundation/gap-profiles/.queue.lock"
MAX_FILES = 4096
MAX_BYTES = 4 << 30
MAX_JSON = 1_000_000
CHUNK = 1 << 20
SHA = re.compile(r"[a-f0-9]{64}\Z")
COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")


class Refused(ValueError):
    """Safe code only: do not expose exception payloads or arbitrary paths."""


def require(condition, code):
    if not condition:
        raise Refused(code)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def relative(name, *, directory=False):
    require(isinstance(name, str), "PATH_REJECTED")
    parts = name.split("/")
    require(
        1 <= len(parts) <= 10
        and parts[0] in ROOTS
        and all(COMPONENT.fullmatch(p) and p not in {".", ".."} for p in parts),
        "PATH_REJECTED",
    )
    require(
        not any(word in name.lower() for word in ("secret", "credential", "password", "private"))
        and not re.search(r"(?:^|[/_.-])(?:rues|company|token)(?:$|[/_.-])", name.lower()),
        "PRIVATE_OR_COMPANY_SCOPE_REJECTED",
    )
    if not directory:
        require(len(parts) >= 2, "PATH_REJECTED")
        require(
            name in INDEXES or name.endswith((".json", ".jsonl.gz", ".md")),
            "FILE_KIND_REJECTED",
        )
    return parts


@contextmanager
def directory(path):
    """Open each ancestor without following symlinks; supports macOS/Linux."""
    require(os.name == "posix", "POSIX_REQUIRED")
    raw = os.fspath(path)
    require("://" not in raw and ".." not in Path(raw).parts, "LOCAL_ROOT_REQUIRED")
    absolute = Path(os.path.abspath(raw))
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in absolute.parts[1:]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def parent(root_fd, parts, *, create=False):
    fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def fingerprint(item):
    return (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)


def bindings(root_fd, names):
    result = {}
    for name in names:
        parts = relative(name)
        with parent(root_fd, parts) as fd:
            item = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
            require(stat.S_ISREG(item.st_mode), "REGULAR_FILE_REQUIRED")
            result[name] = fingerprint(item)
    return result


def read_file(root_fd, name, *, expected=None, destination_fd=None, small=False):
    parts = relative(name)
    with parent(root_fd, parts) as fd:
        source = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            before = os.fstat(source)
            require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1, "REGULAR_FILE_REQUIRED")
            require(before.st_size <= (MAX_JSON if small else MAX_BYTES), "FILE_SIZE_LIMIT")
            if expected is not None:
                require(before.st_size == expected["bytes"], "ARTIFACT_SIZE_MISMATCH")
            digest = hashlib.sha256()
            content = bytearray()
            total = 0
            while block := os.read(source, CHUNK):
                total += len(block)
                require(total <= before.st_size, "SOURCE_CHANGED_DURING_READ")
                digest.update(block)
                if small:
                    content.extend(block)
                if destination_fd is not None:
                    remaining = memoryview(block)
                    while remaining:
                        written = os.write(destination_fd, remaining)
                        require(written > 0, "COPY_WRITE_FAILED")
                        remaining = remaining[written:]
            require(
                total == before.st_size
                and fingerprint(before) == fingerprint(os.fstat(source))
                and fingerprint(before)
                == fingerprint(os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)),
                "SOURCE_CHANGED_DURING_READ",
            )
            result = {"bytes": total, "sha256": digest.hexdigest()}
            if expected is not None:
                require(result == expected, "ARTIFACT_HASH_MISMATCH")
            return (result, bytes(content)) if small else result
        finally:
            os.close(source)


def inventory(root_fd, *, allow_missing=False):
    found = []
    entries = 0

    def walk(fd, prefix):
        nonlocal entries
        # Bound enumeration as well as retained files; no recursive glob/following.
        with os.scandir(fd) as iterator:
            for entry in iterator:
                entries += 1
                require(entries <= MAX_FILES * 2, "ENTRY_LIMIT")
                name = prefix + "/" + entry.name
                item = entry.stat(follow_symlinks=False)
                if entry.name == ".scratch":
                    require(stat.S_ISDIR(item.st_mode), "PRIVATE_SCRATCH_PRESENT")
                    scratch = os.open(
                        entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
                    )
                    try:
                        with os.scandir(scratch) as contents:
                            require(next(contents, None) is None, "PRIVATE_SCRATCH_PRESENT")
                    finally:
                        os.close(scratch)
                    continue
                if name == TRANSIENT:
                    require(stat.S_ISREG(item.st_mode) and item.st_size == 0, "LOCK_NOT_EMPTY")
                    continue
                require(not stat.S_ISLNK(item.st_mode), "SYMLINK_REJECTED")
                if stat.S_ISDIR(item.st_mode):
                    relative(name, directory=True)
                    child = os.open(
                        entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
                    )
                    try:
                        walk(child, name)
                    finally:
                        os.close(child)
                else:
                    relative(name)
                    require(stat.S_ISREG(item.st_mode), "REGULAR_FILE_REQUIRED")
                    found.append(name)
                    require(len(found) <= MAX_FILES, "FILE_COUNT_LIMIT")

    for name in ROOTS:
        try:
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
        except FileNotFoundError:
            if allow_missing:
                continue
            raise Refused("RETAINED_ROOT_MISSING_RUN_HYDRATE") from None
        try:
            walk(fd, name)
        finally:
            os.close(fd)
    return sorted(found)


def validate_contract(value):
    require(
        isinstance(value, dict) and set(value) == {"version", "roots", "files", "total_bytes"},
        "MANIFEST_SCHEMA_INVALID",
    )
    require(value["version"] == VERSION and value["roots"] == list(ROOTS), "MANIFEST_SCOPE_INVALID")
    files = value["files"]
    require(
        isinstance(files, dict) and REQUIRED <= files.keys() and len(files) <= MAX_FILES,
        "MANIFEST_CLOSURE_INCOMPLETE",
    )
    for name, record in files.items():
        relative(name)
        require(
            isinstance(record, dict) and set(record) == {"bytes", "sha256"}, "FILE_RECORD_INVALID"
        )
        require(
            type(record["bytes"]) is int and 0 <= record["bytes"] <= MAX_BYTES, "FILE_SIZE_LIMIT"
        )
        require(
            isinstance(record["sha256"], str) and SHA.fullmatch(record["sha256"]),
            "FILE_HASH_INVALID",
        )
    total = sum(r["bytes"] for r in files.values())
    require(
        type(value["total_bytes"]) is int and value["total_bytes"] == total <= MAX_BYTES,
        "TOTAL_SIZE_LIMIT",
    )
    return files


def declared_closure(root_fd, files):
    """Check local producer artifact links, not historical external input claims."""
    for name in files:
        if not name.endswith("/manifest.json"):
            continue
        _, raw = read_file(root_fd, name, expected=files[name], small=True)
        value = json.loads(raw, object_pairs_hook=unique_pairs)
        require(isinstance(value, dict), "PRODUCER_MANIFEST_INVALID")
        for key in ("files", "artifacts"):
            declarations = value.get(key, {})
            require(isinstance(declarations, dict), "PRODUCER_MANIFEST_INVALID")
            for child, record in declarations.items():
                if not isinstance(record, dict) or "sha256" not in record:
                    continue
                target = str(PurePosixPath(name).parent / child)
                relative(target)
                require(target in files, "DECLARED_ARTIFACT_MISSING")
                require(files[target]["sha256"] == record["sha256"], "PRODUCER_HASH_MISMATCH")
                if "bytes" in record:
                    require(files[target]["bytes"] == record["bytes"], "PRODUCER_SIZE_MISMATCH")
        for key in ("component_manifest_sha256", "enrichment_manifest_sha256"):
            components = value.get(key, {})
            require(isinstance(components, dict), "PRODUCER_MANIFEST_INVALID")
            for child, digest in components.items():
                # verify_source_gap_profiles writes component locators relative
                # to the foundation root, not its gap-verification output dir.
                base = PurePosixPath(name).parent
                if name == "source-foundation/gap-verification/manifest.json":
                    require(
                        value.get("version") == "source-foundation-gap-verification/1",
                        "PRODUCER_MANIFEST_INVALID",
                    )
                    base = PurePosixPath("source-foundation")
                target = str(base / child / "manifest.json")
                relative(target)
                require(
                    target in files and files[target]["sha256"] == digest,
                    "PRODUCER_COMPONENT_MISMATCH",
                )


def export_manifest(data_root):
    with directory(data_root) as fd:
        names = inventory(fd)
        before = bindings(fd, names)
        files = {}
        total = 0
        for name in names:
            files[name] = read_file(fd, name)
            total += files[name]["bytes"]
            require(total <= MAX_BYTES, "TOTAL_SIZE_LIMIT")
        value = {"version": VERSION, "roots": list(ROOTS), "files": files, "total_bytes": total}
        validate_contract(value)
        declared_closure(fd, files)
        require(
            inventory(fd) == names and bindings(fd, names) == before, "SOURCE_INVENTORY_CHANGED"
        )
        return value


def load_manifest(path, expected_sha256):
    require(
        isinstance(expected_sha256, str) and SHA.fullmatch(expected_sha256),
        "MANIFEST_TRUST_PIN_REQUIRED",
    )
    with directory(Path(path).parent) as fd:
        source = os.open(Path(path).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            item = os.fstat(source)
            require(stat.S_ISREG(item.st_mode) and item.st_size <= MAX_JSON, "MANIFEST_SIZE_LIMIT")
            blocks = bytearray()
            while block := os.read(source, min(CHUNK, MAX_JSON + 1 - len(blocks))):
                blocks.extend(block)
                require(len(blocks) <= MAX_JSON, "MANIFEST_SIZE_LIMIT")
            raw = bytes(blocks)
            require(
                len(raw) == item.st_size and fingerprint(os.fstat(source)) == fingerprint(item),
                "MANIFEST_READ_FAILED",
            )
        finally:
            os.close(source)
    require(hashlib.sha256(raw).hexdigest() == expected_sha256, "MANIFEST_HASH_MISMATCH")
    value = json.loads(raw, object_pairs_hook=unique_pairs)
    validate_contract(value)
    return value


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "DUPLICATE_MANIFEST_KEY")
        result[key] = value
    return result


def verify(data_root, manifest):
    files = validate_contract(manifest)
    with directory(data_root) as fd:
        names = inventory(fd)
        require(set(names) == set(files), "ARTIFACT_SET_MISMATCH_RUN_HYDRATE_OR_INSPECT")
        before = bindings(fd, names)
        for name, record in files.items():
            read_file(fd, name, expected=record)
        declared_closure(fd, files)
        require(
            inventory(fd) == names and bindings(fd, names) == before, "SOURCE_INVENTORY_CHANGED"
        )
    return {"status": "verified", "files": len(files), "bytes": manifest["total_bytes"]}


def hydrate(source_root, destination_root, manifest):
    files = validate_contract(manifest)
    verify(source_root, manifest)  # Complete source acceptance before destination writes.
    with directory(source_root) as source, directory(destination_root) as destination:
        require(
            fingerprint(os.fstat(source))[:2] != fingerprint(os.fstat(destination))[:2],
            "SOURCE_EQUALS_DESTINATION",
        )
        existing = inventory(destination, allow_missing=True)
        require(set(existing) <= files.keys(), "DESTINATION_EXTRA_FILES")
        for name in existing:
            read_file(destination, name, expected=files[name])
        missing = sorted(files.keys() - set(existing))
        require(
            os.fstatvfs(destination).f_bavail * os.fstatvfs(destination).f_frsize
            >= sum(files[n]["bytes"] for n in missing) + (64 << 20),
            "DESTINATION_SPACE_LOW",
        )
        for name in missing:
            parts = relative(name)
            with parent(destination, parts, create=True) as target:
                out = os.open(
                    parts[-1],
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=target,
                )
                try:
                    read_file(source, name, expected=files[name], destination_fd=out)
                    os.fsync(out)
                finally:
                    os.close(out)
                os.fsync(target)
    result = verify(destination_root, manifest)
    return {
        **result,
        "status": "hydrated_and_verified",
        "copied_files": len(missing),
        "preserved_existing_files": len(existing),
    }


def write_manifest(path, value):
    raw = (canonical(value) + "\n").encode()
    require(len(raw) <= MAX_JSON, "MANIFEST_SIZE_LIMIT")
    with directory(Path(path).parent) as parent_fd:
        fd = os.open(
            Path(path).name,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=parent_fd,
        )
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    return hashlib.sha256(raw).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    export = sub.add_parser("export", help="Export current local closure for independent review")
    export.add_argument("--data-root", type=Path, required=True)
    export.add_argument("--output", type=Path, required=True)
    for action in ("verify", "hydrate"):
        command = sub.add_parser(action)
        command.add_argument("--data-root", type=Path, required=True)
        command.add_argument("--manifest", type=Path, required=True)
        command.add_argument("--manifest-sha256", required=True)
        if action == "hydrate":
            command.add_argument("--source-root", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "export":
            value = export_manifest(args.data_root)
            result = {
                "status": "exported_for_review",
                "files": len(value["files"]),
                "bytes": value["total_bytes"],
                "manifest_sha256": write_manifest(args.output, value),
            }
        else:
            value = load_manifest(args.manifest, args.manifest_sha256)
            result = (
                verify(args.data_root, value)
                if args.action == "verify"
                else hydrate(args.source_root, args.data_root, value)
            )
            result["manifest_sha256"] = args.manifest_sha256
        print(
            json.dumps(
                {
                    **result,
                    "scope": "retained_metadata_file_closure_only",
                    "semantic_or_live_acceptance": False,
                    "network_requests": 0,
                }
            )
        )
        return 0
    except (OSError, ValueError, TypeError, KeyError) as error:
        code = str(error) if isinstance(error, Refused) else "LOCAL_ARTIFACT_IO_OR_SCHEMA_FAILED"
        print(
            json.dumps(
                {
                    "status": "refused",
                    "code": code,
                    "type": type(error).__name__,
                    "action": args.action,
                    "automatic_retry_or_cleanup": False,
                    "next_step": "Check trusted manifest/local source; preserve partial files.",
                }
            )
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
