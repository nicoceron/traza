-- Answers to the reviewed questions about a department and a year. They come from public tables
-- and say nothing about who asked, so every workspace shares them. A brief saved in a case names
-- one by its digest.

CREATE TABLE sector_answer (
    result_sha256 TEXT PRIMARY KEY CHECK (length(result_sha256) = 64),
    question_sha256 TEXT NOT NULL CHECK (length(question_sha256) = 64),
    recipe_id TEXT NOT NULL,
    department TEXT NOT NULL CHECK (length(department) = 2),
    year INTEGER NOT NULL,
    run_id TEXT NOT NULL UNIQUE,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    created_at TEXT NOT NULL
) WITHOUT ROWID;

CREATE INDEX sector_answer_by_question ON sector_answer (question_sha256, created_at);
