"""P09 pure, closed 6cat corporate-directory projection; no I/O or finance approval.

Source: https://www.datos.gov.co/api/views/6cat-2gcs.json
NIT base/DV separation and nine-position modulo-11 weights:
https://normograma.dian.gov.co/dian/compilacion/docs/orden_administrativa_dian_0004_1989.htm
(section 'Cálculo del Dígito de Verificación'). Corporate-range scope:
https://www.dian.gov.co/atencionciudadano/LMDP/Cercania-al-Ciudadano/Asistencia-al-Usuario/Instructivos/IN-CAC-0237.pdf
Range plus this corporate publication selects candidates, not RUT verification.
The source declares no DV field: calculated digits are NEVER source assertions.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata

from cpdi_contracts import ContractViolation

from .number_literals import integer_literal

VERSION = "supersoc-company-directory/1"
SOURCE_ID = "www.datos.gov.co:6cat-2gcs"
URL = "https://www.datos.gov.co/resource/6cat-2gcs.json"
METADATA_URL = "https://www.datos.gov.co/api/views/6cat-2gcs.json"
MAX_ROWS = 250_000
MAX_BYTES = 100_000_000
PAGE_SIZE = 5_000
SELECT = ":id as source_row_id,nit,raz_n_social,a_o_de_corte"
SCHEMA = {
    "nit": "number",
    "raz_n_social": "text",
    "supervisor": "text",
    "regi_n": "text",
    "departamento_domicilio": "text",
    "ciudad_domicilio": "text",
    "ciiu": "number",
    "macrosector": "text",
    "ingresos_operacionales": "text",
    "ganancia_p_rdida": "text",
    "total_activos": "text",
    "total_pasivos": "text",
    "total_patrimonio": "text",
    "a_o_de_corte": "number",
}

# Exact c82u-588k publisher aggregates, not a generic RUES codebook or a
# declaration of canonical legal identity. Keep the historical source ledger.
# Metadata GET 2026-09-08T18:25:56Z, repeated unchanged at18:30:17Z.
RUES_SOURCE_ID = "www.datos.gov.co:c82u-588k"
RUES_URL = "https://www.datos.gov.co/resource/c82u-588k.json"
RUES_METADATA_URL = "https://www.datos.gov.co/api/views/c82u-588k.json"
RUES_VERSION = "rues-corporate-directory/1"
RUES_MAX_ROWS = 3_000_000
RUES_MAX_BYTES = 1 << 30
RUES_MAX_DISK = 8 << 30
RUES_SECONDS = 3_600
RUES_CATEGORY = "SOCIEDAD ó PERSONA JURIDICA PRINCIPAL ó ESAL"
RUES_LEGAL_FORMS = {
    "03": "SOCIEDAD LIMITADA",
    "04": "SOCIEDAD ANONIMA",
    "05": "SOCIEDAD COLECTIVA",
    "06": "SOCIEDAD EN COMANDITA SIMPLE",
    "07": "SOCIEDAD EN COMANDITA POR ACCIONES",
    "08": "SOCIEDAD EXTRANJERA",
    "09": "EMPRESAS ASOCIATIVAS DE TRABAJO",
    "10": "EMPRESAS UNIPERSONALES",
    "11": "SOCIEDAD AGRARIA DE TRANSFORMACIÓN",
    "13": "EMPRESAS INDUSTRIALES Y COMERCIALES DEL ESTADO",
    "16": "SOCIEDADES POR ACCIONES SIMPLIFICADAS SAS",
}
RUES_EXCLUDED_CODES = {
    "natural_person": ["01"],
    "unlabeled_or_ambiguous": ["00", "12"],
    "named_esal_or_other_forms_pending_separate_contract": [
        "21",
        "22",
        "23",
        "24",
        "25",
        "26",
        "27",
        "28",
        "29",
        "30",
        "31",
        "32",
        "33",
        "34",
        "35",
        "36",
        "37",
        "38",
        "39",
        "40",
        "41",
        "42",
        "43",
        "44",
        "45",
        "46",
        "47",
        "48",
        "49",
        "50",
        "51",
        "52",
        "53",
        "54",
        "55",
        "56",
        "58",
        "59",
        "60",
    ],
}
RUES_EVIDENCE = {
    "metadata_url": RUES_METADATA_URL,
    "metadata_sha256": "bdb2749190db084811d933d60ab9b9cf4b200d4a9369b23f26a0b87eb47841a7",
    "category_aggregate_sha256": "c3e004c8ad5cdcaebf4f3f0a8cf4c483a01b4204f72683d41531730234c766f9",
    "legal_form_aggregate_sha256": (
        "87eaff4b00ef2443d18e930a8eb89b9abe03d2ca63ef23251701639263a717d2"
    ),
    "legal_form_aggregate_query": {
        "$select": "codigo_organizacion_juridica,organizacion_juridica,count(*) as records",
        "$group": "codigo_organizacion_juridica,organizacion_juridica",
        "$limit": "100",
    },
    "rows_updated_at": 1788549335,
    "view_last_modified": 1788826871,
    "reviewed_aggregate_totals": {
        "publication_rows": 9_407_309,
        "category_01_rows": 2_464_111,
        "category_00_natural_rows": 6_943_198,
        "org_01_natural_rows": 6_936_105,
        "natural_marginal_total_difference": 7_093,
    },
    "excluded_observed_legal_form_codes": RUES_EXCLUDED_CODES,
    "category_aggregate_query": {
        "$select": "codigo_categoria_matricula,categoria_matricula,count(*) as records",
        "$group": "codigo_categoria_matricula,categoria_matricula",
        "$limit": "50",
    },
    "status": "source_observed_classification_not_canonical_identity",
}
RUES_FIELDS = (
    "codigo_camara",
    "camara_comercio",
    "matricula",
    "razon_social",
    "nit",
    "digito_verificacion",
    "codigo_organizacion_juridica",
    "organizacion_juridica",
    "codigo_categoria_matricula",
    "categoria_matricula",
    "codigo_estado_matricula",
    "estado_matricula",
)
RUES_ALL_FIELDS = set(RUES_FIELDS) | {
    "inscripcion_proponente",
    "primer_apellido",
    "segundo_apellido",
    "primer_nombre",
    "segundo_nombre",
    "sigla",
    "codigo_clase_identificacion",
    "clase_identificacion",
    "numero_identificacion",
    "cod_ciiu_act_econ_pri",
    "cod_ciiu_act_econ_sec",
    "ciiu3",
    "ciiu4",
    "fecha_matricula",
    "fecha_renovacion",
    "ultimo_ano_renovado",
    "fecha_vigencia",
    "fecha_cancelacion",
    "codigo_tipo_sociedad",
    "tipo_sociedad",
    "clase_identificacion_rl",
    "num_identificacion_representante_legal",
    "representante_legal",
    "fecha_actualizacion",
}
RUES_SELECT = ":id as source_row_id," + ",".join(RUES_FIELDS)
RUES_PAGE_SIZE = 10_000
RUES_TRAVERSAL_VERSION = "socrata-id-keyset/2"
# Main-reviewed actual bounded probe, not full-generation or new-worker RAM proof.
# Different HTTP framing does not require equal raw 10k and 5k body hashes.
RUES_10K_EVIDENCE = {
    "status": "reviewed",
    "receipt_sha256": "4a4f62ca690ab1dd17a33c62436a1e178db53cf9ccdda14927f211055aa0f200",
    "scope": "early_and_late_ordered_10k_equals_two_5k_literal_projections",
    "limits": {"data_rows": 40001, "consumed_http_bytes": 33554432, "seconds": 300},
    "full_generation_approved": False,
    "new_worker_peak_memory_proven": False,
    "raw_http_body_equality_required": False,
}

# Actual P07 preflight 2026-09-08: identical complete ordered literal pages for
# seek vs offset at 5000 and 400000, metadata/count unchanged. Performance is
# observational (late HTTP 4.0852s vs 5.0624s), not a full-run guarantee.
RUES_KEYSET_EVIDENCE = {
    "observed_at": "2026-09-08T20:20:57.168196+00:00",
    "metadata_sha256": RUES_EVIDENCE["metadata_sha256"],
    "filtered_rows": 2_037_536,
    "early_matching_body_sha256": (
        "c83be694ca44bd0be49aefca991f9960ea70b0c816c03868a4f295f33b65aadb"
    ),
    "late_matching_body_sha256": (
        "30281941fa07fb1eda2bf14edb48e03c7f368c88699e2ce96a819b81e03a34b0"
    ),
    "receipt_sha256": "db994e737c47a3599de67ac0fa7c13a249aa6c01e376fd477db386b5c79d61cd",
    "literal_documentation": "https://dev.socrata.com/docs/datatypes/text.html",
    "identifier_documentation": "https://dev.socrata.com/docs/row-identifiers.html",
    "server_order_not_python_string_order": True,
}


def rues_filter() -> str:
    # Constants only, never caller-supplied SoQL. BOTH code and literal label bind.
    forms = " OR ".join(
        f"(codigo_organizacion_juridica='{code}' AND organizacion_juridica='{label}')"
        for code, label in sorted(RUES_LEGAL_FORMS.items())
    )
    require(bool(forms), "DIRECTORY_RUES_ELIGIBILITY_UNRESOLVED")
    return (
        f"codigo_categoria_matricula='01' AND categoria_matricula='{RUES_CATEGORY}' AND ({forms})"
    )


def rues_count_rows(payload: object) -> int:
    require(
        isinstance(payload, list)
        and len(payload) == 1
        and isinstance(payload[0], dict)
        and set(payload[0]) == {"count"},
        "DIRECTORY_COUNT_INVALID",
    )
    value = payload[0]["count"]
    require(
        isinstance(value, str) and re.fullmatch(r"[0-9]{1,7}", value) is not None,
        "DIRECTORY_COUNT_INVALID",
    )
    require(0 < int(value) <= RUES_MAX_ROWS, "DIRECTORY_COUNT_BOUND")
    return int(value)


def rues_query(offset: int | None = None, limit: int = PAGE_SIZE) -> list[tuple[str, str]]:
    query = [("$where", rues_filter())]
    if offset is None:
        return [*query, ("$select", "count(*)"), ("$limit", "1")]
    require(
        type(offset) is int
        and 0 <= offset <= RUES_MAX_ROWS
        and type(limit) is int
        and 1 <= limit <= PAGE_SIZE,
        "DIRECTORY_PAGE_BOUND",
    )
    return [
        *query,
        ("$select", RUES_SELECT),
        ("$order", ":id"),
        ("$offset", str(offset)),
        ("$limit", str(limit)),
    ]


def rues_cursor_literal(cursor: str) -> str:
    """Opaque server ID; no cast, trimming, numeric or Python ordering inference.

    SoQL text literals escape an apostrophe by doubling it. The native server
    compares row_identifier values, whose wire representation may be obfuscated.
    https://github.com/socrata-platform/soql-reference/blob/main/soql-types/src/main/scala/com/socrata/soql/types/SoQLType.scala
    https://github.com/socrata-platform/soql-reference/blob/main/soql-stdlib/src/main/scala/com/socrata/soql/functions/SoQLTypeClasses.scala
    """
    require(
        isinstance(cursor, str)
        and re.fullmatch(r"[!-~]{1,100}", cursor) is not None
        and "\\" not in cursor,
        "DIRECTORY_CURSOR_INVALID",
    )
    return "'" + cursor.replace("'", "''") + "'"


def rues_seek_query(
    cursor: str | None = None, limit: int = RUES_PAGE_SIZE
) -> list[tuple[str, str]]:
    require(type(limit) is int and 1 <= limit <= RUES_PAGE_SIZE, "DIRECTORY_PAGE_BOUND")
    where = rues_filter()
    if cursor is not None:
        where = f"({where}) AND :id > {rues_cursor_literal(cursor)}"
    return [("$where", where), ("$select", RUES_SELECT), ("$order", ":id"), ("$limit", str(limit))]


def rues_traversal_contract() -> dict:
    """Traversal evidence changes independently of source-meaning revisions."""
    contract = {
        "version": RUES_TRAVERSAL_VERSION,
        "source_id": RUES_SOURCE_ID,
        "filter": rues_filter(),
        "select": RUES_SELECT,
        "order": ":id",
        "comparison": ">",
        "page_rows": RUES_PAGE_SIZE,
        "cursor_hash": "hmac-sha256-private-generation-key",
        "query_hash": "hmac-sha256-canonical-json-private-generation-key",
        "ordered_row_ids_hash": "hmac-sha256-canonical-json-private-generation-key",
        "resume_supported": False,
        "evidence": RUES_KEYSET_EVIDENCE,
        "page_size_evidence": dict(RUES_10K_EVIDENCE),
    }
    return {**contract, "contract_sha256": digest(contract)}


def rues_metadata_revision(payload: object) -> dict:
    require(
        isinstance(payload, dict) and payload.get("id") == "c82u-588k", "DIRECTORY_SOURCE_IDENTITY"
    )
    require(
        payload.get("attribution") == "Confecámaras, Bogotá D.C."
        and payload.get("provenance") == "official"
        and payload.get("assetType") == "dataset"
        and payload.get("licenseId") == "CC_40_BY_SA",
        "DIRECTORY_SOURCE_TERMS_DRIFT",
    )
    columns = payload.get("columns")
    require(isinstance(columns, list), "DIRECTORY_SCHEMA_DRIFT")
    fields = [
        (c.get("fieldName"), c.get("dataTypeName"))
        for c in columns
        if isinstance(c, dict) and not c.get("fieldName", "").startswith(":")
    ]
    require(
        len(fields) == len(RUES_ALL_FIELDS)
        and dict(fields) == dict.fromkeys(RUES_ALL_FIELDS, "text"),
        "DIRECTORY_SCHEMA_DRIFT",
    )
    # New source revisions need review of the classification binding, not automatic approval.
    require(
        payload.get("rowsUpdatedAt") == RUES_EVIDENCE["rows_updated_at"]
        and payload.get("viewLastModified") == RUES_EVIDENCE["view_last_modified"],
        "DIRECTORY_RUES_REVIEW_REQUIRED",
    )
    revision = {
        "source_id": RUES_SOURCE_ID,
        "fields": dict(fields),
        "attribution": payload["attribution"],
        "license_id": payload["licenseId"],
        "rows_updated_at": payload["rowsUpdatedAt"],
        "view_last_modified": payload["viewLastModified"],
        "filter": rues_filter(),
        "legal_forms": RUES_LEGAL_FORMS,
        "category_code": "01",
        "category_label": RUES_CATEGORY,
        "evidence": RUES_EVIDENCE,
    }
    return {**revision, "revision_id": digest(revision)}


def rues_project_page(payload: object, *, revision_id: str, page_sha256: str) -> dict:
    require(
        all(
            isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v)
            for v in (revision_id, page_sha256)
        ),
        "DIRECTORY_EVIDENCE_INVALID",
    )
    require(isinstance(payload, list) and len(payload) <= RUES_PAGE_SIZE, "DIRECTORY_PAGE_BOUND")
    observations, row_ids = [], []
    exclusions = dict.fromkeys(
        ("invalid_nit", "invalid_dv", "unusable_source_name", "missing_registration"), 0
    )
    for row in payload:
        require(
            isinstance(row, dict) and set(row) <= set(RUES_FIELDS) | {"source_row_id"},
            "DIRECTORY_ROW_FIELDS",
        )
        row_id = row.get("source_row_id")
        require(
            isinstance(row_id, str) and re.fullmatch(r"[!-~]{1,100}", row_id),
            "DIRECTORY_ROW_ID_INVALID",
        )
        row_ids.append(row_id)
        require(
            all(
                isinstance(v, str)
                and len(v) <= 500
                and not any(unicodedata.category(c).startswith("C") for c in v)
                for field, v in row.items()
                if field != "razon_social"
            ),
            "DIRECTORY_ROW_TYPES",
        )
        require(
            row.get("codigo_categoria_matricula") == "01"
            and row.get("categoria_matricula") == RUES_CATEGORY
            and row.get("codigo_organizacion_juridica") in RUES_LEGAL_FORMS
            and row.get("organizacion_juridica")
            == RUES_LEGAL_FORMS.get(row.get("codigo_organizacion_juridica")),
            "DIRECTORY_CORPORATE_FILTER_DRIFT",
        )
        base, dv, name = (
            row.get("nit", ""),
            row.get("digito_verificacion", ""),
            row.get("razon_social", ""),
        )
        reason = None
        if re.fullmatch(r"[89][0-9]{8}", base) is None:
            reason = "invalid_nit"
        elif dv != check_digit(base):
            reason = "invalid_dv"
        # Unusable name literals exclude this observation, not the whole page.
        # Never strip controls/coerce/truncate or change valid literal identities.
        # The row ID remains above for complete traversal and exclusion accounting.
        elif (
            not isinstance(name, str)
            or not name
            or len(name) > 500
            or any(unicodedata.category(c).startswith("C") for c in name)
            or not any(c.isalpha() for c in name)
        ):
            reason = "unusable_source_name"
        elif not row.get("codigo_camara") or not row.get("matricula"):
            reason = "missing_registration"
        if reason:
            exclusions[reason] += 1
            continue
        # Different chamber/matricula, NIT or literal name => separate candidates.
        identity = [RUES_SOURCE_ID, row["codigo_camara"], row["matricula"], base, dv, name]
        observations.append(
            {
                "candidate_id": "company-candidate-" + digest(identity),
                "source_id": RUES_SOURCE_ID,
                "source_row_id": row_id,
                "revision_id": revision_id,
                "page_sha256": page_sha256,
                "name": name,
                "normalized_name": normalized_name(name),
                "nit_base": base,
                "check_digit": dv,
                "calculated_check_digit": dv,
                "source_fields": {k: row.get(k) for k in RUES_FIELDS},
            }
        )
    require(len(row_ids) == len(set(row_ids)), "DIRECTORY_DUPLICATE_SOURCE_ROW")
    return {
        "observations": observations,
        "row_ids": row_ids,
        "exclusions": exclusions,
        "excluded_rows": sum(exclusions.values()),
    }


def require(ok: bool, code: str) -> None:
    if not ok:
        raise ContractViolation("Company directory validation failed.", code=code)


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def normalized_name(value: str) -> str:
    require(isinstance(value, str) and 1 <= len(value) <= 500, "DIRECTORY_NAME_INVALID")
    require(
        not any(unicodedata.category(c).startswith("C") for c in value), "DIRECTORY_NAME_INVALID"
    )
    folded = "".join(
        c for c in unicodedata.normalize("NFKD", value).casefold() if not unicodedata.combining(c)
    )
    return " ".join("".join(c if c.isalnum() else " " for c in folded).split())


def check_digit(base: str) -> str:
    require(
        isinstance(base, str) and re.fullmatch(r"[89][0-9]{8}", base) is not None,
        "DIRECTORY_NIT_INVALID",
    )
    remainder = (
        sum(int(n) * w for n, w in zip(base, (41, 37, 29, 23, 19, 17, 13, 7, 3), strict=True)) % 11
    )
    return str(remainder if remainder < 2 else 11 - remainder)


# An identifier query may carry the "NIT" label and spaces around the DV hyphen,
# as written on invoices and in the private-list importer; the base is never guessed.
NIT_QUERY = re.compile(
    r"(?:N\.?\s*I\.?\s*T\.?\s*[:#.]?\s*)?"
    r"([89][0-9]{8}|[89][0-9]{2}\.[0-9]{3}\.[0-9]{3})(?:\s*-\s*([0-9]))?",
    re.IGNORECASE,
)


def parse_query(query: str) -> dict:
    require(isinstance(query, str) and 3 <= len(query.strip()) <= 120, "DIRECTORY_QUERY_INVALID")
    value = query.strip()
    match = NIT_QUERY.fullmatch(value)
    if match is not None or not any(c.isalpha() for c in value):
        require(match is not None, "DIRECTORY_NIT_INVALID")
        base = match[1].replace(".", "")
        require(match[2] is None or match[2] == check_digit(base), "DIRECTORY_DV_INVALID")
        return {
            "kind": "nit",
            "value": base,
            "check_digit": match[2],
            "public_query": "******" + base[-3:],
        }
    name = normalized_name(value)
    tokens = name.split()
    require(
        bool(tokens) and len(tokens) <= 12 and any(len(t) >= 3 for t in tokens),
        "DIRECTORY_QUERY_INVALID",
    )
    return {"kind": "name", "value": name, "check_digit": None, "public_query": value}


def metadata_revision(payload: object) -> dict:
    require(
        isinstance(payload, dict) and payload.get("id") == "6cat-2gcs", "DIRECTORY_SOURCE_IDENTITY"
    )
    columns = payload.get("columns")
    require(isinstance(columns, list), "DIRECTORY_SCHEMA_DRIFT")
    fields = [
        (c.get("fieldName"), c.get("dataTypeName"))
        for c in columns
        if isinstance(c, dict) and not c.get("fieldName", "").startswith(":")
    ]
    require(len(fields) == len(SCHEMA) and dict(fields) == SCHEMA, "DIRECTORY_SCHEMA_DRIFT")
    require(
        payload.get("assetType") == "dataset" and payload.get("licenseId") == "CC_40_BY_SA",
        "DIRECTORY_SOURCE_TERMS_DRIFT",
    )
    revision = {
        "source_id": SOURCE_ID,
        "rows_updated_at": payload.get("rowsUpdatedAt"),
        "view_last_modified": payload.get("viewLastModified"),
        "fields": SCHEMA,
        "license_id": payload["licenseId"],
    }
    require(
        all(
            type(revision[k]) is int and revision[k] > 0
            for k in ("rows_updated_at", "view_last_modified")
        ),
        "DIRECTORY_REVISION_MISSING",
    )
    return {**revision, "revision_id": digest(revision)}


def count_rows(payload: object) -> int:
    require(
        isinstance(payload, list)
        and len(payload) == 1
        and isinstance(payload[0], dict)
        and set(payload[0]) == {"count"},
        "DIRECTORY_COUNT_INVALID",
    )
    value = payload[0]["count"]
    require(
        isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}", value) is not None,
        "DIRECTORY_COUNT_INVALID",
    )
    count = int(value)
    require(0 < count <= MAX_ROWS, "DIRECTORY_COUNT_BOUND")
    return count


def page_query(offset: int, limit: int = PAGE_SIZE) -> list[tuple[str, str]]:
    require(
        type(offset) is int
        and 0 <= offset <= MAX_ROWS
        and type(limit) is int
        and 1 <= limit <= PAGE_SIZE,
        "DIRECTORY_PAGE_BOUND",
    )
    # Explicit total order plus before/after revision/count checks. Never default ordering.
    return [
        ("$select", SELECT),
        ("$order", ":id"),
        ("$offset", str(offset)),
        ("$limit", str(limit)),
    ]


def project_page(payload: object, *, revision_id: str, page_sha256: str) -> dict:
    require(
        all(re.fullmatch(r"[a-f0-9]{64}", v or "") for v in (revision_id, page_sha256)),
        "DIRECTORY_EVIDENCE_INVALID",
    )
    require(isinstance(payload, list) and len(payload) <= PAGE_SIZE, "DIRECTORY_PAGE_BOUND")
    observations, row_ids, excluded = [], [], 0
    exclusions = {"outside_corporate_nit_scope": 0, "unusable_source_name": 0}
    for row in payload:
        require(
            isinstance(row, dict)
            and set(row) == {"source_row_id", "nit", "raz_n_social", "a_o_de_corte"},
            "DIRECTORY_ROW_FIELDS",
        )
        require(
            all(isinstance(v, str) and 1 <= len(v) <= 500 for v in row.values()),
            "DIRECTORY_ROW_TYPES",
        )
        row_id = row["source_row_id"]
        # :id is opaque, not a UUID. Bound printable ASCII, retain literally,
        # and use only SQL parameters (https://dev.socrata.com/docs/system-fields.html).
        require(re.fullmatch(r"[!-~]{1,100}", row_id) is not None, "DIRECTORY_ROW_ID_INVALID")
        row_ids.append(row_id)
        # nit and a_o_de_corte are SCHEMA numbers: "899999068.00" is "899999068".
        # The integer form is kept so candidate IDs do not change with serialisation.
        nit = integer_literal(row["nit"])
        year = integer_literal(row["a_o_de_corte"])
        # Exclude out-of-scope identifiers without retaining their name/identifier.
        if nit is None or re.fullmatch(r"[89][0-9]{8}", nit) is None:
            excluded += 1
            exclusions["outside_corporate_nit_scope"] += 1
            continue
        require(
            year is not None and re.fullmatch(r"20[0-9]{2}", year) is not None,
            "DIRECTORY_YEAR_INVALID",
        )
        try:
            normalized = normalized_name(row["raz_n_social"])
        except ContractViolation:
            normalized = ""
        if not any(c.isalpha() for c in normalized):
            excluded += 1
            exclusions["unusable_source_name"] += 1
            continue
        candidate_id = "company-candidate-" + digest([SOURCE_ID, nit, row["raz_n_social"]])
        observations.append(
            {
                "candidate_id": candidate_id,
                "name": row["raz_n_social"],
                "normalized_name": normalized,
                "nit_base": nit,
                "nit_literal": nit,
                "check_digit": None,
                "calculated_check_digit": check_digit(nit),
                "identifier_scheme": "NIT_CO_BASE",
                "check_digit_status": "not_declared_by_source",
                "entity_kind": "legal_entity_candidate",
                "source_id": SOURCE_ID,
                "source_row_id": row_id,
                "source_year": int(year),
                "revision_id": revision_id,
                "page_sha256": page_sha256,
            }
        )
    require(len(set(row_ids)) == len(row_ids), "DIRECTORY_DUPLICATE_SOURCE_ROW")
    return {
        "observations": observations,
        "row_ids": row_ids,
        "excluded_rows": excluded,
        "exclusions": exclusions,
    }
