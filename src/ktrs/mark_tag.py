from __future__ import annotations

import json
import os
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from .atomic import reject_symlink
from .errors import KtrsError, SafetyError
from .komga import KomgaClient


def validate_mark_values(tag: str, filter_tag: str | None, names: list[str]) -> None:
    for value in [tag, *names, *([] if filter_tag is None else [filter_tag])]:
        if not value.strip() or any(unicodedata.category(c) in {"Cc", "Cs"} for c in value):
            raise SafetyError("tags and Library names must be nonblank and contain no control characters")
    if len(set(names)) != len(names):
        raise SafetyError("Library names must be specified only once")


def _record(handle, event: str, **fields) -> None:
    handle.write(json.dumps({
        "event": event, "at": datetime.now(timezone.utc).isoformat(), **fields,
    }, ensure_ascii=False) + "\n")
    handle.flush()
    os.fsync(handle.fileno())


def mark_tag(
    client: KomgaClient, tag: str, names: list[str], filter_tag: str | None,
    *, apply: bool, audit_directory: Path,
) -> int:
    try:
        library_ids = client.resolve_library_ids(names)
        books = client.search_books_for_mark(set(library_ids.values()), filter_tag)
    except (KtrsError, KeyboardInterrupt):
        if apply:
            print("updated=0 skipped=0 failed=1")
        raise
    matched = Counter(book["libraryId"] for book in books)
    planned = Counter(book["libraryId"] for book in books if tag not in book["metadata"]["tags"])
    for name, library_id in library_ids.items():
        print(f"{name} [{library_id}]: matched={matched[library_id]} "
              f"planned={planned[library_id]} skipped={matched[library_id] - planned[library_id]}")
    if not apply:
        return 0
    skipped = len(books) - planned.total()
    if not planned:
        print(f"updated=0 skipped={skipped} failed=0")
        return 0

    updated = failed = 0
    try:
        reject_symlink(audit_directory)
        audit_directory.mkdir(mode=0o700, exist_ok=True)
        if audit_directory.stat().st_mode & 0o077:
            raise SafetyError("mark-tag audit directory must be private")
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix="mark-tag-", suffix=".jsonl",
            dir=audit_directory, delete=False,
        ) as journal:
            _record(journal, "start", server=client.base_url, tag=tag,
                    libraries=library_ids, filter_tag=filter_tag)
            directory = os.open(audit_directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
            print(f"audit: {journal.name}", flush=True)
            for index, book in enumerate(books, start=1):
                print(f"[{index}/{len(books)}] {book['id']}", flush=True)
                try:
                    current = client.get_mark_book(book["id"], book["libraryId"], filter_tag)
                    before = current["metadata"]["tags"]
                    if current["metadata"] != book["metadata"]:
                        raise SafetyError("Book metadata changed since target selection")
                    if tag in before:
                        continue
                    wanted = [*before, tag]
                    fields = {"book_id": book["id"], "library_id": book["libraryId"],
                              "before": before, "expected_after": wanted}
                    _record(journal, "intent", **fields)
                    latest = client.get_mark_book(book["id"], book["libraryId"], filter_tag)
                    if latest["metadata"] != current["metadata"]:
                        raise SafetyError("Book metadata changed before PATCH")
                    client.patch_book_tags(book["id"], wanted)
                    after = client.get_mark_book(book["id"], book["libraryId"], filter_tag)
                    actual = after["metadata"]["tags"]
                    _record(journal, "observed", **fields, after=actual)
                    if (set(actual) != set(wanted)
                            or _other_metadata(after["metadata"]) != _other_metadata(current["metadata"])):
                        raise SafetyError("Book metadata failed verification after PATCH")
                    _record(journal, "verified", **fields, after=actual)
                    updated += 1
                except (KtrsError, OSError, KeyboardInterrupt) as exc:
                    failed = 1
                    _record(journal, "stopped", book_id=book["id"], error=type(exc).__name__)
                    raise
            _record(journal, "completed", updated=updated, skipped=skipped)
    except OSError as exc:
        failed = 1
        raise SafetyError(f"mark-tag audit storage failed: {exc}") from exc
    except (KtrsError, KeyboardInterrupt):
        failed = 1
        raise
    finally:
        print(f"updated={updated} skipped={skipped} failed={failed}")
    return 0


def _other_metadata(metadata: dict) -> dict:
    return {key: value for key, value in metadata.items() if key not in {"tags", "lastModified"}}
