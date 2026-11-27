"""Build a source-only teammate package, excluding host data and credentials."""
from pathlib import Path, PurePosixPath
from datetime import datetime
import hashlib
import json
import re
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DIRECTORIES = {'app', 'src', 'configs', 'prompts', 'tests', '.streamlit', 'data'}
FILES = {'README.md', 'TEAM_TRIAL.md', 'pyproject.toml', '.env.example', '.gitignore',
         'requirements.lock.txt', 'scripts/start.command', 'scripts/start.bat',
         'scripts/doctor.py', 'scripts/build_trial.py', 'scripts/make_classroom_demo.py', 'docs/current-status.md',
         'docs/input-format.md', 'docs/native-format-notes.md'}


def build_trial(destination=None):
    names = subprocess.check_output(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                                    cwd=ROOT).decode().split('\0')
    selected = []
    for name in sorted(set(names) - {''}):
        path = PurePosixPath(name)
        if name not in FILES and path.parts[0] not in DIRECTORIES:
            continue
        if any(part in {'.git', '.venv', '__pycache__', 'outputs', 'human_sessions'} for part in path.parts):
            continue
        if path.name.startswith('.env') and name != '.env.example':
            continue
        source = ROOT / name
        if source.is_symlink() or not source.is_file():
            continue
        if path.suffix.lower() in {'.dwg', '.ifc', '.docx', '.pptx', '.pyc'}:
            continue
        content = source.read_bytes()
        if re.search(rb'sk-[A-Za-z0-9]{20,}', content):
            raise ValueError(f'Credential-like content in {name}; package not created.')
        selected.append((name, content))
    metadata = dict(created_at=datetime.now().isoformat(timespec='seconds'),
                    source_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT).decode().strip(),
                    working_tree_modified=bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT)),
                    files=[dict(path=name, sha256=hashlib.sha256(content).hexdigest()) for name, content in selected])
    destination = Path(destination or ROOT / 'outputs/releases' / f'bim-automodel-trial-{datetime.now():%Y%m%d}.zip')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in selected:
            archive.writestr('bim-automodel-ai/' + name, content)
        archive.writestr('bim-automodel-ai/TRIAL_BUILD.json', json.dumps(metadata, ensure_ascii=False, indent=2))
    return destination


if __name__ == '__main__':
    print(build_trial())
