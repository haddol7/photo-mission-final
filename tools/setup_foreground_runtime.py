"""Install/check the optional local foreground runtime inside a WSL home venv.

Run with the existing project interpreter, for example::

    ~/.venvs/final_project/bin/python final_project/tools/setup_foreground_runtime.py --check

No system packages, Windows Python, model training, API keys or paid services are
used. --check is read-only and performs no downloads or package installation.
"""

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
import tempfile
from urllib.request import Request, urlopen
import zipfile


COMMIT = 'f706ad9c4eb7f219c00d9050e46328518ffb65d2'
SOURCE_URL = 'https://codeload.github.com/ChaoningZhang/MobileSAM/zip/' + COMMIT
SOURCE_SHA256 = 'bdcd4f3fa3b906d502439f6694a5e29b3faaf3f3a768d1c2f4633e0c7e71c4e9'
SOURCE_TREE_SHA256 = 'ce00b7ae88191994df54ce005616ab11e447026a1824a1a98f7c1588f7a898c7'
MODEL_URL = ('https://raw.githubusercontent.com/ChaoningZhang/MobileSAM/'
             + COMMIT + '/weights/mobile_sam.pt')
MODEL_SHA256 = '6dbb90523a35330fedd7f1d3dfc66f995213d81b29a5ca8108dbcdd4e37d6c2f'
CPU_INDEX = 'https://download.pytorch.org/whl/cpu'
VERSIONS = {
    'torch':'2.6.0+cpu', 'torchvision':'0.21.0+cpu', 'timm':'1.0.31',
    'einops':'0.8.2', 'mobile-sam':'1.0',
}
WORKSPACE = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME = WORKSPACE / '.local/final-3d-audit/mobile-sam'


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def source_tree_digest(directory):
    digest = hashlib.sha256()
    for path in sorted(Path(directory).rglob('*.py')):
        name = path.relative_to(directory).as_posix()
        digest.update(name.encode('utf-8') + b'\0' + path.read_bytes() + b'\0')
    return digest.hexdigest()


def enforce_environment():
    if sys.platform != 'linux':
        raise RuntimeError('Run this script with the Linux project interpreter inside WSL Ubuntu.')
    kernel = Path('/proc/sys/kernel/osrelease').read_text().lower()
    if 'microsoft' not in kernel or not os.environ.get('WSL_DISTRO_NAME', '').lower().startswith('ubuntu'):
        raise RuntimeError('The authorized execution environment is WSL Ubuntu.')
    if sys.prefix == sys.base_prefix or not Path(sys.prefix).resolve().is_relative_to(Path.home().resolve()):
        raise RuntimeError('Use the project virtualenv under the WSL home directory; system Python is refused.')
    if sys.version_info < (3, 10):
        raise RuntimeError('The foreground runtime requires Python 3.10 or newer.')


def run(arguments):
    subprocess.run(arguments, check=True)


def installer():
    uv = shutil.which('uv')
    if uv is None:
        candidate = Path.home() / '.local/bin/uv'
        if candidate.is_file():
            uv = str(candidate)
    if uv:
        return [uv, 'pip', 'install', '--python', sys.executable]
    if importlib.util.find_spec('pip') is None:
        # ensurepip runs only after the WSL/home-virtualenv guard has passed.
        run([sys.executable, '-m', 'ensurepip', '--upgrade'])
    return [sys.executable, '-m', 'pip', 'install']


def verified_download(url, destination, expected):
    if destination.is_file():
        if sha256(destination) != expected:
            raise RuntimeError(f'Existing {destination.name} failed SHA256 verification; no file was overwritten.')
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + '.download')
    try:
        request = Request(url, headers={'User-Agent':'PhotoMission-foreground-setup/1'})
        with urlopen(request, timeout=120) as response, temporary.open('wb') as stream:
            shutil.copyfileobj(response, stream, length=1024 * 1024)
        if sha256(temporary) != expected:
            raise RuntimeError(f'Downloaded {destination.name} failed SHA256 verification.')
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def extract_source(archive_path, destination):
    with zipfile.ZipFile(archive_path) as archive:
        if archive.comment.decode('ascii') != COMMIT:
            raise RuntimeError('The verified source archive has an unexpected commit marker.')
        for entry in archive.infolist():
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise RuntimeError('Symlinks are refused in the source archive.')
            output = (destination / entry.filename).resolve()
            if not output.is_relative_to(destination.resolve()):
                raise RuntimeError('Unsafe path in source archive.')
        archive.extractall(destination)
    source = destination / ('MobileSAM-' + COMMIT)
    if source_tree_digest(source / 'mobile_sam') != SOURCE_TREE_SHA256:
        raise RuntimeError('Extracted MobileSAM Python sources failed SHA256 verification.')
    return source


def check(runtime_dir):
    packages = {}
    errors = []
    for name, expected in VERSIONS.items():
        try:
            actual = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            actual = None
        packages[name] = {'expected':expected, 'installed':actual, 'valid':actual == expected}
        if actual != expected:
            errors.append(f'{name}: expected {expected}, found {actual}')
    installed_tree = None
    spec = importlib.util.find_spec('mobile_sam')
    if spec is not None and spec.origin:
        installed_tree = source_tree_digest(Path(spec.origin).parent)
    if installed_tree != SOURCE_TREE_SHA256:
        errors.append('Installed MobileSAM source tree does not match the pinned official commit.')
    model = Path(os.environ.get('PHOTO_MISSION_SEGMENT_MODEL', str(runtime_dir / 'mobile_sam.pt')))
    actual_model_hash = sha256(model) if model.is_file() else None
    if actual_model_hash != MODEL_SHA256:
        errors.append('Foreground checkpoint is missing or has an invalid SHA256.')
    if not errors:
        imported = subprocess.run([sys.executable, '-c',
            'import torch,torchvision; assert torch.version.cuda is None; print(torch.__version__, torchvision.__version__)'],
            text=True, capture_output=True)
        if imported.returncode:
            errors.append('Torch/TorchVision CPU import check failed: ' + imported.stderr[-600:])
    return {'ok':not errors, 'environment':'WSL Ubuntu home virtualenv', 'interpreter':sys.executable,
        'packages':packages, 'source_commit':COMMIT, 'source_archive_sha256':SOURCE_SHA256,
        'installed_source_tree_sha256':installed_tree, 'model_path':str(model),
        'model_sha256':actual_model_hash, 'runtime_network_calls':False, 'errors':errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Read-only offline verification; do not install or download.')
    parser.add_argument('--runtime-dir', type=Path, default=DEFAULT_RUNTIME,
        help='Model/archive directory under workspace .local or the WSL home directory.')
    args = parser.parse_args()
    try:
        enforce_environment()
        runtime = args.runtime_dir.expanduser().resolve()
        if not (runtime.is_relative_to(Path.home().resolve()) or runtime.is_relative_to((WORKSPACE/'.local').resolve())):
            raise RuntimeError('Runtime storage must remain inside WSL home or workspace .local.')
        if not args.check:
            archive = runtime / ('source-' + COMMIT + '.zip')
            verified_download(SOURCE_URL, archive, SOURCE_SHA256)
            verified_download(MODEL_URL, runtime / 'mobile_sam.pt', MODEL_SHA256)
            install = installer()
            run(install + ['--index-url', CPU_INDEX, 'torch==' + VERSIONS['torch'], 'torchvision==' + VERSIONS['torchvision']])
            run(install + ['--index-url','https://pypi.org/simple', 'timm==' + VERSIONS['timm'], 'einops==' + VERSIONS['einops']])
            with tempfile.TemporaryDirectory(prefix='photo-mission-mobilesam-') as temporary:
                source = extract_source(archive, Path(temporary))
                run(install + ['--no-deps', str(source)])
        result = check(runtime)
    except Exception as error:
        result = {'ok':False, 'errors':[str(error)]}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
