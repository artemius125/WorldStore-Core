-- Opt in only after a verified handoff. Runtime cannot change the mode.
CREATE TABLE IF NOT EXISTS ws_source_mode (enabled boolean PRIMARY KEY CHECK(enabled));
CREATE OR REPLACE FUNCTION ws_sources_enabled() RETURNS boolean LANGUAGE sql STABLE
SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT EXISTS (SELECT FROM public.ws_source_mode)
$$;

CREATE OR REPLACE FUNCTION ws_erase_source(rid text) RETURNS void LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public AS $$
BEGIN
 IF current_setting('ws.actor',true) IS DISTINCT FROM 'journal'
    OR NOT public.ws_can_write('journal') OR NOT public.ws_can_id(rid)
    OR NOT public.ws_sources_enabled()
    OR NOT EXISTS (SELECT FROM public.ws_versions WHERE id=rid AND namespace='journal' AND kind='journal.source')
    OR EXISTS (SELECT FROM public.ws_versions WHERE source_id=rid OR target_id=rid)
 THEN RAISE EXCEPTION 'invalid journal erase'; END IF;
 IF to_regclass('public.ws_embeddings') IS NOT NULL THEN
   DELETE FROM public.ws_embeddings e USING public.ws_versions v
   WHERE e.id=rid AND v.id=e.id AND e.version=v.version AND v.namespace='journal' AND v.kind='journal.source';
 END IF;
 DELETE FROM public.ws_timeline t USING public.ws_versions v WHERE t.id=rid AND t.id=v.id
   AND t.seq=v.seq AND v.namespace='journal' AND v.kind='journal.source';
 DELETE FROM public.ws_versions WHERE id=rid AND namespace='journal' AND kind='journal.source';
END $$;
REVOKE ALL ON FUNCTION ws_erase_source(text) FROM PUBLIC;

CREATE OR REPLACE FUNCTION ws_source_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF public.ws_sources_enabled() AND (
    (NEW.namespace='journal' AND (NEW.kind<>'journal.source' OR NEW.deleted OR current_setting('ws.actor',true) IS DISTINCT FROM 'journal'))
    OR (NEW.namespace='legacy' AND NEW.data->>'property'='telemetry.interval')
 ) THEN RAISE EXCEPTION 'use application storage' USING ERRCODE='23514'; END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER ws_source_guard BEFORE INSERT ON ws_versions
 FOR EACH ROW EXECUTE FUNCTION ws_source_guard();
