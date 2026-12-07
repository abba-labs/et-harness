SELECT to_jsonb(i) || CASE WHEN EXISTS (SELECT 1 FROM et_feature_submission s WHERE s.primary_input=i.id)
    THEN jsonb_build_object('classification',(SELECT jsonb_agg(to_jsonb(s) ORDER BY s.parent_node,s.label,s.supporting_input)
         FROM et_feature_submission s WHERE s.primary_input=i.id))
    ELSE '{}'::jsonb END || jsonb_build_object(
    'independent_reading', (SELECT jsonb_build_object('id',r.id,'reader',r.reader,'reading',r.reading,'completed_at',r.completed_at)
                           FROM et_raw_reading r WHERE r.id=i.reading_id),
    'accepted_candidate', (SELECT jsonb_build_object('candidate',a.candidate,'decision',a.decision)
                           FROM et_candidate_attempt a WHERE a.id=i.accepted_attempt),
    'candidate_attempts', COALESCE((SELECT jsonb_agg(to_jsonb(recent) ORDER BY id DESC)
                                   FROM (SELECT id,candidate,decision,recorded_at FROM et_candidate_attempt
                                         WHERE input_id=i.id ORDER BY id DESC LIMIT 10) recent),'[]'::jsonb))
FROM et_short_input i WHERE i.id=$1
