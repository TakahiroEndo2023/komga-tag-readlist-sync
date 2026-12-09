from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from ktrs.cli import build_parser, main
from ktrs.errors import SafetyError
from ktrs.komga import KomgaClient, Response
from ktrs.mark_tag import mark_tag
from tests.test_komga_client import page


LIBRARY = "0123456789ABC"
BOOK = "0123456789ABD"


class MarkTagTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.audit = Path(self.temp.name) / "mark-tag-audit"
        self.libraries = [{"id": LIBRARY, "name": "Exact Name"}]
        self.metadata = {"tags": ["filter", "keep"], "tagsLock": True, "title": "Original"}
        self.requests = []
        self.get_count = 0
        self.drift_at = None
        self.corrupt_after = False
        self.client = KomgaClient("http://komga.example:25600", "test", transport=self.transport)

    def transport(self, method, url, headers, body, timeout):
        path = urlsplit(url).path
        payload = json.loads(body) if body else None
        self.requests.append((method, path, payload))
        if path == "/api/v1/libraries":
            value = self.libraries
        elif path == "/api/v1/books/list":
            value = page([self.book()], 0, 1, 1)
        elif path == f"/api/v1/books/{BOOK}" and method == "GET":
            self.get_count += 1
            if self.get_count == self.drift_at:
                self.metadata["tags"].append("external")
            value = self.book()
        elif path == f"/api/v1/books/{BOOK}/metadata" and method == "PATCH":
            self.assertEqual(set(payload), {"tags"})
            self.metadata["tags"] = payload["tags"]
            if self.corrupt_after:
                self.metadata["tagsLock"] = False
            return Response(204, b"", url)
        else:
            self.fail(f"unexpected {method} {path}")
        return Response(200, json.dumps(value).encode(), url)

    def book(self):
        return {"id": BOOK, "libraryId": LIBRARY, "deleted": False, "metadata": self.metadata}

    def mark(self, *, apply=True, names=None):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            mark_tag(self.client, "marked", names or ["Exact Name"], "filter",
                     apply=apply, audit_directory=self.audit)
        return output.getvalue()

    def events(self):
        journal, = self.audit.glob("*.jsonl")
        self.assertEqual(journal.stat().st_mode & 0o777, 0o600)
        return [json.loads(line) for line in journal.read_text().splitlines()]

    def test_dry_run_and_restart_skip_without_touching_audit(self):
        self.assertIn("matched=1 planned=1 skipped=0", self.mark(apply=False))
        self.assertFalse(self.audit.exists())
        self.assertIn("updated=1 skipped=0 failed=0", self.mark())
        self.assertIn("updated=0 skipped=1 failed=0", self.mark())
        writes = [entry for entry in self.requests if entry[0] == "PATCH"]
        self.assertEqual(len(writes), 1)
        self.assertEqual(self.metadata, {"tags": ["filter", "keep", "marked"], "tagsLock": True, "title": "Original"})
        verified = next(entry for entry in self.events() if entry["event"] == "verified")
        self.assertEqual((verified["book_id"], verified["before"], verified["after"]),
                         (BOOK, ["filter", "keep"], ["filter", "keep", "marked"]))

    def test_ambiguous_name_and_case_mismatch_stop_before_search(self):
        self.libraries.append({"id": BOOK, "name": "Exact Name"})
        for name in ("Exact Name", "exact name"):
            with self.subTest(name=name), self.assertRaises(SafetyError):
                self.mark(names=[name])
        self.assertTrue(all(request[1] == "/api/v1/libraries" for request in self.requests))
        self.assertFalse(self.audit.exists())

    def test_second_get_drift_leaves_durable_intent_and_no_patch(self):
        self.drift_at = 2
        with self.assertRaisesRegex(SafetyError, "changed before PATCH"):
            self.mark()
        self.assertFalse(any(request[0] == "PATCH" for request in self.requests))
        self.assertEqual([entry["event"] for entry in self.events()], ["start", "intent", "stopped"])

    def test_unexpected_metadata_change_after_patch_is_not_verified(self):
        self.corrupt_after = True
        with self.assertRaisesRegex(SafetyError, "failed verification"):
            self.mark()
        self.assertEqual([entry["event"] for entry in self.events()], ["start", "intent", "observed", "stopped"])

    def test_scope_is_mandatory_and_apply_defaults_off(self):
        parser = build_parser()
        with contextlib.redirect_stderr(io.StringIO()):
            for args in (["mark-tag", "marked", "--all"], ["mark-tag", "marked", "--library", "Exact Name"]):
                with self.subTest(args=args), self.assertRaises(SystemExit):
                    parser.parse_args(args)
        config = Path(self.temp.name) / "config.toml"
        config.write_text('''[komga]
url = "http://komga.example:25600"
api_key_file = "key"
[storage]
state_file = "state.json"
lock_file = "lock"
''')
        (config.parent / "key").write_text("test")
        with patch("ktrs.cli.KomgaClient", return_value=self.client), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--config", str(config), "mark-tag", "marked",
                                   "--library", "Exact Name", "--all"]), 0)
        self.assertFalse(any(request[0] == "PATCH" for request in self.requests))
