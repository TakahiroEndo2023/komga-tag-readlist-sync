import json, os
from pathlib import Path
from urllib.request import Request,urlopen
os.umask(0o077)
url='http://127.0.0.1:25600'
def api(path,data=None,method=None):
 req=Request(url+'/api/'+path,None if data is None else json.dumps(data).encode(),headers,method=method)
 with urlopen(req,timeout=10) as r:return json.loads(r.read() or b'null')
headers={'Content-Type':'application/json'}
headers['X-API-Key']=Path('lab/key').read_text()
