CREATE TABLE app_user (
    id uuid PRIMARY KEY,
    username varchar(128) NOT NULL UNIQUE,
    password_hash text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO app_user(id,username,password_hash)
    VALUES (gen_random_uuid(),'admin','${initialPasswordHash}');
-- Only installations with pre-existing data need a legacy owner.
INSERT INTO app_user(id,username,password_hash)
    SELECT gen_random_uuid(),'liyd','${initialPasswordHash}'
    WHERE EXISTS(SELECT 1 FROM rag_document) OR EXISTS(SELECT 1 FROM codex_memory)
       OR EXISTS(SELECT 1 FROM keycenter_entry);

CREATE TABLE app_session (
    token_hash varchar(64) PRIMARY KEY,
    user_id uuid NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);
CREATE INDEX app_session_expiry_idx ON app_session(expires_at);

ALTER TABLE rag_document ADD COLUMN owner_id uuid REFERENCES app_user(id);
ALTER TABLE rag_chunk ADD COLUMN owner_id uuid REFERENCES app_user(id);
ALTER TABLE codex_memory ADD COLUMN owner_id uuid REFERENCES app_user(id);
ALTER TABLE keycenter_entry ADD COLUMN owner_id uuid REFERENCES app_user(id);
UPDATE rag_document SET owner_id=(SELECT id FROM app_user WHERE username='liyd');
UPDATE rag_chunk SET owner_id=(SELECT id FROM app_user WHERE username='liyd');
UPDATE codex_memory SET owner_id=(SELECT id FROM app_user WHERE username='liyd');
UPDATE keycenter_entry SET owner_id=(SELECT id FROM app_user WHERE username='liyd');

ALTER TABLE rag_document ALTER COLUMN owner_id SET NOT NULL;
ALTER TABLE rag_chunk ALTER COLUMN owner_id SET NOT NULL;
ALTER TABLE codex_memory ALTER COLUMN owner_id SET NOT NULL;
ALTER TABLE keycenter_entry ALTER COLUMN owner_id SET NOT NULL;
ALTER TABLE rag_document ALTER COLUMN owner_id SET DEFAULT nullif(current_setting('agentic.user_id',true),'')::uuid;
ALTER TABLE rag_chunk ALTER COLUMN owner_id SET DEFAULT nullif(current_setting('agentic.user_id',true),'')::uuid;
ALTER TABLE codex_memory ALTER COLUMN owner_id SET DEFAULT nullif(current_setting('agentic.user_id',true),'')::uuid;
ALTER TABLE keycenter_entry ALTER COLUMN owner_id SET DEFAULT nullif(current_setting('agentic.user_id',true),'')::uuid;

ALTER TABLE rag_document DROP CONSTRAINT rag_document_namespace_source_key;
ALTER TABLE rag_document ADD UNIQUE(owner_id,namespace,source);
ALTER TABLE codex_memory DROP CONSTRAINT codex_memory_pkey;
ALTER TABLE codex_memory ADD PRIMARY KEY(owner_id,namespace,key);
ALTER TABLE rag_document ADD UNIQUE(id,owner_id);
ALTER TABLE rag_chunk ADD CONSTRAINT rag_chunk_owner_document_fk
    FOREIGN KEY(document_id,owner_id) REFERENCES rag_document(id,owner_id) ON DELETE CASCADE;
CREATE INDEX keycenter_owner_updated_idx ON keycenter_entry(owner_id,updated_at DESC,id);
CREATE INDEX rag_document_owner_updated_idx ON rag_document(owner_id,updated_at DESC,id);
CREATE INDEX rag_chunk_owner_idx ON rag_chunk(owner_id,document_id);

-- Data queries always switch to this restricted role, even if the pool uses postgres.
DO $$ BEGIN
    IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='agentic_data') THEN
        CREATE ROLE agentic_data NOLOGIN NOSUPERUSER NOBYPASSRLS;
    END IF;
END $$;
GRANT agentic_data TO CURRENT_USER;
GRANT USAGE ON SCHEMA agentic,public TO agentic_data;
GRANT SELECT,INSERT,UPDATE,DELETE ON rag_document,rag_chunk,codex_memory,keycenter_entry TO agentic_data;
GRANT USAGE,SELECT ON SEQUENCE codex_memory_revision,keycenter_revision TO agentic_data;

ALTER TABLE rag_document ENABLE ROW LEVEL SECURITY;
ALTER TABLE rag_document FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_only ON rag_document TO agentic_data
    USING(owner_id=nullif(current_setting('agentic.user_id',true),'')::uuid)
    WITH CHECK(owner_id=nullif(current_setting('agentic.user_id',true),'')::uuid);
ALTER TABLE rag_chunk ENABLE ROW LEVEL SECURITY;
ALTER TABLE rag_chunk FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_only ON rag_chunk TO agentic_data
    USING(owner_id=nullif(current_setting('agentic.user_id',true),'')::uuid)
    WITH CHECK(owner_id=nullif(current_setting('agentic.user_id',true),'')::uuid);
ALTER TABLE codex_memory ENABLE ROW LEVEL SECURITY;
ALTER TABLE codex_memory FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_only ON codex_memory TO agentic_data
    USING(owner_id=nullif(current_setting('agentic.user_id',true),'')::uuid)
    WITH CHECK(owner_id=nullif(current_setting('agentic.user_id',true),'')::uuid);
ALTER TABLE keycenter_entry ENABLE ROW LEVEL SECURITY;
ALTER TABLE keycenter_entry FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_only ON keycenter_entry TO agentic_data
    USING(owner_id=nullif(current_setting('agentic.user_id',true),'')::uuid)
    WITH CHECK(owner_id=nullif(current_setting('agentic.user_id',true),'')::uuid);
