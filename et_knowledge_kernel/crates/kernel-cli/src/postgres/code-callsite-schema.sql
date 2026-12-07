CREATE TABLE IF NOT EXISTS et_code_call_site (
    proposal text NOT NULL REFERENCES et_proposal(id),
    source_ref text NOT NULL,
    line integer NOT NULL CHECK (line > 0),
    PRIMARY KEY (proposal,source_ref,line)
);
