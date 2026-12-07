CREATE TABLE et_governance_event (
    revision bigint PRIMARY KEY CHECK (revision>0),
    id text NOT NULL UNIQUE,
    actor text NOT NULL,
    request jsonb NOT NULL,
    affected_nodes text[] NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE et_withdrawn (
    kind text NOT NULL CHECK (kind IN ('proposal','source','edition')),
    target text NOT NULL,
    revision bigint NOT NULL REFERENCES et_governance_event(revision),
    PRIMARY KEY(kind,target)
);
CREATE FUNCTION et_edition(ref text) RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE
RETURN substring(split_part(ref,'#',1) from '(?:^|[:@])(sha256:[0-9a-f]{64})$');
CREATE INDEX et_observation_locator ON et_observation USING hash ((body->>'source_ref'));
CREATE INDEX et_observation_edition ON et_observation (et_edition(body->>'source_ref'));
CREATE INDEX et_feature_evidence_locator ON et_feature_evidence (source_ref);
CREATE INDEX et_feature_evidence_edition ON et_feature_evidence (et_edition(source_ref));
CREATE TABLE et_svd_binding (
    source text PRIMARY KEY, device text NOT NULL, active boolean NOT NULL
);
CREATE UNIQUE INDEX et_svd_current_device ON et_svd_binding(device) WHERE active;
CREATE TABLE et_svd_publication (
    device text NOT NULL, revision bigint NOT NULL, id text NOT NULL UNIQUE, actor text NOT NULL,
    previous text NOT NULL, source text NOT NULL, reason text NOT NULL, changes jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(), PRIMARY KEY(device,revision)
);
CREATE FUNCTION et_allowed(pid text, ref text) RETURNS boolean LANGUAGE sql STABLE PARALLEL SAFE
RETURN NOT EXISTS (SELECT FROM et_withdrawn w WHERE
    (w.kind='proposal' AND w.target=pid) OR (w.kind='source' AND w.target=ref)
    OR (w.kind='edition' AND w.target=et_edition(ref)))
    AND NOT EXISTS (SELECT FROM et_svd_binding b WHERE b.source=split_part(ref,'#',1) AND NOT b.active);
CREATE INDEX et_governance_nodes ON et_governance_event USING gin(affected_nodes);
ALTER TABLE et_source_event ADD COLUMN governance_revision bigint REFERENCES et_governance_event(revision);
CREATE OR REPLACE VIEW et_bound_sources AS
    SELECT DISTINCT s.member,i.id AS input,i.source_ref,i.actor,s.label,
       CASE WHEN s.reason='same_verified_fact' AND (i.proposal IS NULL OR p.knowledge_state IS DISTINCT FROM 'reviewed')
            THEN 'historical' ELSE s.reason END AS relation,i.proposal AS support_proposal
    FROM et_feature_submission s JOIN et_short_input i ON i.id=s.supporting_input
    LEFT JOIN et_visible_proposal p ON p.id=i.proposal WHERE s.member IS NOT NULL;
CREATE INDEX et_short_route_edition ON et_short_route(et_edition(locator));
CREATE FUNCTION et_proof_allowed(proof jsonb) RETURNS boolean LANGUAGE sql STABLE PARALLEL SAFE
RETURN NOT EXISTS (SELECT FROM jsonb_each_text(proof->'evidence_versions') pin(ref,digest)
    WHERE NOT et_allowed(NULL,ref) OR NOT et_allowed(NULL,'sha256:'||lower(digest)));
CREATE FUNCTION et_ruling(answer jsonb) RETURNS jsonb LANGUAGE sql IMMUTABLE PARALLEL SAFE
RETURN jsonb_build_object('node',answer->'node','status',answer->'status',
    'adopted_value',CASE WHEN answer->>'status'='adopted' THEN answer#>'{choices,0,value}' END,
    'text',CASE answer->>'status'
        WHEN 'conflict' THEN '当前没有采纳唯一结论。最高等级的来源互相冲突，以下是待解决的说法。'
        WHEN 'low_reference' THEN '当前没有采纳正式结论。现有材料只够作为低置信线索。'
        WHEN 'unconfirmed' THEN '当前没有采纳正式结论。缺少适用的有效依据。'
        WHEN 'adopted' THEN answer#>>'{choices,0,value}' END);
ALTER TABLE et_source_event ADD COLUMN svd_publication text REFERENCES et_svd_publication(id) DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX et_review_dependencies ON et_review(chosen) WHERE body#>'{verification,evidence_versions}' IS NOT NULL;
CREATE INDEX et_publication_source ON et_svd_publication(source,revision DESC);

