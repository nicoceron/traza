-- The companies and public buyers that the newest version of each case names, so the search box
-- and the identity page find a case by name or NIT without opening every version.
-- Derived from work_revision and cases_opportunity_evidence. Nothing is decided with it.

CREATE TABLE work_company (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    evidence_id TEXT NOT NULL,
    part TEXT NOT NULL CHECK (part IN ('company','buyer')),
    source_identity TEXT NOT NULL,
    name TEXT NOT NULL,
    -- Without check digit. Null when the source hides part of it, and then `ending` is known.
    nit TEXT,
    ending TEXT,
    PRIMARY KEY (tenant_id, case_id, evidence_id, source_identity)
) WITHOUT ROWID;

CREATE INDEX work_company_nit ON work_company (tenant_id, nit);

-- Which version of a case those rows come from. Zero is a folder with saved purchases only.
CREATE TABLE work_company_version (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
    case_id TEXT NOT NULL REFERENCES cases_case(case_id),
    revision INTEGER NOT NULL CHECK (revision >= 0),
    PRIMARY KEY (tenant_id, case_id)
) WITHOUT ROWID;
