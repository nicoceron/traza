-- Ephemeral capability sessions are looked up and cleaned only within their share.
-- Evidence grants and immutable audit history are not deletion targets.
CREATE INDEX lifecycle_share_session_scope_expiry
ON lifecycle_share_session(share_id, expires_at);
