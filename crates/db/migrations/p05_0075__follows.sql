-- Public bodies, contracts, companies, searches and places that the people of a workspace follow.
-- Each one is looked at once a day, for as long as somebody follows it.
CREATE TABLE follow_thing (
 thing_id TEXT PRIMARY KEY,
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 kind TEXT NOT NULL CHECK(kind IN ('body','contract','company','search','place')),
 key TEXT NOT NULL,
 title TEXT NOT NULL,
 detail TEXT,
 href TEXT NOT NULL,
 -- Whether it is in the made-up data. What is real is never compared with what is not.
 made INTEGER NOT NULL CHECK(made IN (0,1)),
 created_by TEXT NOT NULL REFERENCES identity_principal(principal_id),
 created_at TEXT NOT NULL,
 next_at TEXT NOT NULL,
 -- When the last look that could read everything ended.
 looked_at TEXT,
 failures INTEGER NOT NULL DEFAULT 0,
 trouble TEXT,
 lease_token TEXT,
 lease_until TEXT,
 -- What there was then, to tell what is different.
 seen_json TEXT CHECK(seen_json IS NULL OR json_valid(seen_json)),
 UNIQUE(tenant_id,kind,key,made)
);
CREATE INDEX follow_thing_due ON follow_thing(made,next_at);
CREATE TABLE follow_person (
 thing_id TEXT NOT NULL REFERENCES follow_thing(thing_id) ON DELETE CASCADE,
 principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
 since TEXT NOT NULL,
 PRIMARY KEY(thing_id,principal_id)
) WITHOUT ROWID;
CREATE INDEX follow_person_principal ON follow_person(principal_id);
-- What each look found that was not there before.
CREATE TABLE follow_news (
 news_id INTEGER PRIMARY KEY AUTOINCREMENT,
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 thing_id TEXT NOT NULL REFERENCES follow_thing(thing_id) ON DELETE CASCADE,
 found_at TEXT NOT NULL,
 -- 'more' stands for the ones that a look with too many leaves out.
 kind TEXT NOT NULL CHECK(kind IN ('new','changed','more')),
 what TEXT NOT NULL,
 title TEXT,
 detail TEXT,
 before TEXT,
 now TEXT,
 href TEXT,
 dataset TEXT NOT NULL,
 -- Already there when somebody began to follow. It is shown, and no letter tells it.
 first INTEGER NOT NULL DEFAULT 0 CHECK(first IN (0,1))
);
CREATE INDEX follow_news_tenant ON follow_news(tenant_id,news_id);
CREATE INDEX follow_news_thing ON follow_news(thing_id,news_id);
-- Until where the letters have told each person what is new.
CREATE TABLE follow_reader (
 tenant_id TEXT NOT NULL REFERENCES identity_tenant(tenant_id),
 principal_id TEXT NOT NULL REFERENCES identity_principal(principal_id),
 -- The last news and the last change of a watched company that a letter told.
 told INTEGER NOT NULL DEFAULT 0,
 changes_told INTEGER NOT NULL DEFAULT 0,
 -- Where that letter began, to tell it all again when it never went out.
 told_from INTEGER NOT NULL DEFAULT 0,
 changes_from INTEGER NOT NULL DEFAULT 0,
 -- Day of the last letter, and until when the last weekly line told everything.
 told_on TEXT,
 weekly_at TEXT NOT NULL,
 PRIMARY KEY(tenant_id,principal_id)
) WITHOUT ROWID;
