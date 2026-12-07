WITH visible_source AS NOT MATERIALIZED (
    SELECT id,body->>'source_ref' AS ref FROM et_observation WHERE NOT $4::boolean OR CASE WHEN body->>'source_ref' LIKE 'manual:sha256:%' THEN EXISTS (
         SELECT FROM jsonb_each($6::jsonb->'@manual') pin(identity,spec)
         CROSS JOIN LATERAL (VALUES (split_part(body->>'source_ref','/',4))) AS loc(key)
         WHERE pin.identity = regexp_replace(split_part(body->>'source_ref','#',2), '/[^/]+$', '')
           AND pin.spec->>'sha256' = split_part(split_part(body->>'source_ref','#',1),':',3)
           AND NOT COALESCE((pin.spec->'retired') ? loc.key,false)
           AND (COALESCE((pin.spec->'bundles') ? loc.key,false)
             OR EXISTS (SELECT FROM jsonb_array_elements(pin.spec->'pages') allowed(bounds)
                        WHERE substring(loc.key FROM '^p([1-9][0-9]{0,5})-L[0-9]+-L[0-9]+$')::int
                            BETWEEN (allowed.bounds->>0)::int AND (allowed.bounds->>1)::int)))
       ELSE body->>'source_ref' NOT LIKE 'code:sha256:%'
         OR $6::jsonb ->> regexp_replace(split_part(body->>'source_ref','#',2), '/[^/]+$', '')
            = split_part(split_part(body->>'source_ref','#',1),':',3)
       END
), scope AS MATERIALIZED (
    SELECT DISTINCT CASE WHEN $4::boolean THEN et_effective_question(n) ELSE n END AS node
    FROM jsonb_array_elements_text($1::jsonb) n
), policies AS MATERIALIZED (
    SELECT q.node,q.answer,CASE WHEN q.answer->>'status'='adopted' THEN q.answer#>>'{choices,0,id}' END AS chosen
    FROM et_source_question q JOIN scope USING(node)
), page AS MATERIALIZED (
    SELECT part.*
    FROM scope visible
    CROSS JOIN LATERAL (
        SELECT p.* FROM et_visible_proposal p JOIN visible_source o ON o.id=p.observation
        LEFT JOIN et_review approved ON approved.id=p.review_id
        WHERE p.node = visible.node AND p.id > $2
          AND (NOT $4::boolean OR et_allowed(p.id,o.ref))
          AND (NOT $4::boolean OR et_proof_allowed(approved.body->'verification'))
          AND (NOT $4::boolean OR NOT EXISTS(SELECT FROM et_feature_evidence e WHERE e.proposal=p.id))
          AND (NOT $4::boolean OR NOT EXISTS(SELECT FROM et_feature_alternate a
               JOIN et_visible_proposal canonical ON canonical.id=a.member
               JOIN visible_source co ON co.id=canonical.observation
               WHERE a.proposal=p.id AND canonical.knowledge_state='reviewed' AND et_allowed(canonical.id,co.ref)))
          AND (NOT $4::boolean OR (p.knowledge_state='reviewed' AND NOT EXISTS
               (SELECT 1 FROM policies q WHERE q.node=visible.node)))
          AND ($5 = '' OR strpos(lower(p.body->>'claim'),lower($5)) > 0
                       OR strpos(lower(p.body->>'quote'),lower($5)) > 0)
        ORDER BY p.id LIMIT NULLIF($3,'')::bigint
    ) part
    UNION ALL
    SELECT p.*, NULL::text AS review_id,'source_ranked' AS knowledge_state
    FROM policies q JOIN et_proposal p ON p.id=q.chosen JOIN visible_source o ON o.id=p.observation
    WHERE $4::boolean AND p.id>$2 AND et_allowed(p.id,o.ref)
      AND NOT EXISTS(SELECT FROM et_feature_evidence e WHERE e.proposal=p.id)
      AND ($5 = '' OR strpos(lower(p.body->>'claim'),lower($5)) > 0
                   OR strpos(lower(p.body->>'quote'),lower($5)) > 0)
    ORDER BY id LIMIT NULLIF($3,'')::bigint
), cards AS (
SELECT p.id, jsonb_build_object(
    'proposal', p.body, 'source_ref', o.body->>'source_ref',
    'contributor', CASE WHEN original.id IS NOT NULL AND original.proposal IS NULL THEN alternate.actor ELSE p.actor END,
    'source_contributor', CASE WHEN original.id IS NOT NULL AND original.proposal IS NULL THEN NULL ELSE o.actor END, 'root', p.root_id,
    'version', p.version, 'knowledge_state',CASE WHEN NOT $4::boolean AND
          (NOT et_allowed(p.id,o.body->>'source_ref') OR NOT et_proof_allowed(r.body->'verification')) THEN 'withdrawn'
        WHEN q.chosen=p.id THEN 'source_ranked'
        WHEN q.node IS NOT NULL THEN 'source_candidate' ELSE p.knowledge_state END,
    'review_id',p.review_id, 'base_version', p.base_version, 'version_conflict', p.version IS NULL
)
|| CASE WHEN original.proposal=p.id THEN jsonb_build_object('contribution_id',original.id)
        WHEN alternate.id IS NOT NULL THEN jsonb_build_object('contribution_id',alternate.id)
        ELSE '{}'::jsonb END
|| CASE WHEN a.id IS NOT NULL THEN jsonb_build_object('verification_scope',a.decision->>'verification_scope')
        WHEN original.id IS NOT NULL AND original.proposal IS NULL AND alternate.id IS NULL
            THEN jsonb_build_object('verification_scope','source_only')
        ELSE '{}'::jsonb END
|| CASE WHEN r.body ? 'verification' THEN jsonb_build_object('verification',r.body->'verification')
        WHEN member.proposal IS NOT NULL AND a.decision ? 'verification_scope' THEN jsonb_build_object('verification',a.decision)
        ELSE '{}'::jsonb END
|| CASE WHEN sites.refs IS NOT NULL THEN jsonb_build_object('call_sites',sites.refs) ELSE '{}'::jsonb END
|| CASE WHEN macros.refs IS NOT NULL THEN jsonb_build_object('macro_definitions',macros.refs) ELSE '{}'::jsonb END
|| CASE WHEN release.id IS NOT NULL THEN jsonb_build_object('source_publication',jsonb_build_object(
      'id',release.id,'device',release.device,'revision',release.revision,'source',release.source,'reason',release.reason))
   ELSE '{}'::jsonb END
|| CASE WHEN mx.proposal IS NOT NULL THEN jsonb_build_object('manual_context',
    mx.proof || jsonb_build_object('input_id',mx.input_id)) ELSE '{}'::jsonb END
|| CASE WHEN g.group_id IS NOT NULL THEN jsonb_build_object('feature',g.group_id,
         'feature_label',g.definition->>'label','feature_parent',g.definition->>'parent',
         'classification_sources',coalesce(sources.confirmed,'[]'::jsonb),'unverified_support',coalesce(sources.pending,'[]'::jsonb))
        ELSE '{}'::jsonb END
|| CASE WHEN NOT $4::boolean AND EXISTS(SELECT FROM et_feature_evidence e WHERE e.proposal=p.id)
        THEN jsonb_build_object('group_evidence',(SELECT jsonb_agg(e.proof ORDER BY e.group_name,e.source_ref)
             FROM et_feature_evidence e WHERE e.proposal=p.id)) ELSE '{}'::jsonb END
|| CASE WHEN q.chosen=p.id THEN jsonb_build_object('confidence',q.answer->'confidence',
          'policy_version',q.answer->'policy_version') ELSE '{}'::jsonb END AS card
FROM page p JOIN et_observation o ON o.id = p.observation
LEFT JOIN LATERAL (
    SELECT jsonb_agg(d.definition || jsonb_build_object('source_ref',d.source_ref) ORDER BY d.source_ref) AS refs
    FROM et_code_macro_use u JOIN et_code_macro d USING(source_ref)
    WHERE u.proposal=p.id AND et_allowed(p.id,d.source_ref)
      AND u.pins=(SELECT jsonb_object_agg(key,value) FROM jsonb_each($6::jsonb)
                  WHERE split_part(key,'/',1)=split_part(split_part(o.body->>'source_ref','#',2),'/',1))
) macros ON o.body->>'source_ref' LIKE 'code:sha256:%'
LEFT JOIN LATERAL (SELECT id,device,revision,source,reason FROM et_svd_publication
    WHERE source=split_part(o.body->>'source_ref','#',1) ORDER BY revision DESC LIMIT 1) release
    ON o.body->>'source_ref' LIKE 'svd:sha256:%'
LEFT JOIN et_manual_example_context mx ON mx.proposal=p.id AND (NOT $4::boolean OR et_allowed(p.id,mx.source_ref)) AND (NOT $4::boolean OR
    ($6::jsonb->'@manual'->regexp_replace(split_part(mx.source_ref,'#',2),'/[^/]+$','')->'bundles')
    ? split_part(mx.source_ref,'/',4))
LEFT JOIN LATERAL (
    SELECT jsonb_agg(jsonb_build_object('source_ref',c.source_ref,'line',c.line)
                     ORDER BY c.source_ref,c.line) AS refs
    FROM et_code_call_site c WHERE c.proposal=p.id AND (NOT $4::boolean OR et_allowed(p.id,c.source_ref)) AND (NOT $4::boolean OR
        $6::jsonb ->> regexp_replace(split_part(c.source_ref,'#',2),'/[^/]+$','')
        = split_part(split_part(c.source_ref,'#',1),':',3))
) sites ON o.body->>'source_ref' LIKE 'code:sha256:%'
LEFT JOIN et_short_fact f ON f.proposal_id=p.id
LEFT JOIN et_short_input original ON original.id=f.first_input
LEFT JOIN LATERAL (SELECT i.id,i.actor,i.accepted_attempt FROM et_short_input i
                   WHERE original.id IS NOT NULL AND original.proposal IS NULL AND i.proposal=p.id
                   ORDER BY i.recorded_at,i.id LIMIT 1) alternate ON true
LEFT JOIN et_candidate_attempt a ON a.id=coalesce(original.accepted_attempt,alternate.accepted_attempt)
LEFT JOIN et_review r ON r.id = p.review_id AND r.chosen=p.id
LEFT JOIN et_feature_member member ON member.proposal=p.id
LEFT JOIN et_catalog_group g ON g.group_id=member.feature
LEFT JOIN LATERAL (SELECT jsonb_agg(t ORDER BY t.actor,t.input,t.label) FILTER (WHERE relation='same_verified_fact') AS confirmed,
                    jsonb_agg(t ORDER BY t.actor,t.input,t.label) FILTER (WHERE relation!='same_verified_fact') AS pending
    FROM (SELECT input,source_ref,actor,label,relation FROM et_bound_sources s
          WHERE s.member=member.proposal AND (NOT $4::boolean OR et_allowed(s.support_proposal,s.source_ref))) t) sources ON member.proposal IS NOT NULL
LEFT JOIN policies q ON q.node=p.node
)
SELECT jsonb_build_object('proposals',coalesce((SELECT jsonb_agg(card ORDER BY id) FROM cards),'[]'),
       'catalog_revision',coalesce((SELECT max(revision) FROM et_catalog_group),0))
|| CASE WHEN EXISTS(SELECT 1 FROM policies) THEN jsonb_build_object('source_answers',
       (SELECT jsonb_agg(answer ORDER BY node) FROM policies),'official_rulings',
       (SELECT jsonb_agg(et_ruling(answer) ORDER BY node) FROM policies)) ELSE '{}'::jsonb END
