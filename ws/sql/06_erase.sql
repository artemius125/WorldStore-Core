-- Hard erase for ordinary records. Reserved namespaces keep their protocols:
-- journal.source is erased by ws_erase_source(text), legacy values by v1 rules.
CREATE OR REPLACE FUNCTION public.ws_erase_record(rid text, ns text, keep_seq bigint)
RETURNS text[] LANGUAGE plpgsql
SECURITY DEFINER SET search_path=pg_catalog,public AS $$
DECLARE
  shas text[];
BEGIN
  IF current_setting('ws.actor',true) IS NULL
     OR NOT public.ws_can_write(ns) OR NOT public.ws_can_id(rid)
     OR ns IN ('legacy','journal')
  THEN RAISE EXCEPTION 'invalid record erase'; END IF;
  IF NOT EXISTS (
    SELECT FROM public.ws_versions
    WHERE id=rid AND namespace=ns AND seq=keep_seq AND deleted
  ) THEN RAISE EXCEPTION 'missing tombstone'; END IF;
  SELECT array_agg(DISTINCT sha256) INTO shas
    FROM public.ws_versions WHERE id=rid AND namespace=ns AND sha256 IS NOT NULL;
  IF to_regclass('public.ws_embeddings') IS NOT NULL THEN
    DELETE FROM public.ws_embeddings WHERE id=rid;
  END IF;
  DELETE FROM public.ws_timeline WHERE id=rid AND seq<>keep_seq;
  DELETE FROM public.ws_versions WHERE id=rid AND namespace=ns AND seq<>keep_seq;
  IF shas IS NULL THEN RETURN ARRAY[]::text[]; END IF;
  RETURN ARRAY(
    SELECT s FROM unnest(shas) s
    WHERE NOT EXISTS (SELECT 1 FROM public.ws_versions v WHERE v.sha256=s)
  );
END $$;
REVOKE ALL ON FUNCTION public.ws_erase_record(text,text,bigint) FROM PUBLIC;

-- Re-check blob references after the erase commit, under the ws_clock lock.
CREATE OR REPLACE FUNCTION public.ws_file_orphans(shas text[])
RETURNS text[] LANGUAGE sql STABLE
SECURITY DEFINER SET search_path=pg_catalog,public AS $$
  SELECT ARRAY(
    SELECT s FROM unnest(shas) s
    WHERE s ~ '^[0-9a-f]{64}$'
      AND NOT EXISTS (SELECT 1 FROM public.ws_versions v WHERE v.sha256=s)
  )
$$;
REVOKE ALL ON FUNCTION public.ws_file_orphans(text[]) FROM PUBLIC;
