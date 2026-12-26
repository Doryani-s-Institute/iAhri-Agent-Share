"""Rebuild a Windows project exclusively from public pins and the user's own inputs."""
import argparse, hashlib, json, os, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import knowledge
from fetch import extract_zip, fetch, publish_directory
ROOT = HERE.parent
LOCAL = ROOT / '.local'
TOOLS = ROOT / 'tools'
KIT = TOOLS / 'poe-kit'
NODE = TOOLS / 'runtime/node'
PASSIVE = KIT / 'passive-solver'
KB = ROOT / 'poe-knowledge'
PY = KIT / 'servers/Scripts/python.exe'
PINS = json.loads((HERE/'pins.json').read_text(encoding='utf8'))
TREE = '80d750037f4338aa19111c6310ccdb1557bac8d1ef44748e11897e3139e17529'
APP = KIT / 'craft-planner-agent/craft-planner-agent.exe'
SKILL = ROOT / '.agents/skills/craft-planner-agent/SKILL.md'
AGENT = {APP:'329ba593233d434d714850e923b0ce474e6720b0c17b43ccd72e828c1a53bc67',
         SKILL:'02f63ab6fd810da16dea136848f2bab15af7d1bd49d3496332e792ecd01fbfae'}

def _filtered_env(*, drop_keys=(), drop_prefixes=(), updates=None):
    drop_k = {k.lower() for k in drop_keys}
    drop_p = tuple(p.lower() for p in drop_prefixes)
    env = {
        k: v for k, v in os.environ.items()
        if k.lower() not in drop_k and not k.lower().startswith(drop_p)
    }
    if updates:
        env.update(updates)
    return env

def _python_env_vars():
    return _filtered_env(
        drop_keys=('VIRTUAL_ENV', 'CONDA_PREFIX', 'CONDA_DEFAULT_ENV', 'POE2_PASSIVE_SOLVER_DIR'),
        drop_prefixes=('PYTHON', 'PIP_'),
        updates={'TEMP': str(LOCAL), 'TMP': str(LOCAL), 'PIP_CONFIG_FILE': os.devnull},
    )

def _node_env_vars(npmrc):
    return _filtered_env(
        drop_keys=('NODE_OPTIONS', 'NODE_PATH', 'NODE_AUTH_TOKEN', 'NPM_TOKEN'),
        drop_prefixes=('npm_config_',),
        updates={
            'NPM_CONFIG_USERCONFIG': str(npmrc),
            'NPM_CONFIG_GLOBALCONFIG': str(npmrc.with_name('global-npmrc')),
            'NPM_CONFIG_UPDATE_NOTIFIER': 'false',
            'NPM_CONFIG_AUDIT': 'false',
            'NPM_CONFIG_FUND': 'false',
            'NPM_CONFIG_LOGS_DIR': str(LOCAL / 'npm-logs'),
        },
    )

def _go_env_vars(*, offline, extra=None):
    updates = {
        'GOTOOLCHAIN': 'local',
        'GOWORK': 'off',
        'GOENV': 'off',
        'GOTELEMETRY': 'off',
        'GOOS': 'windows',
        'GOARCH': 'amd64',
        'GOCACHE': str(LOCAL / 'go-cache'),
        'GOTMPDIR': str(LOCAL),
        'GOPATH': str(LOCAL / 'go-path'),
        'GOMODCACHE': str(LOCAL / 'go-path/pkg/mod'),
    }
    if offline:
        updates.update({'GOPROXY': 'off', 'GOSUMDB': 'off'})
    if extra:
        updates.update(extra)
    return _filtered_env(
        drop_keys=('GOROOT', 'GOFLAGS', 'GOEXPERIMENT', 'GOTMPDIR', 'GOAMD64'),
        updates=updates,
    )

def run(*args, cwd=None, **kw):
    subprocess.run(args, cwd=ROOT if cwd is None else cwd, check=True, **kw)

def verify(path, digest):
    with path.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != digest.lower():
            raise ValueError(f'Unexpected file contents. Back up and move before reinstalling: {path}')

def asset(key):
    print('Verify', key, flush=True)
    return fetch(*PINS[key], opts.cache, offline=opts.Offline)

def copy(src, dest, digest):
    verify(src, digest)
    if dest.is_symlink():
        raise ValueError(f'Refusing symlink destination: {dest}')
    if dest.exists():
        verify(dest, digest)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as out, src.open('rb') as f:
            tmp = Path(out.name)
            shutil.copyfileobj(f, out)
        tmp.rename(dest)
    except BaseException:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        raise

def unpack(key, dest, inner=False):
    marker = LOCAL / ('installed-' + key)
    if dest.is_symlink():
        raise RuntimeError(f'Unknown or outdated installation: {dest}')
    if dest.exists():
        if not marker.exists() or marker.read_text(encoding='utf8').strip() != PINS[key][1]:
            raise RuntimeError(f'Unknown or outdated installation: {dest}')
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    if inner:
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            directory = Path(tmp) / 'extract'
            extract_zip(asset(key), directory)
            child, = directory.iterdir()
            publish_directory(child, dest)
    else:
        extract_zip(asset(key), dest)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(PINS[key][1], encoding='utf8')

def python_env(name, wheelhouse, path):
    check = path.exists()
    if opts.Offline and not check and not wheelhouse:
        raise ValueError('Missing wheelhouse for ' + name)
    args = ['check' if check else 'install', '--env', name]
    if wheelhouse and not check:
        args.extend(['--wheelhouse', Path(wheelhouse).resolve()])
    run(Path(sys.executable).resolve(), '-I', '-B', '-X', 'utf8', TOOLS/'setup/runtime.py', *args, env=_python_env_vars())

def ensure_browser(env):
    probe = [NODE/'node.exe', TOOLS/'browser.mjs', '--probe']
    result = subprocess.run(probe, cwd=ROOT, env=env, stderr=subprocess.PIPE)
    if result.returncode == 2:
        print('No browser found. Installing the pinned headless browser in this project.', flush=True)
        unpack('browser', TOOLS/'runtime/browser', True)
        run(*probe, env=env)
    elif result.returncode:
        if result.stderr:
            print(result.stderr.decode('utf8', 'replace').strip(), file=sys.stderr)
        result.check_returncode()

def node():
    LOCAL.mkdir(parents=True, exist_ok=True)
    unpack('node', NODE, True)
    cache_dir = opts.cache.resolve() / 'npm'
    with tempfile.TemporaryDirectory(dir=LOCAL) as tmp:
        npmrc = Path(tmp) / 'npmrc'
        npmrc.write_text('', encoding='utf8')
        env = _node_env_vars(npmrc)
        for target in [TOOLS/'card-renderer', TOOLS/'video-tools']:
            lock = json.loads((target/'package-lock.json').read_text(encoding='utf8'))['packages']['node_modules/playwright-core']
            mod = target/'node_modules/playwright-core/package.json'
            if not mod.exists():
                run(NODE/'node.exe', NODE/'node_modules/npm/bin/npm-cli.js', 'ci', '--no-audit', '--no-fund', '--ignore-scripts',
                    '--userconfig', str(npmrc), '--cache', cache_dir, *(['--offline'] if opts.Offline else []), cwd=target, env=env)
            if json.loads(mod.read_text(encoding='utf8'))['version'] != lock['version']:
                raise ValueError('Playwright drift')
            run(NODE/'node.exe', '-e', "require('playwright-core')", cwd=target, env=env)
        ensure_browser(env)

def passive():
    src = LOCAL / 'passive-source'
    unpack('source', src, True)
    # Never compile a modified checkout under a public pin.
    import zipfile
    with zipfile.ZipFile(asset('source')) as z:
        expected = {i.filename.split('/', 1)[1]: i for i in z.infolist() if not i.is_dir()}
        if any(f.is_symlink() for f in src.rglob('*')):
            raise ValueError('Public source inventory changed. Preserve your edits in a separate checkout.')
        if {f.relative_to(src).as_posix() for f in src.rglob('*') if f.is_file()} != set(expected):
            raise ValueError('Public source inventory changed. Preserve your edits in a separate checkout.')
        for rel, info in expected.items():
            verify(src/rel, hashlib.sha256(z.read(info)).hexdigest())
    unpack('go', LOCAL/'go', True)
    base = PASSIVE / 'resources'
    tree = Path('src/frontend/assets/tree_1_0.json')
    copy(src/tree, base/tree, TREE)
    copy(asset('passive'), base/'poe2-passive-solver_v23.html', PINS['passive'][1])
    cli = PASSIVE / 'passive-solver-cli.exe'
    env = _go_env_vars(offline=True, extra={'CGO_ENABLED': '0', 'POE2_PASSIVE_SOLVER_DIR': str(base)})
    # Rebuild against verified sources, including on a repeated sync.
    cli.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cli.parent) as tmp:
        fresh = Path(tmp) / cli.name
        run(LOCAL/'go/bin/go.exe', 'build', '-mod=readonly', '-trimpath', '-ldflags',
            f'-s -w -X main.buildVersion=v23 -X main.buildTreeSHA256={TREE} -X main.buildTreeFile={tree.name}',
            '-o', fresh, './cmd/passive-solver-cli', cwd=src/'src', env=env)
        out = json.loads(subprocess.check_output([fresh, 'info'], cwd=ROOT, env=env))
        if not out['ok'] or out['counts']['sockets'] != 60 or out['tree_drift']:
            raise RuntimeError(out)
        run(fresh, 'self-test', env=env, stdout=subprocess.DEVNULL)
        fresh.replace(cli)
    if opts.PassiveDesktop:
        desktop('passive-desktop')

def desktop(key):
    url, digest = PINS[key]
    copy(asset(key), LOCAL/'desktop'/url.split('/')[-1], digest)

def equipment():
    LOCAL.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=LOCAL) as tmp:
        p = Path(tmp) / 'public'
        extract_zip(asset('agent'), p)
        entries = list(p.iterdir())
        if not all(f.is_file() for f in entries) or {f.name for f in entries} != {f.name for f in AGENT}:
            raise ValueError('Release file list changed')
        for dest, digest in AGENT.items():
            copy(p/dest.name, dest, digest)
    if opts.EquipmentDesktop:
        desktop('agent-desktop')
    config = {'mcpServers': {'craft-planner-agent': {'command': str(APP), 'args': ['--mcp', '--no-auto-update', '--no-web-cabin']},
              'poe1-data': {'command': str(PY.with_name('poemcp.exe')), 'args': []}}}
    (LOCAL/'mcp.json').write_text(json.dumps(config, indent=2), encoding='utf8')

def main(argv=None):
    global opts
    p = argparse.ArgumentParser()
    for key in ('Offline', 'Video', 'EquipmentDesktop', 'PassiveDesktop', 'GitHubCLI', 'MyGo', 'Knowledge', 'Wiki', 'SkipStarter', 'Icons', 'PassiveOnly'):
        p.add_argument('--' + key, action='store_true')
    for key in ('Wheelhouse', 'VideoWheelhouse', 'Foundry', 'cache'):
        p.add_argument('--' + key, type=Path, required=key == 'cache')
    opts = p.parse_args(argv)
    opts.cache = opts.cache.resolve()
    for attr in ('Wheelhouse', 'VideoWheelhouse', 'Foundry'):
        value = getattr(opts, attr)
        if value is not None:
            setattr(opts, attr, value.resolve())
    if opts.cache.exists() and not opts.cache.is_dir():
        p.error(f'Cache path is not a directory: {opts.cache}')
    if opts.Wheelhouse is not None and not opts.Wheelhouse.is_dir():
        p.error(f'Wheelhouse directory not found: {opts.Wheelhouse}')
    if opts.VideoWheelhouse is not None and not opts.VideoWheelhouse.is_dir():
        p.error(f'VideoWheelhouse directory not found: {opts.VideoWheelhouse}')
    if opts.Foundry is not None and not opts.Foundry.exists():
        p.error(f'Foundry path not found: {opts.Foundry}')
    if opts.PassiveOnly and any((opts.Video, opts.EquipmentDesktop, opts.GitHubCLI, opts.MyGo, opts.Knowledge, opts.Wiki, opts.Icons, opts.Foundry)):
        p.error('Non-passive options cannot be combined with --PassiveOnly')
    if opts.Offline and (opts.Icons or opts.Knowledge or opts.Wiki or opts.MyGo):
        p.error('Online sources requested in offline mode')
    if not opts.PassiveOnly and opts.Offline:
        if not PY.parent.parent.exists() and not opts.Wheelhouse:
            p.error('Missing --Wheelhouse for offline poe environment install')
        if opts.Video and not (TOOLS/'video-tools/whisper-env').exists() and not opts.VideoWheelhouse:
            p.error('Missing --VideoWheelhouse for offline video environment install')
    LOCAL.mkdir(exist_ok=True)
    node()
    passive()
    if opts.PassiveOnly:
        return
    equipment()
    python_env('poe', opts.Wheelhouse, PY.parent.parent)
    for game in ('PoE1', 'PoE2'):
        unpack(game.lower(), KIT/'pob-bridge/engines'/game)
    unpack('ffmpeg', TOOLS/'video-tools/ffmpeg', True)
    if opts.Video:
        python_env('video', opts.VideoWheelhouse, TOOLS/'video-tools/whisper-env')
    if opts.MyGo:
        # Optional CLI is installed in the project only.
        run(LOCAL/'go/bin/go.exe', 'install', 'github.com/egoist/mygo/cmd/mygo@v1.0.0-beta.15',
            env=_go_env_vars(offline=False, extra={'GOBIN': str(LOCAL/'go-path/bin')}))
    if opts.GitHubCLI:
        unpack('gh', TOOLS/'.github-cli')
    py_env = _python_env_vars()
    def kb(script, *args):
        run(PY, '-B', '-E', '-s', '-X', 'utf8', KB/script, *args, env=py_env)
    for seed in (HERE/'seeds').rglob('*.json'):
        if not seed.is_file():
            continue
        dest = ROOT/seed.relative_to(HERE/'seeds')
        dest.parent.mkdir(exist_ok=True, parents=True)
        if not dest.exists() and not dest.is_symlink():
            shutil.copyfile(seed, dest)
    kb('sync_pob_excerpts.py')
    failed = knowledge.install(kb, opts, KB)
    for name in ('tracks', 'pending'):
        (ROOT/'music-library'/name).mkdir(exist_ok=True, parents=True)
    if not (ROOT/'music-library/audition.html').exists():
        run(PY, '-B', '-E', '-s', '-X', 'utf8', ROOT/'music-library/manage.py', 'sync', env=py_env)
    kb('build_portal.py')
    knowledge.report(KB, LOCAL, opts, failed)
    print('Ready. Merge .local/mcp.json into your own client and restart it. Run workflows/self-check.ps1 -Scope All.')
if __name__=='__main__':main()
