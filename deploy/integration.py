"""Local checks for data isolation, entry points and real nonempty tree inspection."""
import json, sqlite3, subprocess, sys, tempfile
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/'deploy'))
from setup import AGENT,verify,TREE,PASSIVE,APP,SKILL
for f,digest in AGENT.items():verify(f,digest)
verify(PASSIVE/'resources/src/frontend/assets/tree_1_0.json',TREE)
kb=root/'poe-knowledge'
for f in (root/'资料总览.html',kb/'portal-data.js',kb/'workbench.html',root/'music-library/audition.html'):
    if not f.is_file() or not f.stat().st_size:raise ValueError(f)
with sqlite3.connect((kb/'kb/poe2_trilingual.db').as_uri()+'?mode=ro',uri=True) as c:
    if c.execute('pragma quick_check').fetchone()!=('ok',):raise ValueError('Database integrity')
    for table in ['entities','entities_fts','local_mods']:
        print(table,c.execute(f'select count(*) from {table}').fetchone()[0])
    if c.execute('select count(*) from entities').fetchone()==(0,):print('NEEDS_SYNC: schema only')
bridge=root/'tools/poe-kit/pob-bridge'
sys.path.insert(0,str(bridge))
from pob_bridge import SAMPLE_XML
with tempfile.TemporaryDirectory() as tmp:
    xml=Path(tmp)/'test.xml'
    xml.write_text(SAMPLE_XML['poe2'].replace('<Spec ','<Spec nodes="12345" '),encoding='utf8')
    out=json.loads(subprocess.check_output([sys.executable,'-B','-E','-X','utf8',bridge/'pob_bridge.py','--game','poe2','--mode','inspect','--xml',xml]))
    if not out.get('ok') or not out.get('tree_version'):raise ValueError('Nonempty PoB2 inspect failed')
# Probe a private ephemeral port. Never connect to a pre-existing workspace.
import functools, http.client, threading
sys.path.insert(0,str(kb))
from portal_server import PortalHandler,PortalHTTPServer
handler=functools.partial(PortalHandler,directory=str(root))
with PortalHTTPServer(('127.0.0.1',0),handler) as server:
    th=threading.Thread(target=server.serve_forever,daemon=True)
    th.start()
    try:
        def request(route,expected=200):
            client=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=12)
            try:
                client.request('GET',route)
                resp=client.getresponse()
                if resp.status!=expected:raise RuntimeError((route,resp.status,resp.read()[:140]))
                return resp.read()
            finally:client.close()
        if Path(json.loads(request('/api/health'))['workspace'])!=root:raise RuntimeError('Workspace')
        st=json.loads(request('/api/kb/status'))
        listing=json.loads(request('/api/kb/list?type=unique&limit=1'))
        if any(st['counts'].values()):
            if not st['ok'] or not st['ready'] or not listing['ok']:raise ValueError('Atlas unavailable')
        else:
            for result in (st,listing):
                if result.get('status')!='NEEDS_SYNC' or result.get('ready') or not result.get('hint'):
                    raise ValueError('Expected explicit empty database state',result)
        request('/poe-knowledge/workbench.html')
        request('/.local/mcp.json',403)
    finally:
        server.shutdown()
        th.join()
print('Public Agent, assets, portal APIs, database schema and nonempty PoB2 tree OK')
