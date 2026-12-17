"""Clean-environment bootstrapper for Algo X-Ray (Python venv + pinned deps + Vite build)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_DIR = ROOT / ".venv"
FRONTEND_DIR = ROOT / "frontend"


def venv_python() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print(f"+ {' '.join(cmd)}")
    subprocess.run(cmd, cwd=str(cwd or ROOT), check=True)


def main() -> int:
    if sys.version_info < (3, 11):
        print(f"Python 3.11+ required; found {sys.version}")
        return 1

    py = venv_python()
    if not py.is_file():
        print(f"Creating virtual environment at {VENV_DIR}...")
        run([sys.executable, "-m", "venv", str(VENV_DIR)])

    req = ROOT / "requirements.txt"
    if req.is_file():
        uv_check = subprocess.run([sys.executable, "-m", "uv", "--version"], capture_output=True)
        if uv_check.returncode == 0:
            run([sys.executable, "-m", "uv", "pip", "install", "--python", str(py), "-r", str(req)])
        else:
            run([str(py), "-m", "pip", "install", "--upgrade", "pip"])
            run([str(py), "-m", "pip", "install", "-r", str(req)])

    npm_cmd = shutil.which("npm")
    if npm_cmd and (FRONTEND_DIR / "package.json").is_file():
        lock = FRONTEND_DIR / "package-lock.json"
        if lock.is_file():
            run([npm_cmd, "ci"], cwd=FRONTEND_DIR)
        else:
            run([npm_cmd, "install"], cwd=FRONTEND_DIR)
        run([npm_cmd, "run", "build"], cwd=FRONTEND_DIR)
    else:
        print("Warning: npm not found or frontend/package.json missing; skipping frontend build.")

    print("\nBootstrap complete. Next steps:")
    if os.name == "nt":
        print(r"  .\.venv\Scripts\python.exe scripts/doctor.py --public")
        print(r"  .\.venv\Scripts\python.exe scripts/warm_history.py")
        print(r"  .\.venv\Scripts\python.exe -m pytest -q")
        print(r"  .\.venv\Scripts\python.exe scripts/start.py")
    else:
        print("  ./.venv/bin/python scripts/doctor.py --public")
        print("  ./.venv/bin/python scripts/warm_history.py")
        print("  ./.venv/bin/python -m pytest -q")
        print("  ./.venv/bin/python scripts/start.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
