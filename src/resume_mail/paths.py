"""应用数据目录：Windows 用 %APPDATA%，其它系统用 XDG / ~/.local/share。

可用环境变量 RESUME_MAIL_HOME 覆盖（测试与便携运行用）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_ID


def app_data_dir() -> Path:
    override = os.environ.get("RESUME_MAIL_HOME")
    if override:
        path = Path(override)
    elif sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        path = Path(base) / APP_ID
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        path = Path(base) / APP_ID
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path(data_dir: Path | None = None) -> Path:
    return (data_dir or app_data_dir()) / "data.sqlite3"


def log_dir(data_dir: Path | None = None) -> Path:
    path = (data_dir or app_data_dir()) / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def attachments_dir(slot: str, data_dir: Path | None = None) -> Path:
    path = (data_dir or app_data_dir()) / "attachments" / slot
    path.mkdir(parents=True, exist_ok=True)
    return path


def extract_work_dir(data_dir: Path | None = None) -> Path:
    path = (data_dir or app_data_dir()) / "extract"
    path.mkdir(parents=True, exist_ok=True)
    return path
