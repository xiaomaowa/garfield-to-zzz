import gc
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def cleanup_tmp(tmp) -> None:
    """清理临时目录：Windows 下 SQLite 文件句柄释放可能稍有延迟，重试几次。

    Linux 上删正在打开的文件不会报错，Windows 上会 WinError 32；
    测试的 tearDown 必须先关数据库再走这里，仍失败才忽略（不让清理
    问题掩盖真正的测试结果，临时目录由系统回收）。
    """
    gc.collect()
    for attempt in range(20):
        try:
            tmp.cleanup()
            return
        except PermissionError:
            gc.collect()
            time.sleep(0.1 * (attempt + 1))
    try:
        tmp.cleanup()
    except Exception:
        pass
