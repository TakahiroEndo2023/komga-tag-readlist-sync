import base64, json, secrets, os, zipfile, zlib, struct
from pathlib import Path
from urllib.request import Request,urlopen
os.umask(0o077)
url='http://127.0.0.1:25600'
def api(path,data=None,method=None):
 req=Request(url+'/api/'+path,None if data is None else json.dumps(data).encode(),headers,method=method)
 with urlopen(req,timeout=10) as r:return json.loads(r.read() or b'null')
headers={'Content-Type':'application/json'}
import socket
if {n for _, n in socket.if_nameindex()} != {"lo"} or os.getenv("KTRS_ISOLATED_FIXTURE") != "1":
 raise RuntimeError("use integration/verify.sh")
assert api('v1/claim')=={'isClaimed':False}
def chunk(k,v):
 return struct.pack('>I',len(v))+k+v+struct.pack('>I',zlib.crc32(k+v))
for i in range(2):
 with zipfile.ZipFile(f'lab/books/demo{i}.cbz','w') as z:
  z.writestr('1.png',b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',100,100,8,2,0,0,0))+chunk(b'IDAT',zlib.compress((b'\0'+bytes([i,255,20])*100)*100))+chunk(b'IEND',b''))
email='test@example.org'
pw=secrets.token_hex(18)
headers.update({'X-Komga-Email':email,'X-Komga-Password':pw})
api('v1/claim',{})
headers={'Content-Type':'application/json'}
headers['Authorization']='Basic '+base64.b64encode((email+':'+pw).encode()).decode()
key=api('v2/users/me/api-keys',dict(comment='lab'))
Path('lab/key').write_text(key['key'])
api('v1/libraries',dict(name='test',root='/books',scanOnStartup=False))
import time
for _ in range(60):
 books=api('v1/books')['content']
 if len(books)==2 and all(b['media']['status']=='READY' for b in books):
  break
 time.sleep(1)
else: raise RuntimeError('fixture not ready')
for i,b in enumerate(books):
 api('v1/books/'+b['id']+'/metadata',dict(tags=['no-chara-tag','no-work-tag','work:control']+(['reviewed'] if i else []),tagsLock=True),'PATCH')
time.sleep(2)
