import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from ktrs.cli import main
from ktrs.errors import ApiResponseError, StateError
from ktrs.komga import KomgaClient, Response
from ktrs.models import SyncResult, TagExclusion
from ktrs.portal import publish
from ktrs.state import StateStore
from ktrs.sync import SyncEngine
from tests.test_komga_client import book, page
from tests.test_lifecycle import Lab
from tests.test_sync import FIXED_NOW


class CandidateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tag = "no-chara-tag"
        self.store = StateStore(self.root / "state.json")
        self.file = self.root / "portal" / f"{self.tag}.json"
        self.config = self.root / "sync.toml"
        self.config.write_text('''favorite_tags=["no-chara-tag"]
[komga]
url="http://test.invalid:25600"
library_ids=["0123456789ABC"]
[storage]
state_file="state.json"
lock_file="lock"
[exclude_tags."no-chara-tag"]
tags=["reviewed"]
library_ids=["0123456789ABC"]
''')
        self.client = Lab()
        self.rule = TagExclusion(frozenset({"reviewed"}), frozenset({"0123456789ABC"}))
        self.engine = SyncEngine(self.client, self.store, clock=lambda: FIXED_NOW,
                                 exclude_tags={self.tag: self.rule})
        self.rid = self.sync().readlist_id
        self.client.eligible = False

    def sync(self):
        return self.engine.sync_tag(self.store.load(), self.tag)

    def cli(self):
        with patch.dict("os.environ", {"KTRS_KOMGA_API_KEY": "fixture"}), \
                patch("ktrs.cli.KomgaClient", return_value=self.client), \
                redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            return main(["--config", str(self.config), "sync"])

    def seed(self):
        publish(self.store.path, self.tag, SyncResult(self.tag, "0123456789ABC", 1, 1, 0, "created"))

    def test_incomplete_inclusion_never_reaches_delete(self):
        row = book("b", self.tag, "reviewed") | {"libraryId": "0123456789ABC"}

        def transport(method, url, *_):
            self.assertEqual(method, "POST")
            self.assertIn("/books/list?", url)
            return Response(200, json.dumps(page([row], 0, 2, 1)).encode(), url)

        self.engine.client = KomgaClient("http://test.invalid:25600", "fixture",
                                         library_ids=("0123456789ABC",), transport=transport)
        with self.assertRaisesRegex(ApiResponseError, "incomplete"):
            self.sync()

    def test_crash_on_either_side_of_delete(self):
        delete = self.client.delete_readlist
        for after in (False, True):
            def crash(rid):
                if after:
                    delete(rid)
                raise SystemExit
            with patch.object(self.client, "delete_readlist", crash), self.assertRaises(SystemExit):
                self.sync()
            record = self.store.load()["managed_readlists"][self.tag]
            self.assertEqual(record["status"], "deletion_pending")
            self.assertEqual(self.rid in self.client.readlists, not after)
        self.assertEqual(self.sync().result, "empty")
        self.assertEqual(sum(m[0] == "DELETE" for m in self.client.mutations), 1)

    def test_no_pp_deployment(self):
        self.assertFalse(self.file.parent.exists())
        self.assertEqual(self.cli(), 0)
        self.assertEqual(json.loads(self.file.read_text())["status"], "empty")
        self.assertEqual(self.file.parent.stat().st_mode & 0o777, 0o700)

    def test_initial_replace_failure_withdraws_old_link(self):
        self.seed()
        with patch("ktrs.atomic.os.replace", side_effect=OSError("full")):
            self.assertEqual(self.cli(), 2)
        self.assertFalse(self.file.exists())
        self.assertIn(self.rid, self.client.readlists)

    def test_readonly_output_blocks_mutation_and_preserves_timestamp(self):
        self.seed()
        before = self.file.read_bytes()
        with patch("ktrs.portal.atomic_write_text", side_effect=PermissionError), \
                patch.object(Path, "unlink", side_effect=PermissionError):
            self.assertEqual(self.cli(), 2)
        self.assertEqual(before, self.file.read_bytes())
        self.assertIn(self.rid, self.client.readlists)

    def test_failed_final_publication_after_delete(self):
        self.seed()
        from ktrs.atomic import atomic_write_text

        def fail_final(path, text, **kwargs):
            if json.loads(text)["status"] == "empty":
                raise StateError("full")
            atomic_write_text(path, text, **kwargs)

        with patch("ktrs.portal.atomic_write_text", fail_final):
            self.assertEqual(self.cli(), 2)
        self.assertNotIn(self.rid, self.client.readlists)
        self.assertIsNone(json.loads(self.file.read_text())["readlist_id"])
        self.assertEqual(self.cli(), 0)
        self.assertEqual(json.loads(self.file.read_text())["status"], "empty")

    def test_published_samples_match(self):
        samples = Path(__file__).resolve().parents[1] / "docs/samples"
        self.assertEqual({f.stem for f in samples.glob("*.json")}, {"active", "empty", "failed", "unknown"})
        for sample in samples.glob("*.json"):
            expected = json.loads(sample.read_text())
            tag = expected["tag"]
            action = {"active": "updated", "empty": "empty", "failed": "failed"}.get(sample.stem)
            row = SyncResult(tag, expected["readlist_id"], expected["book_count"] or 0, 0, 0, action) if action else None
            publish(self.store.path, tag, row)
            actual = json.loads((self.file.parent / f"{tag}.json").read_text())
            if row:
                self.assertTrue(actual["checked_at"].endswith("+00:00"))
                actual["checked_at"] = expected["checked_at"]
            self.assertEqual(actual, expected)
