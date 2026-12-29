import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

from ktrs.config import Config, load_config, save_config
from ktrs.discovery import ScopedClient, check_policy, discover, identity
from ktrs.errors import ApiResponseError, ApiTransportError, ConfigError, KtrsError, SafetyError
from ktrs.komga import KomgaClient, Response
from ktrs.models import TagExclusion
from ktrs.state import empty_state
from tests.test_komga_client import book, page

EX, AUTO, DEAD, VERIFY, FUTURE, OTHER = [str(i) * 13 for i in range(6)]
CH = "no-chara-tag"
WORK = "no-work-tag"


def library(key, name):
    return dict(id=key, name=name, root="/fixture/" + key, unavailable=False)


class Discovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        p = Path(temp.name)
        self.cfg = Config("http://lab:25600", None, 5, 100, (CH, WORK, "work:a"),
                          p / "state", p / "lock", (EX, DEAD),
                          {CH: TagExclusion(frozenset({"reviewed"}), frozenset({EX}))},
                          "10_", p / "scope")
        self.rows = [library(EX, "10_old"), library(AUTO, "10_AroiAi"), library(VERIFY, "verification")]
        self.policy = dict(normal=[EX, DEAD], verification=[VERIFY], author_prefix="10_",
                           missing_explicit=[DEAD], server=self.cfg.komga_url,
                           initial={r["id"]: identity(r) for r in self.rows[:2]})
        self.cfg.scope_policy_file.write_text(json.dumps(self.policy))
        self.details = {r["id"]: r for r in self.rows}
        self.calls = []
        self.books = []
        self.client = KomgaClient(self.cfg.komga_url, "fixture", transport=self.transport)

    def transport(self, method, url, headers, body, timeout):
        path = urlsplit(url).path
        self.calls.append((method, path))
        if path == "/api/v1/libraries":
            value = self.rows
        elif path == "/api/v1/books/list":
            value = page(self.books, 0, len(self.books), int(bool(self.books)))
        elif path.startswith("/api/v1/books/"):
            value = self.books[0]
        elif path.startswith("/api/v1/libraries/"):
            value = self.details.get(path.split("/")[-1], 404)
        else:
            self.fail("unexpected mutation request")
        if isinstance(value, Exception):
            raise value
        return Response(value if type(value) is int else 200, json.dumps(value).encode(), url)

    def resolve(self, state=None):
        return discover(self.client, self.cfg, state or empty_state())

    def scoped(self):
        cfg, snapshot, missing = self.resolve()
        return ScopedClient(cfg.komga_url, "fixture", library_ids=cfg.library_ids,
                            snapshot=snapshot["libraries"], missing=missing, transport=self.transport)

    def test_opt_in_roundtrip_and_guard(self):
        path = self.cfg.state_path.parent / "config"
        save_config(path, self.cfg)
        self.assertEqual(load_config(path), self.cfg)
        for prefix in ("", " 10_", "10_ "):
            save_config(path, replace(self.cfg, author_prefix=prefix))
            with self.assertRaises(ConfigError):
                load_config(path)
        with self.assertRaises(SafetyError):
            check_policy(self.cfg, Path("/different"))
        for change in [dict(normal=[EX]), dict(verification=[AUTO]), dict(author_prefix="1"),
                       dict(missing_explicit=[OTHER]), dict(server="http://other:25600"),
                       dict(initial={}), dict(normal=[EX, EX, DEAD])]:
            self.cfg.scope_policy_file.write_text(json.dumps(self.policy | change))
            with self.assertRaises(SafetyError):
                self.resolve()

    def test_explicit_precedence_and_isolation(self):
        cfg, _, _ = self.resolve()
        self.assertEqual(cfg.library_ids, tuple(sorted([EX, DEAD, AUTO])))
        for t in (CH, WORK):
            self.assertTrue(cfg.exclude_tags[t].excludes(AUTO, ["reviewed"]))
            self.assertFalse(cfg.exclude_tags[t].excludes(AUTO, ["manual_tagged"]))
        self.assertTrue(cfg.exclude_tags[CH].excludes(EX, ["reviewed"]))
        self.assertFalse(cfg.exclude_tags[WORK].excludes(EX, ["reviewed"]))
        self.assertNotIn("work:a", cfg.exclude_tags)
        self.cfg = replace(self.cfg, exclude_tags={CH: TagExclusion(frozenset({"done"}), frozenset({EX}))})
        rule = self.resolve()[0].exclude_tags[CH]
        self.assertFalse(rule.excludes(EX, ["reviewed"]))
        self.assertFalse(rule.excludes(AUTO, ["done"]))
        self.assertTrue(rule.excludes(EX, ["done"]))
        self.assertTrue(rule.excludes(AUTO, ["reviewed"]))

    def test_literal_prefix(self):
        for name in ("110_author", "10-author", "１０_author", "10＿author", " 10_author", "10", "other"):
            self.rows.append(library(OTHER, name))
            self.assertNotIn(OTHER, self.resolve()[0].library_ids)
            self.rows.pop()

    def test_one_snapshot_and_new_then_lost(self):
        client = self.scoped()
        future = library(FUTURE, "10_future")
        self.details[FUTURE] = future
        self.rows.append(future)
        for tag in (CH, WORK):
            client.search_book_ids_by_exact_tag(tag)
        self.assertNotIn(FUTURE, client.library_ids)
        self.assertEqual(self.calls.count(("GET", "/api/v1/libraries")), 1)
        cfg, saved, _ = self.resolve()
        self.assertIn(FUTURE, cfg.library_ids)
        self.rows.pop()
        with self.assertRaisesRegex(SafetyError, "incomplete"):
            self.resolve({"library_scope": saved})
        self.details.pop(FUTURE)
        with self.assertRaisesRegex(SafetyError, "404"):
            self.resolve({"library_scope": saved})

    def test_no_implicit_shrink_on_visibility_changes(self):
        self.rows.pop(1)
        for response, message in [(self.details[AUTO], "incomplete"), (403, "denied"),
                                  (404, "deleted or hidden"), (500, "500")]:
            self.details[AUTO] = response
            with self.assertRaisesRegex(KtrsError, message):
                self.resolve()

    def test_list_failures_and_ambiguous_identity(self):
        orig = self.rows
        for value in [[], {}, 500, ApiTransportError("timeout"), [None], orig + [orig[0]],
                      orig + [library(OTHER, "10_old")], orig + [library(DEAD, "back")],
                      orig[:2] + [library(VERIFY, "10_verification")],
                      orig + [{"id": OTHER, "name": "10_bad"}]]:
            self.rows = value
            with self.assertRaises(KtrsError):
                self.resolve()

    def test_identity_drift(self):
        for change in [dict(name="10_new"), dict(name="other"), dict(root="/moved"),
                       dict(id=OTHER), dict(unavailable=True)]:
            self.details[AUTO] = self.rows[1] | change
            with self.assertRaises(SafetyError):
                self.resolve()
        self.details[AUTO] = self.rows[1]
        self.details[DEAD] = library(DEAD, "reappeared")
        with self.assertRaisesRegex(SafetyError, "reappeared"):
            self.resolve()

    def test_recheck_before_mutation(self):
        client = self.scoped()
        self.details[AUTO] = 403
        for method in ("DELETE", "POST", "PATCH"):
            with self.assertRaisesRegex(SafetyError, "denied"):
                client._request(method, "/api/v1/readlists")
        self.assertEqual({m for m, p in self.calls}, {"GET"})

    def test_no_books_from_unresolved_id(self):
        self.books = [book(OTHER, CH) | {"libraryId": DEAD}]
        with self.assertRaises(SafetyError):
            self.scoped().search_book_ids_by_exact_tag(CH)

    def test_removal_must_be_explained(self):
        client = self.scoped()
        row = dict(id=OTHER, libraryId=AUTO, deleted=False, metadata=dict(tags=[CH], tagsLock=True))
        self.books = [row]
        rule = self.resolve()[0].exclude_tags[CH]
        with self.assertRaisesRegex(SafetyError, "eligible"):
            client.verify_removals(CH, {OTHER}, rule)
        row["metadata"]["tags"].append("reviewed")
        client.verify_removals(CH, {OTHER}, rule)
        row["libraryId"] = VERIFY
        with self.assertRaises(ApiResponseError):
            client.verify_removals(CH, {OTHER}, rule)

    def test_bad_saved_snapshot(self):
        _, saved, _ = self.resolve()
        for bad in [None, {}, saved | {"policy": "other"}, saved | {"libraries": {}},
                    saved | {"libraries": {EX: None}}]:
            with self.assertRaises(SafetyError):
                self.resolve({"library_scope": bad})

    def test_cli_failure_never_writes_komga_or_advances_snapshot(self):
        from contextlib import redirect_stderr
        from io import StringIO
        from unittest.mock import patch
        from ktrs.cli import main
        from ktrs.state import StateStore
        path = self.cfg.state_path.parent / "config"
        save_config(path, self.cfg)
        _, snapshot, _ = self.resolve()
        state = empty_state() | {"library_scope": snapshot}
        store = StateStore(self.cfg.state_path)
        store.save(state)
        self.rows.pop(1)
        self.details[AUTO] = 403
        with patch.dict("os.environ", {"KTRS_KOMGA_API_KEY": "fixture"}), \
                patch("ktrs.cli.KomgaClient", return_value=self.client), redirect_stderr(StringIO()):
            self.assertEqual(main(["--config", str(path), "sync"]), 2)
            save_config(path, replace(self.cfg, author_prefix=None, scope_policy_file=None))
            self.assertEqual(main(["--config", str(path), "sync"]), 2)
        self.assertEqual(store.load(), state)
        self.assertTrue(all(m == "GET" for m, _ in self.calls))
        for tag in (CH, WORK):
            public = json.loads((path.parent / "portal" / f"{tag}.json").read_text())
            self.assertEqual(public["status"], "unknown")
            self.assertIsNone(public["readlist_id"])

    def test_policy_change_needs_reconciliation(self):
        _, saved, _ = self.resolve()
        self.cfg.scope_policy_file.write_text(json.dumps(self.policy | {"verification": [OTHER]}))
        with self.assertRaisesRegex(SafetyError, "policy changed"):
            self.resolve({"library_scope": saved})

    def test_guard_blocks_removal_and_deletion_before_intent(self):
        from ktrs.state import StateStore
        from ktrs.sync import SyncEngine
        from tests.test_lifecycle import Lab
        from tests.test_sync import FIXED_NOW
        store = StateStore(self.cfg.state_path)
        fake = Lab()
        fake.eligible = True
        engine = SyncEngine(fake, store, clock=lambda: FIXED_NOW, exclude_tags=self.cfg.exclude_tags)
        result = engine.sync_tag(empty_state(), CH)
        before = store.load()
        def block(tag, removed, rule):
            self.assertEqual(removed, {"b"})
            raise SafetyError("book unavailable")
        engine.removal_guard = block
        for ids in ([], ["different"]):
            fake.search_book_ids_by_exact_tag = lambda *a, **kw: ids
            with self.assertRaisesRegex(SafetyError, "book unavailable"):
                engine.sync_tag(store.load(), CH)
        self.assertIn(result.readlist_id, fake.readlists)
        self.assertEqual(store.load(), before)
        self.assertEqual(len(fake.mutations), 1)
