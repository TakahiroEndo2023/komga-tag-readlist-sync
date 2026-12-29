# Komga Tag Readlist Sync (KTRS)

**[目的別コマンドリファレンス](docs/commands.md)** · [GitHub Releases](https://github.com/TakahiroEndo2023/komga-tag-readlist-sync/releases) · [差分索引](CHANGELOG.md)

ubsv の通常運用は v1.2.0。既存7作者別 Library の reviewed 除外は人物側の未処理リストのみ。自動検出で追加した Library では両方の未処理リストに適用する。

See [author Library discovery](docs/discovery.md) for optional prefix-based sync and the policy guard.

KTRS is a small, on-demand CLI that finds Komga Books with an exact favorite
tag and maintains a protected, cross-library Komga Readlist for that tag.

It does not access the Komga database, run as a daemon, or depend on Media
Ingest (MI) or Komga Auto Tagger (KAT).

## Safety model

- Book discovery uses Komga 1.29.1 `POST /api/v1/books/list` with the exact
  `tag / is / value` search condition.
- Every page is checked for a stable total, stable page count, consistent
  `last` flag, complete Book metadata, unique IDs, and the exact requested tag.
- Desired Books are ordered by Komga's top-level `BookDto.created` registration
  timestamp descending. Equal timestamps are ordered by Book ID ascending.
  Missing or invalid registration timestamps stop synchronization; file
  modification and publication dates are never used as fallbacks.
- Membership updates retain the Readlist ID. An unchanged ordered ID list is never
  PATCHed.
- A PATCH is followed by GET verification of ownership metadata and the exact
  ordered Book ID list.
- A successful zero-result search never empties or creates a Readlist. It is
  reported as requiring human confirmation.
- An unexpectedly deleted managed Readlist is not recreated automatically.
- A matching name alone never establishes KTRS ownership.
- Network requests are bounded by a timeout and are never retried.
- `sync --dry-run` sends the read-only Book-search POST and GET requests, but
  sends no Komga create/update/delete request and makes no local state change.
- A nonblocking `flock` prevents concurrent KTRS commands that can mutate
  configuration, state, or Komga.

Only `no-chara-tag` and `no-work-tag` support planned Readlist deletion.
See [lifecycle, recovery and Portal integration](docs/lifecycle.md).

## Managed Readlist identity

The display name is exactly the tag text:

```text
character:suzuki_hana
```

The summary is intentionally human-readable and contains no ownership secret:

```text
Tag: character:suzuki_hana
Date: 2026-10-24 13:35 JST
Managed by KTRS
```

`Date` is the actual creation or managed-content modification minute in
Asia/Tokyo. An unchanged synchronization neither changes the date nor sends a
PATCH.

Komga 1.29.1 exposes no hidden/custom Readlist metadata field. KTRS therefore
keeps a random secret only in the mode-0600 local state and stores an HMAC-SHA256
proof bound to the Readlist ID, tag, and immutable Komga `createdDate`. Normal
synchronization requires all of the following to agree:

- favorite tag
- stored Readlist ID
- expected display name
- local ownership proof
- exact three-line summary
- immutable Komga `createdDate`
- `ordered=true`

Before the initial Komga POST, KTRS durably writes a `creation_pending` record.
After a successful response it saves the returned ID, GET-verifies the
Readlist, and only then marks it `managed`. If execution is interrupted,
another Readlist is not blindly created. A pending record is accepted only
when its confirmed ID and local proof can be verified. Missing or contradictory
identity data stops for human review.

Version 0.2.0 includes an explicit one-time `migrate-summaries` command. It
first verifies the legacy visible token against state and Komga, then changes
only the summary, GET-verifies the result, and replaces visible-token ownership
with the local HMAC proof. Normal `sync` refuses legacy records so migration
cannot happen implicitly.

Do not edit `state.json` to adopt a manually created Readlist.

## Requirements

- Python 3.11 or later
- A Komga 1.29.1-compatible endpoint with an explicit port
- A dedicated Komga API key with ADMIN rights for managed Readlist operations

KTRS has no mandatory third-party Python dependencies.

## Installation

For a new installation, use a private virtual environment and a verified
release wheel. The systemd files in deploy/systemd are templates. Existing
ubsv installations use a versioned environment and two scope preflights.
See [effective entry points](docs/commands.md#status) and
[scope checks](docs/commands.md#scope). Do not install over that environment.

## Configuration

Copy [`config/config.example.toml`](config/config.example.toml) to the default
location:

```text
~/.config/ktrs/config.toml
```

Minimal example for a new, unscoped installation. Do not use it to replace a scoped configuration:

```toml
favorite_tags = ["no-chara-tag", "no-work-tag"]

[komga]
url = "http://komga.home.arpa:80"
api_key_file = "/home/USER/.config/ktrs/api-key"
timeout_seconds = 30
page_size = 100

[storage]
state_file = "/home/USER/.local/state/ktrs/state.json"
lock_file = "/home/USER/.local/state/ktrs/ktrs.lock"
```

The URL must include a port. Credentials embedded in the URL are rejected.

The API key is loaded in this order:

1. `KTRS_KOMGA_API_KEY`
2. `komga.api_key_file`

Protect the configuration and API key:

```bash
chmod 700 ~/.config/ktrs ~/.local/state/ktrs
chmod 600 ~/.config/ktrs/config.toml ~/.config/ktrs/api-key
```

Do not commit a real API key. The sample contains no credential.

An alternate config can be selected before the subcommand (standalone example only):

```bash
ktrs --config /etc/ktrs/config.toml status
```

### Exclude tags in selected Libraries

Use [exclusion management](docs/commands.md#settings) for explicit rules.
The list command shows configured rules. Discovery adds runtime rules only
for automatically included Libraries. See [scope precedence](docs/commands.md#scope).

Matching is exact and case-sensitive. A Book is excluded if it has any configured
exclusion tag and its Library is listed in the rule. Books in other Libraries
and favorites without a rule use the existing inclusion criteria. A tag does
not need to exist in Komga yet. Removing a favorite also removes its rule.

KTRS validates the complete inclusion search before applying exclusions.
An empty inclusion search still stops sync. When a validated nonempty search
is entirely excluded for `no-chara-tag` or `no-work-tag`, sync deletes the
verified managed Readlist and recreates it with a new ID when eligible Books
return. A missing managed ID without recorded intent still stops sync.
For every other tag, full exclusion reports a WARNING and records
`skipped_all_excluded` with zero eligible Books. No Readlist is created or
changed. Existing membership may be stale. Sync continues with the next tag
and exits 0 unless another error occurs. Dry-run only reports the result.
Incomplete searches, access errors, ownership conflicts and pending creation
still stop sync with exit 2. Komga 1.30.2 rejects empty membership. Normal
sync resumes when eligible Books return.
Clearing the exclusion and syncing recalculates membership from the current
Book tags.

## CLI

See [command reference](docs/commands.md) for syntax, plans, writes and recovery.
Exact favorites are chara:, character: or work: with a nonempty value without
whitespace or control characters, or the literal no-chara-tag and no-work-tag.
Removal also clears the favorite's exclusion rule and invalidates its Portal
projection where applicable. It preserves ownership and the existing Readlist.

Before adding a new favorite, `ktrs add` retrieves all Komga Book tags through
`GET /api/v2/tags?include=BOOK&unpaged=true`, requires an exact case-sensitive match, and
only then atomically updates the configuration. A missing tag, API failure, or
incomplete tag response leaves the configuration unchanged. Close matches may
be displayed as suggestions but are never selected automatically. Adding an
already registered tag remains an offline, idempotent operation.

`sync --tag` only accepts a currently registered favorite.

See [sync results](docs/commands.md#sync) and [empty-list handling](docs/commands.md#empty).
A successful exit can include an exclusion warning. Check results per tag.

## Add a tag to Books in selected Libraries

[Plan and apply Book tags](docs/commands.md#mark). This operation uses exact
Library names supplied on the command line, independently of sync scope.

Passing `--apply` confirms that other writers are excluded. Arrange an
exclusive write window for the selected
Books and keep it in effect until the command exits. Pause all MI and KAT jobs
that can update those Books and exclude concurrent WebUI edits, Komga metadata
refreshes, and other API writers. The KTRS lock coordinates KTRS commands.
Komga 1.30.2 replaces the tag array and provides no compare-and-swap operation
for Book metadata. Pre-write checks and read-back verification cannot prevent
an external write between the final GET and PATCH. If other writers cannot be
excluded, use dry-run only. KTRS does not stop services or block outside writers.

Apply validates the entire search before writing. It skips Books that already
have the tag, rechecks target identity and metadata before an update, sends
only the Book tag array, then verifies the complete tag set and the other Book
metadata. An unexpected response or conflict stops the run at that Book. Review a separate [sync plan](docs/commands.md#sync) to update Reading Lists.

### Audit, retry and rollback

When changes are planned, apply writes a private JSON Lines audit under `mark-tag-audit` next to the
configured state file, and prints its path. Each change records its Book ID,
Library ID, prior tags and expected tags before the PATCH. The log records the
observed tags and a `verified` entry after successful verification. The
service account owns the log. Use the existing administrative access to
inspect it without changing its permissions.

After interruption, inspect any `intent` without a matching `verified` entry
against the live Book before retrying. KTRS skips tags already present on a
rerun, including a PATCH that succeeded before the command lost its response.
The original run's audit is still needed to attribute that change.

To undo a run, use an exclusive write window and inspect its verified entries
against live Book metadata. Check the server, Book ID, Library ID, and exact
post-update tag set before changing a Book. For a matching entry, remove only
the added tag using the per-Book metadata API and verify by GET that the prior
tag set and other metadata are preserved. Stop for review if metadata diverged
or the original write was unverified. There is no bulk tag-removal command.

## Atomic local storage

Configuration and state updates use a private same-directory temporary file,
file `fsync`, `os.replace`, and parent-directory `fsync`. Files are written
with mode `0600`. Symlink configuration, state, and lock targets are rejected.

The state includes:

- schema version
- tag-to-Readlist ownership records
- creation_pending, managed or deletion_pending status, retired tags and the discovery snapshot when enabled
- last synchronization time
- each tag's last result and Book count

## Tests

Run [isolated tests](docs/commands.md#tests) from the intended checkout.

Coverage includes:

- first creation and second-run idempotency
- existing Readlist update
- tag add/remove idempotency
- Book add/remove and tag-result changes
- zero-result protection
- pagination and response consistency
- API transport failure
- missing or contradictory managed Readlist identity
- manual Readlist name collision
- dry-run with zero mutation calls
- nonblocking concurrent execution protection
- post-update GET verification failure
- atomic state/config writes and symlink rejection

## Daily systemd synchronization

The daily timer (16:00 Asia/Tokyo, persistent) and enabled MI integration
share the normal oneshot unit. KTRS can also run without MI.
See [execution evidence](docs/commands.md#automatic), [scope and preflights](docs/commands.md#scope)
and [activation and rollback](docs/discovery.md#activation-and-recovery).


## First deployment

Keep production credentials private. Verify the release and run the isolated
tests first. Check read-only API access, preview scope, ownership, collisions
and ordered membership. For a new installation, obtain approval for a
single-tag canary, verify its membership in Komga, then check idempotence
with another preview before enabling automatic callers. Stop on discrepancies.
