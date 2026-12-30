"""HWPX 편집기 exe 빌드.

    py build.py

결과: 이 폴더의 상위 폴더에 "HWPX 편집기.exe" 하나가 만들어진다.
빌드용 파이썬 환경과 중간 파일은 프로젝트 폴더를 어지럽히지 않도록
%LOCALAPPDATA%\\HWPXEditor-build 에 둔다 (지워도 다음 빌드 때 다시 만든다).
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent
OUT = SRC.parent / "HWPX 편집기.exe"
WORK = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "HWPXEditor-build"
VENV = WORK / "venv"
PY = VENV / "Scripts" / "python.exe"


def run(*cmd):
    print(">", " ".join(map(str, cmd)))
    subprocess.run(list(map(str, cmd)), check=True)


def main():
    WORK.mkdir(parents=True, exist_ok=True)
    if not PY.exists():
        run(sys.executable, "-m", "venv", VENV)
        run(PY, "-m", "pip", "install", "--upgrade", "pip")
        run(PY, "-m", "pip", "install", "lxml", "pywebview", "pyinstaller")
    if not (SRC / "app.ico").exists():
        run(PY, SRC / "make_icon.py")
    run(PY, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN", "--windowed", "--onefile",
        "--name", "HWPXEditor", "--icon", SRC / "app.ico", "--version-file", SRC / "version_info.txt",
        "--add-data", f"{SRC / 'index.html'};.", "--exclude-module", "tkinter",
        "--exclude-module", "unittest", "--exclude-module", "pydoc",
        "--distpath", WORK / "dist", "--workpath", WORK / "work", "--specpath", WORK,
        "--paths", SRC, SRC / "app.py")
    shutil.copy2(WORK / "dist" / "HWPXEditor.exe", OUT)
    shutil.rmtree(SRC / "__pycache__", ignore_errors=True)
    print(f"\n완료: {OUT}  ({OUT.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
