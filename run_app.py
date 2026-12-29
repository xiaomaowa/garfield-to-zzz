"""免安装/开发运行入口：python run_app.py（PyInstaller 也以此为入口）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from resume_mail.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main())
