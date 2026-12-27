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
