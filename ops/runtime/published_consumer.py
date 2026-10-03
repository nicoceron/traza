"""Question index over the accepted SurveyReads projection; no acquisition."""

from collections import Counter

from cpdi_contracts import ContractViolation, canonical_json_hash
from cpdi_contracts.published_consumer import (
    FAMILIES,
    LIMITATIONS,
    PublishedBriefRequest,
    PublishedCatalog,
    PublishedCatalogQuery,
    PublishedCell,
    PublishedSnapshot,
    question_label,
)


class PublishedQuestions:
    def __init__(self, reader):
        self.reader = reader
        self.cells = {}
        for rows in reader.indicator_rows.values():
            for row in rows:
                cell = PublishedCell.from_record(row)
                identity = cell.selection.indicator_id
                if identity in self.cells:
                    raise ContractViolation(
                        "Duplicate published identity.", code="PUBLISHED_REGISTRY_INVALID"
                    )
                self.cells[identity] = cell
        self.sources = {"survey-discovery": reader.discovery_revision, **reader.indicator_revisions}
        self.revision = canonical_json_hash(
            {
                "version": "published-questions/1",
                "sources": self.sources,
                "selections": [
                    self.cells[key].selection.model_dump(mode="json") for key in sorted(self.cells)
                ],
            }
        )

    def catalog(self, query):
        from ops.runtime.survey_reads import _indicator_match, _match

        query = PublishedCatalogQuery.model_validate(query)
        _match(query.query)
        family_cells = [
            cell for cell in self.cells.values() if cell.record()["family"] == query.family
        ]
        found = [cell for cell in family_cells if _indicator_match(cell.record(), query.query)]

        def facets(cells, field, label):
            values = {}
            counts = Counter()
            for cell in cells:
                key = getattr(cell.selection, field)
                values[key] = label(cell.record())
                counts[key] += 1
            return [
                {"id": key, "label": values[key], "count": counts[key]}
                for key in sorted(values, key=lambda k: (values[k], k))
            ]

        questions = facets(
            found,
            "question_id",
            lambda r: (
                question_label(r)
                + " · "
                + r["source_url"].rsplit("/", 1)[-1]
                + " · "
                + r["source_locator"].get("sheet", r["source_locator"].get("worksheet", ""))
            ),
        )
        if query.question_id is not None:
            found = [c for c in found if c.selection.question_id == query.question_id]
        periods = facets(found, "period", lambda r: r["period"])
        if query.period is not None:
            found = [c for c in found if c.selection.period == query.period]
        domains = facets(
            found,
            "domain_id",
            lambda r: (
                r["geography"]["label"]
                + (" · " + r["geographic_scope"] if r.get("geographic_scope") else "")
            ),
        )
        if query.domain_id is not None:
            found = [c for c in found if c.selection.domain_id == query.domain_id]
        cohorts = facets(
            found,
            "cohort_id",
            lambda r: (
                r["population"]
                + " · "
                + " / ".join(
                    str(value) for value in (r["cohort"] or {}).values() if value is not None
                )
                + " · "
                + r["unit"]
            ),
        )
        if query.cohort_id is not None:
            found = [c for c in found if c.selection.cohort_id == query.cohort_id]
        counts = Counter(c.record()["family"] for c in self.cells.values())
        body = dict(
            schema_version="published-consumer-catalog/1",
            request=query.model_dump(mode="json"),
            registry_revision=self.revision,
            source_revisions=self.sources,
            families=[{"family": f, "count": counts[f]} for f in FAMILIES],
            questions=questions,
            periods=periods,
            domains=domains,
            cohorts=cohorts,
            items=[
                cell.model_dump(mode="json")
                for cell in found[query.offset : query.offset + query.limit]
            ],
            total=len(found),
            status="published_estimates"
            if found
            else ("no_matching_estimates" if family_cells else "not_materialized"),
            limitations=LIMITATIONS,
        )
        return PublishedCatalog(**body, sha256=canonical_json_hash(body))

    def snapshot(self, request):
        request = PublishedBriefRequest.model_validate(request)
        if request.registry_revision != self.revision:
            raise ContractViolation(
                "Published registry changed.", code="PUBLISHED_REGISTRY_CHANGED"
            )
        wanted = {cell.indicator_id for cell in request.cells}
        # Recheck the actual accepted projection at execution, including duplicate
        # identity/mutation refusal; no precomputed catalog entry supplies a value.
        found = [
            PublishedCell.from_record(row)
            for rows in self.reader.indicator_rows.values()
            for row in rows
            if row["indicator_id"] in wanted
        ]
        if len(found) != len(wanted) or len({c.selection.indicator_id for c in found}) != len(
            wanted
        ):
            raise ContractViolation("Selected cells unavailable.", code="PUBLISHED_CELLS_INVALID")
        by_id = {cell.selection.indicator_id: cell for cell in found}
        cells = []
        for selector in request.cells:
            current = by_id[selector.indicator_id]
            if current.selection != selector or current != self.cells.get(selector.indicator_id):
                raise ContractViolation("Selected cell changed.", code="PUBLISHED_CELLS_INVALID")
            cells.append(current)
        return PublishedSnapshot(
            registry_revision=self.revision, source_revisions=self.sources, cells=cells
        )
