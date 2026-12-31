-- Postgres. COLLATE "C" makes periods sort and compare by character, whatever the server's language.

-- One row per time series, e.g. cpi.all_items.inflation
CREATE TABLE IF NOT EXISTS series (
    id        TEXT PRIMARY KEY,
    topic     TEXT NOT NULL CHECK (topic IN ('cpi', 'trade', 'gdp')),
    measure   TEXT NOT NULL,
    unit      TEXT NOT NULL,
    frequency TEXT NOT NULL CHECK (frequency IN ('monthly', 'quarterly', 'annual'))
);

-- One row per value per release, so revisions are never lost.
-- "release" is the period the release reports on, not its publication date.
CREATE TABLE IF NOT EXISTS observations (
    series_id TEXT NOT NULL REFERENCES series (id),
    period    TEXT COLLATE "C" NOT NULL,  -- 2026-11, 2026-Q3 or 2025
    release   TEXT COLLATE "C" NOT NULL,  -- 2026-11 or 2026-Q3
    printing  INTEGER NOT NULL,           -- 2 when a release prints the period twice
    base      TEXT,                       -- price or index base, NULL for trade
    value     DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (series_id, period, release, printing)
);

-- Errors found in the agency's own printed tables
CREATE TABLE IF NOT EXISTS errata (
    topic         TEXT NOT NULL,
    publication   TEXT NOT NULL,
    first_release TEXT COLLATE "C" NOT NULL,
    last_release  TEXT COLLATE "C" NOT NULL,
    table_name    TEXT,
    period        TEXT COLLATE "C",
    what          TEXT,
    printed       TEXT,
    should_be     TEXT,
    evidence      TEXT
);
