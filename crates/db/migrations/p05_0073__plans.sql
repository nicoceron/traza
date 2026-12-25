-- The plan of each workspace that pays for itself, with one row for each way to have it.
CREATE TABLE billing_term (
 tenant_id TEXT NOT NULL REFERENCES billing_workspace(tenant_id),
 basis TEXT NOT NULL CHECK(basis IN ('trial','card','invoice')),
 plan TEXT NOT NULL,
 every TEXT CHECK(every IN ('month','year')),
 state TEXT NOT NULL CHECK(state IN ('active','late','ended')),
 starts_at TEXT NOT NULL,
 ends_at TEXT NOT NULL,
 late_at TEXT,
 canceling INTEGER NOT NULL DEFAULT 0 CHECK(canceling IN (0,1)),
 next_json TEXT CHECK(next_json IS NULL OR json_valid(next_json)),
 note TEXT,
 updated_at TEXT NOT NULL,
 PRIMARY KEY(tenant_id,basis)
);
-- Each person tries the service once.
CREATE TABLE billing_trial (
 issuer TEXT NOT NULL,
 subject TEXT NOT NULL,
 tenant_id TEXT NOT NULL,
 started_at TEXT NOT NULL,
 PRIMARY KEY(issuer,subject)
);
-- What a workspace used of its plan each month.
CREATE TABLE plan_usage (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 month TEXT NOT NULL CHECK(length(month)=7),
 measure TEXT NOT NULL CHECK(measure IN ('rows','calls','questions')),
 used INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(tenant_id,month,measure)
);
-- Companies compared with official lists each month, and the first run that compared each one.
CREATE TABLE plan_company (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 month TEXT NOT NULL CHECK(length(month)=7),
 company TEXT NOT NULL CHECK(length(company)=64),
 run TEXT NOT NULL,
 PRIMARY KEY(tenant_id,month,company)
);
CREATE INDEX plan_company_run ON plan_company(tenant_id,run);
