-- Companies somebody saw in a public directory, exactly as it described them. A link or a case
-- can open them again even while the directories are switched off. Public facts only.
CREATE TABLE market_company (
    candidate_id TEXT PRIMARY KEY CHECK (candidate_id GLOB 'company-candidate-*'),
    nit TEXT NOT NULL,
    read_at TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json))
) WITHOUT ROWID;

CREATE INDEX market_company_nit ON market_company (nit);

-- Companies each workspace opened, to offer them again in its own search box.
CREATE TABLE market_company_opened (
    tenant_id TEXT NOT NULL REFERENCES identity_tenant (tenant_id),
    nit TEXT NOT NULL,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    -- It is an invented company, offered only while the installation shows made-up data.
    sample INTEGER NOT NULL CHECK (sample IN (0, 1)),
    opened_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, nit)
) WITHOUT ROWID;

CREATE INDEX market_company_opened_recent ON market_company_opened (tenant_id, opened_at);
