WITH policy AS MATERIALIZED (
    SELECT * FROM et_source_question WHERE node=$1
), members AS MATERIALIZED (
    SELECT q.* FROM et_source_question q WHERE q.node=$1
    UNION ALL
    SELECT q.* FROM policy owner JOIN et_source_question q
      ON q.policy ? 'finding_scope' AND et_scope_key(q.policy->'finding_scope')=et_scope_key(owner.policy->'finding_scope')
    WHERE q.node<>$1 AND EXISTS (SELECT FROM et_field_finding f WHERE f.node=$1 AND et_allowed(f.proposal,f.source_ref))
), pins AS MATERIALIZED (
    SELECT q.node,pin.*, (q.policy->'levels'->>pin.category)::int AS weight
    FROM members q CROSS JOIN LATERAL jsonb_to_recordset(q.policy->'sources')
        AS pin(source_ref text, quote text, value text, category text)
), rated AS MATERIALIZED (
    SELECT p.id, p.body->>'claim' AS value, o.body->>'source_ref' AS source_ref,
           p.body->>'quote' AS quote, CASE WHEN f.proposal IS NOT NULL OR (pin.category IN ('human','hardware') AND pin.weight=3)
                THEN 4 ELSE coalesce(pin.weight,1) END AS weight, f.proposal IS NOT NULL AS attested,
           coalesce(f.origin,pin.category,'inference') AS category
    FROM et_proposal p JOIN et_observation o ON o.id=p.observation
    LEFT JOIN et_field_finding f ON f.proposal=p.id
    LEFT JOIN pins pin ON pin.node=p.node AND pin.source_ref=o.body->>'source_ref'
                      AND pin.quote=p.body->>'quote' AND pin.value=p.body->>'claim'
    WHERE p.node IN (SELECT node FROM members) AND et_allowed(p.id,o.body->>'source_ref')
), peak AS (SELECT max(weight) AS weight FROM rated), winners AS (
    SELECT DISTINCT ON (r.value) r.value,r.id,r.source_ref,r.quote,r.category
    FROM rated r JOIN peak ON peak.weight=r.weight
    ORDER BY r.value,r.attested DESC,r.source_ref,r.id
), summary AS (
    SELECT (SELECT count(*) FROM winners) AS total,
           coalesce(jsonb_agg(to_jsonb(w) ORDER BY w.value),'[]') AS choices
    FROM (SELECT * FROM winners ORDER BY value LIMIT 10) w
)
SELECT jsonb_build_object('node',q.node,'policy_version',q.version,
    'status',CASE WHEN total=0 THEN 'unconfirmed' WHEN total>1 THEN 'conflict'
                  WHEN weight=1 THEN 'low_reference' ELSE 'adopted' END,
    'confidence',CASE weight WHEN 1 THEN 'low' WHEN 2 THEN 'medium' WHEN 3 THEN 'high' WHEN 4 THEN 'high' END,
    'choice_count',total,'choices',choices)
FROM policy q CROSS JOIN peak CROSS JOIN summary
