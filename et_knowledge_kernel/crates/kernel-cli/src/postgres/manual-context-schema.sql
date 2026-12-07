CREATE TABLE IF NOT EXISTS et_manual_example_context (
    proposal text PRIMARY KEY REFERENCES et_proposal(id),
    input_id text NOT NULL REFERENCES et_short_input(id),
    source_ref text NOT NULL,
    proof jsonb NOT NULL
)
