# Changelog

## 1.0.0 (unreleased)

KTRS moves to its first stable version. Existing configuration and managed
Readlists carry forward from 0.5.0. No state migration is required. The state
schema stays at version 2, and the reader still accepts version 1.

- When a complete, validated search returns Books and a configured exclusion
  removes all of them, sync warns and records `skipped_all_excluded` with zero
  eligible Books. It continues to later tags and exits 0 if no other error
  occurs. Dry-run reports the warning without changing state.
- KTRS preserves ownership and the existing ordered membership, which may
  remain stale. It sends no create, update or delete request for that tag.
  Normal sync resumes when eligible Books return.
- Sync rejects malformed Book IDs before applying exclusions. A search that
  returns no Books, incomplete or invalid data, access or transport failures,
  and ownership conflicts still stop sync with exit 2. A pending creation
  cannot be resolved by skipping. Later failures still stop the run.
