"""SQLite 本地数据库：双邮箱工作区完全隔离。

状态约定（recipients.status）：
- pending           待发送
- sending           发送中（程序异常退出后启动时转为 uncertain）
- sent              已发送（绝不重复发）
- failed_permanent  永久失败（地址不存在等，不再重试）
- failed_transient  临时失败（可人工放回待发送补发）
- uncertain         状态不确定（发送中途程序退出，不自动重发，人工处理）
- duplicate         重复（本邮箱已存在/文件内重复/旧表标记重复）
- conflict          冲突（另一个邮箱已有此邮箱，不进入待发送）
- invalid           无效（邮箱格式错误等）
- blocked           勿扰名单，永不发送
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

SLOTS = ("A", "B")


def display_name(email: str) -> str:
    """邮箱显示名：取 @ 前面的部分，如 123@gmail.com 显示为 123。

    无 @ 时原样返回（去掉首尾空格）；完整地址由调用方放 tooltip，
    发送确认、发件人预览等需核对准确地址的场合仍用完整地址。
    """
    email = (email or "").strip()
    if "@" in email:
        return email.split("@", 1)[0] or email
    return email

SCHEMA_VERSION = 3
DEFAULT_DAILY_LIMIT = 300
MAX_DAILY_LIMIT = 500
AUTO_BACKUP_KEEP = 7


class DatabaseCorruptError(RuntimeError):
    """数据库损坏：原文件已隔离，绝不自动建空库冒充。"""


STATUS_LABELS = {
    "pending": "待发送",
    "sending": "发送中",
    "sent": "已发送",
    "failed_permanent": "永久失败",
    "failed_transient": "临时失败",
    "uncertain": "状态不确定（可能已发送）",
    "duplicate": "重复",
    "conflict": "跨邮箱冲突",
    "invalid": "无效",
    "blocked": "勿扰",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    slot TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    smtp_host TEXT NOT NULL,
    smtp_port INTEGER NOT NULL,
    use_ssl INTEGER NOT NULL DEFAULT 1,
    configured_at TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS templates (
    slot TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    body_text TEXT NOT NULL DEFAULT '',
    body_html TEXT NOT NULL DEFAULT '',
    design_json TEXT NOT NULL DEFAULT '',
    attachment_path TEXT NOT NULL DEFAULT '',
    attachment_name TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(slot, workspace_id)
);
CREATE TABLE IF NOT EXISTS template_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slot TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL,
    body_text TEXT NOT NULL,
    body_html TEXT NOT NULL,
    design_json TEXT NOT NULL DEFAULT '',
    attachment_path TEXT NOT NULL,
    attachment_name TEXT NOT NULL,
    version INTEGER NOT NULL,
    saved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recipients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slot TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL,
    email_norm TEXT NOT NULL,
    phone TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    source TEXT NOT NULL DEFAULT '',
    fail_kind TEXT NOT NULL DEFAULT '',
    fail_reason TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_attempt_at TEXT NOT NULL DEFAULT '',
    sent_at TEXT NOT NULL DEFAULT '',
    batch_id INTEGER,
    message_id TEXT NOT NULL DEFAULT '',
    manual_action TEXT NOT NULL DEFAULT '',
    manual_action_at TEXT NOT NULL DEFAULT '',
    manual_prev_status TEXT NOT NULL DEFAULT '',
    import_batch TEXT NOT NULL DEFAULT '',
    extra_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(slot, workspace_id, email_norm)
);
CREATE INDEX IF NOT EXISTS idx_recipients_slot_status ON recipients(slot, status);
CREATE INDEX IF NOT EXISTS idx_recipients_email_norm ON recipients(email_norm);
CREATE TABLE IF NOT EXISTS send_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slot TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT '',
    planned INTEGER NOT NULL DEFAULT 0,
    attempted INTEGER NOT NULL DEFAULT 0,
    succeeded INTEGER NOT NULL DEFAULT 0,
    failed INTEGER NOT NULL DEFAULT 0,
    template_subject TEXT NOT NULL DEFAULT '',
    template_body_text TEXT NOT NULL DEFAULT '',
    template_body_html TEXT NOT NULL DEFAULT '',
    attachment_path TEXT NOT NULL DEFAULT '',
    attachment_name TEXT NOT NULL DEFAULT '',
    template_version INTEGER NOT NULL DEFAULT 0,
    recipient_ids TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'running'
);
CREATE TABLE IF NOT EXISTS send_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER,
    recipient_id INTEGER NOT NULL,
    slot TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'sending',
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_send_attempts_recipient ON send_attempts(recipient_id);
CREATE TABLE IF NOT EXISTS extract_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slot TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT '',
    zip_name TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT '',
    total INTEGER NOT NULL DEFAULT 0,
    included INTEGER NOT NULL DEFAULT 0,
    duplicate INTEGER NOT NULL DEFAULT 0,
    review INTEGER NOT NULL DEFAULT 0,
    excluded INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS saved_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    body_text TEXT NOT NULL DEFAULT '',
    body_html TEXT NOT NULL DEFAULT '',
    design_json TEXT NOT NULL DEFAULT '',
    attachment_path TEXT NOT NULL DEFAULT '',
    attachment_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS do_not_contact (
    email_norm TEXT PRIMARY KEY,
    added_at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

DEFAULT_SUBJECT = "{name}您好"
DEFAULT_BODY = "{name}您好：\n\n"


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalize_email(value: object) -> str:
    return str(value or "").strip().lower()


@dataclass
class Account:
    slot: str
    email: str
    smtp_host: str
    smtp_port: int
    use_ssl: bool
    configured_at: str = ""
    workspace_id: str = ""


@dataclass
class Template:
    slot: str
    subject: str = DEFAULT_SUBJECT
    body_text: str = DEFAULT_BODY
    body_html: str = ""
    design_json: str = ""
    attachment_path: str = ""
    attachment_name: str = ""
    version: int = 1
    updated_at: str = ""


class Database:
    """线程安全封装：发送线程与 GUI 线程共用一个连接（加锁串行化）。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        existed = self.path.exists() and self.path.stat().st_size > 0
        self._conn = None  # type: ignore[assignment]
        try:
            self._conn = self._open_connection()
            with self._lock:
                if existed:
                    self._integrity_check_locked()
                self._init_schema_locked()
                # 上次异常退出时卡在 sending 的记录：转为 uncertain，不自动重发。
                self.recovered_uncertain = self._recover_sending_locked()
        except DatabaseCorruptError:
            raise
        except sqlite3.DatabaseError as exc:
            # 打开/建表阶段发现损坏同样隔离，绝不自动建空库。
            isolated = self._isolate_corrupt_files()
            raise DatabaseCorruptError(
                "数据库文件已损坏，无法打开。原文件已隔离保存为："
                f"{isolated}。请从「设置」页恢复最近的自动备份"
                f"（数据目录 Backup 子文件夹），或联系维护者。详情：{exc}"
            ) from exc

    def _open_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), check_same_thread=False)
        try:
            conn.row_factory = sqlite3.Row
            # 损坏的库会在这里抛 DatabaseError；必须先关连接再抛出，
            # 否则 Windows 下文件被占用，后面的隔离改名会 WinError 32。
            conn.execute("PRAGMA journal_mode=WAL").close()
            conn.execute("PRAGMA synchronous=FULL").close()
            conn.execute("PRAGMA foreign_keys=ON").close()
            conn.execute("PRAGMA busy_timeout=5000").close()
        except Exception:
            conn.close()
            raise
        return conn

    def _integrity_check_locked(self) -> None:
        try:
            rows = self._conn.execute("PRAGMA integrity_check").fetchall()
        except sqlite3.DatabaseError as exc:
            isolated = self._isolate_corrupt_files()
            raise DatabaseCorruptError(
                "数据库完整性检查失败，文件可能已损坏。原文件已隔离保存为："
                f"{isolated}。请恢复最近的自动备份（数据目录 Backup 子文件夹），"
                f"不要删除隔离文件。详情：{exc}"
            ) from exc
        results = [str(row[0]) for row in rows]
        if results != ["ok"]:
            isolated = self._isolate_corrupt_files()
            raise DatabaseCorruptError(
                "数据库完整性检查未通过：" + "；".join(results[:5])
                + f"。原文件已隔离保存为：{isolated}。"
                "请恢复最近的自动备份（数据目录 Backup 子文件夹），不要删除隔离文件。"
            )

    def _isolate_corrupt_files(self) -> Path:
        try:
            self._close_locked()
        except Exception:
            pass
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        isolated = self.path.with_name(
            f"{self.path.stem}.corrupt-{stamp}{self.path.suffix}"
        )
        counter = 1
        while isolated.exists():
            counter += 1
            isolated = self.path.with_name(
                f"{self.path.stem}.corrupt-{stamp}-{counter}{self.path.suffix}"
            )
        # Windows 下句柄释放可能稍有延迟，改名失败时短暂重试。
        import gc
        import time

        gc.collect()
        for attempt in range(20):
            try:
                if self.path.exists():
                    self.path.rename(isolated)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                gc.collect()
                time.sleep(0.1)
        for suffix in ("-wal", "-shm"):
            side = Path(str(self.path) + suffix)
            if side.exists():
                try:
                    side.rename(Path(str(isolated) + suffix))
                except PermissionError:
                    pass
        return isolated

    def _init_schema_locked(self) -> None:
        self._conn.executescript(SCHEMA)
        self._migrate_locked()
        self._conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        self._conn.commit()

    def _migrate_locked(self) -> None:
        """旧库升级：补新列，保留全部历史数据。

        每次打开都逐列检查、幂等补列，绝不以 user_version 门控跳过：
        v1.2.0 曾因 additions 中 send_batches 键重复，旧库缺 workspace_id
        却已写入 user_version=3，覆盖安装新版后必须能自愈。
        """
        additions = {
            "accounts": {"workspace_id": "TEXT NOT NULL DEFAULT ''"},
            "templates": {"workspace_id": "TEXT NOT NULL DEFAULT ''", "design_json": "TEXT NOT NULL DEFAULT ''"},
            "template_history": {"workspace_id": "TEXT NOT NULL DEFAULT ''", "design_json": "TEXT NOT NULL DEFAULT ''"},
            "send_attempts": {"workspace_id": "TEXT NOT NULL DEFAULT ''"},
            "extract_batches": {"workspace_id": "TEXT NOT NULL DEFAULT ''"},
            "recipients": {
                "workspace_id": "TEXT NOT NULL DEFAULT ''",
                "message_id": "TEXT NOT NULL DEFAULT ''",
                "manual_action": "TEXT NOT NULL DEFAULT ''",
                "manual_action_at": "TEXT NOT NULL DEFAULT ''",
                "manual_prev_status": "TEXT NOT NULL DEFAULT ''",
                "import_batch": "TEXT NOT NULL DEFAULT ''",
                "extra_json": "TEXT NOT NULL DEFAULT '{}'",
            },
            "send_batches": {
                "workspace_id": "TEXT NOT NULL DEFAULT ''",
                "template_body_text": "TEXT NOT NULL DEFAULT ''",
                "template_body_html": "TEXT NOT NULL DEFAULT ''",
                "attachment_path": "TEXT NOT NULL DEFAULT ''",
                "attachment_name": "TEXT NOT NULL DEFAULT ''",
                "template_version": "INTEGER NOT NULL DEFAULT 0",
                "recipient_ids": "TEXT NOT NULL DEFAULT '[]'",
            },
        }
        for table, columns in additions.items():
            existing = {
                row[1] for row in self._conn.execute(f"PRAGMA table_info({table})")
            }
            for column, definition in columns.items():
                if column not in existing:
                    self._conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
                    )
        self._rebuild_workspace_tables_locked()

    def _rebuild_workspace_tables_locked(self) -> None:
        """v3：模板主键与收件人唯一键纳入 workspace_id，旧数据 workspace='' 保留可见。"""
        def table_sql(name: str) -> str:
            row = self._conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)
            ).fetchone()
            return row[0] if row else ""

        if "PRIMARY KEY(slot, workspace_id)" not in table_sql("templates"):
            self._conn.executescript(
                """
                CREATE TABLE templates_v3 (
                    slot TEXT NOT NULL, workspace_id TEXT NOT NULL DEFAULT '',
                    subject TEXT NOT NULL DEFAULT '', body_text TEXT NOT NULL DEFAULT '',
                    body_html TEXT NOT NULL DEFAULT '', design_json TEXT NOT NULL DEFAULT '', attachment_path TEXT NOT NULL DEFAULT '',
                    attachment_name TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL DEFAULT '', PRIMARY KEY(slot, workspace_id));
                INSERT OR IGNORE INTO templates_v3 SELECT slot, workspace_id, subject, body_text,
                    body_html, design_json, attachment_path, attachment_name, version, updated_at FROM templates;
                DROP TABLE templates;
                ALTER TABLE templates_v3 RENAME TO templates;
                """
            )
        if "UNIQUE(slot, workspace_id, email_norm)" not in table_sql("recipients"):
            cols = [r[1] for r in self._conn.execute("PRAGMA table_info(recipients)")]
            col_list = ", ".join(cols)
            self._conn.executescript(
                f"""
                CREATE TABLE recipients_v3 (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, slot TEXT NOT NULL,
                    workspace_id TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
                    email TEXT NOT NULL, email_norm TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending', source TEXT NOT NULL DEFAULT '',
                    fail_kind TEXT NOT NULL DEFAULT '', fail_reason TEXT NOT NULL DEFAULT '',
                    attempts INTEGER NOT NULL DEFAULT 0, last_attempt_at TEXT NOT NULL DEFAULT '',
                    sent_at TEXT NOT NULL DEFAULT '', batch_id INTEGER,
                    message_id TEXT NOT NULL DEFAULT '', manual_action TEXT NOT NULL DEFAULT '',
                    manual_action_at TEXT NOT NULL DEFAULT '', manual_prev_status TEXT NOT NULL DEFAULT '',
                    import_batch TEXT NOT NULL DEFAULT '', extra_json TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    UNIQUE(slot, workspace_id, email_norm));
                INSERT OR IGNORE INTO recipients_v3 ({col_list}) SELECT {col_list} FROM recipients;
                DROP TABLE recipients;
                ALTER TABLE recipients_v3 RENAME TO recipients;
                CREATE INDEX IF NOT EXISTS idx_recipients_slot_status ON recipients(slot, status);
                CREATE INDEX IF NOT EXISTS idx_recipients_email_norm ON recipients(email_norm);
                """
            )

    # ---------- 基础 ----------
    def close(self) -> None:
        """关闭连接并释放文件句柄（Windows 下不关干净会锁住 .sqlite3 文件）。

        可重复调用。先把 WAL 合并回主库再关，避免 -wal/-shm 残留占用。
        """
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        conn = self._conn
        if conn is None:
            return
        self._conn = None  # type: ignore[assignment]
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").close()
        except Exception:
            pass
        conn.close()

    def _recover_sending_locked(self) -> int:
        cur = self._conn.execute(
            "UPDATE recipients SET status='uncertain', "
            "fail_reason='发送中途程序退出，是否送达不确定，请人工确认', updated_at=? "
            "WHERE status='sending'",
            (now_text(),),
        )
        self._conn.commit()
        return cur.rowcount

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            # 关闭游标释放语句句柄（lastrowid/rowcount 关闭后仍可读）；
            # Windows 下未关的游标可能让数据库文件在连接关闭后仍被占用。
            cur.close()
            return cur

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            cur = self._conn.execute(sql, params)
            try:
                return cur.fetchall()
            finally:
                cur.close()

    def query_one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    # ---------- 账号 ----------
    def get_account(self, slot: str) -> Account | None:
        row = self.query_one("SELECT * FROM accounts WHERE slot=?", (slot,))
        if not row:
            return None
        return Account(
            slot=row["slot"],
            email=row["email"],
            smtp_host=row["smtp_host"],
            smtp_port=int(row["smtp_port"]),
            use_ssl=bool(row["use_ssl"]),
            configured_at=row["configured_at"],
            workspace_id=row["workspace_id"] if "workspace_id" in row.keys() else "",
        )

    def workspace_id(self, slot: str) -> str:
        account = self.get_account(slot)
        return account.workspace_id if account else ""

    def configured_slots(self) -> list[str]:
        return [slot for slot in SLOTS if self.get_account(slot)]

    def any_account_configured(self) -> bool:
        return bool(self.configured_slots())

    def free_slot(self) -> str | None:
        for slot in SLOTS:
            if not self.get_account(slot):
                return slot
        return None

    def setting_key(self, slot: str, name: str) -> str:
        ws = self.workspace_id(slot)
        return f"{name}_{slot}_{ws}" if ws else f"{name}_{slot}"

    def save_account(self, account: Account) -> bool:
        """保存账号。换成不同邮箱时生成新工作区，旧数据隔离保留不显示。

        返回 True 表示发生了替换（新工作区）。
        """
        existing = self.get_account(account.slot)
        replaced = bool(
            existing and normalize_email(existing.email) != normalize_email(account.email)
        )
        workspace = uuid.uuid4().hex if replaced else (existing.workspace_id if existing else "")
        self.execute(
            "INSERT INTO accounts(slot,email,smtp_host,smtp_port,use_ssl,configured_at,workspace_id) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(slot) DO UPDATE SET "
            "email=excluded.email, smtp_host=excluded.smtp_host, "
            "smtp_port=excluded.smtp_port, use_ssl=excluded.use_ssl, "
            "configured_at=excluded.configured_at, workspace_id=excluded.workspace_id",
            (
                account.slot,
                account.email.strip(),
                account.smtp_host.strip(),
                int(account.smtp_port),
                1 if account.use_ssl else 0,
                now_text(),
                workspace,
            ),
        )
        return replaced

    def both_accounts_configured(self) -> bool:
        return all(self.get_account(slot) for slot in SLOTS)

    # ---------- 模板 ----------
    def get_template(self, slot: str) -> Template:
        ws = self.workspace_id(slot)
        row = self.query_one(
            "SELECT * FROM templates WHERE slot=? AND workspace_id=?", (slot, ws)
        )
        if not row:
            tpl = Template(slot=slot)
            self.execute(
                "INSERT OR IGNORE INTO templates(slot,workspace_id,subject,body_text,body_html,"
                "attachment_path,attachment_name,version,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (slot, ws, tpl.subject, tpl.body_text, "", "", "", 1, now_text()),
            )
            return tpl
        return Template(
            slot=slot,
            subject=row["subject"],
            body_text=row["body_text"],
            body_html=row["body_html"],
            design_json=row["design_json"] if "design_json" in row.keys() else "",
            attachment_path=row["attachment_path"],
            attachment_name=row["attachment_name"],
            version=int(row["version"]),
            updated_at=row["updated_at"],
        )

    def save_template(self, tpl: Template) -> Template:
        """保存新版本；旧版本进历史表，可回退。"""
        old = self.get_template(tpl.slot)
        with self._lock:
            ws = self.workspace_id(tpl.slot)
            self._conn.execute(
                "INSERT INTO template_history(slot,workspace_id,subject,body_text,body_html,design_json,"
                "attachment_path,attachment_name,version,saved_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    old.slot, ws, old.subject, old.body_text, old.body_html, old.design_json,
                    old.attachment_path, old.attachment_name, old.version, now_text(),
                ),
            )
            new_version = old.version + 1
            self._conn.execute(
                "INSERT INTO templates(slot,workspace_id,subject,body_text,body_html,design_json,attachment_path,"
                "attachment_name,version,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(slot,workspace_id) DO UPDATE SET subject=excluded.subject, "
                "body_text=excluded.body_text, body_html=excluded.body_html, design_json=excluded.design_json, "
                "attachment_path=excluded.attachment_path, "
                "attachment_name=excluded.attachment_name, version=excluded.version, "
                "updated_at=excluded.updated_at",
                (
                    tpl.slot, ws, tpl.subject, tpl.body_text, tpl.body_html, tpl.design_json,
                    tpl.attachment_path, tpl.attachment_name, new_version, now_text(),
                ),
            )
            self._conn.commit()
        return self.get_template(tpl.slot)

    def has_template_history(self, slot: str) -> bool:
        """是否有可恢复的上一保存版本。"""
        row = self.query_one(
            "SELECT id FROM template_history WHERE slot=? AND workspace_id=? "
            "ORDER BY id DESC LIMIT 1",
            (slot, self.workspace_id(slot)),
        )
        return row is not None

    def rollback_template(self, slot: str) -> Template | None:
        """回退到上一版本（当前版本同样进历史，可再回退回来）。"""
        row = self.query_one(
            "SELECT * FROM template_history WHERE slot=? AND workspace_id=? "
            "ORDER BY id DESC LIMIT 1",
            (slot, self.workspace_id(slot)),
        )
        if not row:
            return None
        prev = Template(
            slot=slot,
            subject=row["subject"],
            body_text=row["body_text"],
            body_html=row["body_html"],
            design_json=row["design_json"] if "design_json" in row.keys() else "",
            attachment_path=row["attachment_path"],
            attachment_name=row["attachment_name"],
        )
        return self.save_template(prev)

    # ---------- 我的模板（全局共享，两个邮箱都能用） ----------
    def save_my_template(self, name: str, tpl: Template) -> int:
        cur = self.execute(
            "INSERT INTO saved_templates(name,subject,body_text,body_html,"
            "design_json,attachment_path,attachment_name,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (name.strip() or "未命名模板", tpl.subject, tpl.body_text,
             tpl.body_html, tpl.design_json, tpl.attachment_path,
             tpl.attachment_name, now_text(), now_text()))
        return int(cur.lastrowid)

    def list_my_templates(self) -> list[sqlite3.Row]:
        return self.query(
            "SELECT * FROM saved_templates ORDER BY id DESC")

    def get_my_template(self, template_id: int) -> sqlite3.Row | None:
        return self.query_one(
            "SELECT * FROM saved_templates WHERE id=?", (int(template_id),))

    def rename_my_template(self, template_id: int, name: str) -> None:
        self.execute(
            "UPDATE saved_templates SET name=?, updated_at=? WHERE id=?",
            (name.strip() or "未命名模板", now_text(), int(template_id)))

    def delete_my_template(self, template_id: int) -> None:
        self.execute("DELETE FROM saved_templates WHERE id=?",
                     (int(template_id),))

    # ---------- 收件人 ----------
    def find_recipient(self, slot: str, email_norm: str) -> sqlite3.Row | None:
        return self.query_one(
            "SELECT * FROM recipients WHERE slot=? AND workspace_id=? AND email_norm=?",
            (slot, self.workspace_id(slot), email_norm),
        )

    def find_other_slot_recipient(self, slot: str, email_norm: str) -> sqlite3.Row | None:
        return self.query_one(
            "SELECT r.* FROM recipients r LEFT JOIN accounts a "
            "ON a.slot=r.slot "
            "WHERE (a.slot IS NULL AND r.workspace_id='' OR a.workspace_id=r.workspace_id) "
            "AND r.slot!=? AND r.email_norm=? "
            "AND r.status NOT IN ('duplicate','invalid','conflict') ORDER BY r.id LIMIT 1",
            (slot, email_norm),
        )

    def insert_recipient(
        self,
        slot: str,
        name: str,
        email: str,
        phone: str,
        status: str,
        source: str = "",
        fail_kind: str = "",
        fail_reason: str = "",
        sent_at: str = "",
        import_batch: str = "",
        extra: dict | None = None,
    ) -> int | None:
        """插入一条；同邮箱已存在时返回 None（不覆盖历史状态）。"""
        email_norm = normalize_email(email)
        if not email_norm:
            return None
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO recipients(slot,workspace_id,name,email,email_norm,phone,status,"
                "source,fail_kind,fail_reason,sent_at,import_batch,extra_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    slot, self.workspace_id(slot), name.strip(), email.strip(), email_norm, phone.strip(),
                    status, source, fail_kind, fail_reason, sent_at, import_batch,
                    json.dumps(extra or {}, ensure_ascii=False),
                    now_text(), now_text(),
                ),
            )
            self._conn.commit()
            return cur.lastrowid if cur.rowcount else None

    def upsert_recipient(
        self,
        slot: str,
        name: str,
        email: str,
        phone: str,
        status: str,
        source: str = "",
        fail_kind: str = "",
        fail_reason: str = "",
        sent_at: str = "",
        import_batch: str = "",
        extra: dict | None = None,
    ) -> int | None:
        """覆盖导入：同邮箱已有记录时按新文件更新姓名/手机号/变量列与状态。

        状态以新文件为准（旧表标已发送则仍已发送；新文件是待发送则重置为
        待发送并清掉旧发送痕迹，之后可能重复发送，调用方必须先经用户确认）。
        """
        email_norm = normalize_email(email)
        if not email_norm:
            return None
        existing = self.find_recipient(slot, email_norm)
        if existing is None:
            return self.insert_recipient(
                slot, name, email, phone, status, source=source,
                fail_kind=fail_kind, fail_reason=fail_reason,
                sent_at=sent_at, import_batch=import_batch, extra=extra)
        with self._lock:
            self._conn.execute(
                "UPDATE recipients SET name=?, email=?, phone=?, status=?, "
                "source=?, fail_kind=?, fail_reason=?, attempts=0, "
                "last_attempt_at='', sent_at=?, batch_id=NULL, message_id='', "
                "manual_action='', manual_action_at='', manual_prev_status='', "
                "import_batch=?, extra_json=?, updated_at=? WHERE id=?",
                (
                    name.strip(), email.strip(), phone.strip(), status,
                    source, fail_kind, fail_reason, sent_at, import_batch,
                    json.dumps(extra or {}, ensure_ascii=False),
                    now_text(), int(existing["id"]),
                ),
            )
            self._conn.commit()
        return int(existing["id"])

    @staticmethod
    def recipient_extra(row) -> dict:
        """收件人自定义变量列（extra_json），坏数据按空处理。"""
        try:
            raw = row["extra_json"] if row is not None else ""
        except (KeyError, IndexError):
            return {}
        try:
            data = json.loads(raw or "{}")
        except (TypeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def known_variable_columns(self, slot: str) -> list[str]:
        """当前名单已导入的自定义变量列名（按出现顺序去重）。"""
        rows = self.query(
            "SELECT extra_json FROM recipients WHERE slot=? AND workspace_id=? "
            "AND extra_json NOT IN ('', '{}') ORDER BY id",
            (slot, self.workspace_id(slot)),
        )
        columns: list[str] = []
        for row in rows:
            for key in self.recipient_extra(row):
                key = str(key).strip()
                if key and key not in columns:
                    columns.append(key)
        return columns

    def stats(self, slot: str) -> dict[str, int]:
        ws = self.workspace_id(slot)
        rows = self.query(
            "SELECT status, COUNT(*) AS n FROM recipients "
            "WHERE slot=? AND workspace_id=? GROUP BY status",
            (slot, ws),
        )
        counts = {row["status"]: int(row["n"]) for row in rows}
        today = datetime.now().strftime("%Y-%m-%d")
        row = self.query_one(
            "SELECT COUNT(*) AS n FROM recipients WHERE slot=? AND workspace_id=? "
            "AND status='sent' AND sent_at LIKE ?",
            (slot, ws, today + "%"),
        )
        counts["total"] = sum(counts.values())
        counts["today_sent"] = int(row["n"]) if row else 0
        for key in STATUS_LABELS:
            counts.setdefault(key, 0)
        return counts

    def pending_recipients(self, slot: str, limit: int) -> list[sqlite3.Row]:
        return self.query(
            "SELECT * FROM recipients WHERE slot=? AND workspace_id=? AND status='pending' "
            "ORDER BY id LIMIT ?",
            (slot, self.workspace_id(slot), int(limit)),
        )

    def set_recipient_status(
        self,
        recipient_id: int,
        status: str,
        fail_kind: str = "",
        fail_reason: str = "",
        batch_id: int | None = None,
        sent_at: str = "",
        count_attempt: bool = False,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE recipients SET status=?, fail_kind=?, fail_reason=?, "
                "batch_id=COALESCE(?,batch_id), "
                "sent_at=CASE WHEN ?!='' THEN ? ELSE sent_at END, "
                "attempts=attempts+?, last_attempt_at=?, updated_at=? WHERE id=?",
                (
                    status, fail_kind, fail_reason, batch_id,
                    sent_at, sent_at, 1 if count_attempt else 0,
                    now_text(), now_text(), recipient_id,
                ),
            )
            self._conn.commit()

    def bulk_set_status(self, slot: str, from_status: str, to_status: str) -> int:
        cur = self.execute(
            "UPDATE recipients SET status=?, fail_kind='', fail_reason='', updated_at=? "
            "WHERE slot=? AND workspace_id=? AND status=?",
            (to_status, now_text(), slot, self.workspace_id(slot), from_status),
        )
        return cur.rowcount

    def resolve_uncertain(self, slot: str, to_status: str) -> int:
        """人工处理「状态不确定」：放回待发送或标记已发送，均留痕。

        记录处理动作、处理时间与原状态，便于日后核对是否重复发送。
        """
        if to_status not in ("pending", "sent"):
            raise ValueError("不确定状态只能放回待发送或标记已发送。")
        action = (
            "confirm_not_sent_return_pending"
            if to_status == "pending"
            else "confirm_sent_mark_sent"
        )
        with self._lock:
            cur = self._conn.execute(
                "UPDATE recipients SET status=?, manual_action=?, manual_action_at=?, "
                "manual_prev_status='uncertain', fail_kind='', "
                "fail_reason=CASE WHEN ?='pending' THEN '' ELSE fail_reason END, "
                "sent_at=CASE WHEN ?='sent' AND sent_at='' THEN ? ELSE sent_at END, "
                "updated_at=? WHERE slot=? AND workspace_id=? AND status='uncertain'",
                (to_status, action, now_text(), to_status, to_status,
                 now_text(), now_text(), slot, self.workspace_id(slot)),
            )
            self._conn.commit()
            return cur.rowcount

    def phone_name_index(self) -> list[sqlite3.Row]:
        """三级去重提示用：全部工作区已有姓名/手机号/邮箱（排除已判定无效类）。"""
        return self.query(
            "SELECT r.name, r.phone, r.email_norm FROM recipients r "
            "LEFT JOIN accounts a ON a.slot=r.slot "
            "WHERE (a.slot IS NULL AND r.workspace_id='' OR a.workspace_id=r.workspace_id) "
            "AND r.status NOT IN ('duplicate','invalid','conflict')"
        )

    def delete_recipients_by_status(self, slot: str, statuses: tuple[str, ...]) -> int:
        marks = ",".join("?" for _ in statuses)
        cur = self.execute(
            f"DELETE FROM recipients WHERE slot=? AND workspace_id=? AND status IN ({marks})",
            (slot, self.workspace_id(slot), *statuses),
        )
        return cur.rowcount

    def list_recipients(self, slot: str, status: str = "",
                        keyword: str = "", limit: int = 100,
                        offset: int = 0) -> tuple[list[sqlite3.Row], int]:
        """名单表格分页查询：状态筛选 + 关键词（姓名/邮箱/手机号/来源）。"""
        where = ["slot=?", "workspace_id=?"]
        args: list = [slot, self.workspace_id(slot)]
        if status:
            where.append("status=?"); args.append(status)
        kw = (keyword or "").strip().lower()
        if kw:
            where.append("(lower(name) LIKE ? OR lower(email) LIKE ? "
                         "OR phone LIKE ? OR lower(source) LIKE ?)")
            args += [f"%{kw}%"] * 4
        clause = " AND ".join(where)
        total_row = self.query_one(
            f"SELECT COUNT(*) AS n FROM recipients WHERE {clause}", tuple(args))
        rows = self.query(
            f"SELECT * FROM recipients WHERE {clause} ORDER BY id DESC "
            "LIMIT ? OFFSET ?", tuple(args + [int(limit), int(offset)]))
        return rows, int(total_row["n"]) if total_row else 0

    def update_recipient(self, slot: str, recipient_id: int, name: str,
                         email: str, phone: str) -> None:
        """编辑名单行：邮箱校验格式并防同工作区重复。"""
        email = (email or "").strip()
        norm = normalize_email(email)
        if "@" not in norm or "." not in norm.rsplit("@", 1)[-1]:
            raise ValueError("邮箱格式不正确，请检查后再保存。")
        clash = self.query_one(
            "SELECT id FROM recipients WHERE slot=? AND workspace_id=? "
            "AND email_norm=? AND id!=?",
            (slot, self.workspace_id(slot), norm, recipient_id))
        if clash:
            raise ValueError("这个邮箱在当前名单里已存在，不能重复。")
        cur = self.execute(
            "UPDATE recipients SET name=?, email=?, email_norm=?, phone=?, "
            "updated_at=? WHERE id=? AND slot=? AND workspace_id=?",
            (name.strip(), email, norm, phone.strip(), now_text(),
             recipient_id, slot, self.workspace_id(slot)))
        if not cur.rowcount:
            raise ValueError("这条记录不存在或已被删除。")

    def delete_pending_recipients(self, slot: str,
                                  ids: list[int] | None = None,
                                  import_batch: str = "") -> int:
        """只删待发送：撤回导入/清空待发送/删选中共用，已发/失败/不确定永不删。"""
        where = ["slot=?", "workspace_id=?", "status='pending'"]
        args: list = [slot, self.workspace_id(slot)]
        if import_batch:
            where.append("import_batch=?"); args.append(import_batch)
        if ids is not None:
            if not ids:
                return 0
            where.append("id IN (" + ",".join("?" for _ in ids) + ")")
            args += [int(i) for i in ids]
        cur = self.execute(
            "DELETE FROM recipients WHERE " + " AND ".join(where), tuple(args))
        return cur.rowcount

    def delete_recipients(self, slot: str, ids: list[int]) -> int:
        """删除选中记录（任意状态）。删已发送/不确定等于删防重复历史，
        之后重新导入同一邮箱会当新人再发，调用方必须先经用户确认。"""
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        cur = self.execute(
            f"DELETE FROM recipients WHERE slot=? AND workspace_id=? AND id IN ({marks})",
            (slot, self.workspace_id(slot), *[int(i) for i in ids]),
        )
        return cur.rowcount

    def count_pending_import_batch(self, slot: str, import_batch: str) -> int:
        if not import_batch:
            return 0
        row = self.query_one(
            "SELECT COUNT(*) AS n FROM recipients WHERE slot=? "
            "AND workspace_id=? AND status='pending' AND import_batch=?",
            (slot, self.workspace_id(slot), import_batch))
        return int(row["n"]) if row else 0

    def last_import_batch(self, slot: str) -> str:
        return self.get_setting(self.setting_key(slot, "last_import_batch"), "")

    def set_last_import_batch(self, slot: str, batch: str) -> None:
        self.set_setting(self.setting_key(slot, "last_import_batch"), batch)

    # ---------- 发送批次 ----------
    def create_batch(
        self,
        slot: str,
        planned: int,
        template_subject: str,
        template: Template | None = None,
        recipient_ids: list[int] | None = None,
    ) -> int:
        """创建批次并快照模板与收件人名单：发送中改模板不影响本批。"""
        tpl = template or Template(slot=slot, subject=template_subject)
        cur = self.execute(
            "INSERT INTO send_batches(slot,workspace_id,started_at,planned,template_subject,"
            "template_body_text,template_body_html,attachment_path,attachment_name,"
            "template_version,recipient_ids,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,'running')",
            (
                slot, self.workspace_id(slot), now_text(), int(planned), tpl.subject, tpl.body_text,
                tpl.body_html, tpl.attachment_path, tpl.attachment_name,
                int(tpl.version), json.dumps(list(recipient_ids or [])),
            ),
        )
        return int(cur.lastrowid)

    def get_batch(self, batch_id: int) -> sqlite3.Row | None:
        return self.query_one("SELECT * FROM send_batches WHERE id=?", (batch_id,))

    # ---------- 发送尝试记录（Message-ID 存档） ----------
    def record_attempt(
        self, batch_id: int | None, recipient_id: int, slot: str,
        email: str, message_id: str,
    ) -> int:
        with self._lock:
            self._conn.execute(
                "UPDATE recipients SET message_id=?, updated_at=? WHERE id=?",
                (message_id, now_text(), recipient_id),
            )
            cur = self._conn.execute(
                "INSERT INTO send_attempts(batch_id,recipient_id,slot,workspace_id,email,"
                "message_id,status,created_at) VALUES(?,?,?,?,?,?,'sending',?)",
                (batch_id, recipient_id, slot, self.workspace_id(slot), email, message_id, now_text()),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def finish_attempt(self, attempt_id: int, status: str, detail: str = "") -> None:
        self.execute(
            "UPDATE send_attempts SET status=?, detail=?, finished_at=? WHERE id=?",
            (status, detail[:500], now_text(), attempt_id),
        )

    def list_batch_attempts(self, batch_id: int) -> list[sqlite3.Row]:
        return self.query(
            "SELECT * FROM send_attempts WHERE batch_id=? ORDER BY id",
            (batch_id,),
        )

    def list_attempts(self, recipient_id: int) -> list[sqlite3.Row]:
        return self.query(
            "SELECT * FROM send_attempts WHERE recipient_id=? ORDER BY id",
            (recipient_id,),
        )

    def finish_batch(
        self, batch_id: int, attempted: int, succeeded: int, failed: int, status: str
    ) -> None:
        self.execute(
            "UPDATE send_batches SET finished_at=?, attempted=?, succeeded=?, failed=?, "
            "status=? WHERE id=?",
            (now_text(), attempted, succeeded, failed, status, batch_id),
        )

    def list_batches(self, slot: str | None = None, limit: int = 200) -> list[sqlite3.Row]:
        if slot:
            return self.query(
                "SELECT * FROM send_batches WHERE slot=? AND workspace_id=? "
                "ORDER BY id DESC LIMIT ?",
                (slot, self.workspace_id(slot), limit),
            )
        return self.query(
            "SELECT * FROM send_batches ORDER BY id DESC LIMIT ?", (limit,)
        )

    # ---------- 提取批次 ----------
    def record_extract_batch(
        self, slot: str, zip_name: str, counts: dict[str, int]
    ) -> int:
        cur = self.execute(
            "INSERT INTO extract_batches(slot,workspace_id,zip_name,started_at,finished_at,total,"
            "included,duplicate,review,excluded) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                slot, self.workspace_id(slot), zip_name, now_text(), now_text(),
                counts.get("total", 0), counts.get("included", 0),
                counts.get("duplicate", 0), counts.get("review", 0),
                counts.get("excluded", 0),
            ),
        )
        return int(cur.lastrowid)

    def last_extract_batch(self, slot: str) -> sqlite3.Row | None:
        return self.query_one(
            "SELECT * FROM extract_batches WHERE slot=? AND workspace_id=? "
            "ORDER BY id DESC LIMIT 1",
            (slot, self.workspace_id(slot)),
        )

    # ---------- 勿扰名单 ----------
    def add_do_not_contact(self, emails: list[str], note: str = "") -> int:
        added = 0
        with self._lock:
            for email in emails:
                norm = normalize_email(email)
                if "@" not in norm:
                    continue
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO do_not_contact(email_norm,added_at,note) "
                    "VALUES(?,?,?)",
                    (norm, now_text(), note),
                )
                added += cur.rowcount
                # 已在名单里的待发送记录立即改为勿扰，永不发送。
                self._conn.execute(
                    "UPDATE recipients SET status='blocked', updated_at=? "
                    "WHERE email_norm=? AND status IN ('pending','failed_transient','uncertain')",
                    (now_text(), norm),
                )
            self._conn.commit()
        return added

    def is_do_not_contact(self, email_norm: str) -> bool:
        return (
            self.query_one(
                "SELECT 1 FROM do_not_contact WHERE email_norm=?", (email_norm,)
            )
            is not None
        )

    def do_not_contact_count(self) -> int:
        row = self.query_one("SELECT COUNT(*) AS n FROM do_not_contact")
        return int(row["n"]) if row else 0

    # ---------- 设置 ----------
    def get_setting(self, key: str, default: str = "") -> str:
        row = self.query_one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    # ---------- 每日发送上限 ----------
    def get_daily_limit(self, slot: str) -> int:
        raw = self.get_setting(self.setting_key(slot, "daily_limit"), str(DEFAULT_DAILY_LIMIT))
        try:
            value = int(raw)
        except ValueError:
            return DEFAULT_DAILY_LIMIT
        return max(1, min(value, MAX_DAILY_LIMIT))

    def set_daily_limit(self, slot: str, value: int) -> int:
        value = int(value)
        if value < 1:
            raise ValueError("每日发送上限至少为 1 封。")
        if value > MAX_DAILY_LIMIT:
            raise ValueError(
                f"每日发送上限不能超过 {MAX_DAILY_LIMIT} 封。"
                "请同时遵守邮箱服务商的发送限制，超限发送可能导致邮箱被限制。"
            )
        self.set_setting(self.setting_key(slot, "daily_limit"), str(value))
        return value

    def remaining_today(self, slot: str) -> int:
        return max(0, self.get_daily_limit(slot) - self.stats(slot)["today_sent"])

    # ---------- 备份 / 恢复 ----------
    @property
    def backup_dir(self) -> Path:
        return self.path.parent / "Backup"

    def auto_backup(self, reason: str = "auto") -> Path:
        """重要操作前自动备份（在线备份 API），保留最近 7 份轮转。"""
        safe_reason = re.sub(r"[^A-Za-z0-9_-]+", "-", reason).strip("-") or "auto"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        target = self.backup_dir / (
            f"data-backup-{stamp}-{safe_reason}-{uuid.uuid4().hex[:6]}.sqlite3"
        )
        self.backup_to(target)
        backups = sorted(
            self.backup_dir.glob("data-backup-*.sqlite3"),
            key=lambda item: item.name,
        )
        for old in backups[:-AUTO_BACKUP_KEEP]:
            try:
                old.unlink()
            except OSError:
                pass
        return target

    def backup_to(self, target: Path) -> Path:
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            dest = sqlite3.connect(str(target))
            try:
                self._conn.backup(dest)
            finally:
                dest.close()
        return target

    def restore_from(self, source: Path) -> None:
        """恢复备份：先校验是本软件的库，再替换；当前库留 .before-restore 副本。"""
        source = Path(source)
        if not source.exists():
            raise FileNotFoundError(f"备份文件不存在：{source}")
        probe = sqlite3.connect(str(source))
        try:
            check = [str(r[0]) for r in probe.execute("PRAGMA integrity_check")]
            if check != ["ok"]:
                raise ValueError("备份文件完整性检查未通过，已取消恢复。")
            tables = {
                row[0]
                for row in probe.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        except sqlite3.DatabaseError as exc:
            raise ValueError(f"这不是有效的数据库备份文件：{exc}") from exc
        finally:
            probe.close()
        required = {"accounts", "templates", "recipients", "send_batches"}
        if not required.issubset(tables):
            raise ValueError("备份文件缺少必要数据表，不是本软件的备份。")
        # 恢复前先自动备份当前库（进 Backup 轮转），另留一份固定副本。
        self.auto_backup("before-restore")
        with self._lock:
            self._close_locked()
            if self.path.exists():
                shutil.copy(self.path, self.path.with_suffix(".before-restore.sqlite3"))
            for suffix in ("-wal", "-shm"):
                side = Path(str(self.path) + suffix)
                if side.exists():
                    side.unlink()
            shutil.copy(source, self.path)
            self._conn = self._open_connection()
            self._init_schema_locked()
            self.recovered_uncertain = self._recover_sending_locked()
