"""Portable source checks. Operate only on explicitly named source paths."""
from pathlib import Path
import hashlib, json, re, subprocess, sys
root=Path(__file__).resolve().parents[1]

def need(condition, message):
    if not condition: raise ValueError(message)

def check():
    entries=(root/'.gitignore').read_text(encoding='utf8').splitlines()
    need(entries[:2]==['*','!*/'],'Expect deny-by-default source rules')
    allowed=set()
    for entry in entries[2:]:
        need(entry.startswith('!/') and '..' not in entry and not re.search(r'[*?\[\]\\:]',entry),entry)
        key=entry[2:]
        f=root/key
        need(f.is_file() and f.resolve()==f and f.stat().st_nlink==1,key)
        need(f.suffix.lower() in {'.ps1','.cmd','.md','.py','.mjs','.lua','.html','.toml','.txt','.json','.srt'} or key in ('.gitattributes','.gitignore'),key)
        t=f.read_text(encoding='utf-8-sig')
        need(not re.search(r'(?i)github_pat_[\w]{20}|gh[pousr]_[a-z0-9]{25}|-----BEGIN [A-Z ]*PRIVATE KEY-----|data:[\w+/.-]+;base64,[a-z0-9+/]{64}|[a-z]:[\\/]users[\\/]|file:///[a-z]:/',t),key)
        if f.suffix=='.py':compile(t,key,'exec')
        if f.suffix=='.json':json.loads(t)
        allowed.add(key)
    need(len(allowed)==len(entries)-2,'Duplicate path')
    names={f.split('/')[2] for f in allowed if f.endswith('/SKILL.md')}
    need(names==set('pob-poe1 poe2-workbench poe-card-template poe-build-motion poe-item-card poe-league-start-guide'.split()),names)
    required='deploy/knowledge.py deploy/test_knowledge.py deploy/test_starter_wiki.py deploy/test_starter_kb.py deploy/test_starter_detail.py tools/stash_search.py tools/stash_csv.py tools/stash_pack.py AGENTS.md install.ps1 deploy/setup.py deploy/fetch.py deploy/probe_mcp.py workflows/self-check.ps1 workflows/ISSUES.md workflows/SELF-CHECK.md workflows/VIDEO-WORKFLOW.md workflows/DOCUMENT-WORKFLOW.md workflows/crafting-workflow.md workflows/crafting-document-workflow.md workflows/compare-predictions.ps1 tools/poe-kit/pob-bridge/headless_host.lua tools/poe-kit/passive-solver/render_plan.mjs tools/poe-kit/audit_guide.py tools/card-renderer/render-card.mjs tools/video-tools/irongrasp-demo.mjs tools/video-tools/templates/irongrasp.html templates/registry.json poe-knowledge/workbench.html poe-knowledge/kb/sync_base.py poe-knowledge/kb/query_engine.py poe-knowledge/portal_server.py music-library/manage.py'
    need(set(required.split())<=allowed,'Missing module '+str(set(required.split())-allowed))
    ledger=(root/'workflows/ISSUES.md').read_text(encoding='utf8')
    ids=re.findall(r'^### ([A-Z]+-[A-Z]?\d+[A-Z]?) ',ledger,re.M)
    need(len(ids)==len(set(ids))==len(re.findall('^### ',ledger,re.M))>=105,'Issue coverage')
    registry=json.loads((root/'templates/registry.json').read_text(encoding='utf-8-sig'))
    need(len(registry['templates'])==26 and len(registry['reference_samples'])==4,'Template coverage')
    pins=json.loads((root/'deploy/pins.json').read_text())
    sys.path.insert(0,str(root/'deploy'))
    from fetch import validate_url,normalize_sha256
    for k,(url,digest) in pins.items():
        validate_url(url)
        normalize_sha256(digest)
        if k.startswith('agent'):
            need(url.startswith('https://github.com/iahriZ/craft-planner/releases/download/'),k)
    import tempfile
    sys.path.insert(0,str(root/'tools/setup'))
    from package_guard import owned_files
    with tempfile.TemporaryDirectory() as tmp:
        env=Path(tmp)/'project'
        (env/'Scripts').mkdir(parents=True)
        site=env/'Lib/site-packages'
        site.mkdir(parents=True)
        lock=Path(tmp)/'empty.txt'
        lock.touch()
        owned_files(env,lock)
        for bad in [site/'external.pth',env/'Scripts/retired.exe']:
            bad.write_text('../outside')
            try:owned_files(env,lock)
            except RuntimeError:pass
            else:raise AssertionError('Missed unexpected file')
            bad.unlink()
    for test in ('deploy/test_fetch.py','workflows/test_catalog.py'):
        subprocess.run([sys.executable,'-I','-B',test],cwd=root,check=True,timeout=45)
    print(f'{len(allowed)} source files, {len(ids)} issues, {len(names)} skills, {len(pins)} downloads checked')

if __name__=='__main__':check()
