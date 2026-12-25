-- What somebody asked the assistant. The run itself is in agent_agent_run.
CREATE TABLE assistant_question (
 agent_run_id TEXT PRIMARY KEY REFERENCES agent_agent_run(agent_run_id),
 tenant_id TEXT NOT NULL,
 principal_id TEXT NOT NULL,
 question TEXT NOT NULL,
 case_id TEXT,
 wants TEXT NOT NULL CHECK(wants IN ('answer','analysis','report_draft')),
 sample INTEGER NOT NULL DEFAULT 0 CHECK(sample IN (0,1)),
 cost_usd TEXT NOT NULL DEFAULT '0',
 parts_json TEXT NOT NULL DEFAULT '[]',
 created_at TEXT NOT NULL
);
CREATE INDEX assistant_question_own_idx ON assistant_question(tenant_id,principal_id,created_at DESC,agent_run_id DESC);
-- What the assistant costs each workspace every month. Deleting a question does not give it back.
CREATE TABLE assistant_month (
 month TEXT NOT NULL,
 tenant_id TEXT NOT NULL,
 questions INTEGER NOT NULL DEFAULT 0,
 cost_usd TEXT NOT NULL DEFAULT '0',
 PRIMARY KEY(month,tenant_id)
);
-- The records that an answer cites, as they were when it read them.
CREATE TABLE assistant_record (
 agent_run_id TEXT NOT NULL REFERENCES assistant_question(agent_run_id) ON DELETE CASCADE,
 record_id TEXT NOT NULL,
 ordinal INTEGER NOT NULL,
 payload_json TEXT NOT NULL,
 sha256 TEXT NOT NULL,
 PRIMARY KEY(agent_run_id,record_id)
);
-- Files that it read, cited or not.
CREATE TABLE assistant_read (
 agent_run_id TEXT NOT NULL REFERENCES assistant_question(agent_run_id) ON DELETE CASCADE,
 tenant_id TEXT NOT NULL,
 document_id TEXT NOT NULL,
 PRIMARY KEY(agent_run_id,document_id)
);
CREATE INDEX assistant_read_document_idx ON assistant_read(tenant_id,document_id);
-- A question goes with everything that was kept to answer it.
CREATE TRIGGER assistant_question_removed AFTER DELETE ON assistant_question
BEGIN
 DELETE FROM agent_tool_call WHERE agent_run_id=old.agent_run_id;
 DELETE FROM agent_agent_run WHERE agent_run_id=old.agent_run_id;
END;
-- When the text of a file is erased, so are the answers that read it.
CREATE TRIGGER assistant_forgets_document AFTER DELETE ON document_content WHEN old.kind='page'
BEGIN
 DELETE FROM assistant_question WHERE agent_run_id IN
  (SELECT agent_run_id FROM assistant_read WHERE tenant_id=old.tenant_id AND document_id=old.document_id);
END;
