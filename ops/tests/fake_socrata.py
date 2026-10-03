"""An in-memory Socrata dataset behind the P07 client interface (no network).

Serves view metadata, grouped year counts and keyset CSV pages exactly the way
the retained-table acquirer requests them, with an ``X-SODA2-Truth-Last-Modified``
header, and records every request so tests can assert what was (not) fetched.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from cpdi_lakehouse import TableDefinition

TRUTH = "Fri, 02 Oct 2026 22:32:17 GMT"


@dataclass
class FakeSocrata:
    definition: TableDefinition
    spool: Path
    rows: list[dict[str, Any]] = field(default_factory=list)
    rows_updated_at: int = 1790985396
    licence_id: str = "CC_40_BY_SA"
    schema: dict[str, str] | None = None
    truth: Callable[[int], str] = lambda _request: TRUTH
    count_offset: int = 0
    on_page: Callable[[int], None] | None = None
    requests: list[tuple[str, dict[str, str]]] = field(default_factory=list)

    def metadata(self) -> dict[str, Any]:
        schema = self.schema if self.schema is not None else self.definition.source_schema()
        return {
            "id": self.definition.source.dataset_id,
            "name": "Synthetic",
            "rowsUpdatedAt": self.rows_updated_at,
            "viewLastModified": 1779126852,
            "licenseId": self.licence_id,
            "columns": [{"fieldName": name, "dataTypeName": kind} for name, kind in schema.items()],
        }

    def _year(self, item: dict[str, Any]) -> str | None:
        windows = self.definition.windows
        value = item.get(windows.field)
        if value is None:
            return None
        return value[:4] if "-" in value else value

    def _counts(self) -> list[dict[str, str]]:
        if self.definition.windows is None:
            return [{"n": str(len(self.rows) + self.count_offset)}]
        groups: dict[str | None, int] = {}
        for item in self.rows:
            groups[self._year(item)] = groups.get(self._year(item), 0) + 1
        result = []
        for index, (year, rows) in enumerate(sorted(groups.items(), key=lambda pair: str(pair[0]))):
            entry = {"n": str(rows + (self.count_offset if index == 0 else 0))}
            if year is not None:
                entry["y"] = year
            result.append(entry)
        return result

    def _page(self, query: dict[str, str]) -> bytes:
        header = query["$select"].split(",")
        where = query.get("$where", "")
        rows = self.rows
        after = re.search(r":id > '([^']+)'", where)
        if after:
            ids = [item[":id"] for item in rows]
            rows = rows[ids.index(after[1]) + 1 :] if after[1] in ids else []
        since = re.search(r":updated_at >= '([^']+)'", where)
        if since:
            rows = [item for item in rows if item[":updated_at"].rstrip("Z") >= since[1]]
        scope = re.search(r"(\w+) >= (\d{4})\b(?!-)", where)
        if scope and scope[1] != ":id":
            rows = [
                item for item in rows if item.get(scope[1]) and int(item[scope[1]]) >= int(scope[2])
            ]
        rows = rows[: int(query["$limit"])]

        def cell(value: Any) -> str:
            return "" if value is None else '"' + str(value).replace('"', '""') + '"'

        lines = [",".join(f'"{name}"' for name in header)]
        lines += [",".join(cell(item.get(name)) for name in header) for item in rows]
        return ("\n".join(lines) + "\n").encode()

    async def fetch(self, request, context):
        query = dict(request.query)
        url = str(request.url)
        self.requests.append((url, query))
        number = len(self.requests)
        headers = {"x-soda2-truth-last-modified": self.truth(number)}
        if url.endswith(".json") and "/api/views/" in url:
            body, headers = json.dumps(self.metadata()).encode(), {}
        elif url.endswith(".json"):
            body = json.dumps(self._counts()).encode()
        else:
            pages = sum(1 for item in self.requests if item[0].endswith(".csv"))
            if self.on_page is not None:
                self.on_page(pages)
            body = self._page(query)
        self.spool.mkdir(parents=True, exist_ok=True)
        path = self.spool / f"body-{number}"
        path.write_bytes(body)
        return SimpleNamespace(
            observation=SimpleNamespace(
                status_code=200,
                selected_headers=headers,
                retrieved_at=datetime.now(UTC),
            ),
            classification="expected_data",
            warning_codes=[],
            local_spool_path=path,
            size_bytes=len(body),
            sha256=SimpleNamespace(hex_digest=hashlib.sha256(body).hexdigest()),
        )

    async def close(self) -> None:
        return None

    def csv_selects(self) -> list[str]:
        return [query["$select"] for url, query in self.requests if url.endswith(".csv")]


def process_row(number: int, **values: Any) -> dict[str, Any]:
    """A synthetic SECOP II process row (only the fields the tests need)."""

    row = {
        ":id": f"row-{number:06d}",
        "id_del_proceso": f"CO1.REQ.{number}",
        "entidad": "Entidad sintética",
        "nit_entidad": "899999001",
        "departamento_entidad": "Antioquia",
        "ciudad_entidad": "Medellín",
        "nombre_del_procedimiento": f"Proceso {number}",
        "descripci_n_del_procedimiento": "Compra de café",
        "fecha_de_publicacion_del": "2025-03-01T00:00:00.000",
        "precio_base": "1000",
        "codigo_principal_de_categoria": "V1.50201706",
        "estado_de_apertura_del_proceso": "Abierto",
        "urlproceso": "https://community.secop.gov.co/Public/Tendering/OpportunityDetail/Index",
    }
    row.update(values)
    return row


def bid_row(number: int, updated: str = "2026-10-01T00:00:00.000Z", **values: Any) -> dict:
    row = {
        ":id": f"row-{number:06d}",
        ":updated_at": updated,
        "id_procedimiento": f"CO1.REQ.{number % 7}",
        "fecha_publicaci_n": "2024-05-01T00:00:00.000",
        "nombre_procedimiento": "Proceso",
        "nit_entidad": "899999001",
        "codigo_entidad": "700000001",
        "entidad_compradora": "Entidad",
        "proveedor": f"Proveedor {number}",
        "nit_proveedor": "900123456",
        "codigo_proveedor": str(700000000 + number),
    }
    row.update(values)
    return row
