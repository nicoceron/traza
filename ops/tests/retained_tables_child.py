"""Child process for the killed-refresh test: blocks on the second page until killed."""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

from fake_socrata import FakeSocrata, process_row
from ops.runtime.retained_tables import RefreshOptions, refresh_table

from cpdi_geography import load_divipola_reference
from cpdi_lakehouse import RetainedTableJournal
from cpdi_source_socrata import SECOP_PROCESSES


def main(root: Path, marker: Path) -> None:
    def block(page: int) -> None:
        if page == 2:
            marker.write_text("page 2\n")
            time.sleep(3600)

    fake = FakeSocrata(
        SECOP_PROCESSES,
        root.parent / "child-fake",
        rows=[process_row(number) for number in range(1, 6)],
        rows_updated_at=1790985397,
        on_page=block,
    )
    options = RefreshOptions(
        deadline=time.monotonic() + 3600,
        memory_mb=256,
        threads=1,
        page_rows=2,
        divipola=load_divipola_reference(Path(__file__).resolve().parents[2]),
        http_factory=lambda _spool: fake,
    )

    async def go() -> None:
        with RetainedTableJournal(root).locked() as journal:
            await refresh_table(journal, SECOP_PROCESSES, options)

    asyncio.run(go())


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
