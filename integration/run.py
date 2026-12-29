import json, os
from pathlib import Path
from common import api, url
from ktrs.cli import main
from ktrs.komga import KomgaClient
from ktrs.errors import ApiTransportError
from unittest.mock import patch
from contextlib import redirect_stdout,redirect_stderr
import io,hashlib
if os.getenv("KTRS_ISOLATED_FIXTURE") != "1":
 raise RuntimeError("use integration/verify.sh")
root=Path('lab').resolve()
assert not os.getenv('KTRS_KOMGA_API_KEY')
assert api('v1/libraries')[0]['name']=='test'
tags=['no-chara-tag','no-work-tag']
def snapshot():
 return ([api('v1/books/'+b['id']) for b in api('v1/books')['content']],
         sorted(hashlib.sha256(p.read_bytes()).hexdigest() for p in (root/'books').glob('*.cbz')))
initial=snapshot()
lib=initial[0][0]['libraryId']
def config(rule):
 (root/'config.toml').write_text(f'''favorite_tags=["work:control","no-chara-tag","no-work-tag"]
[komga]
url="{url}"
api_key_file="key"
library_ids=["{lib}"]
[storage]
state_file="state.json"
lock_file="ktrs.lock"
'''+''.join(f'[exclude_tags."{t}"]\ntags=["{rule}"]\nlibrary_ids=["{lib}"]\n' for t in tags))
def projection(t):
 return json.loads((root/'portal'/f'{t}.json').read_text())
def run(*args,code=0):
 out=io.StringIO()
 with redirect_stdout(out),redirect_stderr(out):
  rc=main(['--config',str(root/'config.toml'),'sync',*args])
 print(args,rc,[x.strip() for x in out.getvalue().splitlines() if 'result:' in x])
 assert rc==code,out.getvalue()
 assert snapshot()==initial
 return out.getvalue()
def lists():return {l['name']:l for l in api('v1/readlists')['content']}
def files():return {f:f.stat().st_mtime_ns for f in root.rglob('*') if f.is_file()}
config('reviewed')
run()
old=lists()
assert all(projection(t)["book_count"]==1 for t in tags)
# An empty inclusion search must never trigger deletion.
cfg=root/"config.toml"
cfg.write_text(cfg.read_text().replace(lib,"0123456789ABC"))
assert "0 Books" in run("--tag",tags[0],code=2) and lists()==old
assert projection(tags[0])["status"]=="failed"
config('work:control')
pre=files()
assert run('--dry-run').count('would_delete')==2 and pre==files() and old==lists()
fn=KomgaClient.delete_readlist
def lost(self,rid):
 assert projection(tags[0])['readlist_id'] is None
 fn(self,rid)
 raise ApiTransportError('lost response')
with patch.object(KomgaClient,'delete_readlist',lost):
 assert 'lost response' in run(code=2)
assert projection(tags[0])['status']=='failed' and projection(tags[1])['status']=='unknown'
assert tags[0] not in lists()
(root/'pending.snapshot').write_bytes((root/'state.json').read_bytes())
run()
assert lists()=={'work:control':old['work:control']}
assert all(projection(t)['status']=='empty' for t in tags)
(root/'empty.snapshot').write_bytes((root/'state.json').read_bytes())
assert run().count('result: empty')==2
config('reviewed')
pre=files()
assert run('--dry-run').count('would_recreate')==2 and pre==files()
assert run().count('result: recreated')==2
new=lists()
assert new['work:control']==old['work:control']
for t in tags:
 assert old[t]['id']!=new[t]['id']==projection(t)['readlist_id']
 assert new[t]['bookIds']==old[t]['bookIds']
assert run().count('result: unchanged')==3 and lists()==new
(root/'active.snapshot').write_bytes((root/'state.json').read_bytes())
config('work:control')
a=tags[0]
api('v1/readlists/'+new[a]['id'],dict(summary='external'), 'PATCH')
assert 'mismatch' in run('--tag',a,code=2)
assert lists()[a]['summary']=='external'
api('v1/readlists/'+new[a]['id'],method='DELETE')
config('reviewed')
assert 'automatic recreation is forbidden' in run('--tag',a,code=2)
assert a not in lists()
assert lists()['work:control']==old['work:control']
print('PASS: full Book DTOs + CBZ hashes unchanged, work:control unchanged, ownership, response loss, external deletion')
b=tags[1]
config('work:control')
run('--tag',b)
assert b not in lists()
config('reviewed')
fn_create=KomgaClient.create_readlist
def lost_create(self,**kwargs):
 fn_create(self,**kwargs)
 raise ApiTransportError('lost create')
with patch.object(KomgaClient,'create_readlist',lost_create):
 assert 'lost create' in run('--tag',b,code=2)
created=lists()
assert b in created and projection(b)['readlist_id'] is None
assert 'no confirmed' in run('--tag',b,code=2)
assert lists()==created
print('PASS: lost create response blocked duplicate POST')
