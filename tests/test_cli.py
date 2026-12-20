from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest import mock

from ktrs.cli import main
from ktrs.config import load_config
from ktrs.errors import ApiTransportError
from ktrs.locking import ProcessLock
from ktrs.komga import KomgaClient, Response
from ktrs.models import TagExclusion
from tests.test_komga_client import book, page


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = self.root / "config.toml"
        self.api_key = self.root / "api-key"
        self.api_key.write_text("test-key\n", encoding="utf-8")
        self.config.write_text(
            f'''favorite_tags = ["work:z"]
[komga]
url = "http://komga.example:25600"
api_key_file = {json.dumps(str(self.api_key))}
timeout_seconds = 5
page_size = 10
[storage]
state_file = {json.dumps(str(self.root / "state.json"))}
lock_file = {json.dumps(str(self.root / "ktrs.lock"))}
''',
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp.cleanup()

    def invoke(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = main(["--config", str(self.config), *args])
        return code, stdout.getvalue(), stderr.getvalue()

    @mock.patch("ktrs.cli.KomgaClient")
    def test_add_list_remove(self, client_type):
        client_type.return_value.list_book_tags.return_value = ["character:a", "work:z"]
        code, out, _ = self.invoke("add", "character:a")
        self.assertEqual(code, 0)
        self.assertIn("added", out)
        code, out, _ = self.invoke("add", "character:a")
        self.assertEqual(code, 0)
        self.assertIn("unchanged", out)
        self.assertEqual(client_type.call_count, 1)
        code, out, _ = self.invoke("list")
        self.assertEqual(out.splitlines(), ["character:a", "work:z"])
        code, out, _ = self.invoke("remove", "character:a")
        self.assertEqual(code, 0)
        self.assertIn("removed", out)

    @mock.patch("ktrs.cli.KomgaClient")
    def test_add_rejects_missing_tag_with_suggestion_and_preserves_config(self, client_type):
        client_type.return_value.list_book_tags.return_value = ["work:girls'_frontline", "work:bang_dream!"]
        before = self.config.read_bytes()
        code, out, err = self.invoke("add", "work:girls'frontline")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("tag not found: work:girls'frontline", err)
        self.assertIn("Did you mean: work:girls'_frontline", err)
        self.assertIn("No changes made.", err)
        self.assertEqual(self.config.read_bytes(), before)

    @mock.patch("ktrs.cli.KomgaClient")
    def test_add_rejects_case_and_symbol_mismatches(self, client_type):
        actual = "work:tokidoki_bosotto_roshia-go_de_dereru_tonari_no_alya-san"
        client_type.return_value.list_book_tags.return_value = [actual, "work:sono_bisque_doll_wa_koi_wo_suru"]
        for invalid in (
            "work:Tokidoki_bosotto_roshia-Go_de_dereru_tonari_no_alya-San",
            "work:sono_bisque_doll_wa_ko_wo_suru",
        ):
            before = self.config.read_bytes()
            code, _, err = self.invoke("add", invalid)
            self.assertEqual(code, 2)
            self.assertIn("tag not found", err)
            self.assertEqual(self.config.read_bytes(), before)

    @mock.patch("ktrs.cli.KomgaClient")
    def test_add_api_failure_preserves_config(self, client_type):
        client_type.return_value.list_book_tags.side_effect = ApiTransportError("offline")
        before = self.config.read_bytes()
        code, _, err = self.invoke("add", "work:bang_dream!")
        self.assertEqual(code, 2)
        self.assertIn("offline", err)
        self.assertEqual(self.config.read_bytes(), before)

    @mock.patch("ktrs.cli.KomgaClient")
    def test_existing_add_is_idempotent_without_api_call(self, client_type):
        code, out, err = self.invoke("add", "work:z")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("unchanged", out)
        client_type.assert_not_called()

    @mock.patch("ktrs.cli.KomgaClient")
    def test_dry_run_passes_rule_only_to_its_favorite(self, client_type):
        config = self.config.read_text().replace(
            'favorite_tags = ["work:z"]', 'favorite_tags = ["no-chara-tag", "work:z"]',
        ).replace("[komga]", '[komga]\nlibrary_ids = ["0123456789ABC"]')
        self.config.write_text(config + """
[exclude_tags."no-chara-tag"]
tags = ["reviewed"]
library_ids = ["0123456789ABC"]
""")
        client = client_type.return_value
        client.search_book_ids_by_exact_tag.return_value = ["b1"]
        client.list_readlists.return_value = []
        code, out, err = self.invoke("sync", "--dry-run")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out.count("result: created (dry-run)"), 2)
        rule = TagExclusion(frozenset({"reviewed"}), frozenset({"0123456789ABC"}))
        self.assertEqual(client.search_book_ids_by_exact_tag.call_args_list, [
            mock.call("no-chara-tag", exclusion=rule),
            mock.call("work:z"),
        ])
        client.create_readlist.assert_not_called()
        client.update_readlist.assert_not_called()
        self.assertFalse((self.root / "state.json").exists())

    def configure_exclusion_libraries(self):
        self.config.write_text(self.config.read_text().replace(
            "[komga]", '[komga]\nlibrary_ids = ["0123456789ABC", "0123456789ABD"]',
        ))

    @mock.patch("ktrs.cli.KomgaClient")
    def test_exclusion_cli_registers_edits_lists_and_clears_without_network(self, client_type):
        self.configure_exclusion_libraries()
        add = ("exclusion", "add", "work:z")
        remove = ("exclusion", "remove", "work:z")
        tag = ("--exclude-tag", "reviewed")
        library = ("--library-id", "0123456789ABC")
        self.assertEqual(self.invoke("exclusion", "list"), (0, "no exclusions\n", ""))
        self.assertEqual(self.invoke(*add, *tag, *library), (0, "updated: work:z\n", ""))
        self.assertEqual(self.invoke(*add, *tag, *library), (0, "unchanged: work:z\n", ""))
        self.assertEqual(self.invoke(*add, "--exclude-tag", "done")[0], 0)
        self.assertEqual(self.invoke(*add, "--library-id", "0123456789ABD")[0], 0)
        self.assertEqual(self.invoke("exclusion", "list", "work:z"), (
            0, "work:z:\n  exclude-tag: done\n  exclude-tag: reviewed\n"
               "  library-id: 0123456789ABC\n  library-id: 0123456789ABD\n", "",
        ))
        self.assertEqual(self.invoke(*remove, "--exclude-tag", "done")[0], 0)
        self.assertEqual(self.invoke(*remove, "--library-id", "0123456789ABD")[0], 0)
        self.assertEqual(self.invoke(*remove, "--exclude-tag", "done"), (0, "unchanged: work:z\n", ""))
        before = self.config.read_bytes()
        for options in (tag, library):
            code, _, err = self.invoke(*remove, *options)
            self.assertEqual(code, 2)
            self.assertIn("exclusion clear", err)
            self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.invoke("exclusion", "clear", "work:z"), (0, "updated: work:z\n", ""))
        self.assertEqual(self.invoke("exclusion", "clear", "work:z"), (0, "unchanged: work:z\n", ""))
        self.assertEqual(self.invoke("exclusion", "list", "work:z"), (0, "work:z: no exclusions\n", ""))
        self.assertFalse((self.root / "state.json").exists())
        client_type.assert_not_called()

    def test_exclusion_cli_rejects_invalid_or_partial_registration(self):
        self.configure_exclusion_libraries()
        before = self.config.read_bytes()
        for favorite, options in (
            ("work:z", ()),
            ("work:z", ("--exclude-tag", "reviewed")),
            ("work:z", ("--exclude-tag", "reviewed", "--library-id", "0123456789ABE")),
            ("work:z", ("--exclude-tag", " ", "--library-id", "0123456789ABC")),
            ("work:a", ("--exclude-tag", "reviewed", "--library-id", "0123456789ABC")),
        ):
            with self.subTest(favorite=favorite, options=options):
                self.assertEqual(self.invoke("exclusion", "add", favorite, *options)[0], 2)
                self.assertEqual(self.config.read_bytes(), before)

    def test_exclusion_mutation_honors_lock(self):
        self.configure_exclusion_libraries()
        before = self.config.read_bytes()
        with ProcessLock(load_config(self.config).lock_path):
            code, _, err = self.invoke(
                "exclusion", "add", "work:z", "--exclude-tag", "reviewed", "--library-id", "0123456789ABC",
            )
        self.assertEqual(code, 2)
        self.assertIn("another KTRS process holds", err)
        self.assertEqual(self.config.read_bytes(), before)

    def test_locked_command_uses_config_saved_after_initial_read(self):
        self.configure_exclusion_libraries()
        config = self.config
        real_lock = ProcessLock

        class ChangedConfigLock(real_lock):
            def __enter__(self):
                config.write_text(config.read_text().replace(
                    'favorite_tags = ["work:z"]', 'favorite_tags = ["work:z", "work:added"]',
                ))
                return super().__enter__()

        with mock.patch("ktrs.cli.ProcessLock", ChangedConfigLock):
            code, _, _ = self.invoke(
                "exclusion", "add", "work:z", "--exclude-tag", "reviewed", "--library-id", "0123456789ABC",
            )
        self.assertEqual(code, 0)
        self.assertEqual(load_config(self.config).favorite_tags, ("work:added", "work:z"))

    def excluded_sync(self, pages, *args):
        config = self.config.read_text().replace('[komga]', '[komga]\nlibrary_ids = ["0123456789ABC"]')
        config = config.replace('["work:z"]', '["work:z", "work:zz"]')
        test_config = self.root / "excluded.toml"
        test_config.write_text(config + """
[exclude_tags."work:z"]
tags = ["done"]
library_ids = ["0123456789ABC"]
""")
        responses = iter(pages)

        def transport(method, url, headers, body, timeout):
            if method == "POST" and "/books/list?" in url:
                value = next(responses)
            else:
                self.assertEqual(method, "GET")
                self.assertIn("/readlists?", url)
                value = page([], 0, 0, 0)
            if isinstance(value, Exception):
                raise value
            return Response(200, json.dumps(value).encode(), url)

        with mock.patch.object(self, "config", test_config), mock.patch(
            "ktrs.cli.KomgaClient", partial(KomgaClient, transport=transport)
        ):
            return self.invoke("sync", *args)

    def test_excluded_warning_dry_run_and_state(self):
        rows = [book(str(i), "work:z", "done") | {"libraryId": "0123456789ABC"} for i in range(11)]
        rows[-1]["id"] = "0ABC123DE456F"
        pages = [page(rows[:10], 0, 11, 2), page(rows[10:], 1, 11, 2)]
        state = self.root / "state.json"
        for flag in (["--dry-run"], []):
            code, out, err = self.excluded_sync(pages, "--tag", "work:z", *flag)
            self.assertEqual((code, err), (0, ""))
            self.assertIn("result: skipped_all_excluded", out)
            self.assertIn("WARNING", out)
            if flag:
                self.assertIn("(dry-run)", out)
                self.assertFalse(state.exists())
        data = json.loads(state.read_text())
        self.assertEqual(data["managed_readlists"], {})
        result = data["sync_results"]["work:z"]
        self.assertEqual((result["result"], result["book_count"]), ("skipped_all_excluded", 0))
        self.assertIn("WARNING", result["detail"])

    def test_excluded_does_not_mask_next_failure(self):
        row = book("b", "work:z", "done") | {"libraryId": "0123456789ABC"}
        code, out, _ = self.excluded_sync([page([row], 0, 1, 1), ApiTransportError("offline")])
        self.assertEqual(code, 2)
        self.assertIn("skipped_all_excluded", out)
        self.assertIn("result: failed", out)
        self.assertIn("offline", out)

    def test_invalid_book_id_stops_before_exclusion_and_next_tag(self):
        for book_id in ("   ", "\x00", "../bad", "a b", "a\nb", "a\\b", ".", ".."):
            with self.subTest(book_id=book_id):
                row = book(book_id, "work:z", "done") | {"libraryId": "0123456789ABC"}
                code, out, _ = self.excluded_sync([page([row], 0, 1, 1), ApiTransportError("unexpected next tag")])
                self.assertEqual(code, 2)
                self.assertIn("result: failed", out)
                self.assertNotIn("skipped_all_excluded", out)
                self.assertNotIn("tag: work:zz", out)
                results = json.loads((self.root / "state.json").read_text())["sync_results"]
                self.assertEqual(set(results), {"work:z"})
                self.assertEqual(results["work:z"]["result"], "failed")

    def test_exclusions_never_hide_failed_validation(self):
        row = book("b", "work:z", "done") | {"libraryId": "0123456789ABC"}
        for value in (page([], 0, 0, 0), page([row], 0, 2, 1), page([row], 0, 1, 0),
                      page([row, row], 0, 2, 1), page([row | {"id": ""}], 0, 1, 1),
                      page([row | {"metadata": None}], 0, 1, 1),
                      page([row | {"libraryId": "outside"}], 0, 1, 1),
                      page([row | {"metadata": {"tags": ["done"]}}], 0, 1, 1),
                      ApiTransportError("offline")):
            with self.subTest(value=value):
                code, out, _ = self.excluded_sync([value])
                self.assertEqual(code, 2)
                self.assertIn("result: failed", out)
                self.assertNotIn("skipped_all_excluded", out)

    def test_status_without_state(self):
        code, out, _ = self.invoke("status")
        self.assertEqual(code, 0)
        self.assertIn("registered_tags: 1", out)
        self.assertIn("work:z: never", out)

    def test_unregistered_sync_tag_fails_before_network(self):
        code, _, err = self.invoke("sync", "--tag", "character:nope", "--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("tag is not registered", err)


if __name__ == "__main__":
    unittest.main()
