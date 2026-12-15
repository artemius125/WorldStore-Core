-- Trusted application sets transaction-local GUCs. Never grant clients SQL access.
CREATE OR REPLACE FUNCTION ws_can_read(ns text) RETURNS boolean
LANGUAGE sql STABLE AS $$
 SELECT coalesce(nullif(current_setting('ws.read',true),'')::jsonb ?| ARRAY[ns,'*'],false)
$$;
CREATE OR REPLACE FUNCTION ws_can_write(ns text) RETURNS boolean
LANGUAGE sql STABLE AS $$
 SELECT ws_can_read(ns) AND coalesce(nullif(current_setting('ws.write',true),'')::jsonb ?| ARRAY[ns,'*'],false)
$$;
CREATE OR REPLACE FUNCTION ws_can_id(rid text) RETURNS boolean
LANGUAGE sql STABLE AS $$
 SELECT rid IS NULL OR coalesce(x='null'::jsonb OR x ? rid,false)
 FROM (SELECT nullif(current_setting('ws.ids',true),'')::jsonb x) s
$$;

CREATE TABLE IF NOT EXISTS ws_clock (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
 seq bigint NOT NULL DEFAULT 0
);
INSERT INTO ws_clock DEFAULT VALUES ON CONFLICT DO NOTHING;
-- SELECT FOR UPDATE requires UPDATE privilege. Only the owner trigger can
-- actually advance the counter, even if the application has that grant.
ALTER TABLE ws_clock ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_clock_read ON ws_clock;
CREATE POLICY ws_clock_read ON ws_clock FOR SELECT USING (true);
DROP POLICY IF EXISTS ws_clock_lock ON ws_clock;
CREATE POLICY ws_clock_lock ON ws_clock FOR UPDATE USING (true) WITH CHECK (false);
CREATE TABLE IF NOT EXISTS ws_commits (
 seq bigint PRIMARY KEY CHECK(seq>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 actor text NOT NULL
);
CREATE OR REPLACE FUNCTION ws_advance() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 UPDATE public.ws_clock SET seq=NEW.seq WHERE seq<NEW.seq;
 IF NOT FOUND THEN RAISE EXCEPTION 'nonmonotonic commit' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER ws_advance BEFORE INSERT ON ws_commits
 FOR EACH ROW EXECUTE FUNCTION ws_advance();

CREATE TABLE IF NOT EXISTS ws_versions (
 id text NOT NULL CHECK(id<>''), version bigint NOT NULL CHECK(version>0),
 seq bigint NOT NULL REFERENCES ws_commits, namespace text NOT NULL CHECK(namespace NOT IN ('','*')),
 kind text NOT NULL DEFAULT 'record', title text, body text,
 data jsonb NOT NULL DEFAULT '{}',
 metadata jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(metadata)='object'),
 external_ids jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(external_ids)='object'),
 provenance jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(provenance)='object'),
 event_at timestamptz, valid_from timestamptz, valid_to timestamptz,
 deleted boolean NOT NULL DEFAULT false, source_id text, target_id text,
 sha256 text CHECK(sha256 ~ '^[0-9a-f]{64}$'),
 PRIMARY KEY(id,version), UNIQUE(id,seq),
 CHECK(valid_from IS NULL OR valid_to IS NULL OR valid_from<=valid_to)
);
CREATE INDEX IF NOT EXISTS ws_timeline_idx ON ws_versions(seq,id);
CREATE INDEX IF NOT EXISTS ws_namespace_idx ON ws_versions(namespace,seq);
CREATE INDEX IF NOT EXISTS ws_source_idx ON ws_versions(source_id) WHERE source_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ws_target_idx ON ws_versions(target_id) WHERE target_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ws_external_idx ON ws_versions USING gin(external_ids);

-- Resolve the head before filtering link endpoints, so a hidden revision
-- never resurrects an older, visible version of the same record.
CREATE TABLE IF NOT EXISTS ws_timeline (
 id text NOT NULL, namespace text NOT NULL, seq bigint NOT NULL,
 version bigint NOT NULL, PRIMARY KEY(id,seq), UNIQUE(id,version)
);
-- Private index. Only the schema owner (via the following helpers) needs access.
ALTER TABLE ws_timeline ENABLE ROW LEVEL SECURITY;
ALTER TABLE ws_timeline ADD COLUMN IF NOT EXISTS source_id text;
ALTER TABLE ws_timeline ADD COLUMN IF NOT EXISTS target_id text;
CREATE INDEX IF NOT EXISTS ws_timeline_seq ON ws_timeline(seq);
UPDATE ws_timeline t SET source_id=v.source_id,target_id=v.target_id
 FROM ws_versions v WHERE t.id=v.id AND t.seq=v.seq AND
 (t.source_id,t.target_id) IS DISTINCT FROM (v.source_id,v.target_id);
CREATE OR REPLACE FUNCTION ws_can_reference(rid text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT rid IS NULL OR (public.ws_can_id(rid) AND EXISTS (
   SELECT FROM public.ws_timeline WHERE id=rid AND version=1 AND public.ws_can_read(namespace)
 ))
$$;
CREATE OR REPLACE FUNCTION ws_track() RETURNS trigger LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF NEW.version>1 AND NOT EXISTS (
   SELECT FROM public.ws_timeline WHERE id=NEW.id AND version=NEW.version-1
     AND namespace=NEW.namespace AND seq<NEW.seq
 ) THEN RAISE EXCEPTION 'invalid predecessor' USING ERRCODE='23514'; END IF;
 INSERT INTO public.ws_timeline(id,namespace,seq,version,source_id,target_id)
 VALUES(NEW.id,NEW.namespace,NEW.seq,NEW.version,NEW.source_id,NEW.target_id);
 RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER ws_track AFTER INSERT ON ws_versions
 FOR EACH ROW EXECUTE FUNCTION ws_track();

-- A client that saw the preceding version must evict it on a transition
-- to a hidden link. Never expose the new endpoints, content or attribution.
CREATE OR REPLACE FUNCTION ws_revocations(lo bigint, hi bigint, ns text)
RETURNS TABLE(id text, namespace text, seq bigint, version bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT t.id,t.namespace,t.seq,t.version FROM public.ws_timeline t
 JOIN public.ws_timeline p ON p.id=t.id AND p.version=t.version-1
 WHERE t.seq>lo AND t.seq<=hi AND (ns IS NULL OR ns=t.namespace)
 AND public.ws_can_read(t.namespace) AND public.ws_can_id(t.id)
 AND public.ws_can_reference(p.source_id) AND public.ws_can_reference(p.target_id)
 AND NOT (public.ws_can_reference(t.source_id) AND public.ws_can_reference(t.target_id))
$$;

CREATE OR REPLACE FUNCTION ws_head_at(rid text, ns text, cutoff bigint)
RETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog,public AS $$
 SELECT max(seq) FROM public.ws_timeline WHERE id=rid AND namespace=ns
 AND seq<=cutoff AND public.ws_can_read(ns) AND public.ws_can_id(rid)
$$;
CREATE OR REPLACE VIEW ws_records WITH (security_invoker=true) AS
 SELECT * FROM ws_versions WHERE seq=ws_head_at(id,namespace,9223372036854775807);

CREATE TABLE IF NOT EXISTS ws_requests (
 actor text NOT NULL, request_key text NOT NULL, digest text NOT NULL,
 seq bigint NOT NULL REFERENCES ws_commits, PRIMARY KEY(actor,request_key)
);
ALTER TABLE ws_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE ws_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_visible ON ws_versions;
CREATE POLICY ws_visible ON ws_versions FOR SELECT USING
 (ws_can_read(namespace) AND ws_can_id(id) AND ws_can_reference(source_id) AND ws_can_reference(target_id));
DROP POLICY IF EXISTS ws_append ON ws_versions;
CREATE POLICY ws_append ON ws_versions FOR INSERT WITH CHECK
 (ws_can_write(namespace) AND ws_can_id(id) AND ws_can_id(source_id) AND ws_can_id(target_id)
 AND seq=(SELECT seq FROM ws_clock));
ALTER TABLE ws_commits ENABLE ROW LEVEL SECURITY;
ALTER TABLE ws_commits FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_commit_visible ON ws_commits;
CREATE POLICY ws_commit_visible ON ws_commits FOR SELECT USING
 (EXISTS (SELECT FROM ws_versions v WHERE v.seq=ws_commits.seq));
DROP POLICY IF EXISTS ws_commit_append ON ws_commits;
CREATE POLICY ws_commit_append ON ws_commits FOR INSERT WITH CHECK
 (actor=current_setting('ws.actor',true) AND nullif(current_setting('ws.write',true),'')::jsonb <> '[]'::jsonb);
ALTER TABLE ws_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE ws_requests FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_request_owner ON ws_requests;
CREATE POLICY ws_request_owner ON ws_requests USING (actor=current_setting('ws.actor',true));
