CREATE TABLE et_short_input (
    id text PRIMARY KEY,
    actor text NOT NULL,
    source_ref text NOT NULL,
    claim text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','linked')),
    reason text,
    proposal text REFERENCES et_proposal(id),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((status='linked') = (proposal IS NOT NULL))
);
CREATE INDEX et_short_input_proposal ON et_short_input(proposal) WHERE proposal IS NOT NULL;
CREATE TABLE et_short_fact (
    proposal_id text PRIMARY KEY DEFAULT ('short-' || gen_random_uuid()::text)
        REFERENCES et_proposal(id) DEFERRABLE INITIALLY DEFERRED,
    fact_key bytea NOT NULL UNIQUE,
    first_input text NOT NULL REFERENCES et_short_input(id)
);
CREATE TABLE et_short_route (
    locator text NOT NULL,
    node text NOT NULL REFERENCES et_source_question(node),
    pin_index integer NOT NULL
);
CREATE INDEX et_short_route_locator ON et_short_route USING hash(locator);
CREATE INDEX et_short_route_node ON et_short_route(node);
CREATE VIEW et_registered_locations AS
    SELECT DISTINCT trim(location) AS locator, q.node, (s.pos-1)::integer AS pin_index
    FROM et_source_question q
    CROSS JOIN LATERAL jsonb_array_elements(q.policy->'sources') WITH ORDINALITY AS s(pin,pos)
    CROSS JOIN LATERAL (
        SELECT s.pin->>'source_ref' AS location
        UNION ALL
        SELECT jsonb_array_elements_text(s.pin#>'{intake,aliases}')
    ) locations;
INSERT INTO et_short_route SELECT * FROM et_registered_locations
