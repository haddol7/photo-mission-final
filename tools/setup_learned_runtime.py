"""Pin/install the local ALIKED + LightGlue runtime in a WSL home venv.

--install provisions an isolated runtime cache and installs only LightGlue
with --no-deps. --check is offline and read-only; it verifies the installed
official source, two checkpoints, and constructors while network is blocked.
No model training, paid API, SuperPoint weight provisioning, or model patching.

Run from the final project directory with the project interpreter::

    python tools/setup_learned_runtime.py --install
    python tools/setup_learned_runtime.py --check

The default private model directory is ~/.local/share/photo-mission/learned.
Set PHOTO_MISSION_LEARNED_HOME or --runtime-dir to use another private cache.
"""
from contextlib import ExitStack
import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from unittest.mock import patch
from urllib.request import Request, urlopen
import zipfile

sys.dont_write_bytecode = True
TOOL_DIR = Path(__file__).resolve().parent
WORKSPACE = TOOL_DIR.parent.parent
DEFAULT_RUNTIME = Path(os.environ.get('PHOTO_MISSION_LEARNED_HOME',
    str(Path.home()/'.local/share/photo-mission/learned'))).expanduser()
RUNTIME_DIR = DEFAULT_RUNTIME
LEGACY_RUNTIME = WORKSPACE/'.local/final-3d-audit/v4-runtime-setup'
EXISTING_MODELS = WORKSPACE/'.local/final-3d-audit/v4-learned-matching'
COMMIT = '5a650c444718caffc2669dc0094cde908f42dd73'
SOURCE_URL = 'https://codeload.github.com/cvg/LightGlue/zip/' + COMMIT
SOURCE_SHA256 = 'c3f6b0b5b445aeade511bf1470255404a0094fefbdae9e2c599c03c8e3830a8b'
PACKAGE_TREE_SHA256 = '8182c5cb46dd21e1e7c51cb789d77a5433c89f4d068d8b3eb4408d9fa0393771'
SOURCE_ARCHIVE = RUNTIME_DIR / ('lightglue-' + COMMIT + '.zip')
MODELS = {
    'aliked-n16.pth': {
        'existing_name': 'aliked-n16.pth',
        'sha256': '5be8704840ed662d9d8c561bf7279c222092674e7eb05fd0feab94899e9d82f2',
        'bytes': 2738091,
        'url': 'https://raw.githubusercontent.com/Shiaoming/ALIKED/main/models/aliked-n16.pth',
        'license': 'BSD-3-Clause',
    },
    'aliked_lightglue_v0-1_arxiv.pth': {
        'existing_name': 'aliked_lightglue.pth',
        'sha256': 'd975e965b105311a6143194852297dff4f02aea5cc2e10cecfed966ca0e22503',
        'bytes': 47632827,
        'url': 'https://github.com/cvg/LightGlue/releases/download/v0.1_arxiv/aliked_lightglue.pth',
        'license': 'Apache-2.0',
    },
}
FIXED_DEPENDENCIES = {'torch': '2.6.0+cpu', 'torchvision': '0.21.0+cpu', 'kornia': '0.8.2'}


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def tree_hash(directory):
    digest = hashlib.sha256()
    for path in sorted(Path(directory).rglob('*.py')):
        digest.update(path.relative_to(directory).as_posix().encode() + b'\0' + path.read_bytes() + b'\0')
    return digest.hexdigest()


def enforce_environment():
    if sys.platform != 'linux' or 'microsoft' not in Path('/proc/sys/kernel/osrelease').read_text().lower():
        raise RuntimeError('Run with the WSL Ubuntu project interpreter.')
    if not os.environ.get('WSL_DISTRO_NAME', '').lower().startswith('ubuntu'):
        raise RuntimeError('Use the configured Ubuntu WSL distribution.')
    if sys.prefix == sys.base_prefix or not Path(sys.prefix).resolve().is_relative_to(Path.home().resolve()):
        raise RuntimeError('Use a project virtualenv under WSL home; system/Windows Python is refused.')
    if not (RUNTIME_DIR.resolve().is_relative_to(Path.home().resolve())
            or RUNTIME_DIR.resolve().is_relative_to((WORKSPACE/'.local').resolve())):
        raise RuntimeError('Runtime cache must remain under WSL home or workspace .local.')
    versions = {name: importlib.metadata.version(name) for name in FIXED_DEPENDENCIES}
    if versions != FIXED_DEPENDENCIES:
        raise RuntimeError('Existing Torch/TorchVision/Kornia versions changed; this tool will not replace them: ' + str(versions))
    return versions


def verified_download(url, destination, expected_hash, expected_size=None):
    if destination.is_file():
        if file_hash(destination) != expected_hash or (expected_size is not None and destination.stat().st_size != expected_size):
            raise RuntimeError('Existing runtime file has an unexpected hash: ' + destination.name)
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + f'.{os.getpid()}.part')
    request = Request(url, headers={'User-Agent': 'photo-mission-runtime-setup/1.0'})
    with urlopen(request, timeout=60) as source, temporary.open('wb') as target:
        shutil.copyfileobj(source, target)
    if file_hash(temporary) != expected_hash or (expected_size is not None and temporary.stat().st_size != expected_size):
        temporary.unlink()
        raise RuntimeError('Downloaded runtime file failed verification: ' + destination.name)
    temporary.replace(destination)
    return True


def provision_source_archive():
    """Reuse the exact pinned ZIP before considering a network download."""
    if SOURCE_ARCHIVE.is_file():
        if file_hash(SOURCE_ARCHIVE) != SOURCE_SHA256:
            raise RuntimeError('Existing pinned source archive changed.')
        return 'verified-existing-cache'
    existing = LEGACY_RUNTIME/SOURCE_ARCHIVE.name
    if existing.is_file():
        if file_hash(existing) != SOURCE_SHA256:
            raise RuntimeError('Previously verified official source archive changed.')
        SOURCE_ARCHIVE.parent.mkdir(parents=True,exist_ok=True)
        temporary = SOURCE_ARCHIVE.with_suffix('.copy-part')
        shutil.copyfile(existing,temporary)
        if file_hash(temporary) != SOURCE_SHA256:
            temporary.unlink()
            raise RuntimeError('Pinned source archive copy failed verification.')
        temporary.replace(SOURCE_ARCHIVE)
        return 'copied-verified-existing-archive'
    verified_download(SOURCE_URL,SOURCE_ARCHIVE,SOURCE_SHA256)
    return 'downloaded-verified-official-archive'


def package_location():
    spec = importlib.util.find_spec('lightglue')
    return Path(spec.origin).resolve().parent if spec and spec.origin else None


def verify_archive():
    if not SOURCE_ARCHIVE.is_file() or file_hash(SOURCE_ARCHIVE) != SOURCE_SHA256:
        raise RuntimeError('The pinned official source archive is missing or changed.')
    with zipfile.ZipFile(SOURCE_ARCHIVE) as archive:
        if archive.comment.decode() != COMMIT:
            raise RuntimeError('Official archive commit comment does not match the pinned revision.')


def extract_source():
    verify_archive()
    destination = RUNTIME_DIR/'source'
    expected = destination/('LightGlue-'+COMMIT)
    if (expected/'lightglue').is_dir():
        if tree_hash(expected/'lightglue') != PACKAGE_TREE_SHA256:
            raise RuntimeError('Previously extracted official source was modified.')
        return expected
    destination.mkdir(exist_ok=True)
    with zipfile.ZipFile(SOURCE_ARCHIVE) as archive:
        for item in archive.infolist():
            target = (destination/item.filename).resolve()
            if not target.is_relative_to(destination.resolve()) or stat.S_ISLNK(item.external_attr>>16):
                raise RuntimeError('Unsafe archive member')
        archive.extractall(destination)
    if tree_hash(expected/'lightglue') != PACKAGE_TREE_SHA256:
        raise RuntimeError('Extracted package source fingerprint does not match the pinned official revision.')
    return expected


def provision_checkpoints():
    checkpoint_dir = RUNTIME_DIR/'torchhub/checkpoints'
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    actions = {}
    for filename, entry in MODELS.items():
        target = checkpoint_dir/filename
        if target.is_file():
            if target.stat().st_size != entry['bytes'] or file_hash(target) != entry['sha256']:
                raise RuntimeError('Checkpoint cache changed: ' + filename)
            actions[filename] = 'verified-existing-cache'
            continue
        candidates = [LEGACY_RUNTIME/'torchhub/checkpoints'/filename, EXISTING_MODELS/entry['existing_name']]
        existing = next((path for path in candidates if path.is_file()), candidates[0])
        if existing.is_file():
            if existing.stat().st_size != entry['bytes'] or file_hash(existing) != entry['sha256']:
                raise RuntimeError('Existing experimental checkpoint changed: ' + existing.name)
            temporary = target.with_suffix('.copy-part')
            shutil.copyfile(existing, temporary)
            if file_hash(temporary) != entry['sha256']:
                temporary.unlink()
                raise RuntimeError('Checkpoint cache copy failed verification')
            temporary.replace(target)
            actions[filename] = 'copied-verified-existing-checkpoint'
        else:
            verified_download(entry['url'], target, entry['sha256'], entry['bytes'])
            actions[filename] = 'downloaded-verified-official-checkpoint'
    return actions


def provision_licenses(source):
    folder = RUNTIME_DIR/'LICENSES'
    folder.mkdir(exist_ok=True)
    (folder/'LightGlue-Apache-2.0.txt').write_bytes((source/'LICENSE').read_bytes())
    header = (source/'lightglue/aliked.py').read_text().split('from typing',1)[0]
    bsd = '\n'.join(line[2:] if line.startswith('# ') else line[1:] if line.startswith('#') else line for line in header.splitlines())
    (folder/'ALIKED-BSD-3-Clause.txt').write_text(bsd+'\n')
    (RUNTIME_DIR/'open_source_notice.txt').write_text(
        'LightGlue official source, commit '+COMMIT+'\n'
        'https://github.com/cvg/LightGlue/tree/'+COMMIT+'\n'
        'LightGlue code and ALIKED-LightGlue pretrained matcher weights: Apache-2.0.\n'
        'ALIKED inference code and pretrained ALIKED detector: BSD-3-Clause, Zhao Xiaoming.\n'
        'https://github.com/Shiaoming/ALIKED\n'
        'The official package contains other unused extractor modules. This setup does not provision or instantiate SuperPoint weights.\n'
        'This tool does not alter model inference, train models, or call paid APIs.\n'
        'Full notices are retained in LICENSES and in the unmodified official installed package.\n')


def install_package(source):
    location = package_location()
    if location is not None and location.is_relative_to(Path(sys.prefix).resolve()) and tree_hash(location) == PACKAGE_TREE_SHA256:
        return 'verified-existing-installation'
    installer = shutil.which('uv')
    if installer:
        command = [installer,'pip','install','--python',sys.executable,'--no-deps',str(source)]
    elif importlib.util.find_spec('pip') is not None:
        command = [sys.executable,'-m','pip','install','--no-deps',str(source)]
    else:
        raise RuntimeError('uv or venv pip is required; system Python is not used.')
    subprocess.run(command,check=True)
    return 'installed-pinned-official-source-no-deps'


def offline_smoke():
    import torch
    import requests
    hub = RUNTIME_DIR/'torchhub'
    checkpoint_dir = hub/'checkpoints'
    before = {p.name:file_hash(p) for p in checkpoint_dir.iterdir() if p.is_file()}
    if set(before) != set(MODELS):
        raise RuntimeError('Unexpected checkpoint cache files; expected ALIKED and its matcher only.')
    attempted = []
    def deny(label):
        def blocked(*args,**kwargs):
            attempted.append(label)
            raise RuntimeError('Offline smoke attempted a network call: '+label)
        return blocked
    torch.hub.set_dir(str(hub))
    torch.set_num_threads(4)
    with ExitStack() as stack:
        for target in ('socket.create_connection','socket.socket.connect','socket.socket.connect_ex',
                       'urllib.request.urlopen','requests.sessions.Session.request',
                       'torch.hub.urlopen','torch.hub.download_url_to_file'):
            stack.enter_context(patch(target,side_effect=deny(target)))
        from lightglue import ALIKED,LightGlue
        detector = ALIKED(max_num_keypoints=512).eval().cpu()
        matcher = LightGlue(features='aliked').eval().cpu()
        states = {'detector_parameters':sum(p.numel() for p in detector.parameters()),
                  'matcher_parameters':sum(p.numel() for p in matcher.parameters()),
                  'detector_eval':not detector.training,'matcher_eval':not matcher.training,
                  'devices':sorted({str(p.device) for module in (detector,matcher) for p in module.parameters()})}
    after = {p.name:file_hash(p) for p in checkpoint_dir.iterdir() if p.is_file()}
    if before != after or attempted:
        raise RuntimeError('Offline smoke changed checkpoints or attempted network access')
    return {'ok':True,'network_calls':0,'network_attempts':attempted,'cache_unchanged':True,
            'torchhub_dir':str(hub),'official_model_loaders_unmodified':True,**states}


def check_runtime():
    versions = enforce_environment()
    verify_archive()
    location = package_location()
    if location is None or not location.is_relative_to(Path(sys.prefix).resolve()):
        raise RuntimeError('LightGlue must be installed inside the selected WSL virtualenv.')
    actual_tree = tree_hash(location)
    if actual_tree != PACKAGE_TREE_SHA256:
        raise RuntimeError('Installed LightGlue Python source does not match the official pinned source.')
    checkpoint_dir = RUNTIME_DIR/'torchhub/checkpoints'
    checkpoints = {}
    for name,entry in MODELS.items():
        path = checkpoint_dir/name
        if not path.is_file() or path.stat().st_size != entry['bytes'] or file_hash(path) != entry['sha256']:
            raise RuntimeError('Missing or changed verified checkpoint: '+name)
        checkpoints[name]={'path':str(path),'bytes':path.stat().st_size,'sha256':entry['sha256'],'license':entry['license']}
    smoke = offline_smoke()
    assert enforce_environment() == versions
    return {'ok':True,'environment':'WSL Ubuntu home virtualenv','interpreter':sys.executable,
            'protected_dependencies':versions,'lightglue_distribution_version':importlib.metadata.version('lightglue'),
            'installed_package':str(location),'source_commit':COMMIT,'source_url':SOURCE_URL,
            'source_archive_sha256':SOURCE_SHA256,'installed_python_tree_sha256':actual_tree,
            'runtime_home':str(RUNTIME_DIR),'runtime_env_name':'PHOTO_MISSION_LEARNED_HOME',
            'checkpoints':checkpoints,'offline_smoke':smoke,'paid_api_calls':0,'model_training':False,
            'superpoint_weights_provisioned':False}


def main():
    global RUNTIME_DIR, SOURCE_ARCHIVE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime-dir',type=Path,default=DEFAULT_RUNTIME,
                        help='Private cache under WSL home or workspace .local; PHOTO_MISSION_LEARNED_HOME overrides the default.')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--install',action='store_true')
    group.add_argument('--check',action='store_true')
    args = parser.parse_args()
    RUNTIME_DIR = args.runtime_dir.expanduser().resolve()
    SOURCE_ARCHIVE = RUNTIME_DIR/('lightglue-'+COMMIT+'.zip')
    try:
        before = enforce_environment()
        actions = None
        if args.install:
            archive_action = provision_source_archive()
            source = extract_source()
            cache = provision_checkpoints()
            provision_licenses(source)
            package = install_package(source)
            if enforce_environment() != before:
                raise RuntimeError('Protected dependencies changed during no-deps installation')
            actions = {'package':package,'checkpoint_cache':cache,'source_archive':archive_action}
        result = check_runtime()
        if actions is not None:result['provision_actions']=actions
    except Exception as error:
        result = {'ok':False,'errors':[str(error)]}
    print(json.dumps(result,indent=2,ensure_ascii=False))
    return 0 if result['ok'] else 1


if __name__=='__main__':
    raise SystemExit(main())
