CREATE TABLE et_candidate_attempt (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    input_id text NOT NULL REFERENCES et_short_input(id),
    candidate jsonb NOT NULL,
    decision jsonb NOT NULL,
    digest bytea NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (input_id,digest)
);
CREATE INDEX et_candidate_attempt_recent ON et_candidate_attempt(input_id,id DESC);
ALTER TABLE et_short_input ADD COLUMN accepted_attempt bigint REFERENCES et_candidate_attempt(id)
