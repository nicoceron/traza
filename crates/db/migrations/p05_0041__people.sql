-- Names people see instead of internal identifiers. The identity itself never changes.

CREATE TABLE identity_person (
    principal_id TEXT PRIMARY KEY REFERENCES identity_principal(principal_id),
    display_name TEXT NOT NULL CHECK (length(display_name) BETWEEN 1 AND 120),
    updated_at TEXT NOT NULL
) WITHOUT ROWID;
