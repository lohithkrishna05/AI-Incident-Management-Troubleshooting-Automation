CREATE TABLE IF NOT EXISTS incidents (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    fingerprint  TEXT NOT NULL UNIQUE,         -- one incident per distinct error
    status       TEXT NOT NULL DEFAULT 'open', -- 'diagnosed' once a cause is approved
    service      TEXT,
    error_type   TEXT,
    message      TEXT NOT NULL,
    count        INTEGER NOT NULL DEFAULT 1,   -- how many times the error was received
    first_seen   TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen    TIMESTAMPTZ NOT NULL DEFAULT now(),
    latest_error JSONB NOT NULL                -- the newest occurrence, with its stack trace
);

CREATE TABLE IF NOT EXISTS investigations (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    incident_id BIGINT NOT NULL REFERENCES incidents (id) ON DELETE CASCADE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    model       TEXT NOT NULL,   -- which AI model answered
    summary     TEXT NOT NULL,
    causes      JSONB NOT NULL   -- the suggested causes, most likely first
);

-- Added later, so databases made by an earlier version get these columns too.
ALTER TABLE investigations
    ADD COLUMN IF NOT EXISTS decision       TEXT NOT NULL DEFAULT 'pending',
    ADD COLUMN IF NOT EXISTS approved_cause INTEGER,
    ADD COLUMN IF NOT EXISTS reviewer       TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS review_note    TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS reviewed_at    TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS reports (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    incident_id      BIGINT NOT NULL REFERENCES incidents (id) ON DELETE CASCADE,
    investigation_id BIGINT NOT NULL UNIQUE REFERENCES investigations (id) ON DELETE CASCADE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    markdown         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS investigations_by_incident ON investigations (incident_id, id);

-- Filled from the files in runbooks/ each time the service starts.
CREATE TABLE IF NOT EXISTS runbook_sections (
    file     TEXT NOT NULL,
    position INTEGER NOT NULL,     -- the order of the sections in the file
    title    TEXT NOT NULL,
    heading  TEXT NOT NULL,
    content  TEXT NOT NULL,
    -- The words to search in. A match in the title (A) counts most, then the heading (B).
    search   TSVECTOR GENERATED ALWAYS AS (
        setweight(to_tsvector('english', title), 'A') ||
        setweight(to_tsvector('english', heading), 'B') ||
        setweight(to_tsvector('english', content), 'C')
    ) STORED,
    PRIMARY KEY (file, position)
);

CREATE INDEX IF NOT EXISTS runbook_sections_search ON runbook_sections USING GIN (search);
