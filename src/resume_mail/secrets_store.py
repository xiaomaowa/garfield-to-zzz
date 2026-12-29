"""SMTP 授权码存储：绝不明文落盘。

优先级：
1. keyring（Windows 上即 Windows 凭据管理器）；
2. keyring 不可用且在 Windows 上：DPAPI(ctypes CryptProtectData) 加密后落盘；
3. 其它情况报错并给出中文说明，不退回明文。

测试时可注入 MemorySecretStore。
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from typing import Protocol

SERVICE_NAME = "ResumeMailAssistant"


class SecretStore(Protocol):
    def get(self, slot: str, email: str) -> str | None: ...
    def set(self, slot: str, email: str, secret: str) -> None: ...
    def delete(self, slot: str, email: str) -> None: ...


def _key(slot: str, email: str) -> str:
    return f"{slot}:{email.strip().lower()}"


class MemorySecretStore:
    """内存存储，仅供测试/演示注入。"""

    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def get(self, slot: str, email: str) -> str | None:
        return self._data.get(_key(slot, email))

    def set(self, slot: str, email: str, secret: str) -> None:
        self._data[_key(slot, email)] = secret

    def delete(self, slot: str, email: str) -> None:
        self._data.pop(_key(slot, email), None)


class KeyringSecretStore:
    def __init__(self) -> None:
        import keyring  # 延迟导入，缺失时由 default_secret_store 处理

        self._keyring = keyring

    def get(self, slot: str, email: str) -> str | None:
        return self._keyring.get_password(SERVICE_NAME, _key(slot, email))

    def set(self, slot: str, email: str, secret: str) -> None:
        self._keyring.set_password(SERVICE_NAME, _key(slot, email), secret)

    def delete(self, slot: str, email: str) -> None:
        try:
            self._keyring.delete_password(SERVICE_NAME, _key(slot, email))
        except Exception:
            pass


class DpapiFileSecretStore:
    """Windows DPAPI 加密落盘（keyring 不可用时的兜底）。

    文件里只有 DPAPI 密文（base64），只有当前 Windows 用户能解密。
    """

    def __init__(self, path: Path) -> None:
        if not sys.platform.startswith("win"):
            raise RuntimeError("DPAPI 仅在 Windows 上可用。")
        self.path = Path(path)

    # --- DPAPI 封装 ---
    @staticmethod
    def _protect(plain: bytes) -> bytes:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        buf = ctypes.create_string_buffer(plain, len(plain))
        blob_in = DATA_BLOB(len(plain), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = DATA_BLOB()
        crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
        if not crypt32.CryptProtectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
        ):
            raise OSError("DPAPI 加密失败（CryptProtectData）。")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)  # type: ignore[attr-defined]

    @staticmethod
    def _unprotect(cipher: bytes) -> bytes:
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        buf = ctypes.create_string_buffer(cipher, len(cipher))
        blob_in = DATA_BLOB(len(cipher), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob_out = DATA_BLOB()
        crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
        if not crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
        ):
            raise OSError("DPAPI 解密失败（CryptUnprotectData），可能不是同一 Windows 用户。")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)  # type: ignore[attr-defined]

    def _load(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save(self, data: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def get(self, slot: str, email: str) -> str | None:
        raw = self._load().get(_key(slot, email))
        if not raw:
            return None
        return self._unprotect(base64.b64decode(raw)).decode("utf-8")

    def set(self, slot: str, email: str, secret: str) -> None:
        data = self._load()
        data[_key(slot, email)] = base64.b64encode(
            self._protect(secret.encode("utf-8"))
        ).decode("ascii")
        self._save(data)

    def delete(self, slot: str, email: str) -> None:
        data = self._load()
        data.pop(_key(slot, email), None)
        self._save(data)


def default_secret_store(data_dir: Path) -> SecretStore:
    """选择可用的加密存储；都不可用时抛中文错误，绝不退回明文。"""
    try:
        store = KeyringSecretStore()
        # 探活：某些环境 keyring 装了但没有可用后端，读写会抛错。
        probe = "__probe__"
        store._keyring.set_password(SERVICE_NAME, probe, "1")
        store._keyring.delete_password(SERVICE_NAME, probe)
        return store
    except Exception:
        pass
    if sys.platform.startswith("win"):
        return DpapiFileSecretStore(Path(data_dir) / "secrets.dpapi.json")
    raise RuntimeError(
        "找不到可用的加密凭据存储（keyring 无可用后端）。"
        "为避免授权码明文保存，软件已停止；请安装 keyring 或在 Windows 上运行。"
    )
