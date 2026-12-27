CREATE TABLE IF NOT EXISTS incidents (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    fingerprint  TEXT NOT NULL UNIQUE,         -- one incident per distinct error
    status       TEXT NOT NULL DEFAULT 'open',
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

CREATE INDEX IF NOT EXISTS investigations_by_incident ON investigations (incident_id, id);
