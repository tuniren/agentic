CREATE SEQUENCE profile_revision;
CREATE TABLE profile_state (
    owner_id uuid PRIMARY KEY REFERENCES app_user(id) ON DELETE CASCADE,
    generation bigint NOT NULL DEFAULT 1,
    published_generation bigint NOT NULL DEFAULT 0,
    status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','running','ready','failed','disabled')),
    enabled boolean NOT NULL DEFAULT true,
    lease_token uuid,
    lease_until timestamptz,
    attempts integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    last_error text,
    model text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    completed_at timestamptz
);
CREATE TABLE profile_source (
    owner_id uuid NOT NULL DEFAULT nullif(current_setting('agentic.user_id',true),'')::uuid REFERENCES app_user(id) ON DELETE CASCADE,
    source_id text NOT NULL,
    fingerprint text NOT NULL,
    observations jsonb NOT NULL DEFAULT '[]',
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(owner_id,source_id)
);
CREATE TABLE profile_item (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL DEFAULT nullif(current_setting('agentic.user_id',true),'')::uuid REFERENCES app_user(id) ON DELETE CASCADE,
    topic varchar(160) NOT NULL,
    scope varchar(256) NOT NULL DEFAULT 'global',
    category text NOT NULL CHECK(category IN ('background','goals','expertise','preferences','collaboration','workflow')),
    statement text NOT NULL,
    certainty text NOT NULL CHECK(certainty IN ('explicit','observed','inferred')),
    status text NOT NULL CHECK(status IN ('active','tentative','conflicted','stale')),
    core boolean NOT NULL DEFAULT false,
    manual boolean NOT NULL DEFAULT false,
    evidence jsonb NOT NULL DEFAULT '[]',
    revision bigint NOT NULL DEFAULT nextval('profile_revision'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(owner_id,topic,scope)
);
CREATE TABLE profile_suppression (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner_id uuid NOT NULL DEFAULT nullif(current_setting('agentic.user_id',true),'')::uuid REFERENCES app_user(id) ON DELETE CASCADE,
    topic text NOT NULL,
    scope text NOT NULL,
    statement text NOT NULL,
    evidence_hashes jsonb NOT NULL DEFAULT '[]',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX profile_item_owner_idx ON profile_item(owner_id,status,updated_at DESC);
CREATE INDEX profile_state_work_idx ON profile_state(next_attempt_at) WHERE enabled;
-- Only changed source content queues work. Derived profile tables never trigger themselves.
CREATE FUNCTION profile_dirty() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
    SET search_path=agentic,pg_temp AS $$
DECLARE owner uuid; source_key text;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF TG_TABLE_NAME='codex_memory' THEN
            IF NEW.content=OLD.content AND NEW.source=OLD.source AND NEW.kind=OLD.kind AND NEW.title=OLD.title
                THEN RETURN NEW; END IF;
        ELSIF TG_TABLE_NAME='rag_document' THEN
            IF NEW.content=OLD.content AND NEW.metadata=OLD.metadata AND NEW.title=OLD.title AND NEW.source=OLD.source
                THEN RETURN NEW; END IF;
        END IF;
    END IF;
    IF TG_OP='DELETE' THEN owner:=OLD.owner_id; ELSE owner:=NEW.owner_id; END IF;
    IF TG_TABLE_NAME='codex_memory' THEN
        IF TG_OP='DELETE' THEN source_key:='memory:'||OLD.namespace||':'||OLD.key;
        ELSE source_key:='memory:'||NEW.namespace||':'||NEW.key; END IF;
    ELSE
        IF TG_OP='DELETE' THEN source_key:='document:'||OLD.id::text;
        ELSE source_key:='document:'||NEW.id::text; END IF;
    END IF;
    INSERT INTO profile_state(owner_id) VALUES(owner)
        ON CONFLICT(owner_id) DO UPDATE SET generation=profile_state.generation+1,
        status=CASE WHEN profile_state.enabled THEN 'pending' ELSE 'disabled' END,
        attempts=0,next_attempt_at=now(),last_error=NULL,updated_at=now();
    DELETE FROM profile_source WHERE owner_id=owner AND source_id=source_key;
    UPDATE profile_item SET evidence=coalesce((SELECT jsonb_agg(e) FROM jsonb_array_elements(evidence) e
        WHERE e->>'sourceId'<>source_key),'[]'::jsonb)
        WHERE owner_id=owner AND NOT manual;
    UPDATE profile_item SET status='stale',revision=nextval('profile_revision'),updated_at=now()
        WHERE owner_id=owner AND NOT manual AND status<>'stale';
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION profile_dirty() FROM PUBLIC;
CREATE TRIGGER profile_memory_dirty AFTER INSERT OR UPDATE OR DELETE ON codex_memory
    FOR EACH ROW EXECUTE FUNCTION profile_dirty();
CREATE TRIGGER profile_document_dirty AFTER INSERT OR UPDATE OR DELETE ON rag_document
    FOR EACH ROW EXECUTE FUNCTION profile_dirty();
INSERT INTO profile_state(owner_id) SELECT id FROM app_user;
GRANT SELECT,INSERT,UPDATE,DELETE ON profile_state,profile_source,profile_item,profile_suppression TO agentic_data;
GRANT USAGE,SELECT ON SEQUENCE profile_revision TO agentic_data;
DO $$ DECLARE t text; BEGIN
    FOREACH t IN ARRAY ARRAY['profile_state','profile_source','profile_item','profile_suppression'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY',t);
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY',t);
        EXECUTE format('CREATE POLICY owner_only ON %I TO agentic_data USING(owner_id=nullif(current_setting(''agentic.user_id'',true),'''')::uuid) WITH CHECK(owner_id=nullif(current_setting(''agentic.user_id'',true),'''')::uuid)',t);
    END LOOP;
END $$;
