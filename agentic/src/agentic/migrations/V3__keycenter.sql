CREATE SEQUENCE keycenter_revision;
CREATE TABLE keycenter_entry (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('ssh', 'website', 'database', 'api', 'other')),
    host text NOT NULL DEFAULT '',
    ip text NOT NULL DEFAULT '',
    url text NOT NULL DEFAULT '',
    port integer CHECK (port BETWEEN 1 AND 65535),
    username text NOT NULL DEFAULT '',
    tags text[] NOT NULL DEFAULT '{}',
    encrypted_secret text NOT NULL,
    revision bigint NOT NULL DEFAULT nextval('keycenter_revision'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX keycenter_entry_updated ON keycenter_entry (updated_at DESC, id);
CREATE INDEX keycenter_entry_tags ON keycenter_entry USING gin (tags);
-- No credential values, connection URLs, request bodies or arbitrary client metadata in audit rows.
-- Keep audit after entry deletion.
CREATE TABLE keycenter_audit (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    entry_id uuid,
    action text NOT NULL CHECK (action IN ('search', 'get', 'reveal', 'create', 'update', 'delete')),
    reason text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
