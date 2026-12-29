from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TagExclusion:
    tags: frozenset[str]
    library_ids: frozenset[str]
    auto_reviewed_ids: frozenset[str] = frozenset()

    def excludes(self, library_id: str, tags: list[str]) -> bool:
        configured = library_id in self.library_ids and not self.tags.isdisjoint(tags)
        automatic = library_id in self.auto_reviewed_ids and "reviewed" in tags
        return configured or automatic


@dataclass(frozen=True)
class SyncResult:
    tag: str
    readlist_id: str | None
    book_count: int
    added_count: int
    removed_count: int
    result: str
    detail: str = ""
    dry_run: bool = False


LIFECYCLE_TAGS = frozenset({"no-chara-tag", "no-work-tag"})
