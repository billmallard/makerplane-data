-- SPDX-License-Identifier: AGPL-3.0-or-later
-- Project grants (BENCHAUTH1, AER-8841; src/project_grants.ts): a project its
-- owner shares with another user, so the bench agent can save on the bench
-- devices while the project stays the owner's. A grant reads the project's
-- devices, configs and profile and saves configs; nothing else. The Worker
-- honours a row only when ENV is exactly "dev", so the table is inert on qa
-- and prod even if a row reaches it. Additive only: an older Worker never
-- reads it.
CREATE TABLE IF NOT EXISTS project_grants (
  project_id  INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at  TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (project_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_project_grants_user ON project_grants(user_id);
