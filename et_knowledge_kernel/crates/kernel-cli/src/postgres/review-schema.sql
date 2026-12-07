CREATE TABLE et_review (
    id text PRIMARY KEY,
    root_id text NOT NULL REFERENCES et_proposal(id),
    chosen text NOT NULL REFERENCES et_proposal(id),
    generation bigint NOT NULL CHECK (generation > 0),
    considered text[] NOT NULL CHECK (chosen = ANY(considered)),
    actor text NOT NULL,
    body jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (root_id, generation)
);
CREATE VIEW et_visible_proposal AS
SELECT p.*, r.id AS review_id,
    CASE
        WHEN r.id IS NULL AND p.root_id=p.id AND NOT EXISTS (
            SELECT 1 FROM et_proposal other WHERE other.root_id=p.root_id AND other.id<>p.id
        ) THEN 'draft'
        WHEN p.id=r.chosen AND NOT EXISTS (
            SELECT 1 FROM et_proposal newer WHERE newer.root_id=p.root_id AND NOT (newer.id=ANY(r.considered))
        ) THEN 'reviewed'
        ELSE 'contested'
    END AS knowledge_state
FROM et_proposal p
LEFT JOIN LATERAL (
    SELECT id, chosen, considered FROM et_review WHERE root_id=p.root_id ORDER BY generation DESC LIMIT 1
) r ON true
WHERE r.id IS NULL OR p.id=r.chosen OR NOT (p.id=ANY(r.considered));
