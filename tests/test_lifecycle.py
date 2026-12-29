import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ktrs.errors import ApiTransportError, SafetyError, StateError
from ktrs.locking import ProcessLock
from ktrs.models import LIFECYCLE_TAGS, TagExclusion, SyncResult
from ktrs.portal import publish
from ktrs.state import StateStore
from ktrs.sync import SyncEngine
from tests.test_sync import FakeKomga, FIXED_NOW


class Lab(FakeKomga):
    eligible = True

    def search_book_ids_by_exact_tag(self, tag, *, exclusion=None):
        return ["b"] if self.eligible else []

    def delete_readlist(self, rid):
        self.mutations.append(("DELETE", rid))
        del self.readlists[rid]


class Lifecycle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = StateStore(Path(temp.name) / "state.json")
        self.tag = "no-work-tag"
        self.client = Lab()
        rule = TagExclusion(frozenset({"reviewed"}), frozenset({"lib"}))
        self.engine = SyncEngine(self.client, self.store, clock=lambda: FIXED_NOW,
                                 exclude_tags={self.tag: rule})
        self.rid = self.sync().readlist_id
        self.client.eligible = False

    def sync(self):
        return self.engine.sync_tag(self.store.load(), self.tag)

    def test_cycle(self):
        self.engine.dry_run = True
        self.assertEqual(self.sync().result, "would_delete")
        self.engine.dry_run = False
        self.assertEqual(self.sync().result, "deleted")
        self.assertEqual(self.sync().result, "empty")
        self.client.eligible = True
        self.engine.dry_run = True
        self.assertEqual(self.sync().result, "would_recreate")
        self.engine.dry_run = False
        self.assertNotEqual(self.sync().readlist_id, self.rid)
        self.assertEqual(self.sync().result, "unchanged")
        self.assertEqual([m[0] for m in self.client.mutations], ["POST", "DELETE", "POST"])

    def test_search_changes_or_fails(self):
        for second in (["b"], ApiTransportError("timeout")):
            with patch.object(self.client, "search_book_ids_by_exact_tag", side_effect=[[], second]):
                with self.assertRaises((SafetyError, ApiTransportError)):
                    self.sync()
        self.assertIn(self.rid, self.client.readlists)

    def test_foreign_or_tampered(self):
        state = self.store.load()
        state["managed_readlists"][self.tag]["ownership_proof"] = "bad"
        with self.assertRaises(SafetyError):
            self.engine.sync_tag(state, self.tag)
        self.client.readlists[self.rid]["summary"] = "foreign"
        with self.assertRaises(SafetyError):
            self.sync()
        del self.client.readlists[self.rid]
        with self.assertRaises(SafetyError):
            self.sync()
        self.assertEqual(len(self.client.mutations), 1)

    def test_collision_after_retirement(self):
        self.sync()
        self.client.create_readlist(name=self.tag, summary="manual", book_ids=["b"])
        self.client.eligible = True
        with self.assertRaises(SafetyError):
            self.sync()
        self.assertEqual(len(self.client.readlists), 1)

    def test_intent_save_failure(self):
        with patch.object(self.store, "save", side_effect=StateError("full")):
            with self.assertRaises(StateError):
                self.sync()
        self.assertIn(self.rid, self.client.readlists)
        self.assertEqual(self.sync().result, "deleted")

    def test_final_save_failure(self):
        save = self.store.save

        def interrupted(state):
            if self.tag not in state["managed_readlists"]:
                raise StateError("full")
            save(state)

        with patch.object(self.store, "save", interrupted):
            with self.assertRaises(StateError):
                self.sync()
        self.assertEqual(self.sync().result, "empty")
        self.assertEqual(len(self.client.mutations), 2)

    def test_timeout_before_delete_then_eligible(self):
        with patch.object(self.client, "delete_readlist", side_effect=ApiTransportError("lost")):
            with self.assertRaises(ApiTransportError):
                self.sync()
        self.client.eligible = True
        self.assertEqual(self.sync().result, "unchanged")
        self.assertIn(self.rid, self.client.readlists)

    def test_unknown_create_never_reposted(self):
        self.sync()
        self.client.eligible = True
        create = self.client.create_readlist

        def lost(**kwargs):
            create(**kwargs)
            raise ApiTransportError("lost")

        with patch.object(self.client, "create_readlist", lost):
            with self.assertRaises(ApiTransportError):
                self.sync()
        with self.assertRaises(SafetyError):
            self.sync()
        self.assertEqual(len(self.client.readlists), 1)

    def test_confirmed_create_recovers(self):
        self.sync()
        self.client.eligible = True
        with patch.object(self.engine, "_verify_after", side_effect=ApiTransportError("lost")):
            with self.assertRaises(ApiTransportError):
                self.sync()
        self.assertEqual(self.sync().result, "unchanged")
        self.assertEqual(len(self.client.readlists), 1)

    def test_preview_lock(self):
        path = self.store.path.with_suffix(".lock")
        with ProcessLock(path, readonly=True):
            self.assertFalse(path.exists())
        path.write_text("123")
        with ProcessLock(path, readonly=True):
            self.assertEqual(path.read_text(), "123")

    def test_public_projection(self):
        for tag in LIFECYCLE_TAGS:
            file = self.store.path.parent / "portal" / f"{tag}.json"
            for result, status in [(None, "unknown"), ("updated", "active"), ("deleted", "empty"),
                                   ("failed", "failed")]:
                row = SyncResult(tag, "0123456789ABC", 2, 0, 0, result, "private") if result else None
                publish(self.store.path, tag, row)
                data = json.loads(file.read_text())
                self.assertEqual(set(data), {"schema_version", "tag", "status", "readlist_id",
                                             "book_count", "checked_at"})
                self.assertEqual(data["status"], status)
                self.assertEqual(data["book_count"], {"active": 2, "empty": 0}.get(status))
                self.assertEqual(data["readlist_id"] is None, status != "active")
                self.assertNotIn("private", file.read_text())
                self.assertEqual(file.stat().st_mode & 0o777, 0o640)

    def test_public_replacement_failure_retains_unknown(self):
        publish(self.store.path, self.tag)
        path = self.store.path.parent / "portal" / f"{self.tag}.json"
        with patch("ktrs.atomic.os.replace", side_effect=OSError("full")):
            with self.assertRaises(StateError):
                publish(self.store.path, self.tag, SyncResult(self.tag, "0123456789ABC", 1, 1, 0, "created"))
        self.assertEqual(json.loads(path.read_text())["status"], "unknown")
        self.assertEqual(list(path.parent.iterdir()), [path])

    def test_duplicate_record_blocks_delete(self):
        state = self.store.load()
        state["managed_readlists"]["work:t"] = dict(state["managed_readlists"][self.tag], tag="work:t")
        with self.assertRaises(SafetyError):
            self.engine.sync_tag(state, self.tag)
        self.assertIn(self.rid, self.client.readlists)

    def test_old_writer_recreation_overrides_retired_marker(self):
        state = self.store.load()
        state["retired_tags"] = [self.tag]
        self.store.save(state)
        self.assertEqual(self.store.load()["retired_tags"], [])
