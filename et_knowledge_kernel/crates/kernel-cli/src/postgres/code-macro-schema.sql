CREATE TABLE IF NOT EXISTS et_code_macro (
    source_ref text PRIMARY KEY,
    definition jsonb NOT NULL
);
CREATE TABLE IF NOT EXISTS et_code_macro_use (
    proposal text NOT NULL REFERENCES et_proposal(id),
    source_ref text NOT NULL REFERENCES et_code_macro(source_ref),
    pins jsonb NOT NULL,
    PRIMARY KEY (proposal,source_ref)
);
CREATE INDEX IF NOT EXISTS et_code_macro_use_source ON et_code_macro_use(source_ref);
