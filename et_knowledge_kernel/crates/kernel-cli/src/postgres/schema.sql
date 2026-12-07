CREATE TABLE IF NOT EXISTS et_catalog (
    singleton boolean PRIMARY KEY CHECK (singleton),
    schema_version integer NOT NULL,
    nodes jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS et_observation (
    id text PRIMARY KEY,
    body jsonb NOT NULL CHECK (body->>'id' = id),
    actor text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS et_proposal (
    id text PRIMARY KEY,
    body jsonb NOT NULL CHECK (body->>'id' = id),
    observation text GENERATED ALWAYS AS (body->>'observation') STORED NOT NULL REFERENCES et_observation(id),
    node text GENERATED ALWAYS AS (body->>'node') STORED NOT NULL,
    link_target text GENERATED ALWAYS AS (body#>>'{link,target}') STORED REFERENCES et_proposal(id),
    actor text NOT NULL,
    root_id text NOT NULL REFERENCES et_proposal(id),
    base_version bigint,
    seen_version bigint NOT NULL,
    version bigint,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (root_id, version),
    CHECK ((base_version IS NULL AND root_id = id AND version IS NOT DISTINCT FROM 1 AND seen_version = 0)
        OR (base_version IS NOT NULL AND root_id <> id AND base_version BETWEEN 1 AND seen_version AND
            ((base_version = seen_version AND version IS NOT DISTINCT FROM seen_version + 1)
            OR (base_version < seen_version AND version IS NULL))))
);
CREATE INDEX IF NOT EXISTS et_proposal_node_id ON et_proposal (node, id);
CREATE INDEX IF NOT EXISTS et_proposal_observation_id ON et_proposal (observation, id);
