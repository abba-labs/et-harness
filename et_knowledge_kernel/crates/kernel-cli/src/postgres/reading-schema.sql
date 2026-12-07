CREATE TABLE et_raw_reading (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source_ref text NOT NULL,
    claim text NOT NULL,
    raw_key bytea NOT NULL UNIQUE,
    reader text,
    reading jsonb,
    completed_at timestamptz,
    CHECK ((reader IS NULL) = (reading IS NULL))
);
ALTER TABLE et_short_input ADD reading_id uuid REFERENCES et_raw_reading(id),
    ADD waiting_attempt bigint REFERENCES et_candidate_attempt(id);
CREATE INDEX et_input_reading ON et_short_input(reading_id) WHERE reading_id IS NOT NULL;
CREATE INDEX et_reading_pending ON et_raw_reading(id) WHERE reading IS NULL;
INSERT INTO et_raw_reading(source_ref,claim,raw_key)
    SELECT DISTINCT source_ref,claim,sha256(convert_to(jsonb_build_array(source_ref,claim)::text,'UTF8'))
    FROM et_short_input WHERE accepted_attempt IS NOT NULL;
UPDATE et_short_input i SET reading_id=r.id,waiting_attempt=i.accepted_attempt,accepted_attempt=NULL,
    status='pending',reason='awaiting_independent_reading',proposal=NULL
    FROM et_raw_reading r WHERE i.accepted_attempt IS NOT NULL
    AND r.raw_key=sha256(convert_to(jsonb_build_array(i.source_ref,i.claim)::text,'UTF8'))
    AND r.claim=i.claim AND r.source_ref=i.source_ref
