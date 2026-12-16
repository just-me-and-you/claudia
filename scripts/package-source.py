"""
Clean Source Release Packager & Secret Leak Auditor for Claudia.
Creates release/Claudia-v1.0.0-source.zip containing ONLY clean open-source files
(excludes config.json, *.log, __pycache__, build/, dist/, release/, .git/).
"""
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = "v1.0.0"

EXCLUDE_DIRS = {".git", "__pycache__", "build", "dist", "release", ".venv", "venv"}
EXCLUDE_FILES = {"config.json", "debug.log", "Thumbs.db", ".DS_Store"}
EXCLUDE_PREFIXES = ("tests/preview_",)
SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{30,}"),
    re.compile(r"C:\\\\?Users\\\\?15712", re.IGNORECASE),
]


def should_include(rel_posix):
    parts = rel_posix.split("/")
    if any(p in EXCLUDE_DIRS for p in parts):
        return False
    if parts[-1] in EXCLUDE_FILES or parts[-1].endswith((".pyc", ".pyo", ".log")):
        return False
    if any(rel_posix.startswith(pref) for pref in EXCLUDE_PREFIXES):
        return False
    return True


def audit_file(abs_path, rel_posix):
    ext = os.path.splitext(rel_posix)[1].lower()
    if ext not in (".py", ".js", ".css", ".html", ".md", ".json", ".ps1", ".bat", ".yml", ".yaml", ".spec", ".txt"):
        return []
    text = open(abs_path, "r", encoding="utf-8", errors="ignore").read()
    hits = []
    for pat in SECRET_PATTERNS:
        m = pat.search(text)
        if m:
            hits.append(f"{rel_posix}: matched {pat.pattern}")
    return hits


def main():
    included = []
    leaks = []
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        for fname in sorted(files):
            abs_p = os.path.join(base, fname)
            rel_posix = os.path.relpath(abs_p, ROOT).replace("\\", "/")
            if not should_include(rel_posix):
                continue
            leaks.extend(audit_file(abs_p, rel_posix))
            included.append((abs_p, rel_posix))

    if leaks:
        print("[✗] Security audit FAILED — sensitive patterns detected:")
        for hit in leaks:
            print("   ", hit)
        sys.exit(1)

    release_dir = os.path.join(ROOT, "release")
    os.makedirs(release_dir, exist_ok=True)
    zip_path = os.path.join(release_dir, f"Claudia-{VERSION}-source.zip")

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for abs_p, rel_posix in included:
            zf.write(abs_p, f"Claudia-{VERSION}/{rel_posix}")

    size_kb = os.path.getsize(zip_path) / 1024
    print(f"[✓] Security audit passed (0 secrets / 0 personal paths)")
    print(f"[✓] Packaged {len(included)} clean files -> {zip_path} ({size_kb:.1f} KB)")


if __name__ == "__main__":
    main()
