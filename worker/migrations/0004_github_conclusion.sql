-- Store the check_suite conclusion so routing can ignore green suites and
-- dedupe by (repository, pr, head sha, conclusion). Nullable: other events and
-- rows stored before this migration carry no conclusion.
ALTER TABLE github_events ADD COLUMN conclusion TEXT;
