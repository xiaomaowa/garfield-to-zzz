"""批量发送引擎：与 GUI 分离，可用假 SMTP 测试。

状态机：pending -> sending（先落库）-> sent / failed_permanent /
failed_transient / uncertain。发送中途程序退出：启动时 sending 转
uncertain，不自动重发（见 db.py）。

失败分类（v1.1）：
- permanent  地址无效等永久失败，继续下一封，不重试。
- transient  服务器明确拒绝且未接受（如 450 邮箱忙），有限重试。
- auth       授权失效，当前封放回待发送，整批停止。
- rate_limit 服务商限流，当前封（明确未被接受时）放回待发送，
             整批暂停等人工处理，不自动继续。
- uncertain  响应丢失、无法证明服务器未接受：标状态不确定、不重试、
             停批，避免成批产生不确定记录。人工确认后才能处理。

批次启动时快照模板/附件/收件人名单；全软件同时只允许一个发送任务；
发送间隔最少 15 秒，只能调大；每邮箱每日上限在数据库设置中。
"""
from __future__ import annotations

import dataclasses
import logging
import smtplib
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .db import Account, Database, Template, display_name, now_text
from .templates import build_message, new_message_id

logger = logging.getLogger(__name__)

MIN_INTERVAL_SECONDS = 15.0

# (account, secret) -> 已登录的 SMTP 客户端（需有 sendmail/noop/quit/close）
SmtpFactory = Callable[[Account, str], object]
ProgressCallback = Callable[[dict], None]

# 全软件同一时间只允许一个发送任务（两个邮箱不能并行）。
_GLOBAL_SEND_LOCK = threading.Lock()
_ACTIVE_SEND: dict[str, str] = {}


def active_send_slot() -> str:
    return _ACTIVE_SEND.get("slot", "")


def default_smtp_factory(account: Account, secret: str):
    if account.use_ssl:
        client = smtplib.SMTP_SSL(account.smtp_host, account.smtp_port, timeout=30)
    else:
        client = smtplib.SMTP(account.smtp_host, account.smtp_port, timeout=30)
        client.starttls()
    try:
        client.login(account.email, secret)
    except Exception:
        try:
            client.close()
        except Exception:
            pass
        raise
    return client


def friendly_smtp_error(exc: BaseException) -> str:
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "邮箱或 SMTP 授权码不正确（注意：要填授权码，不是登录密码），或邮箱未开启 SMTP 服务。"
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return f"连接 SMTP 服务器失败，请检查网络、服务器地址和端口。详情：{exc}"
    return f"{type(exc).__name__}: {exc}"


def test_connection(
    account: Account, secret: str, factory: SmtpFactory = default_smtp_factory
) -> tuple[bool, str]:
    """保存并测试连接用：只登录不发信。"""
    try:
        client = factory(account, secret)
    except Exception as exc:
        return False, friendly_smtp_error(exc)
    try:
        code, _ = client.noop()  # type: ignore[attr-defined]
        if code != 250:
            return False, f"SMTP 服务器响应异常（状态码 {code}）。"
    except Exception as exc:
        return False, friendly_smtp_error(exc)
    finally:
        _close_quietly(client)
    return True, "连接成功，授权码可用。"


def _close_quietly(client: object) -> None:
    try:
        client.quit()  # type: ignore[attr-defined]
    except Exception:
        try:
            client.close()  # type: ignore[attr-defined]
        except Exception:
            pass


_RATE_LIMIT_HINTS = (
    "rate limit", "ratelimit", "rate-limit", "too many", "frequency",
    "limit exceeded", "exceeds limit", "quota", "throttl", "mi:dmc",
    "限流", "频率", "太频繁", "超出限制", "超过限制", "发送量过大",
    "daily limit", "hourly limit",
)
# 出现这些响应码且信息带限流特征时，判定为服务商限流。
_RATE_LIMIT_CODES = {421, 450, 451, 452, 454, 471, 472}


def _error_text(exc: BaseException) -> str:
    parts = [str(exc)]
    if isinstance(exc, smtplib.SMTPResponseException):
        raw = exc.smtp_error
        parts.append(raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else str(raw))
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        for code, raw in exc.recipients.values():
            text = raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else str(raw)
            parts.append(f"{code} {text}")
    return " ".join(parts).lower()


def _is_rate_limit(code: int | None, text: str) -> bool:
    if not any(hint in text for hint in _RATE_LIMIT_HINTS):
        return False
    # 信息明确写了 rate limit / 限流等，无论码是多少都按限流处理；
    # 其余情况要求响应码在常见限流码集合内。
    strong = ("rate limit", "ratelimit", "rate-limit", "限流", "mi:dmc")
    if any(hint in text for hint in strong):
        return True
    return code in _RATE_LIMIT_CODES


def classify_smtp_error_detailed(
    exc: BaseException, phase: str = "send"
) -> tuple[str, str, bool]:
    """返回 (类别, 原因, 是否明确未被服务器接受)。

    phase='connect'：连接/登录阶段失败，邮件肯定没发出去。
    phase='send'：sendmail 阶段；服务器明确响应拒绝 = 未接受；
    连接中断/超时 = 响应丢失，无法证明未被接受 -> uncertain。
    """
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "auth", friendly_smtp_error(exc), True
    text = _error_text(exc)
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = [int(v[0]) for v in exc.recipients.values()] or [550]
        if any(_is_rate_limit(code, text) for code in codes):
            return (
                "rate_limit",
                f"邮箱服务商限流（发送太频繁或达到限制）：{exc.recipients}",
                True,
            )
        kind = "permanent" if all(500 <= c < 600 for c in codes) else "transient"
        return kind, f"收件人被服务器拒绝：{exc.recipients}", True
    if isinstance(exc, smtplib.SMTPResponseException):
        code = int(exc.smtp_code)
        if code in (530, 534, 535):
            return "auth", friendly_smtp_error(
                smtplib.SMTPAuthenticationError(code, exc.smtp_error)
            ), True
        if _is_rate_limit(code, text):
            return (
                "rate_limit",
                f"邮箱服务商限流（{code}，发送太频繁或达到限制）：{exc.smtp_error!r}",
                True,
            )
        # 552 邮箱已满等属于临时；其余 5xx 视为永久（地址不存在等），4xx 临时。
        if code == 552:
            return "transient", f"服务器临时拒绝（{code}）：{exc.smtp_error!r}", True
        kind = "permanent" if 500 <= code < 600 else "transient"
        return kind, f"服务器拒绝（{code}）：{exc.smtp_error!r}", True
    if isinstance(
        exc, (smtplib.SMTPServerDisconnected, ConnectionError, TimeoutError, OSError)
    ):
        if phase == "send":
            return (
                "uncertain",
                f"发送时连接中断，服务器是否已接受这封邮件无法确认：{exc}",
                False,
            )
        return "transient", f"连接异常（邮件未发出）：{exc}", True
    if isinstance(exc, smtplib.SMTPException):
        if phase == "send":
            return "uncertain", f"发送时出现异常，是否送达无法确认：{exc}", False
        return "transient", f"连接异常（邮件未发出）：{exc}", True
    return "transient", f"{type(exc).__name__}: {exc}", True


def classify_smtp_error(exc: BaseException) -> tuple[str, str]:
    """返回 (类别, 原因)。类别：permanent/transient/auth/rate_limit/uncertain。"""
    kind, reason, _ = classify_smtp_error_detailed(exc, phase="send")
    return kind, reason


def clamp_quantity(
    requested: int, pending: int, remaining_today: int | None = None
) -> int:
    """数量上限 = 待发送数与今日剩余额度中的较小者，下限 0。"""
    limit = int(pending)
    if remaining_today is not None:
        limit = min(limit, int(remaining_today))
    return max(0, min(int(requested), limit))


def estimate_seconds(quantity: int, interval_seconds: float) -> float:
    if quantity <= 1:
        return 0.0
    return (quantity - 1) * max(0.0, interval_seconds)


def format_estimate(quantity: int, interval_seconds: float) -> str:
    seconds = estimate_seconds(quantity, interval_seconds)
    if seconds < 60:
        return f"预计约 {int(seconds)} 秒"
    minutes = seconds / 60
    if minutes < 60:
        return f"预计约 {minutes:.0f} 分钟"
    return f"预计约 {minutes / 60:.1f} 小时"


@dataclass
class SendSummary:
    batch_id: int = 0
    planned: int = 0
    attempted: int = 0
    succeeded: int = 0
    failed: int = 0
    uncertain: int = 0
    # finished / stopped / error / rate_limited / uncertain_stopped
    status: str = "finished"
    error: str = ""
    stopped_early: bool = field(default=False)


class SendEngine:
    """一次批量发送。run() 在调用线程阻塞执行，GUI 放在后台线程里跑。"""

    def __init__(
        self,
        db: Database,
        account: Account,
        secret: str,
        template: Template,
        interval_seconds: float = MIN_INTERVAL_SECONDS,
        factory: SmtpFactory = default_smtp_factory,
        on_progress: ProgressCallback | None = None,
        max_transient_retries: int = 2,
        retry_wait_seconds: float = 5.0,
        sleep_fn: Callable[[float], None] = time.sleep,
        min_interval_seconds: float = MIN_INTERVAL_SECONDS,
    ) -> None:
        if float(interval_seconds) < float(min_interval_seconds):
            raise ValueError(
                f"发送间隔最少 {min_interval_seconds:g} 秒，只能调大不能调小，"
                "以免触发邮箱服务商限流。"
            )
        self.db = db
        self.account = account
        self._secret = secret
        # 批次快照：复制一份模板，之后改模板（界面或数据库）不影响本批。
        self.template = dataclasses.replace(template)
        self.interval_seconds = float(interval_seconds)
        self.factory = factory
        self.on_progress = on_progress or (lambda info: None)
        self.max_transient_retries = max(0, int(max_transient_retries))
        self.retry_wait_seconds = max(0.0, float(retry_wait_seconds))
        self._sleep = sleep_fn
        self._pause_event = threading.Event()  # set=已请求暂停
        self._pause_announced = False
        self._stop_event = threading.Event()
        self._client: object | None = None

    # ---------- 控制 ----------
    def _emit_event(self, event: str) -> None:
        self.on_progress({
            "event": event, "slot": self.account.slot,
            "current": 0, "total": 0, "succeeded": 0, "failed": 0,
            "uncertain": 0, "email": "", "outcome": event,
        })

    def pause(self) -> None:
        """请求暂停：当前封处理完后才真正暂停。"""
        if not self._pause_event.is_set():
            self._pause_event.set()
            self._emit_event("pause_requested")

    def resume(self) -> None:
        if self._pause_event.is_set():
            self._pause_event.clear()
            self._pause_announced = False
            self._emit_event("resumed")

    def stop(self) -> None:
        self._stop_event.set()
        self._pause_event.clear()

    @property
    def paused(self) -> bool:
        """是否已真正进入暂停（当前封已处理完）。"""
        return self._pause_event.is_set() and self._pause_announced

    @property
    def pause_requested(self) -> bool:
        return self._pause_event.is_set()

    def _announce_paused_once(self) -> None:
        if self._pause_event.is_set() and not self._pause_announced:
            self._pause_announced = True
            self._emit_event("paused")

    # ---------- 连接 ----------
    def _ensure_client(self):
        if self._client is not None:
            try:
                code, _ = self._client.noop()  # type: ignore[attr-defined]
                if code == 250:
                    return self._client
                raise smtplib.SMTPServerDisconnected(f"心跳状态码 {code}")
            except Exception:
                _close_quietly(self._client)
                self._client = None
        self._client = self.factory(self.account, self._secret)
        return self._client

    def _drop_client(self) -> None:
        if self._client is not None:
            _close_quietly(self._client)
            self._client = None

    def _wait_interruptible(self, seconds: float) -> None:
        """间隔等待：期间响应暂停/停止，并保持连接心跳。"""
        deadline = time.monotonic() + seconds
        while True:
            if self._stop_event.is_set():
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if self._pause_event.is_set():
                self._announce_paused_once()
                self._sleep(0.2)
                deadline += 0.2  # 暂停期间不计入间隔
                continue
            self._sleep(min(1.0, remaining))
            if self._client is not None:
                try:
                    self._client.noop()  # type: ignore[attr-defined]
                except Exception:
                    self._drop_client()

    def _wait_if_paused(self) -> bool:
        """暂停时阻塞等待；返回 False 表示已停止。"""
        while self._pause_event.is_set():
            self._announce_paused_once()
            if self._stop_event.is_set():
                return False
            self._sleep(0.1)
        return not self._stop_event.is_set()

    def _attachment_missing(self) -> str:
        path_text = self.template.attachment_path
        if path_text and not Path(path_text).is_file():
            return (
                f"模板附件不存在：{self.template.attachment_name or path_text}。"
                "已停止发送，请在「邮件模板」页重新选择附件后再发。"
            )
        return ""

    # ---------- 主流程 ----------
    def run(self, quantity: int) -> SendSummary:
        if not _GLOBAL_SEND_LOCK.acquire(blocking=False):
            other = active_send_slot()
            return SendSummary(
                status="error",
                error=(
                    f"{(self.db.get_account(other).email if self.db.get_account(other) else '另一个邮箱')} 正在发送，"
                    "全软件同时只能跑一个发送任务，不能并行发送。"
                    "请等当前批次结束后再发。"
                    if other else "已有发送任务正在运行，请等它结束后再发。"
                ),
            )
        _ACTIVE_SEND["slot"] = self.account.slot
        try:
            return self._run_locked(quantity)
        finally:
            _ACTIVE_SEND.pop("slot", None)
            _GLOBAL_SEND_LOCK.release()

    def _run_locked(self, quantity: int) -> SendSummary:
        missing = self._attachment_missing()
        if missing:
            return SendSummary(status="error", error=missing)
        stats = self.db.stats(self.account.slot)
        pending = stats["pending"]
        remaining = self.db.remaining_today(self.account.slot)
        quantity = clamp_quantity(quantity, pending, remaining)
        summary = SendSummary(planned=quantity)
        if pending == 0:
            summary.error = "没有待发送名单。"
            return summary
        if remaining == 0:
            summary.status = "error"
            summary.error = (
                f"{display_name(self.account.email)} 今日发送额度已用完"
                f"（今日已发 {stats['today_sent']} 封，每日上限 "
                f"{self.db.get_daily_limit(self.account.slot)} 封）。"
                "请明天再发，或在「设置」页调整每日上限（仍须遵守服务商限制）。"
            )
            return summary
        if quantity == 0:
            summary.error = "发送数量为 0。"
            return summary
        targets = self.db.pending_recipients(self.account.slot, quantity)
        summary.planned = len(targets)
        # 开始发送批次之前自动备份。
        self.db.auto_backup("before-send-batch")
        batch_id = self.db.create_batch(
            self.account.slot,
            len(targets),
            self.template.subject,
            template=self.template,
            recipient_ids=[int(row["id"]) for row in targets],
        )
        summary.batch_id = batch_id
        try:
            for index, row in enumerate(targets, 1):
                if not self._wait_if_paused():
                    summary.status = "stopped"
                    summary.stopped_early = True
                    break
                missing = self._attachment_missing()
                if missing:
                    # 发送中附件被删：立即停批，当前及剩余保持待发送。
                    summary.status = "error"
                    summary.error = missing
                    summary.stopped_early = True
                    break
                recipient_id = int(row["id"])
                message_id = new_message_id(self.account.email)
                self.db.set_recipient_status(
                    recipient_id, "sending", batch_id=batch_id, count_attempt=True
                )
                attempt_id = self.db.record_attempt(
                    batch_id, recipient_id, self.account.slot,
                    row["email"], message_id,
                )
                summary.attempted += 1
                outcome, reason = self._send_one(row, message_id)
                self.db.finish_attempt(attempt_id, outcome, reason)
                if outcome == "sent":
                    self.db.set_recipient_status(
                        recipient_id, "sent", batch_id=batch_id, sent_at=now_text()
                    )
                    summary.succeeded += 1
                elif outcome == "auth":
                    # 授权失效：当前这封没发出去，放回待发送，整批停止。
                    self.db.set_recipient_status(recipient_id, "pending", batch_id=batch_id)
                    summary.attempted -= 1
                    summary.status = "error"
                    summary.error = reason
                    summary.stopped_early = True
                elif outcome == "rate_limit":
                    # 限流且明确未被接受：放回待发送，整批暂停等人工。
                    self.db.set_recipient_status(
                        recipient_id, "pending",
                        fail_kind="rate_limit", fail_reason=reason, batch_id=batch_id,
                    )
                    summary.status = "rate_limited"
                    summary.error = (
                        reason + "。整批已暂停，当前这封已放回待发送。"
                        "请等一段时间（或明天）再手动继续发送，不要立即重试，"
                        "以免邮箱被服务商进一步限制。"
                    )
                    summary.stopped_early = True
                elif outcome == "uncertain":
                    self.db.set_recipient_status(
                        recipient_id, "uncertain",
                        fail_kind="uncertain", fail_reason=reason, batch_id=batch_id,
                    )
                    summary.uncertain += 1
                    summary.status = "uncertain_stopped"
                    summary.error = (
                        reason + "。这封已标为「状态不确定」（可能已经发送成功），"
                        "整批已停止，软件不会自动重发。请先确认后再人工处理，"
                        "不要直接放回待发送重发，以免对方收到两封。"
                    )
                    summary.stopped_early = True
                elif outcome == "attachment_missing":
                    self.db.set_recipient_status(recipient_id, "pending", batch_id=batch_id)
                    summary.attempted -= 1
                    summary.status = "error"
                    summary.error = reason
                    summary.stopped_early = True
                elif outcome == "permanent":
                    self.db.set_recipient_status(
                        recipient_id, "failed_permanent",
                        fail_kind="permanent", fail_reason=reason, batch_id=batch_id,
                    )
                    summary.failed += 1
                else:
                    self.db.set_recipient_status(
                        recipient_id, "failed_transient",
                        fail_kind="transient", fail_reason=reason, batch_id=batch_id,
                    )
                    summary.failed += 1
                self.on_progress(
                    {
                        "batch_id": batch_id,
                        "current": index,
                        "total": len(targets),
                        "succeeded": summary.succeeded,
                        "failed": summary.failed,
                        "uncertain": summary.uncertain,
                        "email": row["email"],
                        "outcome": outcome,
                        "message_id": message_id,
                    }
                )
                if summary.stopped_early:
                    break
                if index < len(targets) and not self._stop_event.is_set():
                    self._wait_interruptible(self.interval_seconds)
            if self._stop_event.is_set() and summary.status == "finished":
                summary.status = "stopped"
                summary.stopped_early = True
        finally:
            self._drop_client()
            self.db.finish_batch(
                batch_id, summary.attempted, summary.succeeded,
                summary.failed, summary.status,
            )
        return summary

    def _send_one(self, row, message_id: str) -> tuple[str, str]:
        """发送一封。仅「明确未被服务器接受」的临时失败才有限重试。"""
        try:
            message = build_message(
                self.account.email, row["name"], row["email"], row["phone"],
                self.template, message_id=message_id,
                extra=Database.recipient_extra(row),
            )
        except FileNotFoundError as exc:
            return "attachment_missing", str(exc)
        last_reason = ""
        for attempt in range(self.max_transient_retries + 1):
            try:
                client = self._ensure_client()
            except Exception as exc:
                kind, reason, _ = classify_smtp_error_detailed(exc, phase="connect")
                last_reason = reason
                if kind in ("auth", "rate_limit", "permanent"):
                    self._drop_client()
                    return kind, reason
                self._drop_client()
                if attempt < self.max_transient_retries:
                    logger.warning("连接失败，%s 秒后重试：%s", self.retry_wait_seconds, reason)
                    self._sleep(self.retry_wait_seconds)
                    continue
                return "transient", last_reason
            try:
                refused = client.sendmail(  # type: ignore[attr-defined]
                    self.account.email, [row["email"]], message.as_string()
                )
                if refused:
                    raise smtplib.SMTPRecipientsRefused(refused)
                return "sent", ""
            except Exception as exc:
                kind, reason, _not_accepted = classify_smtp_error_detailed(
                    exc, phase="send"
                )
                last_reason = reason
                if kind != "transient":
                    # permanent/auth/rate_limit/uncertain 都不重试。
                    self._drop_client()
                    return kind, reason
                # 明确未被接受的临时拒绝：断开重连后有限重试。
                self._drop_client()
                if attempt < self.max_transient_retries:
                    logger.warning("临时失败，%s 秒后重试：%s", self.retry_wait_seconds, reason)
                    self._sleep(self.retry_wait_seconds)
                    if self._stop_event.is_set():
                        break
        return "transient", last_reason


def send_test_mail(
    account: Account,
    secret: str,
    template: Template,
    factory: SmtpFactory = default_smtp_factory,
    to_email: str = "",
    extra: dict | None = None,
) -> tuple[bool, str]:
    """发一封测试邮件，默认发给发件邮箱本人，可指定收件人。"""
    recipient = (to_email or account.email).strip()
    try:
        message = build_message(account.email, "测试", recipient, "", template,
                                extra=extra)
    except FileNotFoundError as exc:
        return False, str(exc)
    message.replace_header("Subject", "[测试] " + str(message["Subject"]))
    client = None
    try:
        client = factory(account, secret)
        refused = client.sendmail(  # type: ignore[attr-defined]
            account.email, [recipient], message.as_string()
        )
        if refused:
            return False, f"测试邮件被拒绝：{refused}"
        return True, f"测试邮件已发送到 {recipient}，请查收（包括垃圾箱）。"
    except Exception as exc:
        return False, friendly_smtp_error(exc)
    finally:
        if client is not None:
            _close_quietly(client)
