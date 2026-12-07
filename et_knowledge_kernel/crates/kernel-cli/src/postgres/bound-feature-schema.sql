CREATE TABLE et_bound_feature (
    feature text PRIMARY KEY REFERENCES et_catalog_group(group_id)
);
CREATE TABLE et_feature_member (
    feature text NOT NULL REFERENCES et_bound_feature(feature),
    proposal text PRIMARY KEY REFERENCES et_proposal(id),
    verified_input text NOT NULL REFERENCES et_short_input(id),
    witness bytea NOT NULL UNIQUE
);
CREATE TABLE et_feature_submission (
    parent_node text NOT NULL,
    primary_input text NOT NULL REFERENCES et_short_input(id),
    label text NOT NULL,
    requested_target text NOT NULL,
    supporting_input text NOT NULL REFERENCES et_short_input(id),
    feature text REFERENCES et_bound_feature(feature),
    member text REFERENCES et_feature_member(proposal),
    reason text NOT NULL,
    PRIMARY KEY(parent_node,primary_input,label,requested_target,supporting_input)
);
CREATE INDEX et_feature_member_bound ON et_feature_member(feature);
CREATE TABLE et_feature_alternate (
    proposal text PRIMARY KEY REFERENCES et_proposal(id),
    member text NOT NULL REFERENCES et_feature_member(proposal),
    CHECK (proposal <> member)
);
CREATE VIEW et_bound_sources AS
    SELECT DISTINCT s.member,i.id AS input,i.source_ref,i.actor,s.label,
       CASE WHEN s.reason='same_verified_fact' AND (i.proposal IS NULL OR p.knowledge_state IS DISTINCT FROM 'reviewed')
            THEN 'historical' ELSE s.reason END AS relation
    FROM et_feature_submission s JOIN et_short_input i ON i.id=s.supporting_input
    LEFT JOIN et_visible_proposal p ON p.id=i.proposal WHERE s.member IS NOT NULL;
CREATE INDEX et_feature_submission_member ON et_feature_submission(member) WHERE member IS NOT NULL;
CREATE INDEX et_feature_submission_input ON et_feature_submission(primary_input)
