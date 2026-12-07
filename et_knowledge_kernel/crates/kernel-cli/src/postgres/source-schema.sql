CREATE TABLE et_source_question (
    node text PRIMARY KEY,
    version bigint NOT NULL CHECK (version > 0),
    policy jsonb NOT NULL,
    answer jsonb NOT NULL DEFAULT '{}'
);
CREATE TABLE et_source_event (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    node text NOT NULL REFERENCES et_source_question(node),
    actor text NOT NULL,
    proposal text REFERENCES et_proposal(id),
    policy_snapshot jsonb,
    answer jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX et_source_event_node ON et_source_event(node,id);
