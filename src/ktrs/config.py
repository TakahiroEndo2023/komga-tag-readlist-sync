from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal, Sequence

from .atomic import atomic_write_text, reject_symlink
from .errors import ConfigError, StateError
from .models import TagExclusion

TAG_RE = re.compile(r"^(?:(?:chara|character|work):[^\s\x00-\x1f\x7f]+|no-chara-tag|no-work-tag)$")


def default_config_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "ktrs" / "config.toml"


def default_state_path() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return base / "ktrs" / "state.json"


@dataclass(frozen=True)
class Config:
    komga_url: str
    api_key_file: Path | None
    timeout_seconds: float
    page_size: int
    favorite_tags: tuple[str, ...]
    state_path: Path
    lock_path: Path
    library_ids: tuple[str, ...] = ()
    exclude_tags: dict[str, TagExclusion] = field(default_factory=dict)
    author_prefix: str | None = None
    scope_policy_file: Path | None = None

    def api_key(self) -> str:
        from_env = os.environ.get("KTRS_KOMGA_API_KEY")
        if from_env:
            return from_env
        if self.api_key_file is None:
            raise ConfigError("KTRS_KOMGA_API_KEY or komga.api_key_file is required")
        reject_symlink(self.api_key_file)
        try:
            value = self.api_key_file.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigError(f"cannot read API key file: {self.api_key_file}: {exc}") from exc
        if not value:
            raise ConfigError("Komga API key file is empty")
        return value


def validate_tag(tag: str) -> str:
    if not isinstance(tag, str) or not TAG_RE.fullmatch(tag):
        raise ConfigError(
            "tag must be chara:<value>, character:<value>, work:<value>, no-chara-tag, or no-work-tag"
        )
    return tag


def _absolute(value: str | Path, *, relative_to: Path) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (relative_to / path).resolve()


def _validate_exclusion_values(
    favorite: str, tags: Sequence[str], ids: Sequence[str], libraries: tuple[str, ...],
) -> None:
    if (any(not isinstance(item, str) or not item.strip() or item != item.strip()
            or re.search(r"[\x00-\x1f\x7f]", item) for item in tags)
            or len(set(tags)) != len(tags)):
        raise ConfigError(f"exclude_tags.{favorite}.tags must contain unique nonblank tags")
    if (any(not isinstance(item, str) or item not in libraries for item in ids)
            or len(set(ids)) != len(ids)):
        raise ConfigError(f"exclude_tags.{favorite}.library_ids must be a subset of komga.library_ids with unique IDs")


def _load_exclusions(
    raw: object, favorite_tags: list[str], libraries: tuple[str, ...],
) -> dict[str, TagExclusion]:
    if not isinstance(raw, dict):
        raise ConfigError("exclude_tags must be a TOML table")
    rules = {}
    for tag, rule in raw.items():
        if tag not in favorite_tags:
            raise ConfigError(f"exclude_tags key is not a registered favorite tag: {tag}")
        if not isinstance(rule, dict) or set(rule) != {"tags", "library_ids"}:
            raise ConfigError(f"exclude_tags.{tag} requires tags and library_ids")
        tags = rule["tags"]
        if not isinstance(tags, list) or not tags:
            raise ConfigError(f"exclude_tags.{tag}.tags must be a nonempty array")
        ids = rule["library_ids"]
        if not isinstance(ids, list) or not ids:
            raise ConfigError(f"exclude_tags.{tag}.library_ids must be a nonempty array")
        _validate_exclusion_values(tag, tags, ids, libraries)
        rules[tag] = TagExclusion(frozenset(tags), frozenset(ids))
    return rules


def load_config(path: Path) -> Config:
    path = path.expanduser()
    reject_symlink(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"config file not found: {path}") from exc
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot load config file {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config root must be a TOML table")
    komga = raw.get("komga", {})
    storage = raw.get("storage", {})
    if not isinstance(komga, dict) or not isinstance(storage, dict):
        raise ConfigError("komga and storage must be TOML tables")
    url = os.environ.get("KTRS_KOMGA_URL", komga.get("url"))
    if not isinstance(url, str) or not url:
        raise ConfigError("komga.url is required")
    from urllib.parse import urlsplit

    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.port is None:
        raise ConfigError("komga.url must be http(s), include a host and explicit port")
    if parsed.path.rstrip("/") or parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ConfigError("komga.url must not contain credentials, path, query, or fragment")
    key_file_value = komga.get("api_key_file")
    if key_file_value is not None and not isinstance(key_file_value, str):
        raise ConfigError("komga.api_key_file must be a path string")
    timeout = komga.get("timeout_seconds", 30)
    page_size = komga.get("page_size", 100)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 300:
        raise ConfigError("komga.timeout_seconds must be in (0, 300]")
    if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= 500:
        raise ConfigError("komga.page_size must be in [1, 500]")
    libraries = komga.get("library_ids")
    if libraries is not None and (not isinstance(libraries, list) or not libraries
            or any(not isinstance(item, str) or not re.fullmatch(r"[0-9A-Z]{13}", item) for item in libraries)
            or len(set(libraries)) != len(libraries)):
        raise ConfigError("komga.library_ids must be a nonempty array of unique Library IDs")
    prefix = komga.get("author_prefix")
    policy = komga.get("scope_policy_file")
    if prefix is not None or policy is not None:
        if (not libraries or not isinstance(prefix, str) or not prefix
                or prefix != prefix.strip() or not prefix.isprintable()
                or not isinstance(policy, str) or not Path(policy).is_absolute()):
            raise ConfigError("discovery requires explicit IDs, a literal author_prefix and absolute scope_policy_file")
    tags = raw.get("favorite_tags", [])
    if not isinstance(tags, list) or any(not isinstance(item, str) for item in tags):
        raise ConfigError("favorite_tags must be an array of strings")
    validated = [validate_tag(tag) for tag in tags]
    if len(set(validated)) != len(validated):
        raise ConfigError("favorite_tags contains duplicates")
    relative_to = path.parent
    state_value = storage.get("state_file", str(default_state_path()))
    lock_value = storage.get("lock_file", str(default_state_path().with_name("ktrs.lock")))
    if not isinstance(state_value, str) or not isinstance(lock_value, str):
        raise ConfigError("storage paths must be strings")
    try:
        state_path = _absolute(state_value, relative_to=relative_to)
        lock_path = _absolute(lock_value, relative_to=relative_to)
        key_path = _absolute(key_file_value, relative_to=relative_to) if key_file_value else None
    except (OSError, RuntimeError) as exc:
        raise ConfigError(f"invalid path in config: {exc}") from exc
    return Config(
        komga_url=url.rstrip("/"),
        api_key_file=key_path,
        timeout_seconds=float(timeout),
        page_size=page_size,
        favorite_tags=tuple(sorted(validated)),
        state_path=state_path,
        lock_path=lock_path,
        library_ids=tuple(libraries or ()),
        author_prefix=prefix,
        scope_policy_file=Path(policy) if policy else None,
        exclude_tags=_load_exclusions(raw.get("exclude_tags", {}), validated, tuple(libraries or ())),
    )


def _quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def save_config(path: Path, config: Config) -> None:
    tags = ", ".join(_quote(tag) for tag in sorted(config.favorite_tags))
    lines = [
        "# Komga Tag Readlist Sync configuration",
        f"favorite_tags = [{tags}]",
        "",
        "[komga]",
        f"url = {_quote(config.komga_url)}",
        f"timeout_seconds = {config.timeout_seconds:g}",
        f"page_size = {config.page_size}",
    ]
    if config.library_ids:
        libraries = ", ".join(_quote(item) for item in config.library_ids)
        lines.append(f"library_ids = [{libraries}]")
    if config.author_prefix is not None:
        lines.append(f"author_prefix = {_quote(config.author_prefix)}")
        lines.append(f"scope_policy_file = {_quote(str(config.scope_policy_file))}")
    if config.api_key_file is not None:
        lines.append(f"api_key_file = {_quote(str(config.api_key_file))}")
    lines.extend(
        [
            "",
            "[storage]",
            f"state_file = {_quote(str(config.state_path))}",
            f"lock_file = {_quote(str(config.lock_path))}",
            "",
        ]
    )
    for tag, rule in sorted(config.exclude_tags.items()):
        tags = ", ".join(_quote(item) for item in sorted(rule.tags))
        libraries = ", ".join(_quote(item) for item in sorted(rule.library_ids))
        lines.extend([
            f"[exclude_tags.{_quote(tag)}]",
            f"tags = [{tags}]",
            f"library_ids = [{libraries}]",
            "",
        ])
    try:
        atomic_write_text(path, "\n".join(lines))
    except StateError as exc:
        raise ConfigError(str(exc)) from exc


def with_added_tag(config: Config, tag: str) -> tuple[Config, bool]:
    tag = validate_tag(tag)
    if tag in config.favorite_tags:
        return config, False
    return replace(config, favorite_tags=tuple(sorted((*config.favorite_tags, tag)))), True


def with_removed_tag(config: Config, tag: str) -> tuple[Config, bool]:
    tag = validate_tag(tag)
    if tag not in config.favorite_tags:
        return config, False
    return replace(
        config,
        favorite_tags=tuple(value for value in config.favorite_tags if value != tag),
        exclude_tags={key: rule for key, rule in config.exclude_tags.items() if key != tag},
    ), True


def with_updated_exclusion(
    config: Config, favorite: str, action: Literal["add", "remove", "clear"],
    tags: Sequence[str], library_ids: Sequence[str],
) -> Config:
    favorite = validate_tag(favorite)
    if favorite not in config.favorite_tags:
        raise ConfigError(f"tag is not registered: {favorite}")
    rules = dict(config.exclude_tags)
    if action == "clear":
        rules.pop(favorite, None)
        return replace(config, exclude_tags=rules)

    if not tags and not library_ids:
        raise ConfigError("specify at least one --exclude-tag or --library-id")
    _validate_exclusion_values(favorite, tags, library_ids, config.library_ids)
    current = rules.get(favorite)
    if action == "remove" and current is None:
        return config

    current_tags = current.tags if current else frozenset()
    current_ids = current.library_ids if current else frozenset()
    if action == "add":
        updated = TagExclusion(current_tags.union(tags), current_ids.union(library_ids))
    else:
        updated = TagExclusion(current_tags.difference(tags), current_ids.difference(library_ids))
    if not updated.tags or not updated.library_ids:
        if current is None:
            raise ConfigError("a new exclusion requires both --exclude-tag and --library-id")
        raise ConfigError("an exclusion requires at least one tag and one Library ID; use exclusion clear to remove it")
    rules[favorite] = updated
    return replace(config, exclude_tags=rules)
