# Changelog

[GitHub Releases](https://github.com/TakahiroEndo2023/komga-tag-readlist-sync/releases) が公開履歴の正本。以下は安定版の差分索引。

## [1.2.0](https://github.com/TakahiroEndo2023/komga-tag-readlist-sync/releases/tag/v1.2.0)

- Opt in to literal author Library prefix discovery. Manual runs, dry-runs,
  timers and MI use the same per-sync scope. Existing installations with no
  discovery settings keep the explicit behavior.
- Apply reviewed exclusions to both work queues for automatically added
  Libraries. Explicit Library rules keep precedence.
- Pin identities, reject unexplained shrinkage and verify removed Books.
  A new preflight supplements the original systemd Library boundary check.
- Review [activation and rollback](docs/discovery.md) before enabling.
  Portal schema v1 and Readlist ownership/lifecycle rules remain unchanged.

## [1.1.0](https://github.com/TakahiroEndo2023/komga-tag-readlist-sync/releases/tag/v1.1.0)

- Retire owned no-chara-tag and no-work-tag Readlists after verified full
  exclusion. Eligible Books trigger recreation with a new ID. Empty source
  searches and unexpected disappearance still stop sync.
- Record deletion intent. Preview plans with sync --dry-run. Resolve pending
  operations before rollback to 1.0.0.
- Publish private, atomic per-tag JSON for Portal integration. Distribution
  requires separate configuration. See docs/portal.md.
- Block sync if link invalidation fails. Withdraw the affected snapshot when
  possible and report a potentially stale ID if the directory is read-only.

## [1.0.0](https://github.com/TakahiroEndo2023/komga-tag-readlist-sync/releases/tag/v1.0.0)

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
