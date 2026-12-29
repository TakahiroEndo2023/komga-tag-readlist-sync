from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path

from . import __version__
from .config import (
    default_config_path,
    load_config,
    save_config,
    validate_tag,
    with_added_tag,
    with_removed_tag,
    with_updated_exclusion,
)
from .discovery import ScopedClient, check_policy, discover
from .errors import KtrsError
from .komga import KomgaClient
from .locking import ProcessLock
from .portal import publish
from .mark_tag import mark_tag, validate_mark_values
from .state import StateStore
from .sync import SyncEngine


def _tag_suggestions(tag: str, available: list[str]) -> list[str]:
    prefix = tag.partition(":")[0] + ":" if ":" in tag else ""
    candidates = [item for item in available if not prefix or item.startswith(prefix)]
    return difflib.get_close_matches(tag, candidates, n=3, cutoff=0.6)


def _validate_tag_exists(client: KomgaClient, tag: str) -> None:
    available = client.list_book_tags()
    if tag in available:
        return
    lines = [f"tag not found: {tag}"]
    suggestions = _tag_suggestions(tag, available)
    if suggestions:
        lines.append(f"Did you mean: {', '.join(suggestions)}")
    lines.append("No changes made.")
    raise KtrsError("\n".join(lines))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ktrs", description="Synchronize Komga Book tags to protected readlists")
    parser.add_argument("--config", type=Path, default=default_config_path(), help="configuration file path")
    parser.add_argument("--version", action="version", version=f"ktrs {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("add", "remove"):
        child = sub.add_parser(command, help=f"{command} a favorite tag")
        child.add_argument("tag")
    sub.add_parser("list", help="list favorite tags")
    sub.add_parser("status", help="show local synchronization status")
    exclusion = sub.add_parser("exclusion", help="manage favorite-tag exclusions")
    actions = exclusion.add_subparsers(dest="exclusion_action", required=True)
    listing = actions.add_parser("list", help="show exclusion tags and Library IDs")
    listing.add_argument("favorite", nargs="?", help="show one registered favorite")
    for action in ("add", "remove", "clear"):
        editor = actions.add_parser(action, help=f"{action} exclusion settings for a favorite")
        editor.add_argument("favorite", help="registered favorite tag")
        if action == "clear":
            editor.set_defaults(exclude_tag=(), library_id=())
        else:
            editor.add_argument("--exclude-tag", action="append", default=[], help="exact exclusion tag (repeatable)")
            editor.add_argument("--library-id", action="append", default=[], help="allowed Library ID (repeatable)")
    mark = sub.add_parser("mark-tag", help="add a Book tag in explicitly named Libraries")
    mark.add_argument("tag", help="exact tag to add")
    mark.add_argument("--library", action="append", required=True, help="exact Library name (repeatable)")
    scope = mark.add_mutually_exclusive_group(required=True)
    scope.add_argument("--filter-tag", help="require an exact existing Book tag")
    scope.add_argument("--all", action="store_true", help="select all non-deleted Books in these Libraries")
    mode = mark.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="show planned changes (default)")
    mode.add_argument("--apply", action="store_true", help="apply and confirm that other writers are excluded")
    guard = sub.add_parser("check-scope", help="verify the pinned discovery policy without accessing Komga")
    guard.add_argument("--policy", type=Path, required=True)
    sync = sub.add_parser("sync", help="synchronize managed readlists")
    sync.add_argument("--tag", help="synchronize one registered favorite tag")
    sync.add_argument("--dry-run", action="store_true", help="calculate changes without Komga mutation requests")
    sub.add_parser("migrate-summaries", help="explicitly migrate verified legacy ownership summaries")
    return parser


def _print_results(results) -> None:
    for result in results:
        print(f"tag: {result.tag}")
        print(f"  readlist_id: {result.readlist_id or '-'}")
        print(f"  books: {result.book_count}")
        print(f"  added: {result.added_count}")
        print(f"  removed: {result.removed_count}")
        suffix = " (dry-run)" if result.dry_run else ""
        print(f"  result: {result.result}{suffix}")
        if result.detail:
            print(f"  detail: {result.detail}")


def _status(config) -> None:
    state = StateStore(config.state_path).load()
    managed = state["managed_readlists"]
    print(f"registered_tags: {len(config.favorite_tags)}")
    print(f"managed_readlists: {sum(1 for item in managed.values() if item['status'] == 'managed')}")
    print(f"pending_creations: {sum(1 for item in managed.values() if item['status'] == 'creation_pending')}")
    print(f"pending_deletions: {sum(1 for item in managed.values() if item['status'] == 'deletion_pending')}")
    print(f"last_sync_at: {state['last_sync_at'] or '-'}")
    for tag in config.favorite_tags:
        previous = state["sync_results"].get(tag)
        if previous:
            print(f"{tag}: {previous['result']}, books={previous['book_count']}, at={previous['at']}")
        else:
            print(f"{tag}: never")


def _list_exclusions(config, favorite: str | None) -> None:
    if favorite is not None:
        favorite = validate_tag(favorite)
        if favorite not in config.favorite_tags:
            raise KtrsError(f"tag is not registered: {favorite}")
        if favorite not in config.exclude_tags:
            print(f"{favorite}: no exclusions")
            return
    elif not config.exclude_tags:
        print("no exclusions")
        return
    for tag, rule in sorted(config.exclude_tags.items()):
        if favorite is None or tag == favorite:
            print(f"{tag}:")
            for excluded in sorted(rule.tags):
                print(f"  exclude-tag: {excluded}")
            for library_id in sorted(rule.library_ids):
                print(f"  library-id: {library_id}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
        if args.command == "check-scope":
            check_policy(config, args.policy)
            print("KTRS discovery policy PASS")
            return 0
        if args.command == "list":
            for tag in config.favorite_tags:
                print(tag)
            return 0
        if args.command == "status":
            _status(config)
            return 0
        if args.command == "exclusion" and args.exclusion_action == "list":
            _list_exclusions(config, args.favorite)
            return 0
        lock_path = config.lock_path
        preview = args.command == "sync" and args.dry_run
        with (ProcessLock(lock_path, readonly=True) if preview else ProcessLock(lock_path)):
            config = load_config(args.config)
            if config.lock_path != lock_path:
                raise KtrsError("config lock path changed while acquiring the lock")
            if args.command == "mark-tag":
                validate_mark_values(args.tag, args.filter_tag, args.library)
                client = KomgaClient(
                    config.komga_url, config.api_key(),
                    timeout=config.timeout_seconds, page_size=config.page_size,
                )
                return mark_tag(client, args.tag, args.library, args.filter_tag,
                                apply=args.apply, audit_directory=config.state_path.parent / "mark-tag-audit")
            if args.command == "exclusion":
                updated = with_updated_exclusion(
                    config, args.favorite, args.exclusion_action, args.exclude_tag, args.library_id,
                )
                if updated != config:
                    publish(config.state_path, args.favorite)
                    save_config(args.config, updated)
                print(f"{'updated' if updated != config else 'unchanged'}: {args.favorite}")
                return 0
            if args.command == "add":
                updated, changed = with_added_tag(config, args.tag)
                if changed:
                    client = KomgaClient(
                        config.komga_url,
                        config.api_key(),
                        timeout=config.timeout_seconds,
                        page_size=config.page_size,
                    )
                    _validate_tag_exists(client, validate_tag(args.tag))
                    save_config(args.config, updated)
                print(f"{'added' if changed else 'unchanged'}: {validate_tag(args.tag)}")
                return 0
            if args.command == "remove":
                updated, changed = with_removed_tag(config, args.tag)
                if changed:
                    publish(config.state_path, validate_tag(args.tag))
                    save_config(args.config, updated)
                print(f"{'removed' if changed else 'unchanged'}: {validate_tag(args.tag)}")
                return 0
            if args.command == "migrate-summaries":
                store = StateStore(config.state_path)
                state = store.load()
                client = KomgaClient(config.komga_url, config.api_key(), timeout=config.timeout_seconds, page_size=config.page_size)
                results = SyncEngine(client, store).migrate_summaries(state, list(config.favorite_tags))
                _print_results(results)
                return 0
            tag = validate_tag(args.tag) if args.tag else None
            if tag is not None and tag not in config.favorite_tags:
                raise KtrsError(f"tag is not registered: {tag}")
            tags = [tag] if tag else list(config.favorite_tags)
            if not tags:
                raise KtrsError("no favorite tags are registered")
            if not preview:
                for target in tags:
                    publish(config.state_path, target)
            store = StateStore(config.state_path)
            state = store.load()
            client = KomgaClient(
                config.komga_url,
                config.api_key(),
                timeout=config.timeout_seconds,
                page_size=config.page_size,
                library_ids=config.library_ids,
            )
            if config.author_prefix:
                config, snapshot, missing = discover(client, config, state)
                client = ScopedClient(
                    config.komga_url, client.api_key, timeout=config.timeout_seconds,
                    page_size=config.page_size, library_ids=config.library_ids,
                    snapshot=snapshot["libraries"], missing=missing,
                )
                print("effective_library_ids:", ",".join(config.library_ids))
                if not preview and state.get("library_scope") != snapshot:
                    # Record new identities before the first possible Komga mutation.
                    state["library_scope"] = snapshot
                    store.save(state)
            elif "library_scope" in state:
                raise KtrsError("discovery disabled with a saved scope; reconcile before narrowing")
            engine = SyncEngine(client, store, dry_run=args.dry_run, exclude_tags=config.exclude_tags,
                                removal_guard=client.verify_removals if config.author_prefix else None)
            results, failed = engine.run(state, tags)
            if not preview:
                for result in results:
                    publish(config.state_path, result.tag, result)
            _print_results(results)
            return 2 if failed else 0
    except KeyboardInterrupt:
        if args.command != "mark-tag":
            raise
        print("ktrs: mark-tag interrupted; consult the audit log before rerunning", file=sys.stderr)
        return 130
    except KtrsError as exc:
        print(f"ktrs: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
