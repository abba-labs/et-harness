CREATE TABLE et_catalog_group (
    revision bigint PRIMARY KEY CHECK (revision > 0),
    definition jsonb NOT NULL,
    group_id text GENERATED ALWAYS AS (definition->>'id') STORED NOT NULL UNIQUE,
    actor text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
