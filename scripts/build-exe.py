"""
Local Windows Executable Builder (requires `pip install pyinstaller`).
Builds dist/Claudia/Claudia.exe and packages release/Claudia-v1.0.0-win-x64.zip.
"""
import os
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = "v1.0.0"


def main():
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("[!] PyInstaller is not installed. Run: pip install pyinstaller")
        print("    Or push a git tag (e.g. git tag v1.0.0 && git push origin v1.0.0)")
        print("    to let GitHub Actions automatically build & publish Claudia.exe!")
        sys.exit(1)

    subprocess.run(
        [sys.executable, "-m", "PyInstaller", os.path.join(ROOT, "Claudia.spec"), "--noconfirm", "--clean"],
        cwd=ROOT,
        check=True,
    )

    dist_dir = os.path.join(ROOT, "dist", "Claudia")
    for extra in ("README.md", "LICENSE", "config.example.json"):
        src = os.path.join(ROOT, extra)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(dist_dir, extra))

    release_dir = os.path.join(ROOT, "release")
    os.makedirs(release_dir, exist_ok=True)
    zip_path = os.path.join(release_dir, f"Claudia-{VERSION}-win-x64.zip")

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for base, _, files in os.walk(dist_dir):
            for f in files:
                abs_p = os.path.join(base, f)
                rel_p = os.path.relpath(abs_p, dist_dir)
                zf.write(abs_p, os.path.join("Claudia", rel_p))

    size_mb = os.path.getsize(zip_path) / (1024 * 1024)
    print(f"[✓] Built standalone Windows release: {zip_path} ({size_mb:.1f} MB)")


if __name__ == "__main__":
    main()
