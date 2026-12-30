"""Build a read-only first-look index. Never issue live evidence from this data."""

import argparse
import asyncio
import csv
import hashlib
import os
import re
import shutil
import sqlite3
import tempfile
import time
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from cpdi_source_socrata import (
    BUYER_DATE_FIELDS as DATE_FIELDS,
    BUYER_PROJECTIONS as PROJECTIONS,
    table_definition,
    table_page_query as page_query,
    table_row_identifier as row_identifier,
    validate_buyer_schema_metadata as validate_schema_metadata,
)
from ops.runtime.heavy_lock import configured_lock, configured_wait, heavy_job_lock
from ops.runtime.retained_tables import (
    COUNT_BYTES,
    METADATA_BYTES,
    SocrataTableAcquirer,
    _http,
    app_token,
    require,
)

PAGE = 100_000
MAX_ROWS = 4_000_000
MAX_BYTES = 160 * 1024**2
BOGOTA = ZoneInfo("America/Bogota")


def prepare(db):
    db.executescript("""
        PRAGMA journal_mode=DELETE;
        PRAGMA cache_size=-65536;
        PRAGMA synchronous=NORMAL;
        CREATE TABLE meta(stage TEXT,year INTEGER,dataset TEXT,revision TEXT,
          observed REAL, entries INTEGER, receipts TEXT, truth TEXT);
        CREATE TABLE item(source TEXT NOT NULL UNIQUE, buyer TEXT NOT NULL,
          record TEXT NOT NULL, description TEXT NOT NULL, published TEXT NOT NULL);
        CREATE VIRTUAL TABLE grams USING fts5(body, tokenize='trigram case_sensitive 1',
          detail=none,content='',columnsize=0);
    """)


def add_page(db, fetched, header):
    path = fetched.local_spool_path
    with path.open("rb") as handle:
        require(
            hashlib.file_digest(handle, "sha256").hexdigest() == fetched.sha256.hex_digest,
            "INDEX_SOURCE_DIGEST",
        )
    batch = []
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        require(next(reader) == header, "INDEX_SOURCE_HEADER")
        for row in reader:
            require(len(row) == 5 and len(batch) < PAGE, "INDEX_SOURCE_ROW")
            row_identifier(row[0])
            batch.append(row)
    with db:
        first = db.execute("select coalesce(max(rowid),0) from item").fetchone()[0]
        db.executemany("INSERT INTO item VALUES(?,?,?,?,?)", batch)
        db.executemany(
            "INSERT INTO grams(rowid,body) VALUES(?,?)",
            ((first + i, r[3].upper()) for i, r in enumerate(batch, 1)),
        )
    return len(batch), batch[-1][0] if batch else None


def unchanged(dest, file, identity):
    """Recheck a matching generation without downloading its rows again."""
    if not dest.exists():
        return False
    try:
        with closing(
            sqlite3.connect(dest.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as db:
            (row,) = db.execute(
                "SELECT stage,year,dataset,revision,entries,truth,receipts FROM meta"
            )
            if row[:-1] != identity or not re.fullmatch("[0-9a-f]{64}", row[-1]):
                return False
            if db.execute("SELECT count(*) FROM item").fetchone() != (identity[4],):
                return False
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                return False
        shutil.copyfile(dest, file)
        with closing(sqlite3.connect(file)) as db, db:
            db.execute("INSERT INTO grams(grams) VALUES('integrity-check')")
        return True
    except (sqlite3.Error, ValueError, TypeError):
        file.unlink(missing_ok=True)
        return False


async def build(stage: str, year: int, root: Path):
    start = time.monotonic()
    definition = table_definition("secop." + stage)
    date = DATE_FIELDS[stage]
    clause = (
        f"{date}={year}"
        if stage == "plans"
        else (f"{date} >= '{year}-01-01T00:00:00' AND {date} < '{year + 1}-01-01T00:00:00'")
    )
    fields = {alias: name for alias, name, _ in PROJECTIONS[stage]}
    header = [
        ":id",
        fields["buyer_name"],
        fields["record_id"],
        fields["description"],
        fields["reference_date"],
    ]
    require(shutil.disk_usage(root).free > 6 * 1024**3, "INDEX_DISK_LOW")
    dest = root / f"{stage}-{year}.sqlite"
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        file = Path(tmp) / "index.sqlite"
        source = SocrataTableAcquirer(
            definition,
            _http(Path(tmp)),
            f"index-{uuid.uuid4().hex}",
            start + 7200,
            token=app_token(),
        )

        async def metadata():
            body = await source._json(source.source.metadata_url, [], METADATA_BYTES, truth=False)
            return validate_schema_metadata(stage, body)

        async def count():
            data = await source._json(
                source.source.json_url,
                [("$select", "count(*) AS total"), ("$where", clause)],
                COUNT_BYTES,
                truth=True,
            )
            total = int(data[0]["total"])
            # On Jan 1 (and until the first current-year SECOP row publishes), allow
            # an empty verified current-year index instead of crashing refresh/sync.
            minimum = 0 if year == datetime.now(BOGOTA).year else 1
            require(minimum <= total <= MAX_ROWS, "INDEX_SOURCE_SIZE")
            return total

        before = await metadata()
        expected = await count()
        print(stage, year, "expected", expected, flush=True)
        identity = (stage, year, source.source.dataset_id, before.revision, expected, source.truth)
        if unchanged(dest, file, identity):
            require(
                await count() == expected and await metadata() == before, "INDEX_REVISION_CHANGED"
            )
            with closing(sqlite3.connect(file)) as db, db:
                db.execute("UPDATE meta SET observed=?", (time.time(),))
            file.chmod(0o644)
            file.replace(dest)
            print(stage, year, "revalidated", dest.stat().st_size, flush=True)
            return
        with closing(sqlite3.connect(file)) as db:
            prepare(db)
            rows = 0
            cursor = None
            while rows < expected:
                require(shutil.disk_usage(root).free > 3 * 1024**3, "INDEX_DISK_LOW")
                params = page_query(definition, where=clause, after=cursor, limit=PAGE)
                params[0] = ("$select", ",".join(header))
                page = await source._fetch(source.source.csv_url, params, csv=True, bound=MAX_BYTES)
                try:
                    source._accept(page, truth=True)
                    size, cursor = add_page(db, page, header)
                    require(size == min(PAGE, expected - rows), "INDEX_PAGE_COUNT")
                    rows += size
                    print(stage, year, rows, round(time.monotonic() - start, 1), flush=True)
                finally:
                    page.local_spool_path.unlink(missing_ok=True)
            with db:
                db.execute("INSERT INTO grams(grams) VALUES('optimize')")
                db.execute("INSERT INTO grams(grams) VALUES('integrity-check')")
            require(db.execute("PRAGMA quick_check").fetchone() == ("ok",), "INDEX_CORRUPT")
            require(await count() == rows and await metadata() == before, "INDEX_REVISION_CHANGED")
            with db:
                db.execute(
                    "insert into meta values(?,?,?,?,?,?,?,?)",
                    (
                        stage,
                        year,
                        source.source.dataset_id,
                        before.revision,
                        time.time(),
                        rows,
                        source.receipts.hexdigest(),
                        source.truth,
                    ),
                )
        file.chmod(0o644)
        file.replace(dest)
        print(stage, year, "published", dest.stat().st_size, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("year", type=int, choices=range(2022, datetime.now(BOGOTA).year + 1))
    parser.add_argument("stages", nargs="+", choices=tuple(PROJECTIONS))
    args = parser.parse_args()
    args.root.mkdir(exist_ok=True, parents=True)
    with heavy_job_lock(configured_lock(), wait_seconds=configured_wait(0)):
        for stage in args.stages:
            asyncio.run(build(stage, args.year, args.root))


if __name__ == "__main__":
    os.umask(0o077)
    main()
