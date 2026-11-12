-- Runs ONCE, the first time the Postgres volume is created.
-- (To run it again: make reset  -> deletes the volume.)

-- Separate databases for the tools' own internal state.
CREATE DATABASE metabase;
CREATE DATABASE prefect;

-- Inside our main database (commercelake), one schema per data layer.
-- Data moves left to right:  raw -> (quarantine) -> staging -> warehouse
\connect commercelake

CREATE SCHEMA IF NOT EXISTS meta;        -- sources, pipeline runs, checkpoints, quality results
CREATE SCHEMA IF NOT EXISTS raw;         -- records exactly as received from the source
CREATE SCHEMA IF NOT EXISTS quarantine;  -- records that failed validation
CREATE SCHEMA IF NOT EXISTS staging;     -- cleaned, typed, deduplicated records (dbt)
CREATE SCHEMA IF NOT EXISTS warehouse;   -- facts and dimensions for analytics (dbt)
