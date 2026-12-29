"""程序入口：python -m resume_mail"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

from .db import Database, DatabaseCorruptError
from .paths import app_data_dir, db_path, log_dir
from .secrets_store import default_secret_store

_LOCK = None  # 保持单实例锁引用，进程退出时释放


def acquire_single_instance_lock(data_dir: Path):
    """单实例锁：已有实例运行时返回 None。"""
    from PySide6.QtCore import QLockFile

    lock = QLockFile(str(Path(data_dir) / "app.lock"))
    lock.setStaleLockTime(0)  # 不按时间自动判定失效，避免误开双实例
    if not lock.tryLock(100):
        return None
    return lock


def main() -> int:
    global _LOCK
    from PySide6.QtWidgets import QApplication, QMessageBox

    data_dir = app_data_dir()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[
            logging.FileHandler(log_dir(data_dir) / "app.log", encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )
    app = QApplication(sys.argv)
    _LOCK = acquire_single_instance_lock(data_dir)
    if _LOCK is None:
        QMessageBox.warning(
            None,
            "软件已在运行",
            "Garfield to ZZZ已经打开了，不能同时运行两个。\n"
            "请切换到已打开的窗口；如果找不到，请先在任务栏或任务管理器里确认。",
        )
        return 0
    try:
        store = default_secret_store(data_dir)
    except RuntimeError as exc:
        QMessageBox.critical(None, "无法安全保存授权码", str(exc))
        return 1
    try:
        db = Database(db_path(data_dir))
    except DatabaseCorruptError as exc:
        QMessageBox.critical(None, "数据库损坏，已隔离原文件", str(exc))
        return 1
    if db.recovered_uncertain:
        QMessageBox.warning(
            None,
            "有状态不确定的邮件",
            f"上次退出时有 {db.recovered_uncertain} 封邮件正在发送，"
            "可能已经发送成功，是否送达不确定。\n"
            "软件已把它们标为「状态不确定」，不会自动重发，"
            "请不要直接放回待发送，以免对方收到两封；"
            "请到对应邮箱的「批量发邮件」页人工确认后处理。",
        )
    from .gui import MainWindow

    window = MainWindow(db, store, data_dir)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
