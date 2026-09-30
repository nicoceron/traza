"""Tenant-private customer lists: purpose-bound customer records, never public sources.

A list is the customer's own record. Its revisions, content versions, entries and
tombstones are immutable. Matching yields candidate evidence with
``customer_record`` provenance; a result without candidates is scoped to one exact
list version and is never a clearance. Contents never enter public caches, URLs
or logs; search text travels in request bodies.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from cpdi_contracts import ContractViolation, canonical_json_hash

Identifier = Annotated[
    str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
]
ListId = Annotated[str, Field(min_length=7, max_length=160, pattern=r"^plist_[A-Za-z0-9._:-]+$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]

PURPOSES = {
    "counterparty_review": "Revisión de contrapartes",
    "supplier_exclusion": "Exclusión de proveedores",
    "customer_exclusion": "Exclusión de clientes",
    "conflict_of_interest": "Conflictos de interés declarados",
}
Purpose = Literal[
    "counterparty_review", "supplier_exclusion", "customer_exclusion", "conflict_of_interest"
]
NORMALIZATION = "private-list-names/1"
MAX_ACTIVE_ENTRIES = 5_000
MAX_IMPORT_BYTES = 512 * 1024
MAX_IMPORT_ROWS = 5_000
MAX_IMPORT_COLUMNS = 20
MAX_CELL_CHARACTERS = 1_000
MAX_ALIASES = 10
MAX_MATCH_CANDIDATES = 20
MAX_PREVIEW_ROWS = 250
NIT_WEIGHTS = (41, 37, 29, 23, 19, 17, 13, 7, 3)
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")

# Controls, bidirectional overrides/isolates, zero-width marks, byte-order marks,
# replacement characters (evidence of a lossy decode) and unpaired surrogates.
_UNSAFE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u2028\u2029"
    r"\u202a-\u202e\u2060-\u2069\ufeff\ufffd\ud800-\udfff]"
)


def normalized_name(value: str) -> str:
    """Accent/case/punctuation equivalence; identical to organization screening."""
    folded = unicodedata.normalize("NFKD", value).casefold()
    return " ".join(
        "".join(c if c.isalnum() else " " for c in folded if not unicodedata.combining(c)).split()
    )


def nit_check_digit(base: str) -> str:
    """DIAN verification digit over the corporate NIT scope accepted by the directory."""
    if not re.fullmatch(r"[89][0-9]{8}", base):
        raise ValueError("NIT_OUTSIDE_CORPORATE_SCOPE")
    remainder = sum(int(n) * w for n, w in zip(base, NIT_WEIGHTS, strict=True)) % 11
    return str(remainder if remainder < 2 else 11 - remainder)


def _clean(value: str, multiline: bool) -> str:
    value = unicodedata.normalize("NFC", value)
    if _UNSAFE.search(value) or re.search(r"\t" if multiline else r"[\t\r\n]", value):
        raise ValueError("PRIVATE_LIST_TEXT_UNSAFE")
    if multiline:
        return "\n".join(
            line.strip() for line in value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        ).strip()
    return " ".join(value.split())


def _single(value: str) -> str:
    return _clean(value, False)


def _multiline(value: str) -> str:
    return _clean(value, True)


Name = Annotated[str, Field(min_length=2, max_length=300), AfterValidator(_single)]
Category = Annotated[str, Field(min_length=1, max_length=80), AfterValidator(_single)]
Reference = Annotated[str, Field(max_length=200), AfterValidator(_single)]
PrivateNote = Annotated[str, Field(max_length=1000), AfterValidator(_multiline)]
Explanation = Annotated[str, Field(min_length=3, max_length=1000), AfterValidator(_multiline)]


class ListModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _hashed(model):
    if canonical_json_hash(model.model_dump(mode="json", exclude={"sha256"})) != model.sha256:
        raise ValueError("PRIVATE_LIST_HASH_MISMATCH")
    return model


class ListMetadata(ListModel):
    name: Annotated[str, Field(min_length=3, max_length=120), AfterValidator(_single)]
    purpose_code: Purpose
    legal_basis: Annotated[str, Field(min_length=10, max_length=1000), AfterValidator(_multiline)]
    owner_id: Identifier
    review_cadence_days: Annotated[int, Field(ge=7, le=730)]
    retain_until: date


class CreatePrivateList(ListModel):
    metadata: ListMetadata
    reason: Explanation


class ChangePrivateList(ListModel):
    expected_revision: Annotated[int, Field(ge=1)]
    action: Literal["update", "confirm_review", "retire"]
    metadata: ListMetadata | None = None
    reason: Explanation

    @model_validator(mode="after")
    def metadata_scope(self) -> Self:
        if (self.action == "update") != (self.metadata is not None):
            raise ValueError("PRIVATE_LIST_METADATA_SCOPE")
        return self


class PrivateListRevision(ListModel):
    schema_version: Literal["private-list/1"] = "private-list/1"
    tenant_id: Identifier
    list_id: ListId
    revision: Annotated[int, Field(ge=1)]
    status: Literal["active", "retired"]
    metadata: ListMetadata
    content_version: Annotated[int, Field(ge=0)]
    manifest_sha256: Digest | None
    active_entries: Annotated[int, Field(ge=0, le=MAX_ACTIVE_ENTRIES)]
    reviewed_at: AwareDatetime
    review_due_on: date
    change: Literal["created", "updated", "reviewed", "retired", "content"]
    reason: Explanation
    updated_by: Identifier
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        due = self.reviewed_at.astimezone(UTC).date() + timedelta(
            days=self.metadata.review_cadence_days
        )
        if self.review_due_on != due or (self.content_version == 0) != (
            self.manifest_sha256 is None
        ):
            raise ValueError("PRIVATE_LIST_REVISION_INVALID")
        return _hashed(self)


class EntryIdentifier(ListModel):
    scheme: Literal["co_nit"] = "co_nit"
    value: Annotated[str, Field(pattern=r"^[89][0-9]{8}$")]
    check_digit: Annotated[str, Field(pattern=r"^[0-9]$")]
    check_digit_status: Literal["declared_valid", "calculated_not_declared"]

    @model_validator(mode="after")
    def digit(self) -> Self:
        if self.check_digit != nit_check_digit(self.value):
            raise ValueError("NIT_CHECK_DIGIT_INVALID")
        return self

    @property
    def masked(self) -> str:
        return "******" + self.value[-3:]


class EntryContent(ListModel):
    identifier: EntryIdentifier | None = None
    primary_name: Name
    aliases: Annotated[list[Name], Field(max_length=MAX_ALIASES)] = []
    category: Category
    private_note: PrivateNote = ""
    source_reference: Reference = ""
    valid_until: date | None = None

    @model_validator(mode="after")
    def names(self) -> Self:
        primary = normalized_name(self.primary_name)
        aliases = [normalized_name(alias) for alias in self.aliases]
        if (
            len(primary) < 2
            or not any(c.isalpha() for c in primary)
            or any(
                len(alias) < 2 or "|" in raw
                for alias, raw in zip(aliases, self.aliases, strict=True)
            )
            or len({primary, *aliases}) != len(aliases) + 1
        ):
            raise ValueError("PRIVATE_LIST_ENTRY_NAMES_INVALID")
        return self


def entry_key(content: EntryContent) -> tuple[str, str]:
    """One stable entry identity: the NIT when declared, otherwise the primary name."""
    if content.identifier:
        return ("co_nit", content.identifier.value)
    return ("name", normalized_name(content.primary_name))


def key_sha256(key: tuple[str, str]) -> str:
    return canonical_json_hash(["private-list-entry-key/1", *key])


def match_keys(content: EntryContent) -> list[tuple[str, str]]:
    keys = [("co_nit", content.identifier.value)] if content.identifier else []
    names = dict.fromkeys(normalized_name(v) for v in [content.primary_name, *content.aliases])
    return keys + [("name", value) for value in names]


class PrivateListEntry(ListModel):
    schema_version: Literal["private-list-entry/1"] = "private-list-entry/1"
    tenant_id: Identifier
    list_id: ListId
    entry_id: Identifier
    revision: Annotated[int, Field(ge=1)]
    list_version: Annotated[int, Field(ge=1)]
    status: Literal["active", "removed"]
    key_sha256: Digest
    content: EntryContent | None
    removal_reason: Explanation | None = None
    added_by: Identifier
    updated_by: Identifier
    updated_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        # A tombstone copies no content forward; earlier immutable revisions keep it.
        if (self.status == "active") != (self.content is not None) or (
            self.status == "removed"
        ) != (self.removal_reason is not None):
            raise ValueError("PRIVATE_LIST_ENTRY_INVALID")
        if self.content is not None and key_sha256(entry_key(self.content)) != self.key_sha256:
            raise ValueError("PRIVATE_LIST_ENTRY_KEY_INVALID")
        return _hashed(self)


class SkippedRow(ListModel):
    row: Annotated[int, Field(ge=1)]
    codes: Annotated[list[str], Field(min_length=1, max_length=12)]


ImportField = Literal[
    "identifier",
    "primary_name",
    "alias",
    "category",
    "private_note",
    "source_reference",
    "valid_until",
    "ignore",
]


class ImportReceipt(ListModel):
    """What was committed from a file: hashes, bounds and row numbers, never cell text."""

    file_sha256: Digest
    file_bytes: Annotated[int, Field(ge=1, le=MAX_IMPORT_BYTES)]
    rows_total: Annotated[int, Field(ge=0, le=MAX_IMPORT_ROWS)]
    delimiter: Literal[",", ";", "\t"]
    has_header: bool
    mapping: Annotated[list[ImportField], Field(min_length=1, max_length=MAX_IMPORT_COLUMNS)]
    mode: Literal["append", "replace"]
    skipped: Annotated[list[SkippedRow], Field(max_length=200)]
    skipped_total: Annotated[int, Field(ge=0)]
    preview_sha256: Digest


class PrivateListVersion(ListModel):
    schema_version: Literal["private-list-version/1"] = "private-list-version/1"
    tenant_id: Identifier
    list_id: ListId
    version: Annotated[int, Field(ge=1)]
    list_revision: Annotated[int, Field(ge=1)]
    source: Literal["import", "edit"]
    active_entries: Annotated[int, Field(ge=0, le=MAX_ACTIVE_ENTRIES)]
    added: Annotated[int, Field(ge=0)]
    updated: Annotated[int, Field(ge=0)]
    removed: Annotated[int, Field(ge=0)]
    manifest_sha256: Digest
    import_receipt: ImportReceipt | None
    reason: Explanation
    created_by: Identifier
    created_at: AwareDatetime
    previous_sha256: Digest | None
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if (self.source == "import") != (self.import_receipt is not None) or not (
            self.added or self.updated or self.removed
        ):
            raise ValueError("PRIVATE_LIST_VERSION_INVALID")
        return _hashed(self)


def manifest_sha256(entries: list[PrivateListEntry]) -> str:
    """Exact active content of one version, independent of storage order."""
    return canonical_json_hash(
        ["private-list-manifest/1", sorted([e.entry_id, e.sha256] for e in entries)]
    )


class PrivateListCommandResult(ListModel):
    list: PrivateListRevision
    version: PrivateListVersion | None


class PrivateListPage(ListModel):
    items: Annotated[list[PrivateListRevision], Field(max_length=50)]
    next_cursor: str | None


class PrivateListVersionPage(ListModel):
    items: Annotated[list[PrivateListVersion], Field(max_length=50)]
    next_cursor: str | None


class EntryDraft(ListModel):
    """User-entered values; the file-row normalizer produces the stored EntryContent."""

    identifier: Annotated[str, Field(max_length=40)] = ""
    primary_name: Annotated[str, Field(max_length=MAX_CELL_CHARACTERS)]
    aliases: Annotated[
        list[Annotated[str, Field(max_length=MAX_CELL_CHARACTERS)]],
        Field(max_length=MAX_ALIASES),
    ] = []
    category: Annotated[str, Field(max_length=MAX_CELL_CHARACTERS)] = ""
    private_note: Annotated[str, Field(max_length=MAX_CELL_CHARACTERS)] = ""
    source_reference: Annotated[str, Field(max_length=MAX_CELL_CHARACTERS)] = ""
    valid_until: Annotated[str, Field(max_length=20)] = ""

    def fields(self) -> dict[str, list[str]]:
        return {
            "identifier": [self.identifier],
            "primary_name": [self.primary_name],
            "alias": list(self.aliases),
            "category": [self.category],
            "private_note": [self.private_note],
            "source_reference": [self.source_reference],
            "valid_until": [self.valid_until],
        }


class EditEntry(ListModel):
    expected_version: Annotated[int, Field(ge=0)]
    action: Literal["upsert", "remove"]
    entry_id: Identifier | None = None
    entry: EntryDraft | None = None
    reason: Explanation

    @model_validator(mode="after")
    def scope(self) -> Self:
        if (self.action == "upsert") != (self.entry is not None) or (
            self.action == "remove" and self.entry_id is None
        ):
            raise ValueError("PRIVATE_LIST_EDIT_SCOPE")
        return self


class EntrySearch(ListModel):
    """Search text travels in the body, never in a logged URL."""

    version: Annotated[int, Field(ge=1)] | None = None
    query: Annotated[str, Field(max_length=120)] = ""
    cursor: Annotated[str, Field(max_length=200)] = ""
    limit: Annotated[int, Field(ge=1, le=50)] = 25


class EntryPage(ListModel):
    list_id: ListId
    version: Annotated[int, Field(ge=0)]
    items: Annotated[list[PrivateListEntry], Field(max_length=50)]
    next_cursor: str | None


class EntryHistory(ListModel):
    items: Annotated[list[PrivateListEntry], Field(max_length=50)]


class ImportOptions(ListModel):
    expected_version: Annotated[int, Field(ge=0)]
    # The exact file text: never whitespace-stripped, so its hash is the file's hash.
    csv_text: Annotated[
        str,
        StringConstraints(strip_whitespace=False, min_length=1, max_length=MAX_IMPORT_BYTES),
    ]
    delimiter: Literal[",", ";", "\t"] = ","
    has_header: bool = True
    mapping: (
        Annotated[list[ImportField], Field(min_length=1, max_length=MAX_IMPORT_COLUMNS)] | None
    ) = None
    mode: Literal["append", "replace"] = "append"
    default_category: Category | None = None


class ImportCommit(ImportOptions):
    mapping: Annotated[list[ImportField], Field(min_length=1, max_length=MAX_IMPORT_COLUMNS)]
    skip_invalid_rows: bool = False
    preview_sha256: Digest
    reason: Explanation


class ImportColumn(ListModel):
    index: Annotated[int, Field(ge=0, lt=MAX_IMPORT_COLUMNS)]
    header: Annotated[str, Field(max_length=120)]
    proposed: ImportField
    samples: Annotated[list[Annotated[str, Field(max_length=80)]], Field(max_length=3)]


class ImportRow(ListModel):
    row: Annotated[int, Field(ge=1)]
    action: Literal["new", "update", "unchanged", "error"]
    entry_id: Identifier | None
    key_kind: Literal["co_nit", "name"] | None
    identifier: Annotated[str, Field(max_length=12)] | None
    primary_name: Annotated[str, Field(max_length=300)] | None
    errors: Annotated[list[str], Field(max_length=12)]
    notes: Annotated[list[str], Field(max_length=12)]


class ImportRemoval(ListModel):
    entry_id: Identifier
    identifier: Annotated[str, Field(max_length=12)] | None
    primary_name: Annotated[str, Field(max_length=300)]


class ImportCounts(ListModel):
    new: Annotated[int, Field(ge=0)]
    update: Annotated[int, Field(ge=0)]
    unchanged: Annotated[int, Field(ge=0)]
    error: Annotated[int, Field(ge=0)]
    remove: Annotated[int, Field(ge=0)]
    notes: Annotated[int, Field(ge=0)]


class ImportPreview(ListModel):
    list_id: ListId
    base_version: Annotated[int, Field(ge=0)]
    file_sha256: Digest
    file_bytes: Annotated[int, Field(ge=1, le=MAX_IMPORT_BYTES)]
    rows_total: Annotated[int, Field(ge=0, le=MAX_IMPORT_ROWS)]
    delimiter: Literal[",", ";", "\t"]
    has_header: bool
    columns: Annotated[list[ImportColumn], Field(max_length=MAX_IMPORT_COLUMNS)]
    mapping: Annotated[list[ImportField], Field(max_length=MAX_IMPORT_COLUMNS)]
    mapping_proposed: bool
    mode: Literal["append", "replace"]
    default_category: str | None
    counts: ImportCounts
    rows: Annotated[list[ImportRow], Field(max_length=MAX_PREVIEW_ROWS)]
    rows_truncated: bool
    removals: Annotated[list[ImportRemoval], Field(max_length=200)]
    removals_truncated: bool
    resulting_active_entries: Annotated[int, Field(ge=0)]
    blockers: list[str]
    preview_sha256: Digest


class ExportRequest(ListModel):
    """An export is an audited action on one exact version (the current one by default)."""

    version: Annotated[int, Field(ge=1)] | None = None


class ExportFile(ListModel):
    list_id: ListId
    version: Annotated[int, Field(ge=1)]
    manifest_sha256: Digest
    filename: Annotated[str, Field(pattern=r"^[a-z0-9._-]{1,120}\.csv$")]
    content_type: Literal["text/csv; charset=utf-8"] = "text/csv; charset=utf-8"
    rows: Annotated[int, Field(ge=0, le=MAX_ACTIVE_ENTRIES)]
    neutralized_cells: Annotated[int, Field(ge=0)]
    csv: str


UseState = Literal[
    "current", "superseded", "list_retired", "list_expired", "review_overdue", "entry_expired"
]


class PrivateListUse(ListModel):
    """Read-time state of one retained match against the list's current head."""

    check_id: Identifier
    list_id: ListId
    required: bool
    used_version: Annotated[int, Field(ge=0)]
    current_version: Annotated[int, Field(ge=0)]
    state: UseState


class AffectedCase(ListModel):
    case_id: Identifier
    case_revision: Annotated[int, Field(ge=1)]
    title: str
    check_id: Identifier
    required: bool
    used_version: Annotated[int, Field(ge=0)]
    state: UseState


class AffectedCasePage(ListModel):
    list_id: ListId
    current_version: Annotated[int, Field(ge=0)]
    items: Annotated[list[AffectedCase], Field(max_length=50)]
    next_cursor: str | None


class RunPrivateLists(ListModel):
    expected_revision: Annotated[int, Field(ge=1)]


# Matching evidence -------------------------------------------------------------------


class MatchSubject(ListModel):
    """The selected directory observation; exact NIT matching uses its 9-digit base.

    Some directory sources do not declare a verification digit; that source
    disposition is kept instead of presenting a calculated digit as declared.
    """

    subject_id: Annotated[str, Field(pattern=r"^company-candidate-[a-f0-9]{64}$")]
    name: Annotated[str, Field(min_length=1, max_length=500)]
    identifier_masked: Annotated[str, Field(pattern=r"^\*{6}[0-9]{3}$")]
    check_digit: Annotated[str, Field(pattern=r"^[0-9]$")] | None
    check_digit_status: Literal["source_declared_checksum_valid", "not_declared_by_source"]

    @model_validator(mode="after")
    def disposition(self) -> Self:
        if (self.check_digit is None) != (self.check_digit_status == "not_declared_by_source"):
            raise ValueError("PRIVATE_LIST_SUBJECT_DIGIT_INVALID")
        return self


class MatchListRef(ListModel):
    list_id: ListId
    name: str
    purpose_code: Purpose
    list_revision: Annotated[int, Field(ge=1)]
    version: Annotated[int, Field(ge=0)]
    manifest_sha256: Digest | None
    active_entries: Annotated[int, Field(ge=0)]
    expired_entries_excluded: Annotated[int, Field(ge=0)]
    review_due_on: date
    review_overdue: bool
    retain_until: date


class MatchCandidate(ListModel):
    entry_id: Identifier
    entry_revision: Annotated[int, Field(ge=1)]
    entry_sha256: Digest
    method: Literal["exact_identifier", "normalized_name", "normalized_alias"]
    matched_value: str
    primary_name: str
    category: str
    identifier_masked: str | None
    identifier_conflict: bool
    valid_until: date | None


class PrivateListMatch(ListModel):
    schema_version: Literal["private-list-match/1"] = "private-list-match/1"
    subject: MatchSubject
    list: MatchListRef
    status: Literal[
        "exact_identifier_match",
        "name_candidates_require_review",
        "no_match_in_version",
        "unavailable",
    ]
    reason: Annotated[str, Field(pattern=r"^[A-Z0-9_]{1,80}$")] | None
    candidates: Annotated[list[MatchCandidate], Field(max_length=MAX_MATCH_CANDIDATES)]
    truncated: bool
    normalization: Literal["private-list-names/1"] = NORMALIZATION
    not_checked: list[str]
    clearance: Literal[False] = False
    auto_merge: Literal[False] = False
    checked_at: AwareDatetime
    valid_until: AwareDatetime | None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.status == "unavailable":
            if not self.reason or self.candidates:
                raise ValueError("PRIVATE_LIST_MATCH_INCONSISTENT")
            return self
        expected = (
            "exact_identifier_match"
            if any(c.method == "exact_identifier" for c in self.candidates)
            else "name_candidates_require_review"
            if self.candidates
            else "no_match_in_version"
        )
        if self.status != expected or self.list.version < 1:
            raise ValueError("PRIVATE_LIST_MATCH_INCONSISTENT")
        return self


def match_check_state(match: PrivateListMatch) -> tuple[str, str, bool]:
    """Execution, source outcome and completeness; never a clearance."""
    if match.status == "unavailable":
        return "failed", "unavailable", False
    complete = not match.truncated and not match.list.review_overdue
    if match.candidates:
        return ("succeeded" if complete else "partial"), "candidate_finding", complete
    # An overdue owner review cannot establish absence, only a stale result.
    return ("succeeded", "no_match_within_scope", True) if complete else ("partial", "stale", False)


def evidence_valid_until(retain_until: date, candidates: list[MatchCandidate]) -> datetime:
    days = [retain_until, *(c.valid_until for c in candidates if c.valid_until)]
    return datetime.combine(min(days) + timedelta(days=1), time.min, UTC)


# Import normalization ----------------------------------------------------------------

_HEADERS = {
    "identifier": {"nit", "identificacion", "numero de identificacion", "documento", "nit empresa"},
    "primary_name": {"nombre", "razon social", "nombre o razon social", "empresa", "name"},
    "alias": {"alias", "sigla", "otros nombres", "nombre comercial"},
    "category": {"categoria", "motivo", "tipo", "clasificacion"},
    "private_note": {"nota", "notas", "nota privada", "observacion", "observaciones"},
    "source_reference": {"referencia", "fuente", "soporte", "referencia interna"},
    "valid_until": {"vigencia", "vigente hasta", "vence", "fecha de vencimiento", "valida hasta"},
}


def propose_mapping(headers: list[str]) -> list[ImportField]:
    """A suggestion only; a commit always carries the user's explicit mapping."""
    proposed: list[ImportField] = []
    for header in headers:
        key = normalized_name(header)
        field = next((f for f, names in _HEADERS.items() if key in names), "ignore")
        proposed.append("ignore" if field in proposed and field != "alias" else field)
    return proposed


def read_import(text: str, delimiter: str, has_header: bool) -> tuple[list[str], list]:
    """Strict bounded parse; an unsafe encoding rejects the whole file, never a guess."""
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise ContractViolation(
            "The file is not valid UTF-8 text.", code="PRIVATE_LIST_ENCODING_INVALID"
        ) from None
    if size > MAX_IMPORT_BYTES:
        raise ContractViolation("The file exceeds 512 KiB.", code="PRIVATE_LIST_IMPORT_TOO_LARGE")
    text = text.removeprefix("\N{ZERO WIDTH NO-BREAK SPACE}")
    unsafe = _UNSAFE.search(text)
    if unsafe:
        raise ContractViolation(
            "The file contains unsafe or undecodable characters.",
            code="PRIVATE_LIST_ENCODING_INVALID",
            details={"line": text.count("\n", 0, unsafe.start()) + 1},
        )
    rows = []
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        for ordinal, cells in enumerate(reader, 1):
            if not any(cell.strip() for cell in cells):
                continue
            if len(cells) > MAX_IMPORT_COLUMNS or any(
                len(cell) > MAX_CELL_CHARACTERS for cell in cells
            ):
                raise ContractViolation(
                    "A row exceeds the column or cell bound.",
                    code="PRIVATE_LIST_IMPORT_SHAPE_INVALID",
                    details={"row": ordinal},
                )
            rows.append((ordinal, cells))
            if len(rows) > MAX_IMPORT_ROWS + int(has_header):
                raise ContractViolation(
                    "The file exceeds 5,000 rows.", code="PRIVATE_LIST_IMPORT_TOO_LARGE"
                )
    except csv.Error:
        raise ContractViolation(
            "The file is not valid delimited text.", code="PRIVATE_LIST_CSV_INVALID"
        ) from None
    if not rows:
        raise ContractViolation("The file has no rows.", code="PRIVATE_LIST_IMPORT_EMPTY")
    width = len(rows[0][1])
    headers = [" ".join(v.split())[:120] for v in rows[0][1]] if has_header else []
    return headers or [f"Columna {i + 1}" for i in range(width)], rows[int(has_header) :]


def _date(value: str) -> date:
    match = re.fullmatch(
        r"([0-9]{4})-([0-9]{2})-([0-9]{2})|([0-9]{1,2})/([0-9]{1,2})/([0-9]{4})", value
    )
    if not match:
        raise ValueError("ROW_VALID_UNTIL_INVALID")
    if match[1]:
        return date(int(match[1]), int(match[2]), int(match[3]))
    # Colombian day/month/year only; a month-first reading is never guessed.
    return date(int(match[6]), int(match[5]), int(match[4]))


def normalize_identifier(raw: str) -> tuple[EntryIdentifier | None, list[str], list[str]]:
    value = raw.strip()
    if not value:
        return None, [], []
    match = re.fullmatch(r"([0-9]{9}|[0-9]{3}\.[0-9]{3}\.[0-9]{3})(?:\s*-\s*([0-9]))?", value)
    if match is None:
        digits = re.sub(r"[.\-\s]", "", value)
        if not digits.isdigit():
            return None, ["ROW_NIT_INVALID"], []
        return None, ["ROW_NIT_FORMAT" if len(digits) == 10 else "ROW_NIT_OUTSIDE_SCOPE"], []
    base = match[1].replace(".", "")
    if not re.fullmatch(r"[89][0-9]{8}", base):
        return None, ["ROW_NIT_OUTSIDE_SCOPE"], []
    calculated = nit_check_digit(base)
    if match[2] is not None and match[2] != calculated:
        return None, ["ROW_DV_MISMATCH"], []
    notes = [] if value in {base, f"{base}-{calculated}"} else ["NIT_FORMAT_NORMALIZED"]
    if match[2] is None:
        notes.append("DV_CALCULATED_NOT_DECLARED")
    identifier = EntryIdentifier(
        value=base,
        check_digit=calculated,
        check_digit_status="declared_valid" if match[2] is not None else "calculated_not_declared",
    )
    return identifier, [], notes


def _unescape(value: str, notes: list[str]) -> str:
    if len(value) > 1 and value[0] == "'" and value[1] in FORMULA_PREFIXES:
        notes.append("FORMULA_ESCAPE_REMOVED")
        return value[1:]
    return value


def normalize_entry(
    fields: dict[str, list[str]], today: date, default_category: str | None = None
) -> tuple[EntryContent | None, list[str], list[str]]:
    """Shared by file rows and single edits; results are codes, never echoed content."""
    errors: list[str] = []
    notes: list[str] = []
    values = {k: [_unescape(item.strip(), notes) for item in v] for k, v in fields.items()}

    def one(key: str) -> str:
        items = [item for item in values.get(key, []) if item]
        if len(items) > 1:
            errors.append("ROW_FIELD_REPEATED")
        return items[0] if items else ""

    identifier, identifier_errors, identifier_notes = normalize_identifier(one("identifier"))
    errors += identifier_errors
    notes += identifier_notes
    aliases = [a.strip() for raw in values.get("alias", []) for a in raw.split("|") if a.strip()]
    name, declared_category = one("primary_name"), one("category")
    category = declared_category or default_category or ""
    if not name:
        errors.append("ROW_NAME_REQUIRED")
    if not category:
        errors.append("ROW_CATEGORY_REQUIRED")
    elif not declared_category:
        notes.append("DEFAULT_CATEGORY_APPLIED")
    if len(aliases) > MAX_ALIASES:
        errors.append("ROW_ALIAS_LIMIT")
    valid_until = None
    if raw_date := one("valid_until"):
        try:
            valid_until = _date(raw_date)
        except ValueError:
            errors.append("ROW_VALID_UNTIL_INVALID")
        else:
            if valid_until.isoformat() != raw_date:
                notes.append("VALID_UNTIL_REFORMATTED")
            if valid_until < today:
                errors.append("ROW_VALID_UNTIL_PAST")
    if any(
        item.startswith(FORMULA_PREFIXES)
        for key in ("primary_name", "alias", "category", "private_note", "source_reference")
        for item in values.get(key, [])
    ):
        notes.append("FORMULA_PREFIX_NEUTRALIZED_ON_EXPORT")
    if errors:
        return None, sorted(set(errors)), sorted(set(notes))
    raw = dict(
        identifier=identifier,
        primary_name=name,
        aliases=list(dict.fromkeys(aliases)),
        category=category,
        private_note=one("private_note"),
        source_reference=one("source_reference"),
        valid_until=valid_until,
    )
    try:
        content = EntryContent.model_validate(raw)
    except ValidationError as error:
        kinds = {item["type"] for item in error.errors()}
        text = str(error)
        code = (
            "ROW_TEXT_UNSAFE"
            if "PRIVATE_LIST_TEXT_UNSAFE" in text
            else "ROW_NAMES_INVALID"
            if "PRIVATE_LIST_ENTRY_NAMES_INVALID" in text
            else "ROW_TEXT_TOO_LONG"
            if "string_too_long" in kinds
            else "ROW_TEXT_TOO_SHORT"
            if "string_too_short" in kinds
            else "ROW_INVALID"
        )
        return None, [code], sorted(set(notes))
    if content.primary_name != name or content.aliases != raw["aliases"]:
        notes.append("NAME_WHITESPACE_NORMALIZED")
    return content, [], sorted(set(notes))


def neutralize_cell(value: str) -> tuple[str, bool]:
    """OWASP CSV-injection guard: a leading formula trigger is exported as text."""
    if value.startswith(FORMULA_PREFIXES):
        return "'" + value, True
    return value, False


EXPORT_HEADERS = [
    "nit",
    "dv_calculado",
    "nombre",
    "alias",
    "categoria",
    "nota",
    "referencia",
    "vigente_hasta",
]


def export_csv(entries: list[PrivateListEntry]) -> tuple[str, int]:
    """Re-importable UTF-8 CSV of active entries with every text cell neutralized."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(EXPORT_HEADERS)
    neutralized = 0
    for entry in sorted(entries, key=lambda item: item.entry_id):
        content = entry.content
        if content is None:
            raise ValueError("PRIVATE_LIST_EXPORT_TOMBSTONE")
        identifier = content.identifier
        row = []
        # The NIT keeps its declared form so a re-import is an exact no-op; the
        # calculated digit is informative and maps to "ignore" when re-imported.
        declared = identifier and identifier.check_digit_status == "declared_valid"
        for value in (
            (f"{identifier.value}-{identifier.check_digit}" if declared else identifier.value)
            if identifier
            else "",
            identifier.check_digit if identifier else "",
            content.primary_name,
            " | ".join(content.aliases),
            content.category,
            content.private_note,
            content.source_reference,
            content.valid_until.isoformat() if content.valid_until else "",
        ):
            cell, changed = neutralize_cell(value)
            neutralized += changed
            row.append(cell)
        writer.writerow(row)
    return buffer.getvalue(), neutralized
