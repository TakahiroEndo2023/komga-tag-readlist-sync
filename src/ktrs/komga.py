from __future__ import annotations

import json
import re
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from .errors import ApiForbiddenError, ApiNotFoundError, ApiResponseError, ApiTransportError, SafetyError
from .models import TagExclusion

MAX_RESPONSE_BYTES = 32 * 1024 * 1024
MAX_PAGES = 10_000


def _valid_sync_book_id(value: Any) -> bool:
    # Sync accepts opaque IDs of varying lengths, but only a single path segment.
    return (isinstance(value, str) and value not in ("", ".", "..")
            and value.isprintable() and not re.search(r"[\s/\\?#%]", value))


def _valid_entity_id(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9A-Z]{13}", value) is not None


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    final_url: str


Transport = Callable[[str, str, dict[str, str], bytes | None, float], Response]


def urllib_transport(method: str, url: str, headers: dict[str, str], body: bytes | None, timeout: float) -> Response:
    request = Request(url, headers=headers, data=body, method=method)
    try:
        with urlopen(request, timeout=timeout) as response:
            data = response.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                raise ApiResponseError("Komga response exceeds the size limit")
            return Response(response.status, data, response.geturl())
    except HTTPError as exc:
        body_value = exc.read(MAX_RESPONSE_BYTES + 1)
        return Response(exc.code, body_value, exc.geturl())
    except (URLError, TimeoutError, socket.timeout, OSError) as exc:
        raise ApiTransportError(f"Komga request failed: {exc}") from exc


class KomgaClient:
    def __init__(self, base_url: str, api_key: str, *, timeout: float = 30, page_size: int = 100,
                 library_ids: tuple[str, ...] = (), transport: Transport = urllib_transport):
        parsed = urlsplit(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.port is None:
            raise ValueError("invalid Komga URL")
        if parsed.path.rstrip("/") or parsed.query or parsed.fragment or parsed.username or parsed.password:
            raise ValueError("invalid Komga URL")
        if not api_key:
            raise ValueError("Komga API key is required")
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.page_size = page_size
        self.transport = transport
        self.library_ids = frozenset(library_ids)
        self._origin = (parsed.scheme, parsed.hostname, parsed.port)

    def _request(self, method: str, path: str, *, payload: dict[str, Any] | None = None, expected: tuple[int, ...] = (200,)) -> Any:
        headers = {"Accept": "application/json", "X-API-Key": self.api_key}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        response = self.transport(method, self.base_url + path, headers, body, self.timeout)
        final = urlsplit(response.final_url)
        if (final.scheme, final.hostname, final.port) != self._origin:
            raise ApiResponseError("Komga redirected outside the configured origin")
        if response.status == 403:
            raise ApiForbiddenError(f"Komga returned HTTP 403 for {method} {path.split('?')[0]}")
        if response.status == 404:
            raise ApiNotFoundError(f"Komga returned HTTP 404 for {path.split('?')[0]}")
        if response.status not in expected:
            raise ApiResponseError(f"Komga returned HTTP {response.status} for {method} {path.split('?')[0]}")
        if response.status == 204:
            if response.body not in {b"", None}:
                raise ApiResponseError("Komga HTTP 204 response unexpectedly had a body")
            return None
        try:
            return json.loads(response.body)
        except (TypeError, ValueError) as exc:
            raise ApiResponseError("Komga returned invalid JSON") from exc

    @staticmethod
    def _validate_page(value: Any, page: int, expected_total: int | None, expected_pages: int | None) -> tuple[list[Any], int, int, bool]:
        if not isinstance(value, dict):
            raise ApiResponseError("Komga page response is not an object")
        content = value.get("content")
        number = value.get("number")
        total = value.get("totalElements")
        pages = value.get("totalPages")
        last = value.get("last")
        count = value.get("numberOfElements")
        if (
            not isinstance(content, list)
            or isinstance(number, bool) or not isinstance(number, int)
            or isinstance(total, bool) or not isinstance(total, int)
            or isinstance(pages, bool) or not isinstance(pages, int)
            or not isinstance(last, bool)
            or isinstance(count, bool) or not isinstance(count, int)
            or number != page or total < 0 or pages < 0 or count != len(content)
        ):
            raise ApiResponseError("Komga pagination response is invalid")
        if pages > MAX_PAGES:
            raise ApiResponseError("Komga pagination exceeds the safe page limit")
        if expected_total is not None and (total != expected_total or pages != expected_pages):
            raise ApiResponseError("Komga result changed during pagination")
        expected_last = pages == 0 or page == pages - 1
        if last != expected_last:
            raise ApiResponseError("Komga pagination last flag is inconsistent")
        return content, total, pages, last

    def search_book_ids_by_exact_tag(self, tag: str, *, exclusion: TagExclusion | None = None) -> list[str]:
        if exclusion is not None and (not exclusion.library_ids or not exclusion.tags
                                      or not (exclusion.library_ids | exclusion.auto_reviewed_ids) <= self.library_ids):
            raise SafetyError("tag exclusion requires a nonempty subset of the allowed Libraries")
        condition: dict[str, Any] = {"tag": {"operator": "is", "value": tag}}
        if self.library_ids:
            libraries = [{"libraryId": {"operator": "is", "value": library_id}}
                         for library_id in sorted(self.library_ids)]
            condition = {"allOf": [condition, {"anyOf": libraries}]}
        payload = {"condition": condition}
        books: dict[str, datetime] = {}
        excluded: set[str] = set()
        page = 0
        expected_total: int | None = None
        expected_pages: int | None = None
        while True:
            query = urlencode({"page": page, "size": self.page_size, "sort": "id,asc"})
            value = self._request("POST", f"/api/v1/books/list?{query}", payload=payload)
            content, total, pages, last = self._validate_page(value, page, expected_total, expected_pages)
            if exclusion is not None and total > 0 and (not pages or not content):
                raise ApiResponseError("invalid nonempty Book search page")
            if expected_total is None:
                expected_total, expected_pages = total, pages
            for book in content:
                if not isinstance(book, dict):
                    raise ApiResponseError("Komga book entry is invalid")
                book_id = book.get("id")
                created = book.get("created")
                metadata = book.get("metadata")
                tags = metadata.get("tags") if isinstance(metadata, dict) else None
                if not _valid_sync_book_id(book_id) or book_id in books:
                    raise ApiResponseError("Komga book identity is invalid or duplicated")
                if not isinstance(created, str):
                    raise ApiResponseError("Komga book created timestamp is missing or invalid")
                try:
                    created_at = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                except ValueError as exc:
                    raise ApiResponseError("Komga book created timestamp is missing or invalid") from exc
                if not isinstance(tags, list) or any(not isinstance(item, str) for item in tags):
                    raise ApiResponseError("Komga book tags are incomplete")
                if tag not in tags:
                    raise ApiResponseError("Komga returned a book without the exact requested tag")
                library_id = book.get("libraryId")
                if self.library_ids and (not isinstance(library_id, str) or library_id not in self.library_ids):
                    raise ApiResponseError("Komga returned a Book outside the allowed Libraries")
                books[book_id] = created_at
                if exclusion is not None and exclusion.excludes(library_id, tags):
                    excluded.add(book_id)
            if last:
                break
            page += 1
        if expected_total is None or len(books) != expected_total:
            raise ApiResponseError("Komga book search result is incomplete")
        if exclusion is not None and not books:
            raise SafetyError("exact tag search succeeded with 0 Books; empty create/update requires human confirmation")
        by_id = sorted((book_id, created_at) for book_id, created_at in books.items() if book_id not in excluded)
        return [book_id for book_id, _ in sorted(by_id, key=lambda item: item[1], reverse=True)]

    def resolve_library_ids(self, names: list[str]) -> dict[str, str]:
        if not names or len(set(names)) != len(names):
            raise SafetyError("specify at least one distinct Library name")
        values = self._request("GET", "/api/v1/libraries")
        if not isinstance(values, list):
            raise ApiResponseError("invalid Library list")
        ids = set()
        matches: dict[str, list[str]] = {name: [] for name in names}
        for item in values:
            if (not isinstance(item, dict) or not isinstance(item.get("name"), str)
                    or not _valid_entity_id(item.get("id")) or item["id"] in ids):
                raise ApiResponseError("invalid or duplicate Library identity")
            ids.add(item["id"])
            if item["name"] in matches:
                matches[item["name"]].append(item["id"])
        for name, found in matches.items():
            if len(found) != 1:
                raise SafetyError(f"Library name does not identify exactly one Library: {name}")
        return {name: found[0] for name, found in matches.items()}

    def search_books_for_mark(self, library_ids: set[str], tag: str | None) -> list[dict]:
        if not library_ids or not all(_valid_entity_id(value) for value in library_ids):
            raise SafetyError("Book marking requires valid explicit Library IDs")
        conditions = [
            {"anyOf": [{"libraryId": {"operator": "is", "value": value}}
                       for value in sorted(library_ids)]},
            {"deleted": {"operator": "isFalse"}},
        ]
        if tag is not None:
            conditions.append({"tag": {"operator": "is", "value": tag}})
        books = {}
        page = 0
        total = pages = None
        while True:
            query = urlencode({"page": page, "size": self.page_size, "sort": "id,asc"})
            value = self._request("POST", f"/api/v1/books/list?{query}",
                                  payload={"condition": {"allOf": conditions}})
            items, total, pages, last = self._validate_page(value, page, total, pages)
            for item in items:
                self._validate_mark_book(item, library_ids, tag)
                if item["id"] in books:
                    raise ApiResponseError("duplicate Book ID in mark-tag search")
                books[item["id"]] = item
            if last:
                break
            page += 1
        if len(books) != total:
            raise ApiResponseError("incomplete mark-tag search")
        return list(books.values())

    @staticmethod
    def _validate_mark_book(value: Any, libraries: set[str], tag: str | None) -> None:
        if (not isinstance(value, dict) or not _valid_entity_id(value.get("id"))
                or not isinstance(value.get("libraryId"), str) or value["libraryId"] not in libraries
                or value.get("deleted") is not False):
            raise ApiResponseError("invalid or out-of-scope Book identity")
        metadata = value.get("metadata")
        tags = metadata.get("tags") if isinstance(metadata, dict) else None
        if (not isinstance(tags, list) or any(not isinstance(item, str) for item in tags)
                or len(tags) != len(set(tags)) or not isinstance(metadata.get("tagsLock"), bool)):
            raise ApiResponseError("invalid Book tag metadata")
        if tag is not None and tag not in tags:
            raise SafetyError("Book does not have the exact filter tag")

    def get_mark_book(self, book_id: str, library_id: str, tag: str | None) -> dict:
        if not _valid_entity_id(book_id):
            raise SafetyError("invalid Book ID")
        value = self._request("GET", f"/api/v1/books/{book_id}")
        self._validate_mark_book(value, {library_id}, tag)
        if value["id"] != book_id:
            raise ApiResponseError("Book ID mismatch")
        return value

    def patch_book_tags(self, book_id: str, tags: list[str]) -> None:
        if not _valid_entity_id(book_id):
            raise SafetyError("invalid Book ID")
        self._request("PATCH", f"/api/v1/books/{book_id}/metadata",
                      payload={"tags": tags}, expected=(204,))

    def list_book_tags(self) -> list[str]:
        tags: set[str] = set()
        query = urlencode({"include": "BOOK", "unpaged": "true"})
        value = self._request("GET", f"/api/v2/tags?{query}")
        content, total, pages, last = self._validate_page(value, 0, None, None)
        if not last or pages not in {0, 1}:
            raise ApiResponseError("Komga unpaged tag list has invalid pagination")
        for tag in content:
            if not isinstance(tag, str) or not tag or tag in tags:
                raise ApiResponseError("Komga tag list contains an invalid or duplicate tag")
            tags.add(tag)
        if len(tags) != total:
            raise ApiResponseError("Komga tag list is incomplete")
        return sorted(tags)

    @staticmethod
    def validate_readlist(value: Any, *, expected_id: str | None = None) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ApiResponseError("Komga readlist response is not an object")
        required = {
            "id": str,
            "name": str,
            "summary": str,
            "ordered": bool,
            "bookIds": list,
            "createdDate": str,
            "lastModifiedDate": str,
        }
        for field, field_type in required.items():
            if not isinstance(value.get(field), field_type):
                raise ApiResponseError(f"Komga readlist response has invalid {field}")
        if not value["id"] or not value["name"]:
            raise ApiResponseError("Komga readlist identity is empty")
        if expected_id is not None and value["id"] != expected_id:
            raise ApiResponseError("Komga readlist identity mismatch")
        book_ids = value["bookIds"]
        if any(not isinstance(item, str) or not item for item in book_ids) or len(set(book_ids)) != len(book_ids):
            raise ApiResponseError("Komga readlist contains invalid or duplicate Book IDs")
        return value

    def list_readlists(self) -> list[dict[str, Any]]:
        values: list[dict[str, Any]] = []
        seen: set[str] = set()
        page = 0
        expected_total: int | None = None
        expected_pages: int | None = None
        while True:
            query = urlencode({"page": page, "size": self.page_size})
            value = self._request("GET", f"/api/v1/readlists?{query}")
            content, total, pages, last = self._validate_page(value, page, expected_total, expected_pages)
            if expected_total is None:
                expected_total, expected_pages = total, pages
            for item in content:
                readlist = self.validate_readlist(item)
                if readlist["id"] in seen:
                    raise ApiResponseError("Komga returned a duplicate readlist ID")
                seen.add(readlist["id"])
                values.append(readlist)
            if last:
                break
            page += 1
        if expected_total is None or len(values) != expected_total:
            raise ApiResponseError("Komga readlist result is incomplete")
        return values

    def get_readlist(self, readlist_id: str) -> dict[str, Any]:
        return self.validate_readlist(self._request("GET", f"/api/v1/readlists/{readlist_id}"), expected_id=readlist_id)

    def delete_readlist(self, readlist_id: str) -> None:
        if not _valid_entity_id(readlist_id):
            raise SafetyError("invalid deletion ID")
        self._request("DELETE", f"/api/v1/readlists/{readlist_id}", expected=(204,))

    def create_readlist(self, *, name: str, summary: str, book_ids: list[str]) -> dict[str, Any]:
        if not book_ids:
            raise ValueError("Komga requires at least one Book ID when creating a readlist")
        payload = {"name": name, "summary": summary, "ordered": True, "bookIds": book_ids}
        return self.validate_readlist(self._request("POST", "/api/v1/readlists", payload=payload))

    def update_readlist(self, readlist_id: str, *, book_ids: list[str] | None = None, summary: str | None = None) -> None:
        payload: dict[str, Any] = {}
        if book_ids is not None:
            payload["bookIds"] = book_ids
        if summary is not None:
            payload["summary"] = summary
        if not payload:
            raise ValueError("readlist update payload must not be empty")
        self._request("PATCH", f"/api/v1/readlists/{readlist_id}", payload=payload, expected=(204,))

    def update_readlist_books(self, readlist_id: str, book_ids: list[str]) -> None:
        self.update_readlist(readlist_id, book_ids=book_ids)
