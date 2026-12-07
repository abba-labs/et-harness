-- Same visibility as current: a source policy takes precedence over ordinary reviews.
WITH visible_source AS NOT MATERIALIZED (
    SELECT id,body->>'source_ref' AS ref FROM et_observation WHERE CASE WHEN body->>'source_ref' LIKE 'manual:sha256:%' THEN EXISTS (
         SELECT FROM jsonb_each($2::jsonb->'@manual') pin(identity,spec)
         CROSS JOIN LATERAL (VALUES (split_part(body->>'source_ref','/',4))) AS loc(key)
         WHERE pin.identity = regexp_replace(split_part(body->>'source_ref','#',2), '/[^/]+$', '')
           AND pin.spec->>'sha256' = split_part(split_part(body->>'source_ref','#',1),':',3)
           AND NOT COALESCE((pin.spec->'retired') ? loc.key,false)
           AND (COALESCE((pin.spec->'bundles') ? loc.key,false)
             OR EXISTS (SELECT FROM jsonb_array_elements(pin.spec->'pages') allowed(bounds)
                        WHERE substring(loc.key FROM '^p([1-9][0-9]{0,5})-L[0-9]+-L[0-9]+$')::int
                            BETWEEN (allowed.bounds->>0)::int AND (allowed.bounds->>1)::int)))
       ELSE body->>'source_ref' NOT LIKE 'code:sha256:%'
         OR $2::jsonb ->> regexp_replace(split_part(body->>'source_ref','#',2), '/[^/]+$', '')
            = split_part(split_part(body->>'source_ref','#',1),':',3)
       END
), scopes AS (
    SELECT key AS location, et_effective_question(n) AS node
    FROM jsonb_each($1::jsonb) CROSS JOIN LATERAL jsonb_array_elements_text(value) n
), available AS MATERIALIZED (
    SELECT n.node
    FROM (SELECT DISTINCT node FROM scopes) n
    LEFT JOIN et_source_question q USING (node)
    WHERE CASE WHEN q.node IS NULL THEN EXISTS (
        SELECT FROM et_visible_proposal p JOIN visible_source o ON o.id=p.observation
        LEFT JOIN et_review approved ON approved.id=p.review_id
        WHERE p.node=n.node AND p.knowledge_state='reviewed' AND et_allowed(p.id,o.ref)
            AND et_proof_allowed(approved.body->'verification')
    ) ELSE EXISTS (
        SELECT FROM et_proposal p JOIN visible_source o ON o.id=p.observation
        WHERE q.answer->>'status'='adopted' AND p.id=q.answer#>>'{choices,0,id}' AND p.node=q.node AND et_allowed(p.id,o.ref)
    ) END
)
SELECT DISTINCT location FROM scopes JOIN available USING (node)
