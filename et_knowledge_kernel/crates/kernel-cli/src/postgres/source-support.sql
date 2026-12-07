WITH owner AS MATERIALIZED (SELECT et_effective_question($1) AS node), members AS MATERIALIZED (
    SELECT q.* FROM et_source_question q,owner w WHERE q.node=w.node
    UNION ALL
    SELECT q.* FROM owner w JOIN et_field_finding f ON f.node=w.node
    JOIN et_source_question q ON q.policy ? 'finding_scope' AND et_scope_key(q.policy->'finding_scope')=f.scope
    WHERE q.node<>w.node AND et_allowed(f.proposal,f.source_ref)
    GROUP BY q.node
), candidates AS (
    SELECT p.id,p.actor,p.body->>'quote' AS quote,o.body->>'source_ref' AS ref,
           coalesce(f.origin,pin.category,'inference') AS category,
           CASE WHEN f.proposal IS NOT NULL THEN 3 ELSE coalesce((q.policy->'levels'->>pin.category)::int,1) END AS weight
    FROM et_proposal p JOIN et_observation o ON o.id=p.observation
    JOIN members q ON q.node=p.node LEFT JOIN et_field_finding f ON f.proposal=p.id
    LEFT JOIN LATERAL jsonb_to_recordset(q.policy->'sources') pin(source_ref text, quote text, value text, category text)
        ON pin.source_ref=o.body->>'source_ref' AND pin.quote=p.body->>'quote' AND pin.value=$2
    WHERE p.body->>'claim'=$2 AND et_allowed(p.id,o.body->>'source_ref')
), contributors AS (
    SELECT ref,quote,category,weight,actor FROM candidates
    UNION SELECT c.ref,c.quote,c.category,c.weight,i.actor FROM candidates c JOIN et_short_input i ON i.proposal=c.id
)
SELECT jsonb_build_object('source_ref',c.ref,'quote',c.quote,'contributors',array_agg(c.actor ORDER BY c.actor),
    'category',c.category,'weight',c.weight)
FROM contributors c GROUP BY c.ref,c.quote,c.category,c.weight ORDER BY c.ref,c.quote,c.category
