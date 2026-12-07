CREATE TABLE et_field_finding (
    proposal text PRIMARY KEY REFERENCES et_proposal(id),
    node text NOT NULL REFERENCES et_source_question(node),
    scope jsonb NOT NULL,
    origin text NOT NULL CHECK (origin IN ('hardware','human')),
    source_ref text NOT NULL,
    outcome boolean NOT NULL,
    UNIQUE (scope,origin,source_ref)
);
CREATE INDEX et_finding_scope ON et_field_finding(scope,node);
CREATE FUNCTION et_scope_key(scope jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE RETURN scope-'positive'-'negative';
CREATE INDEX et_question_finding_scope ON et_source_question (et_scope_key(policy->'finding_scope')) WHERE policy ? 'finding_scope';
CREATE FUNCTION et_effective_question(question text) RETURNS text LANGUAGE sql STABLE AS $$
    SELECT coalesce((SELECT f.node FROM et_source_question q
        JOIN et_field_finding f ON f.scope=et_scope_key(q.policy->'finding_scope')
        WHERE q.node=question AND et_allowed(f.proposal,f.source_ref) LIMIT 1),question)
$$;
