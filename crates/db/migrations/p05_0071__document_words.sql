-- The words of each file, to find it by what it says. The index does not keep the texts, and
-- forgets the words of a text at the moment it is erased.
CREATE TABLE document_word (
 word_id INTEGER PRIMARY KEY,
 tenant_id TEXT NOT NULL,
 document_id TEXT NOT NULL,
 kind TEXT NOT NULL,
 item_key TEXT NOT NULL,
 UNIQUE(tenant_id,document_id,kind,item_key)
);
CREATE VIRTUAL TABLE document_words USING fts5(tenant, text, content='', tokenize='unicode61 remove_diacritics 2');
INSERT INTO document_words(document_words,rank) VALUES('secure-delete',1);
-- A quote repeats what its page says.
INSERT INTO document_word(tenant_id,document_id,kind,item_key)
 SELECT tenant_id,document_id,kind,item_key FROM document_content WHERE kind<>'quote';
INSERT INTO document_words(rowid,tenant,text)
 SELECT w.word_id,c.tenant_id,c.text FROM document_word w JOIN document_content c USING(tenant_id,document_id,kind,item_key);
CREATE TRIGGER document_content_found AFTER INSERT ON document_content WHEN new.kind<>'quote'
BEGIN
 INSERT INTO document_word(tenant_id,document_id,kind,item_key) VALUES(new.tenant_id,new.document_id,new.kind,new.item_key);
 INSERT INTO document_words(rowid,tenant,text) VALUES(last_insert_rowid(),new.tenant_id,new.text);
END;
CREATE TRIGGER document_content_forgotten AFTER DELETE ON document_content WHEN old.kind<>'quote'
BEGIN
 INSERT INTO document_words(document_words,rowid,tenant,text)
  SELECT 'delete',word_id,old.tenant_id,old.text FROM document_word
  WHERE tenant_id=old.tenant_id AND document_id=old.document_id AND kind=old.kind AND item_key=old.item_key;
 DELETE FROM document_word WHERE tenant_id=old.tenant_id AND document_id=old.document_id AND kind=old.kind AND item_key=old.item_key;
END;
CREATE TRIGGER document_content_no_update BEFORE UPDATE ON document_content
BEGIN SELECT RAISE(ABORT,'The text of a document is written once'); END;
