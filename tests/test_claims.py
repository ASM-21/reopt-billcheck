"""The claim guard must pass on the repo and fail when a quoted figure drifts."""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "tools" / "check_claims.py"


def run(root):
    return subprocess.run([sys.executable, "-I", str(GUARD), str(root)], capture_output=True, text=True)


def copy_repo(tmp_path):
    for name in ("README.md", "FINDINGS.md", "results"):
        src = ROOT / name
        (shutil.copytree if src.is_dir() else shutil.copy)(src, tmp_path / name)
    return tmp_path


def inject(path, old, new):
    text = path.read_text()
    changed = text.replace(old, new, 1)
    assert changed != text, f"injection did not change {path.name}: {old!r} not found"
    path.write_text(changed)


def test_guard_passes_on_repo():
    r = run(ROOT)
    assert r.returncode == 0, r.stdout + r.stderr


def test_guard_fails_on_drifted_figure(tmp_path):
    root = copy_repo(tmp_path)
    inject(root / "FINDINGS.md", "AVEC Alakanuk +$231.31", "AVEC Alakanuk +$213.31")
    r = run(root)
    assert r.returncode == 1 and "AVEC" in r.stdout


def test_guard_fails_without_disclaimer(tmp_path):
    root = copy_repo(tmp_path)
    inject(root / "README.md", "Not affiliated with, reviewed by, or endorsed by any employer.", "")
    assert run(root).returncode == 1
