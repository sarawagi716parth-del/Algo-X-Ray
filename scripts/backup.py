"""Create an allowlisted, secret-scanned source backup ZIP outside the repository."""

from __future__ import annotations

import argparse
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ALLOWED_TOP_FILES = {
    ".env.example",
    ".gitignore",
    "Algo-X-Ray-Spec.md",
    "DECISIONS.md",
    "PROGRESS.md",
    "README.md",
    "README.pdf",
    "pyproject.toml",
    "requirements.txt",
    "start.cmd",
}

ALLOWED_DIRS = ("backend", "frontend", "scripts", "tests", "docs")

EXCLUDED_PARTS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "dist",
    "__pycache__",
    ".pytest_cache",
    "data_cache",
    "backups",
}

SECRET_PATTERNS = [
    re.compile(r"^DELTA_INDIA_API_KEY[ \t]*=[ \t]*\S+", re.MULTILINE),
    re.compile(r"^DELTA_INDIA_API_SECRET[ \t]*=[ \t]*\S+", re.MULTILINE),
    re.compile(r"^DELTA_TESTNET_API_KEY[ \t]*=[ \t]*\S+", re.MULTILINE),
    re.compile(r"^DELTA_TESTNET_API_SECRET[ \t]*=[ \t]*\S+", re.MULTILINE),
    re.compile(r"^XRAY_SESSION_SECRET[ \t]*=[ \t]*\S+", re.MULTILINE),
]


def should_include(rel_path: Path) -> bool:
    parts = set(rel_path.parts)
    if parts & EXCLUDED_PARTS:
        return False
    name = rel_path.name
    if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
        return False
    if name.endswith((".sqlite", ".sqlite3", ".db", ".log", ".pyc", ".zip")):
        return False
    if len(rel_path.parts) == 1:
        return name in ALLOWED_TOP_FILES
    return rel_path.parts[0] in ALLOWED_DIRS


def scan_bytes_for_secrets(rel_str: str, data: bytes) -> list[str]:
    findings: list[str] = []
    if rel_str.endswith((".pdf", ".png", ".ico", ".woff2")):
        return findings
    text = data.decode("utf-8", errors="ignore")
    for pat in SECRET_PATTERNS:
        if pat.search(text):
            findings.append(f"Secret-like assignment matched {pat.pattern} in {rel_str}")
    return findings


def create_backup(output_dir: Path | None = None) -> Path:
    default_out = ROOT.parent / "Algo-X-Ray-backups"
    target_dir = output_dir or default_out
    if ROOT in target_dir.parents or target_dir == ROOT:
        raise ValueError(f"Backup directory must be outside repository: {target_dir}")
    target_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    zip_path = target_dir / f"algo-x-ray-source-{stamp}.zip"

    included: list[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(ROOT.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(ROOT)
            if not should_include(rel):
                continue
            rel_posix = rel.as_posix()
            zf.write(p, arcname=rel_posix)
            included.append(rel_posix)

    # Reopen, verify manifest, check README.md, and scan for secrets
    secret_hits: list[str] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
        if "README.md" not in names:
            raise RuntimeError("Backup verification failed: README.md missing from archive")
        for forbidden in (".env", ".git/config"):
            if forbidden in names:
                raise RuntimeError(f"Backup verification failed: forbidden file {forbidden} present")
        for name in names:
            secret_hits.extend(scan_bytes_for_secrets(name, zf.read(name)))

    if secret_hits:
        zip_path.unlink(missing_ok=True)
        raise RuntimeError("Backup aborted due to secret scan hits:\n" + "\n".join(secret_hits))

    print(f"Backup created and verified: {zip_path}")
    print(f"Files archived: {len(included)}")
    print("Rewarm data after unzip with:")
    print(r"  py -3.11 scripts/bootstrap.py")
    print(r"  .\.venv\Scripts\python.exe scripts/warm_history.py")
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Create allowlisted source backup ZIP outside repository")
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    create_backup(args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
