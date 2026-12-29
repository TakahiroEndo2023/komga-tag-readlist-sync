"""Independent Komga network namespace; only generated fixture Books."""
import io
import json
import os
import socket
import time
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from common import api, url
from ktrs.cli import main
from ktrs.discovery import identity

assert __debug__ and os.getenv("KTRS_ISOLATED_FIXTURE") == "1"
assert {n for _, n in socket.if_nameindex()} == {"lo"}
root = Path("lab").resolve()
policy = root / "scope.json"
cfg = root / "config.toml"
state = root / "state.json"
ch, work, control = "no-chara-tag", "no-work-tag", "work:control"
base, = api("v1/libraries")
assert base["name"] == "test"


def create(folder, name):
    folder_path = root / "extra" / folder
    folder_path.mkdir()
    with zipfile.ZipFile(root / "books/demo0.cbz") as src, zipfile.ZipFile(folder_path / "lab.cbz", "w") as dst:
        for n in range(2 + len(folder)):
            dst.writestr(f"{n}.png", src.read("1.png"))
    api("v1/libraries", dict(name=name, root="/extra/" + folder, scanOnStartup=False))
    lib, = [x for x in api("v1/libraries") if x["name"] == name]
    for _ in range(60):
        books = [b for b in api("v1/books")["content"] if b["libraryId"] == lib["id"]]
        if len(books) == 1 and books[0]["media"]["status"] == "READY":
            break
        time.sleep(1)
    else:
        raise AssertionError("scan did not finish")
    key = books[0]["id"]
    api(f"v1/books/{key}/metadata", dict(tags=[control, ch, work, "reviewed"], tagsLock=True), "PATCH")
    return lib, key


def sync(*flags, code=0):
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(out):
        rc = main(["--config", str(cfg), "sync", *flags])
    assert rc == code, out.getvalue()
    print(flags, rc, [s for s in out.getvalue().splitlines() if "result:" in s or "error:" in s])
    return out.getvalue()


def lists():
    return {x["name"]: x for x in api("v1/readlists")["content"]}


def books():
    return {b["id"]: b["metadata"]["tags"] for b in api("v1/books")["content"]}


def projection(tag):
    return json.loads((root / "portal" / (tag + ".json")).read_text())


auto, aid = create("a", "10_AroiAi")
other, oid = create("bb", "１０_other")
policy.write_text(json.dumps(dict(normal=[base["id"]], verification=[], missing_explicit=[],
                                  initial={r["id"]: identity(r) for r in (base, auto)},
                                  server=url, author_prefix="10_")))
cfg.write_text(f'''favorite_tags=["{ch}","{work}","{control}"]
[komga]
url="{url}"
library_ids=["{base['id']}"]
api_key_file="key"
author_prefix="10_"
scope_policy_file="{policy}"
[storage]
state_file="state.json"
lock_file="lock"
[exclude_tags."{ch}"]
tags=["reviewed"]
library_ids=["{base['id']}"]
''')
assert main(["--config", str(cfg), "check-scope", "--policy", str(policy)]) == 0
before = books()
assert sync("--dry-run").count("result: created") == 3
assert not state.exists() and not lists()
sync()
first = lists()
assert len(first[work]["bookIds"]) == 2 and len(first[ch]["bookIds"]) == 1
assert aid in first[control]["bookIds"] and oid not in first[control]["bookIds"]
assert len(first[control]["bookIds"]) == 3 and books() == before
future, fid = create("ccc", "10_future")
saved = state.read_bytes()
assert "result: updated" in sync("--tag", control, "--dry-run")
assert state.read_bytes() == saved and lists() == first
before = books()
sync()
second = lists()
assert second[ch] == first[ch] and second[work] == first[work]
assert set(second[control]["bookIds"]) == set(first[control]["bookIds"]) | {fid}
assert second[control]["id"] == first[control]["id"]
assert sync().count("result: unchanged") == 3
assert lists() == second and books() == before
for t in [ch, work]:
    row = projection(t)
    assert row["schema_version"] == 1 and row["readlist_id"] == second[t]["id"]
    assert row["status"] == "active" and row["book_count"] == len(second[t]["bookIds"])
saved = state.read_bytes()
api("v1/libraries/" + future["id"], dict(future, name="retired", root="/extra/ccc"), "PUT")
assert "renamed" in sync(code=2)
assert state.read_bytes() == saved and lists() == second and books() == before
assert projection(work)["readlist_id"] is None
api("v1/libraries/" + future["id"], method="DELETE")
# Removing the fixture library can itself alter Komga lists. Compare from post-removal.
after_external = lists()
assert "404" in sync(code=2)
assert lists() == after_external and state.read_bytes() == saved
print("PASS: prefix, non-match, future addition, both exclusions, stable IDs, preview, PP, rename, deletion")
