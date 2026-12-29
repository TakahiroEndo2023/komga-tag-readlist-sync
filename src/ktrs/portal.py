"""Public projection. Never serialize a state record or API response."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .atomic import atomic_write_text, reject_symlink
from .errors import StateError
from .komga import _valid_entity_id
from .models import LIFECYCLE_TAGS, SyncResult


def publish(state_path: Path, tag: str, result: SyncResult | None = None) -> None:
    if tag not in LIFECYCLE_TAGS:
        return
    status, count, rid = "unknown", None, None
    if result is not None:
        if result.dry_run or result.tag != tag:
            raise StateError("invalid portal result")
        status = "failed"
        if result.result in {"deleted", "empty"}:
            status, count = "empty", 0
        elif result.result in {"created", "recreated", "updated", "unchanged"}:
            if not _valid_entity_id(result.readlist_id) or result.book_count <= 0:
                raise StateError("invalid active portal identity")
            status, count, rid = "active", result.book_count, result.readlist_id
    data = {
        "schema_version": 1, "tag": tag, "status": status,
        "readlist_id": rid, "book_count": count,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")
        if status != "unknown" else None,
    }
    directory = state_path.parent / "portal"
    reject_symlink(directory)
    path = directory / f"{tag}.json"
    reject_symlink(path)
    try:
        atomic_write_text(path, json.dumps(data) + "\n", mode=0o640)
    except (StateError, OSError) as exc:
        if result is not None:
            raise StateError("cannot publish portal result") from exc
        # Never start a remote mutation after failed invalidation. A missing
        # projection also disables links if replace failed (e.g. disk full).
        try:
            reject_symlink(directory)
            reject_symlink(path)
            path.unlink(missing_ok=True)
            if directory.is_dir():
                fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        except (OSError, StateError) as cleanup:
            raise StateError("portal invalidation failed; old ID may remain; sync blocked") from cleanup
        raise StateError("portal invalidation failed; projection withdrawn; sync blocked") from exc
