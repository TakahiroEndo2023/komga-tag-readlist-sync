# Author Library discovery

Discovery is opt-in for the normal sync command. Without both new settings,
existing unscoped or explicit-only installations continue to operate as before.
Do not enable discovery for a verification unit. The mark-tag command still
requires explicit Library names.

See [current scope and approved exceptions](commands.md#scope) for ubsv.

## Static configuration

Keep the existing explicit IDs and per-favorite exclusion rules. Under
`[komga]` add `author_prefix = "10_"` and an absolute
`scope_policy_file = "/etc/ktrs/library-scope.json"`. Matching is literal,
case-sensitive startswith, without trimming, Unicode normalization or globs.
A name beginning with the exact prefix is an operational authorization to
include that Library. Restrict who can create or rename Libraries.

The trusted policy is a JSON object with the following exact keys.

| Key | Value |
|---|---|
| normal | Existing unique explicit IDs, including any approved unresolved ID |
| verification | Unique IDs forbidden in the normal scope |
| server | Exact effective Komga origin with explicit port and no trailing slash |
| author_prefix | Exact approved nonempty prefix |
| missing_explicit | Strict subset of normal, empty unless an audited pre-existing 404 must be retained |
| initial | Map keyed by visible explicit IDs and initially approved matching IDs |

Each initial value is an object with `name` (exact API string) and `root_sha256`
(lowercase SHA-256 of the UTF-8 API root string, without path conversions).
Use `ktrs.discovery.identity` on verified Library DTOs. Confirm ID, name, root
and availability before trusting the baseline. Protect the policy from writes
by the sync account. Never regenerate it automatically after an error.

Keep the existing systemd explicit-ID preflight. Add
`deploy/systemd/30-author-discovery.conf` to the normal unit's drop-ins only,
after adjusting absolute paths for the installation. The second preflight
checks the policy path and static equality. Run both checks before re-enabling
callers. The CLI also checks the policy under the existing sync lock.

## Runtime

One GET of the unpaged Library list per sync supplies the candidate set. The
individual Library endpoint verifies identity and availability. The explicit
IDs and matches are deduplicated. Matches outside the explicit set receive
`reviewed` exclusions only for `no-chara-tag` and `no-work-tag`. Other
configured exclusions retain their original tags and Library scope. Neither
favorite registration nor the config files are rewritten by sync.

Before the first remote write KTRS durably records the policy digest and
selected identities in `library_scope` in the private state. Preview does not
persist the snapshot. Each remote Readlist mutation rechecks the frozen IDs.
A new Library appearing mid-run waits for the next run. Each removal from a
managed list requires readable Book detail in scope and evidence that the Book
is no longer eligible. Empty source searches still fail. Verified full
exclusion still uses the existing two-tag lifecycle and ownership checks.

A known ID omitted from the list but returned by detail means an incomplete
listing. An explicit 403 indicates denied access. A 404 can mean deletion or
hidden access. Check administrator evidence before classifying it. A renamed
Library, changed root, duplicate name/ID, unavailable target, verification
prefix collision, malformed response, newly visible unresolved ID or changed
policy stops sync. An unresolved ID may never contribute Books. The API
cannot prove that a previously unknown, invisible Library exists. External
changes after a final GET are not excluded by the local lock. Earlier
successful tags remain committed on a later failure.

## Activation and recovery

Back up state and configuration privately. Quiesce all callers. Validate the
policy, preview all favorites and compare the exact membership plans with the
approved baseline. On a successful run verify the snapshot, ownership and
Portal output. Preview again for idempotence. A failed discovery leaves the
selected Portal rows unknown. Do not proceed with a smaller list.

Keep the latest ownership records and pending operations. Reconcile IDs,
permissions, scope and actual members before authorizing any contraction.
Disabling discovery with a saved snapshot is blocked. For an approved
rollback, stop callers, resolve pending operations, restore the prior binary,
configuration, policy and preflights, then preview against the latest state.
Version 1.1.0 ignores the extra top-level key. Only remove memberships covered
by an approved rollback plan. Do not copy an old ledger over live IDs or
manually adopt a same-name list. Reconcile the snapshot before reactivation.
