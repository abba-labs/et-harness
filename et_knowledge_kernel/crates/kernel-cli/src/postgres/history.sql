WITH members AS MATERIALIZED (
    SELECT p.*, o.actor AS source_actor, o.body->>'source_ref' AS source_ref,
       CASE WHEN EXISTS(SELECT FROM et_feature_evidence e WHERE e.proposal=p.id)
            THEN EXISTS(SELECT FROM et_feature_evidence e WHERE e.proposal=p.id AND et_allowed(p.id,e.source_ref))
            ELSE et_allowed(p.id,o.body->>'source_ref') END AS allowed
    FROM et_proposal p JOIN et_observation o ON o.id=p.observation WHERE p.root_id=$1
), reviews AS MATERIALIZED (
    SELECT * FROM et_review WHERE root_id=$1
), last_review AS (
    SELECT * FROM reviews ORDER BY generation DESC LIMIT 1
), source_question AS (
    SELECT q.answer,
           CASE WHEN q.answer->>'status'='adopted' THEN q.answer#>>'{choices,0,id}' END AS chosen
    FROM et_source_question q WHERE q.node=(SELECT node FROM members LIMIT 1)
)
SELECT jsonb_build_object(
    'target',$1::text,
    'head',(SELECT id FROM members WHERE version IS NOT NULL ORDER BY version DESC LIMIT 1),
    'version',max(version),
    'contribution_count',count(*),
    'review_version',coalesce((SELECT generation FROM last_review),0),
    'current',CASE WHEN EXISTS(SELECT 1 FROM source_question)
                   THEN (SELECT chosen FROM source_question WHERE chosen IN (SELECT id FROM members))
                   ELSE (SELECT chosen FROM last_review WHERE cardinality(considered)=(SELECT count(*) FROM members)
                         AND chosen IN (SELECT id FROM members WHERE allowed)
                         AND et_proof_allowed(body->'verification')) END,
    'entries',(SELECT jsonb_agg(jsonb_build_object(
        'proposal',p.body,'contributor',p.actor,'source_ref',p.source_ref,'source_contributor',p.source_actor,
        'version',p.version,'base_version',p.base_version,'seen_version',p.seen_version,
        'version_conflict',p.version IS NULL,'recorded_at',p.recorded_at,
        'knowledge_state',CASE WHEN NOT p.allowed OR NOT et_proof_allowed(decision.body->'verification') THEN 'withdrawn'
                               WHEN q.chosen=p.id THEN 'source_ranked' WHEN q.answer IS NOT NULL
                               THEN 'source_candidate' ELSE coalesce(v.knowledge_state,'superseded') END
    ) ORDER BY p.seen_version,p.version NULLS LAST,p.id)
        FROM members p LEFT JOIN et_visible_proposal v ON v.id=p.id LEFT JOIN source_question q ON true
        LEFT JOIN et_review decision ON decision.id=v.review_id AND decision.chosen=p.id),
    'reviews',coalesce((SELECT jsonb_agg(jsonb_build_object(
        'decision',r.body,'reviewer',r.actor,'review_version',r.generation,'considered',r.considered,
        'recorded_at',r.recorded_at,'observation',p.observation,'quote',p.body->>'quote','source_ref',p.source_ref
    ) ORDER BY r.generation) FROM reviews r JOIN members p ON p.id=r.chosen),'[]'::jsonb)
) || coalesce((SELECT jsonb_build_object('source_answer',answer) FROM source_question),'{}'::jsonb)
FROM members HAVING count(*)>0
