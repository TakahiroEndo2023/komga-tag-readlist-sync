"""Resolve one immutable search scope per locked sync."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from pathlib import Path

from .atomic import reject_symlink
from .config import Config
from .errors import ApiForbiddenError, ApiNotFoundError, SafetyError
from .komga import KomgaClient, _valid_entity_id
from .models import LIFECYCLE_TAGS, TagExclusion


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SafetyError("duplicate scope policy key")
        result[key] = value
    return result


def _ids(value):
    if (not isinstance(value, list) or not all(map(_valid_entity_id, value))
            or len(value) != len(set(value))):
        raise SafetyError("invalid scope policy IDs")
    return frozenset(value)


def _identities(value):
    if not isinstance(value, dict):
        raise SafetyError("invalid Library snapshot")
    for key, entry in value.items():
        if (not _valid_entity_id(key) or not isinstance(entry, dict)
                or set(entry) != {"name", "root_sha256"}
                or not isinstance(entry["name"], str) or not entry["name"].strip()
                or not isinstance(entry["root_sha256"], str)
                or not re.fullmatch("[0-9a-f]{64}", entry["root_sha256"])):
            raise SafetyError("invalid Library identity")
    return value


@dataclass(frozen=True)
class Policy:
    verification: frozenset[str]
    missing: frozenset[str]
    initial: dict
    fingerprint: str


def check_policy(config: Config, required: Path | None = None) -> Policy:
    path = config.scope_policy_file
    if not path or not config.author_prefix or (required is not None and required != path):
        raise SafetyError("expected discovery policy is not configured")
    reject_symlink(path)
    try:
        policy = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    except (OSError, ValueError) as exc:
        raise SafetyError("cannot read discovery policy") from exc
    if not isinstance(policy, dict) or set(policy) != {
            "normal", "verification", "author_prefix", "missing_explicit", "initial", "server"}:
        raise SafetyError("invalid discovery policy")
    normal = _ids(policy["normal"])
    verification = _ids(policy["verification"])
    missing = _ids(policy["missing_explicit"])
    initial = _identities(policy["initial"])
    if (not normal or normal != set(config.library_ids) or normal & verification
            or not missing < normal or not normal - missing <= initial.keys()
            or (verification | missing) & initial.keys()
            or policy["server"] != config.komga_url
            or policy["author_prefix"] != config.author_prefix
            or any(not initial[i]["name"].startswith(config.author_prefix) for i in initial.keys() - normal)):
        raise SafetyError("KTRS Library scope mismatch")
    fingerprint = hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest()
    return Policy(verification, missing, initial, fingerprint)


def identity(row):
    if not isinstance(row, dict) or not _valid_entity_id(row.get("id")):
        raise SafetyError("invalid Library ID")
    name, root = row.get("name"), row.get("root")
    if (not isinstance(name, str) or not name.strip() or not name.isprintable()
            or not isinstance(root, str) or not root.strip()
            or not isinstance(row.get("unavailable"), bool)):
        raise SafetyError("incomplete Library identity")
    return {"name": name, "root_sha256": hashlib.sha256(root.encode()).hexdigest()}


def _detail(client, key):
    try:
        row = client._request("GET", f"/api/v1/libraries/{key}")
    except ApiNotFoundError:
        return None
    except ApiForbiddenError as exc:
        raise SafetyError(f"Library access denied: {key}") from exc
    info = identity(row)
    if row["id"] != key or row["unavailable"]:
        raise SafetyError(f"unavailable Library or ID mismatch: {key}")
    return info


def _verify(client, snapshot, missing):
    for key, previous in snapshot.items():
        current = _detail(client, key)
        if current is None:
            raise SafetyError(f"Library deleted or hidden (404): {key}")
        if current["name"] != previous["name"]:
            raise SafetyError(f"Library renamed: {key}")
        if current != previous:
            raise SafetyError(f"Library root changed: {key}")
    for key in missing:
        if _detail(client, key) is not None:
            raise SafetyError(f"unresolved explicit Library has reappeared: {key}")


def discover(client: KomgaClient, config: Config, state: dict):
    policy = check_policy(config)
    explicit = set(config.library_ids)
    saved = state.get("library_scope", {"policy": policy.fingerprint, "libraries": policy.initial})
    if (not isinstance(saved, dict) or saved.get("policy") != policy.fingerprint
            or set(saved) != {"policy", "libraries"}):
        raise SafetyError("scope policy changed; reconcile the Library snapshot")
    known = _identities(saved["libraries"])
    if (any(known.get(k) != v for k, v in policy.initial.items())
            or (policy.missing | policy.verification) & known.keys()
            or any(not known[i]["name"].startswith(config.author_prefix) for i in known.keys() - explicit)):
        raise SafetyError("Library snapshot violates scope policy")

    rows = client._request("GET", "/api/v1/libraries")
    if not isinstance(rows, list) or not rows:
        raise SafetyError("missing or invalid Library list")
    visible, names, selected = set(), set(), {}
    for row in rows:
        entry = identity(row)
        key, name = row["id"], entry["name"]
        if key in visible or name in names:
            raise SafetyError("duplicate Library ID or ambiguous name")
        visible.add(key)
        names.add(name)
        matches = name.startswith(config.author_prefix)
        if key in policy.missing or (matches and key in policy.verification):
            raise SafetyError(f"unexpected Library at protected boundary: {key}")
        if key in known and entry != known[key]:
            reason = "renamed" if entry["name"] != known[key]["name"] else "root changed"
            raise SafetyError(f"Library {reason}: {key}")
        if key in explicit or matches:
            if row["unavailable"]:
                raise SafetyError(f"unavailable Library: {key}")
            selected[key] = entry

    for key in known.keys() - visible:
        if _detail(client, key) is None:
            raise SafetyError(f"Library deleted or hidden (404): {key}")
        raise SafetyError(f"incomplete Library list: {key}")
    _verify(client, selected, policy.missing)
    automatic = frozenset(selected.keys() - explicit)
    rules = config.exclude_tags.copy()
    if automatic:
        for tag in LIFECYCLE_TAGS.intersection(config.favorite_tags):
            if tag in rules:
                rules[tag] = replace(rules[tag], auto_reviewed_ids=automatic)
            else:
                rules[tag] = TagExclusion(frozenset({"reviewed"}), automatic)
    effective = replace(config, library_ids=tuple(sorted(explicit | automatic)), exclude_tags=rules)
    return effective, {"policy": policy.fingerprint, "libraries": selected}, policy.missing


class ScopedClient(KomgaClient):
    """Never reselect scope. Check the frozen identities before remote writes."""

    def __init__(self, *args, snapshot, missing, **kwargs):
        super().__init__(*args, **kwargs)
        self._snapshot = snapshot
        self._missing = missing

    def verify_removals(self, tag: str, removed: set[str], exclusion: TagExclusion | None):
        for key in sorted(removed):
            if not _valid_entity_id(key):
                raise SafetyError("invalid existing Book ID")
            book = self._request("GET", f"/api/v1/books/{key}")
            self._validate_mark_book(book, set(self._snapshot), None)
            if book["id"] != key:
                raise SafetyError("existing Book ID mismatch")
            tags = book["metadata"]["tags"]
            if tag in tags and not (exclusion and exclusion.excludes(book["libraryId"], tags)):
                raise SafetyError("eligible Book missing from discovery search")

    def _request(self, method, path, **kwargs):
        if method in {"PATCH", "DELETE", "POST"} and path.startswith("/api/v1/readlists"):
            _verify(self, self._snapshot, self._missing)
        result = super()._request(method, path, **kwargs)
        if path.startswith("/api/v1/books/list?") and isinstance(result, dict):
            items = result.get("content")
            if isinstance(items, list):
                for book in items:
                    key = book.get("libraryId") if isinstance(book, dict) else None
                    if not isinstance(key, str) or key not in self._snapshot:
                        raise SafetyError("Book outside the verified Library snapshot")
        return result
