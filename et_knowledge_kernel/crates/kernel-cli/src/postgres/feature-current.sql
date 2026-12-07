SELECT jsonb_build_object('proposal',p.body || jsonb_build_object('quote',e.proof->>'evidence','observation',e.observation),
    'source_ref',e.source_ref,'verification',e.proof,'verification_scope','group_register_entry',
    'source_contributor',i.actor,'contributor',p.actor,'contribution_id',e.input_id,
    'group_evidence',e.sources,'version',p.version,'root',p.root_id,'version_conflict',false,
    'knowledge_state',CASE WHEN q.node IS NULL THEN 'reviewed' ELSE 'source_ranked' END)
FROM et_visible_proposal p
LEFT JOIN et_source_question q ON q.node=p.node
CROSS JOIN LATERAL (
    SELECT s.*, jsonb_agg(s.proof) OVER (ORDER BY s.group_name,s.source_ref
        ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) AS sources FROM et_feature_evidence s
    WHERE s.proposal=p.id AND ($2='' OR s.group_name=$2)
        AND et_allowed(p.id,s.source_ref)
        AND (s.source_ref NOT LIKE 'svd:%' OR split_part(s.source_ref,'#',1)=$6)
    ORDER BY s.group_name,s.source_ref LIMIT 1
) e
JOIN et_short_input i ON i.id=e.input_id
WHERE p.node=$1 AND p.id>$3 AND p.version IS NOT NULL
    AND ((q.node IS NULL AND p.knowledge_state='reviewed') OR (q.answer->>'status'='adopted' AND q.answer#>>'{choices,0,id}'=p.id))
    AND ($5='' OR strpos(lower(p.body->>'claim'),lower($5))>0 OR strpos(lower(e.sources::text),lower($5))>0)
ORDER BY p.id LIMIT NULLIF($4,'')::bigint
