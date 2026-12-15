CREATE TABLE IF NOT EXISTS ws_tokens (
    digest text PRIMARY KEY CHECK (digest ~ '^[0-9a-f]{64}$'),
    name text NOT NULL,
    read_ns text[] NOT NULL,
    write_ns text[] NOT NULL DEFAULT '{}' CHECK (write_ns <@ read_ns),
    ids text[],
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz,
    revoked_at timestamptz
);
ALTER TABLE ws_tokens DROP CONSTRAINT IF EXISTS ws_tokens_read_ns_check;
ALTER TABLE ws_tokens ADD CONSTRAINT ws_tokens_read_ns_check CHECK (
    cardinality(read_ns)>0 AND NOT read_ns && ARRAY['*','journal']
    AND NOT write_ns && ARRAY['legacy']
);
REVOKE ALL ON ws_tokens FROM PUBLIC;

