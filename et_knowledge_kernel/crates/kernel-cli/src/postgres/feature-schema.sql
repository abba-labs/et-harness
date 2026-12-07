CREATE TABLE et_feature_evidence (
    proposal text NOT NULL REFERENCES et_proposal(id),
    group_name text NOT NULL,
    source_ref text NOT NULL,
    input_id text NOT NULL REFERENCES et_short_input(id),
    observation text NOT NULL REFERENCES et_observation(id),
    proof jsonb NOT NULL,
    PRIMARY KEY (proposal,group_name,source_ref)
)
