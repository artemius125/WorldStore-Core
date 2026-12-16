-- Use the existing GIN indexes to narrow the lexical search. Return only
-- visible, current keys. The caller fetches and ranks records under RLS.
CREATE OR REPLACE FUNCTION public.ws_text_candidates(needle text, mode_name text)
RETURNS TABLE(rid text, rev bigint)
LANGUAGE plpgsql STABLE STRICT SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
SET plan_cache_mode = force_custom_plan
AS $$
BEGIN
 RETURN QUERY
 SELECT v.id, v.version
 FROM public.ws_versions v
 WHERE NOT v.deleted
 AND public.ws_can_read(v.namespace) AND public.ws_can_id(v.id)
 AND (v.source_id IS NULL OR public.ws_can_reference(v.source_id))
 AND (v.target_id IS NULL OR public.ws_can_reference(v.target_id))
 AND v.seq=public.ws_head_at(v.id,v.namespace,9223372036854775807)
 AND (
   (mode_name IN ('trigram','hybrid') AND
       public.ws_search_fold(needle) OPERATOR(public.<%) public.ws_search_text(v.title,v.body,v.data))
   OR (mode_name IN ('fts','hybrid') AND (
     to_tsvector('russian'::regconfig,public.ws_search_text(v.title,v.body,v.data))
        @@ websearch_to_tsquery('russian'::regconfig,public.ws_search_fold(needle))
     OR to_tsvector('english'::regconfig,public.ws_search_text(v.title,v.body,v.data))
        @@ websearch_to_tsquery('english'::regconfig,public.ws_search_fold(needle))
   ))
 );
END
$$;
REVOKE ALL ON FUNCTION public.ws_text_candidates(text,text) FROM PUBLIC;
