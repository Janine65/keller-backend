CREATE TABLE auth_mfa (
    user_id integer PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    secret text,
    backup_hashes json NOT NULL,
    last_step integer,
    challenge_hash varchar(64) UNIQUE,
    challenge_expires timestamptz,
    challenge_context varchar(64),
    challenge_stage varchar(20),
    email_code_hash varchar(64),
    last_email_at timestamptz,
    pending_secret text,
    failed_attempts integer NOT NULL,
    locked_until timestamptz
);
