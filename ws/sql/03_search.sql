CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- C locale does not case-fold Cyrillic, even in UTF-8 databases.
CREATE OR REPLACE FUNCTION ws_search_fold(s text)
RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
 SELECT translate(s,'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ','абвгдеёжзийклмнопрстуфхцчшщъыьэюя')
$$;

-- Bound index entries even when the record is a very large document.
CREATE OR REPLACE FUNCTION ws_search_text(t text, b text, d jsonb)
RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
 SELECT public.ws_search_fold(left(coalesce(t,''),4096) || ' ' || left(coalesce(b,''),65536)
        || ' ' || left(coalesce(d::text,''),65536))
$$;

CREATE INDEX IF NOT EXISTS ws_search_ru ON ws_versions USING gin
 (to_tsvector('russian'::regconfig, public.ws_search_text(title,body,data))) WHERE NOT deleted;
CREATE INDEX IF NOT EXISTS ws_search_en ON ws_versions USING gin
 (to_tsvector('english'::regconfig, public.ws_search_text(title,body,data))) WHERE NOT deleted;
CREATE INDEX IF NOT EXISTS ws_search_trgm ON ws_versions USING gin
 (public.ws_search_text(title,body,data) gin_trgm_ops) WHERE NOT deleted;
CREATE INDEX IF NOT EXISTS ws_row_table ON ws_versions
 ((md5(data->>'table_id')), id) WHERE kind='ws.row' AND NOT deleted;


DO $$
BEGIN
 IF EXISTS (SELECT FROM pg_available_extensions WHERE name='vector') THEN
   BEGIN
     CREATE EXTENSION IF NOT EXISTS vector;
   EXCEPTION WHEN insufficient_privilege THEN
     RAISE NOTICE 'Install optional vector extension as privileged role';
   END;
 END IF;
 IF EXISTS (SELECT FROM pg_extension WHERE extname='vector') THEN
   CREATE TABLE IF NOT EXISTS ws_embeddings (
     id text NOT NULL, version bigint NOT NULL, model text NOT NULL,
     embedding vector NOT NULL, PRIMARY KEY(id, version, model),
     FOREIGN KEY(id, version) REFERENCES ws_versions(id,version)
   );
   ALTER TABLE ws_embeddings ENABLE ROW LEVEL SECURITY;
   ALTER TABLE ws_embeddings FORCE ROW LEVEL SECURITY;
   DROP POLICY IF EXISTS ws_embedding_read ON ws_embeddings;
   DROP POLICY IF EXISTS ws_embedding_write ON ws_embeddings;
   CREATE POLICY ws_embedding_read ON ws_embeddings FOR SELECT USING (
     EXISTS (SELECT FROM ws_versions v WHERE v.id=ws_embeddings.id AND v.version=ws_embeddings.version
       AND ws_can_id(v.id) AND ws_can_read(v.namespace) AND NOT v.deleted));
   CREATE POLICY ws_embedding_write ON ws_embeddings FOR ALL USING (
     EXISTS (SELECT FROM ws_versions v WHERE v.id=ws_embeddings.id AND v.version=ws_embeddings.version
       AND ws_can_id(v.id) AND ws_can_write(v.namespace) AND ws_can_read(v.namespace) AND NOT v.deleted));
 END IF;
END $$;

-- Also cover alternate writers (e.g. file upload) that do not call validate_commit.
CREATE OR REPLACE FUNCTION ws_keep_table_kind() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.version > 1 AND NEW.namespace NOT IN ('legacy','journal') AND EXISTS (
   SELECT FROM public.ws_versions prev WHERE prev.id=NEW.id AND prev.version=NEW.version-1
     AND prev.kind IN ('ws.table','ws.row','ws.view') AND prev.kind<>NEW.kind
 ) THEN
   RAISE EXCEPTION 'reserved table record' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER ws_keep_table_kind BEFORE INSERT ON ws_versions
 FOR EACH ROW EXECUTE FUNCTION ws_keep_table_kind();
