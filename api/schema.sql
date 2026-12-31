-- One row per time series, e.g. cpi.all_items.inflation
CREATE TABLE series (
    id        TEXT PRIMARY KEY,
    topic     TEXT NOT NULL CHECK (topic IN ('cpi', 'trade', 'gdp')),
    measure   TEXT NOT NULL,
    unit      TEXT NOT NULL,
    frequency TEXT NOT NULL CHECK (frequency IN ('monthly', 'quarterly', 'annual'))
);

-- One row per value per release, so revisions are never lost.
-- "release" is the period the release reports on, not its publication date.
CREATE TABLE observations (
    series_id TEXT NOT NULL REFERENCES series (id),
    period    TEXT NOT NULL,          -- 2026-11, 2026-Q3 or 2025
    release   TEXT NOT NULL,          -- 2026-11 or 2026-Q3
    base      TEXT,                   -- price or index base, NULL for trade
    value     DOUBLE NOT NULL,
    printing  INTEGER NOT NULL,       -- 2 when a release prints the period twice
    PRIMARY KEY (series_id, period, release, printing)
);

-- Errors found in the agency's own printed tables
CREATE TABLE errata (
    topic         TEXT NOT NULL,
    publication   TEXT NOT NULL,
    first_release TEXT NOT NULL,
    last_release  TEXT NOT NULL,
    table_name    TEXT,
    period        TEXT,
    what          TEXT,
    printed       TEXT,
    should_be     TEXT,
    evidence      TEXT
);
