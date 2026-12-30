"""PySide6 图形界面：首次邮箱设置 + 双邮箱独立工作区首页。

核心逻辑都在 db/importer/sender/extractor 中，本文件只做界面与线程调度。
"""
from __future__ import annotations

import html as html_lib
import logging
import shutil
import threading
import sys
from pathlib import Path
from typing import Callable

from PySide6.QtCore import (QEasingCurve, QPropertyAnimation, QRect, QRectF,
                            QSize, QSizeF, Qt, QThread, QTimer, QUrl, Signal)
from PySide6.QtGui import (QColor, QCursor, QDesktopServices, QFont, QIcon,
                           QImage, QKeySequence, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QShortcut,
                           QTextDocument)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QColorDialog,
    QDialog,
    QGroupBox,
    QInputDialog,
    QLayout,
    QSizePolicy,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import APP_NAME, __version__
from .db import SLOTS, STATUS_LABELS, Account, Database, Template, display_name
from .help_knowledge import answer_question
from .extractor import (
    CATEGORY_LABELS as EXTRACT_LABELS,
    DependencyError,
    ExtractResult,
    export_records_excel,
    extract_zip,
    transfer_to_recipients,
)
from .importer import classify_rows, commit_import, parse_email_list_file, parse_excel
from .paths import attachments_dir, extract_work_dir, log_dir
from .secrets_store import SecretStore
from .sender import SendEngine, clamp_quantity, format_estimate, send_test_mail, test_connection
from .smtp_presets import detect_smtp
from .templates import (BUILTIN_TEMPLATES, TemplateDesign, extract_variables,
                        html_from_text, qt_preview_html, render, render_design,
                        text_from_html, unknown_variables)

logger = logging.getLogger(__name__)


def _short_email(email: str, limit: int = 28) -> str:
    """界面显示用邮箱名（@ 前部分）：过长时截断，完整地址放 tooltip。"""
    name = display_name(email)
    if len(name) <= limit:
        return name
    return name[: max(1, limit - 1)] + "…"


def _account_email(db: Database, slot: str, fallback: str = "当前邮箱") -> str:
    """完整邮箱地址：tooltip、发件人预览、发送确认等核对场合用。"""
    account = db.get_account(slot) if slot else None
    return account.email if account else fallback


def _account_display_name(db: Database, slot: str,
                          fallback: str = "当前邮箱") -> str:
    """邮箱显示名（@ 前部分）：界面标签、弹窗、状态文案用。"""
    account = db.get_account(slot) if slot else None
    return display_name(account.email) if account else fallback

APP_STYLE = """
* { font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif; }
QMainWindow, QWidget { background: #F6F7F9; color: #20242E; font-size: 14px; }
QLabel { background: transparent; }
QLabel[class="appTitle"] { font-size: 26px; font-weight: 700; color: #1C2333; }
QLabel[class="pageTitle"] { font-size: 20px; font-weight: 700; color: #1C2333; }
QLabel[class="cardTitle"] { font-size: 15px; font-weight: 700; color: #262C3A; }
QLabel[class="subtitle"] { color: #6E7686; font-size: 13px; }
QLabel[class="muted"] { color: #6E7686; font-size: 13px; }
QLabel[class="statValue"] { font-size: 30px; font-weight: 700; color: #1C2333; }
QLabel[class="statLabel"] { color: #8A919F; font-size: 12px; font-weight: 600; }
QLabel[class="badge"] { border-radius: 10px; padding: 3px 12px; font-size: 12px; font-weight: 700; background: #ECEEF2; color: #6E7686; }
QLabel[class="badge"][state="success"] { background: #E3F2EA; color: #1E7A4F; }
QLabel[class="badge"][state="error"] { background: #FBE9E9; color: #B23A3A; }
QLabel[class="badge"][state="busy"] { background: #E6EAF9; color: #3348C5; }
QFrame[class="card"], QGroupBox {
    background: #FFFFFF; border: 1px solid #E2E5EB; border-radius: 12px;
}
QGroupBox { margin-top: 12px; padding: 18px 16px 14px 16px; font-weight: 700; }
QGroupBox::title { subcontrol-origin: margin; left: 14px; padding: 0 4px; color: #3A4152; }
QFrame[class="topBar"] { background: #FFFFFF; border: none; }
QFrame[class="gradLine"] {
    border: none; min-height: 1px; max-height: 1px; background: #E2E5EB;
}
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextBrowser, QTextEdit {
    background: #FFFFFF; border: 1px solid #D5D9E1; border-radius: 8px;
    padding: 8px 12px; selection-background-color: #D9DEF5;
}
QLineEdit, QSpinBox, QComboBox { min-height: 24px; }
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {
    border: 1.5px solid #3348C5;
}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled { background: #EEF0F3; color: #9AA1AF; }
QSpinBox { font-size: 15px; font-weight: 600; color: #20242E; }
QComboBox { padding-right: 40px; min-height: 26px; }
QComboBox::drop-down {
    subcontrol-origin: padding; subcontrol-position: center right;
    width: 34px; border: none; border-left: 1px solid #E2E5EB;
    border-top-right-radius: 8px; border-bottom-right-radius: 8px;
    background: #F2F3F6;
}
QComboBox::drop-down:hover { background: #E8EAF0; }
QComboBox QAbstractItemView {
    background: #FFFFFF; border: 1px solid #D5D9E1; border-radius: 8px;
    padding: 5px; outline: none; selection-background-color: #E6EAF9;
    selection-color: #20242E;
}
QComboBox QAbstractItemView::item { min-height: 30px; padding: 4px 10px; border-radius: 6px; }
QPushButton {
    background: #FFFFFF; border: 1px solid #D8DCE6; border-radius: 18px;
    padding: 7px 18px; min-height: 22px; color: #333A49; font-weight: 600;
}
QPushButton:hover {
    background: #F2F3F6; border-color: #9AA3B8; color: #1C2333;
}
QPushButton:pressed { background: #E6E9F0; border-color: #7E879C; }
QPushButton:focus { border: 1.5px solid #5B6FD6; outline: none; }
QPushButton:disabled {
    background: #F1F2F5; border-color: #E4E7ED; color: #A6ADBA;
}
QPushButton[class="primary"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #1C2333, stop:1 #2E3FA3);
    border: 1px solid #1C2333; border-radius: 19px; color: #FFFFFF;
    padding: 8px 22px;
}
QPushButton[class="primary"]:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #262F45, stop:1 #3D5BD6);
    border: 1px solid #C7A85B; color: #FFFFFF;
}
QPushButton[class="primary"]:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #141A28, stop:1 #26348C);
    border-color: #141A28; color: #FFFFFF;
}
QPushButton[class="primary"]:disabled {
    background: #C3C9DE; border-color: #C3C9DE; color: #F4F5F8;
}
QPushButton[class="danger"] {
    background: #FFFFFF; border: 1px solid #E5C4C4; color: #B23A3A;
}
QPushButton[class="danger"]:hover {
    background: #FBE9E9; border-color: #D89A9A; color: #9E2F2F;
}
QPushButton[class="danger"]:pressed { background: #F5D7D7; }
QPushButton[class="danger"]:disabled {
    background: #F1F2F5; border-color: #E4E7ED; color: #A6ADBA;
}
QPushButton[class="segment"] { border-radius: 19px; padding: 8px 24px; }
QPushButton[class="segment"]:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #1C2333, stop:1 #2E3FA3);
    border-color: #1C2333; color: #FFFFFF;
}
QPushButton[class="segment"]:checked:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #262F45, stop:1 #3D5BD6);
    border: 1px solid #C7A85B; color: #FFFFFF;
}
QPushButton[class="stepBtn"] {
    padding: 0; min-width: 36px; max-width: 36px; min-height: 38px; max-height: 38px;
    font-size: 17px; font-weight: 700; color: #4A5265; border-radius: 19px;
    background: #F2F3F6;
}
QPushButton[class="stepBtn"]:hover { background: #E8EAF0; border-color: #B9C0CF; }
QPushButton[class="stepBtn"]:disabled { background: #EEF0F3; color: #9AA1AF; }
QPushButton[class="styleCard"] {
    text-align: left; padding: 7px 14px 8px 14px; min-height: 38px;
    border: 1px solid transparent; border-radius: 10px;
    background: #FFFFFF; color: #333A49; font-size: 15px;
}
QPushButton[class="styleCard"]:hover { background: #F6F7F9; border-color: #D5D9E1; }
QPushButton[class="styleCard"]:checked {
    background: #F2F4FC; border: 1.5px solid #3348C5; color: #1C2333;
}
QCheckBox { spacing: 8px; background: transparent; }
QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #B9C0CF; border-radius: 5px; background: #FFFFFF; }
QCheckBox::indicator:checked { background: #3348C5; border-color: #3348C5; }
QListWidget[class="nav"] {
    background: transparent; border: none; border-radius: 14px;
    padding: 14px 10px; outline: none; font-size: 14px;
}
QListWidget[class="nav"]::item {
    padding: 12px 12px 12px 13px; margin: 2px 8px; border-radius: 8px;
    border-left: 3px solid transparent; color: #AEB6C9; font-weight: 600;
}
QListWidget[class="nav"]::item:hover { background: rgba(255,255,255,0.07); color: #E8EBF4; }
QListWidget[class="nav"]::item:selected {
    background: rgba(255,255,255,0.14); border-left: 3px solid #8FE3D4;
    color: #FFFFFF;
}
QTableWidget {
    background: #FFFFFF; border: 1px solid #E2E5EB; border-radius: 10px;
    gridline-color: #ECEEF2; alternate-background-color: #F8F9FB;
}
QHeaderView::section {
    background: #F2F3F6; color: #6E7686; font-size: 12px; font-weight: 700; border: none;
    border-bottom: 1px solid #E2E5EB; padding: 10px 12px;
}
QTableWidget::item { padding: 7px 12px; }
QTableWidget::item:hover { background: #F2F4FC; }
QTableWidget::item:selected { background: #E6EAF9; color: #1C2333; }
QProgressBar {
    background: #E8EAF0; border: none; border-radius: 6px; height: 12px;
    text-align: center; color: #4A5265; font-size: 12px;
}
QProgressBar::chunk { background: #3348C5; border-radius: 6px; }
QTabWidget::pane { border: 1px solid #D5D9E1; border-radius: 10px; background: #FFFFFF; top: -1px; }
QTabBar::tab {
    background: #EEF0F3; color: #6E7686; padding: 9px 20px; margin-right: 4px;
    border: 1px solid #E2E5EB; border-bottom: none;
    border-top-left-radius: 10px; border-top-right-radius: 10px; font-weight: 600;
}
QTabBar::tab:hover:!selected { background: #F6F7F9; color: #3A4152; }
QTabBar::tab:selected {
    background: #FFFFFF; color: #3348C5; border-color: #D5D9E1;
    border-bottom: 2px solid #3348C5; font-weight: 700;
}
QScrollArea { border: none; background: transparent; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #C6CBD6; border-radius: 5px; min-height: 36px; }
QScrollBar::handle:vertical:hover { background: #A9B0BF; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #C6CBD6; border-radius: 5px; min-width: 36px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QToolTip { background: #262C3A; color: #FFFFFF; border: none; padding: 6px 10px; border-radius: 6px; }
"""


def _set_class(widget, name: str) -> None:
    widget.setProperty("class", name)


def _repolish(widget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


class NavListWidget(QListWidget):
    """左侧菜单：深色低饱和渐变底 + 右下角半透明圆弧装饰。

    渐变只留在这里（和应用图标），其余界面一律纯色克制。
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)
        self.viewport().setStyleSheet("background: transparent;")

    def viewportEvent(self, event) -> bool:  # noqa: N802
        if event.type() != event.Type.Paint:
            return super().viewportEvent(event)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.viewport().rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)
        painter.setClipPath(path)
        gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        gradient.setColorAt(0.0, QColor("#262040"))
        gradient.setColorAt(0.5, QColor("#1E2A47"))
        gradient.setColorAt(1.0, QColor("#14393B"))
        painter.fillRect(rect, gradient)
        # 装饰：右下角两道半透明圆弧 + 左上微光晕，不抢内容
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for radius, alpha, width in ((150, 26, 30), (104, 34, 22)):
            pen = QPen(QColor(143, 227, 212, alpha), width)
            painter.setPen(pen)
            cx, cy = rect.right() - 6, rect.bottom() + 34
            painter.drawEllipse(
                QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
            )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(120, 130, 220, 26))
        painter.drawEllipse(QRectF(-70, -90, 190, 190))
        painter.end()
        return super().viewportEvent(event)



# 样式模板卡顶线：降饱和单色，只作区分不抢眼
_STYLE_CARD_COLORS = {
    "original": "#B18D3F",
    "letter": "#8A919F", "cards": "#3348C5", "steps": "#17705F",
    "warm": "#C26D3D", "minimal": "#20242E", "metrics": "#3348C5",
    "qa": "#5B6FB8", "invite": "#B18D3F", "checklist": "#17705F",
    "twocol": "#4A5A78", "signature": "#1C2333",
    "interview_formal": "#0B1A2F", "interview_video": "#17705F",
    "interview_reschedule": "#C26D3D",
}


def _template_thumbnail(subject: str, body_html: str, accent: str) -> QPixmap:
    """把模板 HTML 渲染成真实缩略图（与预览同一份渲染）。

    失败时降级为纯色占位图，绝不让画廊崩掉。
    """
    width, height = 520, 620
    try:
        doc = QTextDocument()
        doc.setDocumentMargin(0)
        safe_subject = html_lib.escape(subject or "（无主题）")
        doc.setHtml(
            '<div style="font-family:\'Microsoft YaHei\',sans-serif;">'
            '<p style="margin:12px 16px 2px;font-size:12px;color:#8a919f;">'
            '发件人：info_1949@163.com</p>'
            '<p style="margin:0 16px 12px;font-size:17px;font-weight:700;'
            f'color:#1c2333;">{safe_subject}</p>'
            + qt_preview_html(body_html) + "</div>")
        doc.setPageSize(QSizeF(width, 10000))
        image = QImage(width, height, QImage.Format.Format_ARGB32)
        image.fill(QColor("#EEF0F3"))
        painter = QPainter(image)
        doc.drawContents(painter, QRectF(0, 0, width, height))
        painter.end()
        pixmap = QPixmap.fromImage(image)
        if pixmap.isNull():
            raise ValueError("thumbnail render returned null")
        return pixmap
    except Exception:
        logger.exception("模板缩略图生成失败，使用色块占位")
        pixmap = QPixmap(width, height)
        pixmap.fill(QColor(accent or "#8A919F"))
        return pixmap


class TemplateGalleryCard(QFrame):
    """模板库画廊卡：真实缩略预览图 + 模板名字，hover 放大。

    保留 setChecked/isChecked 接口，兼容原样式按钮的选中逻辑。
    """

    def __init__(self, name: str, accent: str, on_click,
                 actions: list | None = None, parent=None,
                 on_hover=None) -> None:
        super().__init__(parent)
        self.template_name = name
        self._accent = accent or "#8A919F"
        self._on_click = on_click
        self._on_hover = on_hover
        self._checked = False
        self._hovered = False
        self._base_geometry: QRect | None = None
        self._pixmap: QPixmap | None = None
        self.setObjectName("templateGalleryCard")
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.setToolTip(f"应用「{name}」（不自动保存）")
        from PySide6.QtWidgets import QGraphicsDropShadowEffect
        self._shadow = QGraphicsDropShadowEffect(self)
        self._shadow.setBlurRadius(14)
        self._shadow.setOffset(0, 4)
        self._shadow.setColor(QColor(28, 35, 51, 42))
        self.setGraphicsEffect(self._shadow)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(7)
        self.thumb = QLabel()
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setFixedHeight(230)
        self.thumb.setSizePolicy(QSizePolicy.Policy.Ignored,
                                 QSizePolicy.Policy.Fixed)
        self._painted_key = None
        self.thumb.setStyleSheet(
            "background: #EEF0F3; border: 1px solid #E6E9EF;"
            "border-radius: 12px;")
        layout.addWidget(self.thumb)
        self.name_label = QLabel(name)
        self.name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name_label.setWordWrap(True)
        self.name_label.setMinimumHeight(24)
        layout.addWidget(self.name_label)
        self.action_buttons: list[QPushButton] = []
        if actions:
            row = QHBoxLayout()
            row.setSpacing(6)
            for text, handler in actions:
                button = QPushButton(text)
                if text == "删除":
                    _set_class(button, "danger")
                button.setFixedHeight(30)
                button.clicked.connect(handler)
                self.action_buttons.append(button)
                row.addWidget(button, 1)
            layout.addLayout(row)
        self.badge = QLabel("✓ 当前", self)
        self.badge.setStyleSheet(
            "background: #3348C5; color: #FFFFFF; border-radius: 10px;"
            "padding: 3px 10px; font-size: 12px; font-weight: 700;")
        self.badge.adjustSize()
        self.badge.setVisible(False)
        self._restyle()

    # 兼容原样式按钮接口
    def setChecked(self, checked: bool) -> None:  # noqa: N802
        self._checked = bool(checked)
        self.badge.setVisible(self._checked)
        self._restyle()

    def isChecked(self) -> bool:  # noqa: N802
        return self._checked

    def set_thumbnail(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self._paint_thumb()

    def _paint_thumb(self) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            placeholder = QPixmap(520, 620)
            placeholder.fill(QColor(self._accent))
            self._pixmap = placeholder
        size = self.thumb.size()
        if size.width() < 10 or size.height() < 10:
            size = QSize(220, 240)
        zoom = 1.07 if self._hovered else 1.0
        scaled = self._pixmap.scaled(
            int(size.width() * zoom), int(size.height() * zoom),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation)
        x = max(0, (scaled.width() - size.width()) // 2)
        key = (id(self._pixmap), size.width(), size.height(), zoom)
        if key == self._painted_key:
            return
        self._painted_key = key
        self.thumb.setPixmap(scaled.copy(x, 0, size.width(), size.height()))

    def _restyle(self) -> None:
        if self._checked:
            border, width = "#3348C5", 2
        elif self._hovered:
            border, width = "#7C8BD8", 2
        else:
            border, width = "#E2E5EB", 1
        self.setStyleSheet(
            "QFrame#templateGalleryCard { background: #FFFFFF;"
            f" border: {width}px solid {border}; border-radius: 16px; }}")
        self.name_label.setStyleSheet(
            "font-size: 15px; font-weight: 700; background: transparent;"
            f"color: {'#3348C5' if (self._checked or self._hovered) else '#262C3A'};")

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.badge.move(max(8, self.width() - self.badge.width() - 14), 14)
        self.badge.raise_()
        if self._pixmap is not None:
            self._paint_thumb()

    def enterEvent(self, event) -> None:  # noqa: N802
        super().enterEvent(event)
        self._hovered = True
        if self._base_geometry is None:
            self._base_geometry = QRect(self.geometry())
        self.raise_()
        self._shadow.setBlurRadius(34)
        self._shadow.setOffset(0, 10)
        self._shadow.setColor(QColor(28, 35, 51, 78))
        self._restyle()
        self._paint_thumb()
        if self._on_hover is not None:
            self._on_hover(self, True)

    def leaveEvent(self, event) -> None:  # noqa: N802
        super().leaveEvent(event)
        self._hovered = False
        self._shadow.setBlurRadius(14)
        self._shadow.setOffset(0, 4)
        self._shadow.setColor(QColor(28, 35, 51, 42))
        self._restyle()
        self._paint_thumb()
        if self._on_hover is not None:
            self._on_hover(self, False)

    def reset_base_geometry(self) -> None:
        """网格重排后刷新 hover 放大的基准位置。"""
        if not self._hovered:
            self._base_geometry = None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        super().mousePressEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self._on_click()


def _mask_email(email: str) -> str:
    if "@" not in email:
        return email
    name, domain = email.split("@", 1)
    shown = name[:2] if len(name) > 2 else name[:1]
    return f"{shown}***@{domain}"


def _format_size(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / 1024 / 1024:.1f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.0f} KB"
    return f"{num_bytes} B"


def _spin_widget(spin: QSpinBox, min_width: int = 104) -> QWidget:
    """数字输入框 + 两侧步进按钮。原生上下小按钮在 Windows 上会挤压数字，
    改为隐藏按钮、数字居中、两侧大按钮步进，3-5 位数字完整显示。"""
    spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
    spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
    spin.setMinimumWidth(min_width)
    spin.setMinimumHeight(40)
    container = QWidget()
    row = QHBoxLayout(container)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    minus = QPushButton("−")
    _set_class(minus, "stepBtn")
    minus.setToolTip("减少")
    plus = QPushButton("+")
    _set_class(plus, "stepBtn")
    plus.setToolTip("增加")
    minus.clicked.connect(spin.stepDown)
    plus.clicked.connect(spin.stepUp)
    row.addWidget(minus)
    row.addWidget(spin, 1)
    row.addWidget(plus)
    container.setMaximumWidth(min_width + 92)
    return container


def _asset_path(name: str) -> Path | None:
    for base in (Path(getattr(sys, "_MEIPASS", "")),
                 Path(__file__).resolve().parents[2]):
        path = base / "assets" / name
        if path.exists():
            return path
    return None


def _app_icon() -> QIcon:
    path = _asset_path("icon.png")
    return QIcon(str(path)) if path else QIcon()


def _app_style() -> str:
    """APP_STYLE + 下拉箭头/勾选标记图片（路径运行时解析，打包后同样有效）。"""
    extra = ""
    arrow = _asset_path("arrow-down.png")
    if arrow:
        url = arrow.as_posix()
        extra += (f'QComboBox::down-arrow {{ image: url("{url}");'
                  " width: 15px; height: 15px; }")
    check = _asset_path("check.png")
    if check:
        url = check.as_posix()
        extra += (f'QCheckBox::indicator:checked {{ image: url("{url}"); }}')
    return APP_STYLE + extra


def _nav_icon(kind: str) -> QIcon:
    """自绘几何线图标（深色侧栏用），不依赖 emoji/字体符号。"""
    pix = QPixmap(40, 40)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor("#C7D6EA"), 3)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    if kind == "home":
        p.drawPolyline([_pt(8, 20), _pt(20, 9), _pt(32, 20)])
        p.drawRect(12, 19, 16, 13)
    elif kind == "doc":
        p.drawRect(11, 7, 18, 26)
        p.drawLine(15, 15, 25, 15); p.drawLine(15, 21, 25, 21); p.drawLine(15, 27, 22, 27)
    elif kind == "inbox":
        p.drawRect(8, 12, 24, 20)
        p.drawPolyline([_pt(8, 24), _pt(15, 24), _pt(18, 28), _pt(22, 28), _pt(25, 24), _pt(32, 24)])
        p.drawLine(20, 6, 20, 16); p.drawPolyline([_pt(15, 12), _pt(20, 17), _pt(25, 12)])
    elif kind == "send":
        p.drawPolyline([_pt(7, 20), _pt(33, 8), _pt(24, 33), _pt(18, 24), _pt(7, 20)])
        p.drawLine(18, 24, 33, 8)
    elif kind == "list":
        for y in (12, 20, 28):
            p.drawLine(16, y, 32, y)
            p.drawEllipse(_pt(10, y), 2, 2)
    else:  # gear: circle + spokes
        p.drawEllipse(_pt(20, 20), 6, 6)
        for x1, y1, x2, y2 in [(20,7,20,12),(20,28,20,33),(7,20,12,20),(28,20,33,20),
                               (11,11,14,14),(26,26,29,29),(29,11,26,14),(14,26,11,29)]:
            p.drawLine(x1, y1, x2, y2)
    p.end()
    return QIcon(pix)


def _pt(x: int, y: int):
    from PySide6.QtCore import QPoint
    return QPoint(x, y)


class FuncWorker(QThread):
    """在后台线程跑一个函数；fn(progress_emit) -> result。"""

    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int, str)
    progress_info = Signal(dict)

    def __init__(self, fn: Callable) -> None:
        super().__init__()
        self._fn = fn

    def run(self) -> None:  # noqa: D102
        try:
            result = self._fn(self.progress.emit, self.progress_info.emit)
        except Exception as exc:  # 界面层统一提示，不崩溃
            logger.exception("后台任务失败")
            self.failed.emit(str(exc) or type(exc).__name__)
            return
        self.done.emit(result)


class AccountForm(QWidget):
    """单个邮箱设置表单（首次设置页用两个，设置页复用一个）。"""

    saved = Signal(str)  # slot

    def __init__(
        self, db: Database, store: SecretStore, slot: str, show_title: bool = True
    ) -> None:
        super().__init__()
        self.db = db
        self.store = store
        self.slot = slot
        self._worker: FuncWorker | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        header = QHBoxLayout()
        self.card_title = QLabel("邮箱")
        _set_class(self.card_title, "cardTitle")
        self.card_title.setVisible(show_title)
        header.addWidget(self.card_title)
        header.addStretch(1)
        self.badge_label = QLabel("未保存")
        _set_class(self.badge_label, "badge")
        self.badge_label.setProperty("state", "idle")
        header.addWidget(self.badge_label)
        outer.addLayout(header)

        layout = QFormLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(14)
        layout.setVerticalSpacing(13)
        layout.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.email_edit = QLineEdit()
        self.email_edit.setStyleSheet("font-size: 13px;")
        self.email_edit.setPlaceholderText("例如 name@163.com")
        self.code_edit = QLineEdit()
        self.code_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.code_edit.setPlaceholderText("SMTP 授权码（不是登录密码）")
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("填邮箱后自动识别，也可手填")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(465)
        self.ssl_check = QCheckBox("SSL 直连（465 端口）")
        self.ssl_check.setChecked(True)
        self.ssl_check.setToolTip("不勾选则使用 STARTTLS（587 端口）")
        self.save_button = QPushButton("保存并测试连接")
        _set_class(self.save_button, "primary")
        self.save_button.setMinimumHeight(40)
        self.save_button.clicked.connect(self._on_save)
        self.email_edit.editingFinished.connect(self._autofill_preset)
        self.email_edit.returnPressed.connect(self._on_save)
        self.code_edit.returnPressed.connect(self._on_save)

        layout.addRow("邮箱地址", self.email_edit)
        layout.addRow("SMTP 授权码", self.code_edit)
        layout.addRow("SMTP 服务器", self.host_edit)
        layout.addRow("端口", _spin_widget(self.port_spin, 120))
        layout.addRow("", self.ssl_check)
        outer.addLayout(layout)
        outer.addWidget(self.save_button)
        self.status_label = QLabel("")
        _set_class(self.status_label, "muted")
        self.status_label.setWordWrap(True)
        self.status_label.setMinimumHeight(20)
        outer.addWidget(self.status_label)
        self.reload()

    def _set_badge(self, text: str, state: str) -> None:
        self.badge_label.setText(text)
        self.badge_label.setProperty("state", state)
        _repolish(self.badge_label)

    def set_slot(self, slot: str) -> None:
        self.slot = slot
        self.reload()

    def reload(self) -> None:
        account = self.db.get_account(self.slot)
        if account:
            self.card_title.setText(_short_email(account.email, 36))
            self.card_title.setToolTip(account.email)
            self.email_edit.setText(account.email)
            self.email_edit.setCursorPosition(0)
            self.host_edit.setText(account.smtp_host)
            self.host_edit.setCursorPosition(0)
            self.port_spin.setValue(account.smtp_port)
            self.ssl_check.setChecked(account.use_ssl)
            self.code_edit.clear()
            self.code_edit.setPlaceholderText("已保存（留空表示不修改授权码）")
            self._set_badge("已保存", "success")
            self.status_label.setText(f"已保存：{display_name(account.email)}（{account.configured_at}）")
            self.status_label.setToolTip(account.email)
        else:
            self.card_title.setText("邮箱")
            self.card_title.setToolTip("")
            self.email_edit.clear()
            self.host_edit.clear()
            self.code_edit.clear()
            self.code_edit.setPlaceholderText("SMTP 授权码（不是登录密码）")
            self._set_badge("未保存", "idle")
            self.status_label.setText("")

    def _autofill_preset(self) -> None:
        preset = detect_smtp(self.email_edit.text())
        if preset:
            self.host_edit.setText(preset.host)
            self.port_spin.setValue(preset.port)
            self.ssl_check.setChecked(preset.use_ssl)
            self._set_badge("待保存", "busy")
            self.status_label.setText("服务器已自动填写。")
        elif "@" in self.email_edit.text():
            self.status_label.setText(
                "未能自动识别该邮箱的 SMTP 服务器，请手填（可在邮箱设置里查 SMTP 地址）。"
            )

    def _on_save(self) -> None:
        email = self.email_edit.text().strip()
        host = self.host_edit.text().strip()
        code = self.code_edit.text().strip()
        if "@" not in email:
            QMessageBox.warning(self, "提示", "请先填写正确的邮箱地址。")
            return
        if not host:
            self._autofill_preset()
            host = self.host_edit.text().strip()
            if not host:
                QMessageBox.warning(self, "提示", "请填写 SMTP 服务器地址。")
                return
        if not code:
            code = self.store.get(self.slot, email) or ""
            if not code:
                QMessageBox.warning(
                    self, "提示",
                    "请填写 SMTP 授权码。注意：是邮箱设置里开启 SMTP 后生成的授权码，"
                    "不是邮箱登录密码。",
                )
                return
        existing = self.db.get_account(self.slot)
        if existing and existing.email.strip().lower() != email.lower():
            answer = QMessageBox.question(
                self, "替换邮箱",
                f"将 {existing.email} 替换为 {email}？\n"
                "原邮箱的模板、名单和记录会保留但不再显示，新邮箱使用全新工作区。",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        account = Account(
            slot=self.slot, email=email, smtp_host=host,
            smtp_port=self.port_spin.value(), use_ssl=self.ssl_check.isChecked(),
        )
        self.save_button.setEnabled(False)
        self._set_badge("测试中", "busy")
        self.status_label.setText("正在测试连接，请稍候……")

        def task(_progress, _info):
            ok, message = test_connection(account, code)
            if ok:
                self.store.set(self.slot, email, code)
                self.db.save_account(account)
            return ok, message

        self._worker = FuncWorker(task)
        self._worker.done.connect(self._on_test_done)
        self._worker.failed.connect(
            lambda msg: self._on_test_done((False, f"测试失败：{msg}"))
        )
        self._worker.start()

    def _on_test_done(self, result) -> None:
        ok, message = result
        self.save_button.setEnabled(True)
        if ok:
            self.code_edit.clear()
            self.reload()
            self._set_badge("已保存", "success")
            self.status_label.setText(f"✓ {message}已保存。")
            self.saved.emit(self.slot)
        else:
            self._set_badge("未通过", "error")
            self.status_label.setText(f"✗ {message}")
            QMessageBox.warning(self, "连接测试未通过", message)


class SetupPage(QWidget):
    """首次打开：两个相同表单，都保存成功后才能下一步。"""

    finished = Signal()

    def __init__(self, db: Database, store: SecretStore) -> None:
        super().__init__()
        self.db = db
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 20, 28, 20)
        outer.addStretch(1)

        center_row = QHBoxLayout()
        center_row.addStretch(1)
        container = QWidget()
        container.setMaximumWidth(980)
        container.setMinimumWidth(760)
        box = QVBoxLayout(container)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(16)

        title = QLabel(f"{APP_NAME} · 首次设置")
        _set_class(title, "appTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(title)

        forms_row = QHBoxLayout()
        forms_row.setSpacing(18)
        self.forms: dict[str, AccountForm] = {}
        for slot in SLOTS:
            card = QFrame()
            _set_class(card, "card")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(22, 18, 22, 18)
            form = AccountForm(db, store, slot)
            form.saved.connect(self._refresh_next)
            self.forms[slot] = form
            card_layout.addWidget(form)
            forms_row.addWidget(card, 1)
        box.addLayout(forms_row)

        bottom = QFrame()
        _set_class(bottom, "card")
        bottom_layout = QHBoxLayout(bottom)
        bottom_layout.setContentsMargins(20, 14, 20, 14)
        bottom_layout.setSpacing(16)
        self.next_hint = QLabel("尚未添加邮箱")
        _set_class(self.next_hint, "muted")
        self.next_button = QPushButton("下一步，进入首页")
        _set_class(self.next_button, "primary")
        self.next_button.setMinimumSize(190, 42)
        self.next_button.setEnabled(False)
        self.next_button.clicked.connect(self.finished.emit)
        bottom_layout.addWidget(self.next_hint)
        bottom_layout.addStretch(1)
        bottom_layout.addWidget(self.next_button)
        box.addWidget(bottom)

        center_row.addWidget(container, 10)
        center_row.addStretch(1)
        outer.addLayout(center_row)
        outer.addStretch(1)
        self._refresh_next()

    def _refresh_next(self, _slot: str = "") -> None:
        ready = self.db.any_account_configured()
        self.next_button.setEnabled(ready)
        saved = self.db.configured_slots()
        self.next_hint.setText(f"已添加 {len(saved)} 个邮箱" if saved else "尚未添加邮箱")


def _stat_card(title: str) -> tuple[QFrame, QLabel]:
    card = QFrame()
    _set_class(card, "card")
    card.setMinimumHeight(72)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(4)
    label = QLabel(title)
    _set_class(label, "statLabel")
    label.setAlignment(Qt.AlignmentFlag.AlignLeft)
    value = QLabel("0")
    _set_class(value, "statValue")
    value.setAlignment(Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(label)
    layout.addWidget(value)
    layout.addStretch(1)
    return card, value


class OverviewPage(QWidget):
    def __init__(self, window: "MainWindow") -> None:
        super().__init__()
        self.win = window
        layout = QVBoxLayout(self)
        self.title = QLabel("首页总览")
        _set_class(self.title, "pageTitle")
        layout.addWidget(self.title)
        grid = QGridLayout()
        self.cards: dict[str, QLabel] = {}
        for index, (key, label) in enumerate(
            [
                ("total", "名单总数"), ("sent", "已发送"),
                ("pending", "待发送"), ("failed", "发送失败"),
                ("duplicate", "重复"), ("conflict", "跨邮箱冲突"),
                ("uncertain", "状态不确定"), ("today_sent", "今日已发"),
            ]
        ):
            box, value = _stat_card(label)
            box.setCursor(Qt.CursorShape.PointingHandCursor)
            box.setToolTip("点击查看名单明细")
            box.setProperty("stat_key", key)
            box.installEventFilter(self)
            self.cards[key] = value
            grid.addWidget(box, index // 4, index % 4)
        layout.addLayout(grid)
        detail_card = QFrame()
        _set_class(detail_card, "card")
        detail_layout = QVBoxLayout(detail_card)
        detail_layout.setContentsMargins(18, 14, 18, 14)
        self.detail = QLabel("")
        _set_class(self.detail, "muted")
        self.detail.setWordWrap(True)
        detail_layout.addWidget(self.detail)
        layout.addWidget(detail_card)
        actions_card = QFrame()
        _set_class(actions_card, "card")
        actions_layout = QVBoxLayout(actions_card)
        actions_layout.setContentsMargins(18, 14, 18, 16)
        actions_layout.setSpacing(10)
        actions_title = QLabel("常用操作")
        _set_class(actions_title, "cardTitle")
        actions_layout.addWidget(actions_title)
        actions_hint = QLabel("")
        _set_class(actions_hint, "muted")
        actions_layout.addWidget(actions_hint)
        actions_row = QHBoxLayout()
        for text, row in (("提取简历", 2), ("批量发邮件", 3), ("编辑邮件模板", 1), ("查看发送记录", 4)):
            btn = QPushButton(text)
            if text == "批量发邮件":
                _set_class(btn, "primary")
            btn.clicked.connect(lambda _=False, r=row: self.win.nav.setCurrentRow(r))
            actions_row.addWidget(btn)
        actions_row.addStretch(1)
        actions_layout.addLayout(actions_row)
        layout.addWidget(actions_card)
        layout.addStretch(1)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == event.Type.MouseButtonRelease:
            key = obj.property("stat_key")
            if key:
                batch_page = self.win.pages[3]
                status_map = {
                    "total": "", "sent": "sent", "pending": "pending",
                    "failed": "failed_permanent", "duplicate": "duplicate",
                    "conflict": "conflict", "uncertain": "uncertain",
                    "today_sent": "sent",
                }
                wanted = status_map.get(key, "")
                combo = batch_page.recipient_status_filter
                for i in range(combo.count()):
                    if combo.itemData(i) == wanted:
                        combo.setCurrentIndex(i)
                        break
                batch_page.recipient_search.clear()
                self.win.nav.setCurrentRow(3)
                return True
        return super().eventFilter(obj, event)

    def refresh(self) -> None:
        slot = self.win.slot
        stats = self.win.db.stats(slot)
        stats["failed"] = stats["failed_permanent"] + stats["failed_transient"]
        for key, label in self.cards.items():
            label.setText(f"{stats.get(key, 0):,}")
        lines = []
        if stats["uncertain"]:
            lines.append(
                f"⚠ 有 {stats['uncertain']} 封状态不确定：可能已经发送成功，"
                "不要直接重发，以免对方收到两封。请到「批量发邮件」页人工确认后"
                "再处理，软件不会自动重发。"
            )
        extract = self.win.db.last_extract_batch(slot)
        if extract:
            lines.append(
                f"最近提取：{extract['zip_name']}，共 {extract['total']} 份，"
                f"成功 {extract['included']}，重复 {extract['duplicate']}，"
                f"需复核 {extract['review']}，未纳入 {extract['excluded']}。"
            )
        batches = self.win.db.list_batches(slot, limit=1)
        if batches:
            b = batches[0]
            lines.append(
                f"最近发送批次：{b['started_at']}，计划 {b['planned']}，"
                f"成功 {b['succeeded']}，失败 {b['failed']}，状态 "
                f"{ {'finished': '已完成', 'stopped': '已停止', 'error': '出错', 'rate_limited': '限流暂停', 'uncertain_stopped': '状态不确定', 'running': '发送中'}.get(b['status'], b['status']) }。"
            )
        self.detail.setText("\n".join(lines) or "暂无名单。")


class TemplatePage(QWidget):
    """邮件模板：左可视化编辑、右实时预览；默认不出现 HTML 代码。

    三种来源模式：
    - visual：结构化字段 + 富文本正文生成 HTML（内置模板/新编辑）；
    - legacy：旧模板原样保留（HTML 在高级区、预览渲染原 HTML），
      一旦改可视化字段即转为 visual 生成，不丢正文；
    - advanced：高级区手改 HTML 后以代码为准，纯文本自动同步。
    """

    def __init__(self, window: "MainWindow") -> None:
        super().__init__()
        self.win = window
        self._worker: FuncWorker | None = None
        self._attachment_path = ""
        self._attachment_name = ""
        self._style_buttons: dict[str, TemplateGalleryCard] = {}
        self._design = TemplateDesign()
        self._mode = "visual"
        self._legacy_text = ""
        self._legacy_html = ""
        self._body_exact_html = ""
        self._body_touched = False
        self._loading = False
        self._loaded_snapshot: tuple = ()
        self._pre_apply_state: tuple | None = None
        self._template_name = ""

        layout = QVBoxLayout(self)
        layout.setSpacing(7)
        title_row = QHBoxLayout()
        self.title = QLabel("邮件模板")
        _set_class(self.title, "pageTitle")
        title_row.addWidget(self.title)
        title_row.addStretch(1)
        self.library_button = QPushButton("模板库")
        self.library_button.setFixedHeight(36)
        self.library_button.clicked.connect(self._toggle_library)
        title_row.addWidget(self.library_button)
        self.dirty_badge = QLabel("已保存")
        _set_class(self.dirty_badge, "badge")
        self.dirty_badge.setProperty("state", "success")
        title_row.addWidget(self.dirty_badge)
        layout.addLayout(title_row)

        self._build_library_drawer()

        split = QHBoxLayout()
        split.setSpacing(12)

        # ---------- 左：可视化编辑（可滚动） ----------
        edit_card = QFrame()
        _set_class(edit_card, "card")
        edit_outer = QVBoxLayout(edit_card)
        edit_outer.setContentsMargins(16, 12, 16, 12)
        edit_outer.setSpacing(7)
        edit_head = QHBoxLayout()
        edit_title = QLabel("编辑")
        _set_class(edit_title, "cardTitle")
        edit_head.addWidget(edit_title)
        edit_head.addStretch(1)
        self.word_count = QLabel("")
        _set_class(self.word_count, "muted")
        edit_head.addWidget(self.word_count)
        self.undo_apply_button = QPushButton("撤销应用")
        self.undo_apply_button.setFixedHeight(34)
        self.undo_apply_button.setEnabled(False)
        self.undo_apply_button.clicked.connect(self._undo_apply)
        edit_head.addWidget(self.undo_apply_button)
        edit_outer.addLayout(edit_head)

        scroll = QScrollArea()
        scroll.setObjectName("templateEditScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumHeight(220)
        scroll.setSizePolicy(QSizePolicy.Policy.Expanding,
                             QSizePolicy.Policy.Expanding)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        form_widget = QWidget()
        form_widget.setObjectName("templateEditForm")
        form_widget.setSizePolicy(QSizePolicy.Policy.Expanding,
                                  QSizePolicy.Policy.Minimum)
        form_layout = QVBoxLayout(form_widget)
        form_layout.setContentsMargins(0, 2, 14, 8)
        form_layout.setSpacing(10)
        form_layout.setSizeConstraint(
            QLayout.SizeConstraint.SetMinAndMaxSize)
        scroll.setWidget(form_widget)
        self.edit_scroll = scroll
        self.edit_form_widget = form_widget
        edit_outer.addWidget(scroll, 1)

        def field(label: str, widget: QWidget, layout=None,
                  multiline: bool = False) -> QWidget:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            lab = QLabel(label)
            lab.setFixedWidth(88)
            lab.setWordWrap(True)
            lab.setAlignment(
                Qt.AlignmentFlag.AlignRight
                | (Qt.AlignmentFlag.AlignTop if multiline
                   else Qt.AlignmentFlag.AlignVCenter))
            if multiline:
                lab.setContentsMargins(0, 9, 0, 0)
            row.addWidget(lab)
            widget.setSizePolicy(QSizePolicy.Policy.Expanding,
                                 QSizePolicy.Policy.Fixed)
            row.addWidget(widget, 1)
            holder = QWidget()
            holder.setLayout(row)
            holder.setSizePolicy(QSizePolicy.Policy.Expanding,
                                 QSizePolicy.Policy.Fixed)
            (layout or form_layout).addWidget(holder)
            return widget

        def line(placeholder: str = "") -> QLineEdit:
            edit = QLineEdit()
            edit.setMinimumHeight(38)
            if placeholder:
                edit.setPlaceholderText(placeholder)
            edit.textChanged.connect(self._on_visual_edited)
            return edit

        self.subject_edit = field("邮件主题", line("可用变量 {name}，或 {Excel列名} 如 {职位}"))
        self.eyebrow_edit = field("头图小字", line("如公司名，可留空"))
        self.header_title_edit = field("头图标题", line())
        self.header_subtitle_edit = field("头图副标题", line("可留空"))
        self.greeting_edit = field("称呼", line("{name}您好："))

        notice_row = QHBoxLayout()
        notice_row.setSpacing(10)
        notice_lab = QLabel("提示框")
        notice_lab.setFixedWidth(88)
        notice_lab.setAlignment(Qt.AlignmentFlag.AlignRight
                                | Qt.AlignmentFlag.AlignVCenter)
        notice_row.addWidget(notice_lab)
        self.notice_check = QCheckBox("显示提示框")
        self.notice_check.toggled.connect(self._on_visual_edited)
        notice_row.addWidget(self.notice_check)
        notice_row.addStretch(1)
        form_layout.addLayout(notice_row)
        self.notice_title_edit = field("提示标题", line())
        self.notice_body_edit = QPlainTextEdit()
        self.notice_body_edit.setMinimumHeight(104)
        self.notice_body_edit.setFixedHeight(108)
        self.notice_body_edit.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.notice_body_edit.textChanged.connect(self._on_visual_edited)
        field("提示内容", self.notice_body_edit, multiline=True)


        # 面试信息区：仅面试邀请模板显示，时间/地点等逐项可视化填写
        self.info_box = QFrame()
        _set_class(self.info_box, "card")
        info_layout = QVBoxLayout(self.info_box)
        info_layout.setContentsMargins(12, 12, 12, 12)
        info_layout.setSpacing(10)
        info_head = QLabel("面试信息")
        _set_class(info_head, "cardTitle")
        info_layout.addWidget(info_head)
        self.info_title_edit = field("信息标题", line("面试信息"),
                                     layout=info_layout)
        self.event_time_edit = field("面试时间", line("[面试时间]"),
                                     layout=info_layout)
        self.event_place_edit = field("地点/方式", line("[面试地点]"),
                                      layout=info_layout)
        self.event_contact_edit = field("联系人", line("[联系人]"),
                                        layout=info_layout)
        self.event_phone_edit = field("联系电话", line("[联系电话]"),
                                      layout=info_layout)
        self.meeting_link_edit = field("会议链接", line("[会议链接]"),
                                       layout=info_layout)
        self.event_materials_edit = QPlainTextEdit()
        self.event_materials_edit.setMinimumHeight(72)
        self.event_materials_edit.setFixedHeight(76)
        self.event_materials_edit.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.event_materials_edit.textChanged.connect(self._on_visual_edited)
        field("携带材料", self.event_materials_edit, layout=info_layout,
              multiline=True)
        self.info_box.setVisible(False)
        form_layout.addWidget(self.info_box)

        body_label_row = QHBoxLayout()
        body_lab = QLabel("正文")
        body_lab.setFixedWidth(88)
        body_lab.setAlignment(Qt.AlignmentFlag.AlignRight
                              | Qt.AlignmentFlag.AlignVCenter)
        body_label_row.addWidget(body_lab)
        body_label_row.addStretch(1)
        form_layout.addLayout(body_label_row)
        toolbar = QGridLayout()
        toolbar.setContentsMargins(98, 0, 0, 0)
        toolbar.setSpacing(6)
        self._toolbar_buttons: dict[str, QPushButton] = {}
        for key, label, tip in (
            ("bold", "B", "加粗"), ("size_up", "A+", "字号加大"),
            ("size_down", "A−", "字号减小"), ("color", "颜色", "文字颜色"),
            ("left", "左对齐", "左对齐"), ("center", "居中", "居中对齐"),
            ("list", "列表", "项目列表"), ("link", "链接", "插入链接"),
        ):
            btn = QPushButton(label)
            btn.setFixedHeight(32)
            btn.setToolTip(tip)
            if key == "bold":
                btn.setCheckable(True)
                font = btn.font(); font.setBold(True); btn.setFont(font)
            btn.clicked.connect(
                lambda _=False, k=key: self._rich_action(k))
            btn.setMinimumWidth(58)
            self._toolbar_buttons[key] = btn
            index = len(self._toolbar_buttons) - 1
            toolbar.addWidget(btn, index // 4, index % 4)
        form_layout.addLayout(toolbar)
        self.var_grid = QGridLayout()
        self.var_grid.setContentsMargins(98, 0, 0, 0)
        self.var_grid.setSpacing(6)
        form_layout.addLayout(self.var_grid)
        self.body_edit = QTextEdit()
        self.body_edit.setMinimumHeight(240)
        self.body_edit.setFixedHeight(264)
        self.body_edit.setAcceptRichText(True)
        self.body_edit.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.body_edit.textChanged.connect(self._on_body_edited)
        field("正文内容", self.body_edit, multiline=True)

        button_row = QHBoxLayout()
        button_row.setSpacing(10)
        button_lab = QLabel("按钮")
        button_lab.setFixedWidth(88)
        button_lab.setAlignment(Qt.AlignmentFlag.AlignRight
                                | Qt.AlignmentFlag.AlignVCenter)
        button_row.addWidget(button_lab)
        self.button_check = QCheckBox("显示按钮")
        self.button_check.toggled.connect(self._on_visual_edited)
        button_row.addWidget(self.button_check)
        button_row.addStretch(1)
        form_layout.addLayout(button_row)
        self.button_text_edit = field("按钮文字", line())
        self.button_url_edit = field("按钮链接", line("https://…"))
        self.footer_edit = QPlainTextEdit()
        self.footer_edit.setMinimumHeight(96)
        self.footer_edit.setFixedHeight(100)
        self.footer_edit.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.footer_edit.textChanged.connect(self._on_visual_edited)
        field("页脚", self.footer_edit, multiline=True)

        # 高级区：默认折叠，HTML 代码与纯文本版都在这里
        self.advanced_toggle = QPushButton("高级：查看 HTML / 纯文本版 ▸")
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.setFixedHeight(34)
        self.advanced_toggle.toggled.connect(self._toggle_advanced)
        form_layout.addWidget(self.advanced_toggle)
        self.advanced_box = QWidget()
        advanced_layout = QVBoxLayout(self.advanced_box)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        advanced_layout.setSpacing(7)
        advanced_layout.addWidget(QLabel("HTML 代码（手改后以代码为准）"))
        self.advanced_html_edit = QPlainTextEdit()
        self.advanced_html_edit.setMinimumHeight(220)
        self.advanced_html_edit.setFixedHeight(228)
        self.advanced_html_edit.textChanged.connect(self._on_advanced_edited)
        advanced_layout.addWidget(self.advanced_html_edit)
        advanced_layout.addWidget(QLabel("纯文本版（自动生成，可微调）"))
        self.plain_text_edit = QPlainTextEdit()
        self.plain_text_edit.setMinimumHeight(160)
        self.plain_text_edit.setFixedHeight(168)
        self.plain_text_edit.textChanged.connect(self._on_plain_edited)
        advanced_layout.addWidget(self.plain_text_edit)
        self.advanced_box.setVisible(False)
        form_layout.addWidget(self.advanced_box)
        form_layout.addStretch(1)

        attach_row = QHBoxLayout()
        attach_row.setSpacing(10)
        self.attachment_label = QLabel("附件：无")
        self.attachment_label.setWordWrap(True)
        choose = QPushButton("选择附件")
        choose.setFixedHeight(36)
        choose.clicked.connect(self._choose_attachment)
        clear = QPushButton("清除附件")
        clear.setFixedHeight(36)
        clear.clicked.connect(self._clear_attachment)
        attach_row.addWidget(self.attachment_label, 1)
        attach_row.addWidget(choose)
        attach_row.addWidget(clear)
        edit_outer.addLayout(attach_row)
        buttons = QGridLayout()
        buttons.setSpacing(8)
        for index, (text, handler) in enumerate([
            ("保存模板", self._save),
            ("发测试邮件", self._send_test),
            ("导入模板", self._import_old_template),
            ("保存到模板库", self._save_as_my_template),
        ]):
            button = QPushButton(text)
            button.setMinimumHeight(34)
            if text == "保存模板":
                _set_class(button, "primary")
            button.clicked.connect(handler)
            buttons.addWidget(button, index // 4, index % 4)
        edit_outer.addLayout(buttons)
        edit_card.setMinimumWidth(0)
        split.addWidget(edit_card, 55)

        # ---------- 右：实时预览 ----------
        preview_card = QFrame()
        _set_class(preview_card, "card")
        preview_layout = QVBoxLayout(preview_card)
        preview_layout.setContentsMargins(16, 12, 16, 12)
        preview_layout.setSpacing(7)
        preview_head = QHBoxLayout()
        preview_title = QLabel("实时预览")
        _set_class(preview_title, "cardTitle")
        preview_head.addWidget(preview_title)
        preview_head.addStretch(1)
        preview_layout.addLayout(preview_head)

        mail_card = QFrame()
        mail_card.setObjectName("mailCard")
        mail_card.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        mail_card.setStyleSheet(
            "QFrame#mailCard { background: #FFFFFF; border: 1px solid #E2E5EB;"
            " border-radius: 12px; }")
        mail_layout = QVBoxLayout(mail_card)
        mail_layout.setContentsMargins(0, 0, 0, 0)
        mail_layout.setSpacing(0)
        mail_head = QVBoxLayout()
        mail_head.setContentsMargins(18, 14, 18, 10)
        mail_head.setSpacing(5)
        self.preview_from = QLabel("发件人：—")
        _set_class(self.preview_from, "muted")
        self.preview_from.setWordWrap(True)
        self.preview_subject = QLabel("（无主题）")
        self.preview_subject.setStyleSheet(
            "font-size: 16px; font-weight: 700; color: #1C2333;")
        self.preview_subject.setWordWrap(True)
        mail_head.addWidget(self.preview_from)
        mail_head.addWidget(self.preview_subject)
        mail_layout.addLayout(mail_head)
        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background: #ECEEF2; border: none;")
        mail_layout.addWidget(divider)
        self.preview_body = QTextBrowser()
        self.preview_body.setOpenExternalLinks(False)
        self.preview_body.setFrameShape(QFrame.Shape.NoFrame)
        self.preview_body.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.preview_body.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.preview_body.document().setDocumentMargin(0)
        self.preview_body.setStyleSheet(
            "QTextBrowser { border: none; background: #F2F4F7; padding: 0; }")
        self.preview_body.setMinimumHeight(118)
        self.preview_body.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        mail_layout.addWidget(self.preview_body, 1)
        self.preview_attachment = QLabel("")
        _set_class(self.preview_attachment, "muted")
        self.preview_attachment.setStyleSheet(
            "background: #F8F9FB; border-top: 1px solid #ECEEF2;"
            "border-bottom-left-radius: 11px; border-bottom-right-radius: 11px;")
        self.preview_attachment.setContentsMargins(18, 8, 18, 12)
        self.preview_attachment.setWordWrap(True)
        mail_layout.addWidget(self.preview_attachment)
        self.mail_card = mail_card
        preview_layout.addWidget(mail_card, 1)
        self.preview_note = QLabel(
            "预览与实际发送使用同一份邮件，变量已替换为示例（张三）。")
        _set_class(self.preview_note, "muted")
        self.preview_note.setWordWrap(True)
        preview_layout.addWidget(self.preview_note)
        preview_card.setMinimumWidth(0)
        split.addWidget(preview_card, 45)
        layout.addLayout(split, 1)

        self.status = QLabel("")
        _set_class(self.status, "muted")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self._save)

    # ---------- 设计状态 ----------
    def _collect_design(self) -> TemplateDesign:
        body_html = self._body_exact_html
        if self._body_touched or not body_html:
            body_html = self._rich_fragment()
        return TemplateDesign(
            layout=self._design.layout, name=self._template_name,
            subject=self.subject_edit.text(),
            eyebrow=self.eyebrow_edit.text(),
            header_title=self.header_title_edit.text(),
            header_subtitle=self.header_subtitle_edit.text(),
            greeting=self.greeting_edit.text(),
            notice_enabled=self.notice_check.isChecked(),
            notice_title=self.notice_title_edit.text(),
            notice_body=self.notice_body_edit.toPlainText(),
            body_html=body_html,
            button_enabled=self.button_check.isChecked(),
            button_text=self.button_text_edit.text(),
            button_url=self.button_url_edit.text(),
            footer=self.footer_edit.toPlainText(),
            info_enabled=not self.info_box.isHidden(),
            info_title=self.info_title_edit.text(),
            event_time=self.event_time_edit.text(),
            event_place=self.event_place_edit.text(),
            event_contact=self.event_contact_edit.text(),
            event_phone=self.event_phone_edit.text(),
            meeting_link=self.meeting_link_edit.text(),
            event_materials=self.event_materials_edit.toPlainText(),
        )

    def _rich_fragment(self) -> str:
        """QTextEdit 富文本 -> 邮件安全片段（只保留基本格式）。"""
        from PySide6.QtGui import QTextCharFormat

        blocks: list[str] = []
        doc = self.body_edit.document()
        block = doc.begin()
        while block.isValid():
            parts: list[str] = []
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    text = frag.text().replace("\u2028", "\n")
                    fmt: QTextCharFormat = frag.charFormat()
                    piece = html_lib.escape(text).replace("\n", "<br>")
                    if fmt.fontWeight() >= QFont.Weight.Bold:
                        piece = f"<strong>{piece}</strong>"
                    color = fmt.foreground().color()
                    size = fmt.fontPointSize()
                    styles = []
                    if color.isValid() and color.name().lower() not in (
                            "#000000", "#20242e"):
                        styles.append(f"color:{color.name()}")
                    if size and abs(size - 14) > 0.5:
                        styles.append(f"font-size:{int(round(size))}px")
                    if fmt.isAnchor() and fmt.anchorHref():
                        piece = (f'<a href="{html_lib.escape(fmt.anchorHref(), quote=True)}" '
                                 f'style="color:#3348c5;">{piece}</a>')
                    elif styles:
                        piece = f'<span style="{";".join(styles)}">{piece}</span>'
                    parts.append(piece)
                it += 1
            content = "".join(parts).strip()
            align = block.blockFormat().alignment()
            align_css = ("text-align:center;" if align & Qt.AlignmentFlag.AlignCenter
                         else "")
            if block.textList() is not None:
                blocks.append(
                    f'<p style="margin:0 0 6px;{align_css}">· {content}</p>')
            elif content:
                blocks.append(
                    f'<p style="margin:0 0 14px;{align_css}">{content}</p>')
            block = block.next()
        return "".join(blocks) or "<p></p>"

    def _load_design(self, design: TemplateDesign) -> None:
        self._loading = True
        try:
            self._design = design
            self.subject_edit.setText(design.subject)
            self.eyebrow_edit.setText(design.eyebrow)
            self.header_title_edit.setText(design.header_title)
            self.header_subtitle_edit.setText(design.header_subtitle)
            self.greeting_edit.setText(design.greeting)
            self.notice_check.setChecked(design.notice_enabled)
            self.notice_title_edit.setText(design.notice_title)
            self.notice_body_edit.setPlainText(design.notice_body)
            self._body_exact_html = design.body_html
            self._body_touched = False
            self.body_edit.setHtml(design.body_html)
            self.button_check.setChecked(design.button_enabled)
            self.button_text_edit.setText(design.button_text)
            self.button_url_edit.setText(design.button_url)
            self.footer_edit.setPlainText(design.footer)
            self.info_box.setVisible(bool(
                design.info_enabled
                or design.layout.startswith("interview_")))
            self.info_title_edit.setText(design.info_title)
            self.event_time_edit.setText(design.event_time)
            self.event_place_edit.setText(design.event_place)
            self.event_contact_edit.setText(design.event_contact)
            self.event_phone_edit.setText(design.event_phone)
            self.meeting_link_edit.setText(design.meeting_link)
            self.event_materials_edit.setPlainText(design.event_materials)
        finally:
            self._loading = False

    def _sync_advanced(self) -> None:
        """可视化内容变化时，同步高级区 HTML/纯文本（不触发高级模式）。"""
        _subject, text, body_html = render_design(self._collect_design())
        self._loading = True
        try:
            self.advanced_html_edit.setPlainText(body_html)
            self.plain_text_edit.setPlainText(text)
        finally:
            self._loading = False

    def _state(self) -> tuple:
        tpl = self._current_template()
        return (tpl.subject, tpl.body_text, tpl.body_html, tpl.design_json,
                self._attachment_path, self._mode)

    def _is_dirty(self) -> bool:
        return self._state() != self._loaded_snapshot

    def _refresh_dirty_badge(self) -> None:
        if self._is_dirty():
            self.dirty_badge.setText("未保存修改")
            self.dirty_badge.setProperty("state", "busy")
        else:
            self.dirty_badge.setText("已保存")
            self.dirty_badge.setProperty("state", "success")
        _repolish(self.dirty_badge)

    def _refresh_variable_buttons(self) -> None:
        """插入变量区：基础变量 + 当前名单已导入的自定义列动态生成。"""
        while self.var_grid.count():
            item = self.var_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        columns = self.win.db.known_variable_columns(self.win.slot)
        custom = [c for c in columns
                  if c not in ("姓名", "邮箱", "手机号", "name", "email", "phone")]
        items = [("插入变量", None), ("姓名", "{name}"), ("邮箱", "{email}"),
                 ("手机号", "{phone}")]
        items += [(c, "{" + c + "}") for c in custom]
        for index, (label, token) in enumerate(items):
            if token is None:
                self.var_grid.addWidget(QLabel(label), 0, 0)
                continue
            button = QPushButton(label)
            button.setFixedHeight(32)
            button.setToolTip(token)
            button.clicked.connect(
                lambda _=False, t=token: self._insert_variable(t))
            self.var_grid.addWidget(button, index // 4, index % 4)
        if not custom:
            hint = QLabel("导入带其他列的 Excel 后可插入 {列名} 变量")
            _set_class(hint, "muted")
            row = (len(items) + 3) // 4
            self.var_grid.addWidget(hint, row, 0, 1, 4)

    def _set_title_name(self, name: str) -> None:
        self._template_name = (name or "").strip()
        self.title.setText(self._template_name or "邮件模板")
        self.title.setToolTip(_account_email(self.win.db, self.win.slot))

    def refresh(self) -> None:
        self._refresh_variable_buttons()
        tpl = self.win.db.get_template(self.win.slot)
        self._attachment_path = tpl.attachment_path
        self._attachment_name = tpl.attachment_name
        self._refresh_attachment_label()
        design = TemplateDesign.from_json(tpl.design_json)
        self._set_title_name(design.name if design is not None else "")
        if design is not None:
            self._mode = "visual"
            self._load_design(design)
            self._sync_advanced()
        else:
            # 旧模板：原 HTML 进高级区、预览原样渲染；正文进富文本编辑器
            self._mode = "legacy"
            self._legacy_text = tpl.body_text
            self._legacy_html = tpl.body_html
            legacy_design = TemplateDesign(
                layout="letter", subject=tpl.subject,
                greeting="", body_html=html_from_text(tpl.body_text),
                footer="")
            self._load_design(legacy_design)
            self._loading = True
            try:
                self.advanced_html_edit.setPlainText(tpl.body_html)
                self.plain_text_edit.setPlainText(tpl.body_text)
            finally:
                self._loading = False
        for button in self._style_buttons.values():
            button.setChecked(False)
        self._pre_apply_state = None
        self.undo_apply_button.setEnabled(False)
        self._loaded_snapshot = self._state()
        attach_note = ""
        if tpl.attachment_path and not Path(tpl.attachment_path).is_file():
            attach_note = " ⚠ 附件文件已失效，发送前请重新选择附件。"
        self.status.setText(f"上次保存：{tpl.updated_at or '—'}{attach_note}")
        self._update_preview()
        self._refresh_dirty_badge()
        self._refresh_word_count()

    def _refresh_word_count(self) -> None:
        self.word_count.setText(
            f"主题 {len(self.subject_edit.text())} 字 · "
            f"正文 {len(self.body_edit.toPlainText())} 字")

    def _attachment_size_text(self) -> str:
        if self._attachment_path and Path(self._attachment_path).is_file():
            return _format_size(Path(self._attachment_path).stat().st_size)
        return ""

    def _refresh_attachment_label(self) -> None:
        if self._attachment_name:
            size = self._attachment_size_text()
            missing = (self._attachment_path
                       and not Path(self._attachment_path).is_file())
            self.attachment_label.setText(
                f"附件：{self._attachment_name}"
                + (f"（{size}）" if size else "")
                + ("（文件已失效，请重新选择）" if missing else ""))
        else:
            self.attachment_label.setText("附件：无")

    def _current_template(self) -> Template:
        if self._mode == "legacy":
            return Template(
                slot=self.win.slot, subject=self.subject_edit.text().strip(),
                body_text=self._legacy_text, body_html=self._legacy_html,
                attachment_path=self._attachment_path,
                attachment_name=self._attachment_name)
        if self._mode == "advanced":
            return Template(
                slot=self.win.slot, subject=self.subject_edit.text().strip(),
                body_text=self.plain_text_edit.toPlainText(),
                body_html=self.advanced_html_edit.toPlainText(),
                attachment_path=self._attachment_path,
                attachment_name=self._attachment_name)
        design = self._collect_design()
        subject, text, body_html = render_design(design)
        return Template(
            slot=self.win.slot, subject=subject.strip(), body_text=text,
            body_html=body_html, design_json=design.to_json(),
            attachment_path=self._attachment_path,
            attachment_name=self._attachment_name)

    # ---------- 编辑事件 ----------
    def _on_visual_edited(self, *_args) -> None:
        if self._loading:
            return
        if self._mode in ("legacy", "advanced"):
            self._mode = "visual"
            self.status.setText("已切换为可视化编辑，保存后按当前版式生成邮件。")
        self._sync_advanced()
        self._update_preview()
        self._refresh_dirty_badge()
        self._refresh_word_count()

    def _on_body_edited(self) -> None:
        if self._loading:
            return
        self._body_touched = True
        self._on_visual_edited()

    def _on_advanced_edited(self) -> None:
        if self._loading:
            return
        self._mode = "advanced"
        self._loading = True
        try:
            self.plain_text_edit.setPlainText(
                text_from_html(self.advanced_html_edit.toPlainText()))
        finally:
            self._loading = False
        self._update_preview()
        self._refresh_dirty_badge()
        self.status.setText("高级 HTML 已修改，保存与发送以代码为准。")

    def _on_plain_edited(self) -> None:
        if self._loading:
            return
        if self._mode == "visual":
            self._mode = "advanced"
            self.status.setText("纯文本版已微调，保存时以高级区内容为准。")
        self._refresh_dirty_badge()

    def _toggle_advanced(self, checked: bool) -> None:
        self.advanced_box.setVisible(checked)
        self.advanced_toggle.setText(
            "高级：查看 HTML / 纯文本版 ▾" if checked
            else "高级：查看 HTML / 纯文本版 ▸")

    def _rich_action(self, key: str) -> None:
        editor = self.body_edit
        cursor = editor.textCursor()
        if key == "bold":
            fmt = cursor.charFormat()
            fmt.setFontWeight(
                QFont.Weight.Normal
                if fmt.fontWeight() >= QFont.Weight.Bold
                else QFont.Weight.Bold)
            cursor.mergeCharFormat(fmt)
        elif key in ("size_up", "size_down"):
            fmt = cursor.charFormat()
            size = fmt.fontPointSize() or 14
            size = max(11, min(24, size + (2 if key == "size_up" else -2)))
            fmt.setFontPointSize(size)
            cursor.mergeCharFormat(fmt)
        elif key == "color":
            color = QColorDialog.getColor(QColor("#20242e"), self, "文字颜色")
            if color.isValid():
                fmt = cursor.charFormat()
                fmt.setForeground(color)
                cursor.mergeCharFormat(fmt)
        elif key in ("left", "center"):
            from PySide6.QtGui import QTextBlockFormat
            block_fmt = QTextBlockFormat()
            block_fmt.setAlignment(
                Qt.AlignmentFlag.AlignCenter if key == "center"
                else Qt.AlignmentFlag.AlignLeft)
            cursor.mergeBlockFormat(block_fmt)
        elif key == "list":
            from PySide6.QtGui import QTextListFormat
            list_fmt = QTextListFormat()
            list_fmt.setStyle(QTextListFormat.Style.ListDisc)
            cursor.createList(list_fmt)
        elif key == "link":
            url, ok = QInputDialog.getText(
                self, "插入链接", "链接地址：", text="https://")
            if ok and url.strip():
                selected = cursor.selectedText() or url.strip()
                cursor.insertHtml(
                    f'<a href="{html_lib.escape(url.strip(), quote=True)}" '
                    f'style="color:#3348c5;">{html_lib.escape(selected)}</a>')
        editor.setTextCursor(cursor)
        editor.setFocus()
        self._body_touched = True
        self._on_visual_edited()

    def _insert_variable(self, token: str) -> None:
        from PySide6.QtWidgets import QApplication
        focus = QApplication.focusWidget()
        if focus is self.subject_edit:
            self.subject_edit.insert(token)
            self.subject_edit.setFocus()
            return
        if focus in (self.header_title_edit, self.greeting_edit,
                     self.notice_title_edit):
            focus.insert(token)  # type: ignore[attr-defined]
            focus.setFocus()
            return
        self.body_edit.insertPlainText(token)
        self.body_edit.setFocus()

    # ---------- 预览（与实发同一份 HTML） ----------
    def _update_preview(self, reset_scroll: bool = False) -> None:
        scroll_bar = self.preview_body.verticalScrollBar()
        scroll_value = 0 if reset_scroll else scroll_bar.value()
        account = self.win.db.get_account(self.win.slot)
        sender = account.email if account else "（当前邮箱未设置）"
        self.preview_from.setText(f"发件人：{sender}")
        tpl = self._current_template()
        columns = self.win.db.known_variable_columns(self.win.slot)
        sample = {c: f"示例{c}" for c in columns}
        sample.update({"姓名": "张三", "邮箱": "zhangsan@example.com",
                       "手机号": "13800000000"})
        subject = render(tpl.subject, name="张三",
                         email="zhangsan@example.com",
                         phone="13800000000", extra=sample).strip()
        self.preview_subject.setText(subject or "（无主题）")
        if tpl.body_html.strip():
            body = render(tpl.body_html, name="张三",
                          email="zhangsan@example.com", phone="13800000000",
                          extra=sample)
            self.preview_body.setHtml(qt_preview_html(body))
        else:
            text = render(tpl.body_text, name="张三",
                          email="zhangsan@example.com", phone="13800000000",
                          extra=sample)
            escaped = html_lib.escape(text).replace("\n", "<br>")
            self.preview_body.setHtml(
                '<div style="font-size:15px;color:#26314d;'
                f'padding:14px 18px;">{escaped or "（无正文）"}</div>')
        size = self._attachment_size_text()
        self.preview_attachment.setText(
            f"附件：{self._attachment_name}" + (f"（{size}）" if size else "")
            if self._attachment_name else "")
        self.preview_attachment.setVisible(bool(self._attachment_name))
        unknown = unknown_variables(
            [tpl.subject, tpl.body_text, tpl.body_html],
            columns + ["姓名", "邮箱", "手机号"])
        if unknown:
            self.preview_note.setText(
                "⚠ 名单中没有这些变量列："
                + "、".join("{" + v + "}" for v in unknown)
                + "，发送时会原样发出，请改成 Excel 列名或先导入含该列的名单。")
        else:
            self.preview_note.setText(
                "预览与实际发送使用同一份邮件，变量已替换为示例（张三）。")
        scroll_bar.setValue(min(scroll_value, scroll_bar.maximum()))
        self.preview_body.viewport().update()

    # ---------- 模板库宽幅画廊 ----------
    def _build_library_drawer(self) -> None:
        from PySide6.QtWidgets import QGraphicsDropShadowEffect
        # 半透明遮罩：盖住整个窗口，点遮罩关闭
        scrim = QWidget(self.win)
        scrim.setObjectName("libraryScrim")
        scrim.setStyleSheet("background: rgba(18, 22, 34, 118);")
        scrim.setVisible(False)
        scrim.mousePressEvent = lambda event: self._close_library()
        self.library_scrim = scrim

        drawer = QFrame(self.win)
        drawer.setObjectName("libraryDrawer")
        drawer.setStyleSheet(
            "QFrame#libraryDrawer { background: #F8F9FB;"
            " border: 1px solid #D5D9E1; border-radius: 18px; }")
        shadow = QGraphicsDropShadowEffect(drawer)
        shadow.setBlurRadius(42)
        shadow.setOffset(-10, 10)
        shadow.setColor(QColor(18, 22, 34, 110))
        drawer.setGraphicsEffect(shadow)
        drawer_layout = QVBoxLayout(drawer)
        drawer_layout.setContentsMargins(26, 20, 26, 20)
        drawer_layout.setSpacing(12)
        head = QHBoxLayout()
        head_title = QLabel("模板库")
        head_title.setStyleSheet(
            "font-size: 22px; font-weight: 700; color: #1C2333;"
            "background: transparent;")
        head.addWidget(head_title)
        count_label = QLabel(f"{len(BUILTIN_TEMPLATES)} 套样式模板")
        _set_class(count_label, "muted")
        head.addWidget(count_label)
        head.addStretch(1)
        close_button = QPushButton("✕")
        close_button.setFixedSize(38, 38)
        close_button.setToolTip("关闭模板库")
        close_button.setStyleSheet(
            "QPushButton { border-radius: 19px; font-size: 15px; }")
        close_button.clicked.connect(self._close_library)
        head.addWidget(close_button)
        drawer_layout.addLayout(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.library_scroll = scroll
        content = QWidget()
        content.setStyleSheet("background: transparent;")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(2, 2, 14, 8)
        content_layout.setSpacing(12)
        my_title = QLabel("我的模板")
        _set_class(my_title, "cardTitle")
        content_layout.addWidget(my_title)
        self.my_templates_grid = QGridLayout()
        self.my_templates_grid.setSpacing(16)
        self.my_templates_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        content_layout.addLayout(self.my_templates_grid)
        self.my_templates_hint = QLabel(
            "暂无保存的模板，点「保存到模板库」把当前编辑新建为模板。")
        _set_class(self.my_templates_hint, "muted")
        self.my_templates_hint.setWordWrap(True)
        content_layout.addWidget(self.my_templates_hint)
        builtin_title = QLabel("样式模板")
        _set_class(builtin_title, "cardTitle")
        content_layout.addWidget(builtin_title)
        self.builtin_grid = QGridLayout()
        self.builtin_grid.setSpacing(16)
        self.builtin_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        content_layout.addLayout(self.builtin_grid)
        content_layout.addStretch(1)
        scroll.setWidget(content)
        drawer_layout.addWidget(scroll, 1)
        drawer.setVisible(False)
        self.library_drawer = drawer
        self._my_cards: list[TemplateGalleryCard] = []
        self._thumb_cache: dict[str, QPixmap] = {}
        self._thumb_queue: list[tuple] = []
        self._thumb_timer = QTimer(self)
        self._thumb_timer.setInterval(24)
        self._thumb_timer.timeout.connect(self._process_thumb_queue)
        self._gallery_anim = QPropertyAnimation(drawer, b"geometry", self)
        self._gallery_anim.setDuration(270)
        self._gallery_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        for builtin in BUILTIN_TEMPLATES:
            card = TemplateGalleryCard(
                builtin.name,
                _STYLE_CARD_COLORS.get(builtin.key, builtin.accent),
                lambda b=builtin: self._apply_from_library(b),
                on_hover=self._card_hover)
            card.setFixedHeight(292)
            self._style_buttons[builtin.key] = card
            subject, _text, body_html = render_design(builtin.design)
            self._queue_thumbnail(
                card, f"builtin:{builtin.key}",
                render(subject, name="张三",
                       email="zhangsan@example.com", phone="13800000000"),
                render(body_html, name="张三",
                       email="zhangsan@example.com", phone="13800000000"),
                _STYLE_CARD_COLORS.get(builtin.key, builtin.accent))
        self._relayout_gallery()
        QShortcut(QKeySequence("Esc"), self.win,
                  activated=self._close_library)


        # hover 放大浮层：悬停卡片时浮出更大的真实预览
        preview = QFrame(self.win)
        preview.setObjectName("templateHoverPreview")
        preview.setStyleSheet(
            "QFrame#templateHoverPreview { background: #FFFFFF;"
            " border: 1.5px solid #7C8BD8; border-radius: 16px; }")
        pshadow = QGraphicsDropShadowEffect(preview)
        pshadow.setBlurRadius(38)
        pshadow.setOffset(0, 12)
        pshadow.setColor(QColor(18, 22, 34, 120))
        preview.setGraphicsEffect(pshadow)
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(10, 10, 10, 10)
        preview_layout.setSpacing(8)
        self._hover_thumb = QLabel()
        self._hover_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hover_thumb.setStyleSheet(
            "background: #EEF0F3; border-radius: 12px;")
        preview_layout.addWidget(self._hover_thumb, 1)
        self._hover_name = QLabel("")
        self._hover_name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hover_name.setStyleSheet(
            "font-size: 16px; font-weight: 700; color: #1C2333;"
            "background: transparent;")
        preview_layout.addWidget(self._hover_name)
        preview.setVisible(False)
        self.hover_preview = preview
        scroll.verticalScrollBar().valueChanged.connect(
            lambda _v: self.hover_preview.setVisible(False))

    def _card_hover(self, card, entered: bool) -> None:
        if not entered or not self.library_drawer.isVisible():
            self.hover_preview.setVisible(False)
            return
        if card._pixmap is None:
            card._paint_thumb()
        width, height = 330, 430
        # 浮层只覆盖缩略图区域向上展开，底边停在卡片名字上方，
        # 绝不盖住名字与重命名/删除按钮；上方空间不够时改到卡片侧边，
        # 与卡片横向不重叠，按钮始终可见可点。
        card_top_left = card.mapTo(self.win, card.rect().topLeft())
        name_top = card.name_label.mapTo(
            self.win, card.name_label.rect().topLeft()).y()
        footer_top = name_top - 4
        px = card_top_left.x() + card.width() // 2 - width // 2
        px = max(10, min(px, self.win.width() - width - 10))
        py = footer_top - height
        if py < 10:
            if footer_top - 10 >= 300:
                # 上方够放一张略矮的预览：缩高，底边仍停在名字上方
                height = footer_top - 10
                py = 10
            else:
                # 卡片太靠上：浮层放到卡片左侧或右侧，不与卡片重叠
                card_left = card_top_left.x()
                card_right = card_left + card.width()
                side = None
                if card_left - width - 12 >= 10:
                    side = card_left - width - 12
                elif card_right + 12 + width <= self.win.width() - 10:
                    side = card_right + 12
                if side is not None:
                    px = side
                    py = max(10, min(card_top_left.y(),
                                     self.win.height() - height - 10))
                else:
                    # 两侧都放不下：宁可预览矮一点，底边也不越过名字
                    height = footer_top - 10
                    py = 10
                    px = max(10, min(px, self.win.width() - width - 10))
        scaled = card._pixmap.scaled(
            width - 20, height - 64,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation)
        x = max(0, (scaled.width() - (width - 20)) // 2)
        self._hover_thumb.setPixmap(
            scaled.copy(x, 0, width - 20, height - 64))
        self._hover_name.setText(card.template_name)
        self.hover_preview.setGeometry(px, py, width, height)
        self.hover_preview.setVisible(True)
        self.hover_preview.raise_()
        # 浮层不挡点击：鼠标穿透，点下去仍是卡片
        self.hover_preview.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def _queue_thumbnail(self, card, cache_key: str, subject: str,
                         body_html: str, accent: str) -> None:
        cached = self._thumb_cache.get(cache_key)
        if cached is not None:
            card.set_thumbnail(cached)
            return
        card._paint_thumb()  # 先色块占位，生成后替换
        self._thumb_queue.append((card, cache_key, subject, body_html, accent))

    def _process_thumb_queue(self) -> None:
        if not self._thumb_queue:
            self._thumb_timer.stop()
            return
        card, cache_key, subject, body_html, accent = self._thumb_queue.pop(0)
        pixmap = _template_thumbnail(subject, body_html, accent)
        self._thumb_cache[cache_key] = pixmap
        try:
            card.set_thumbnail(pixmap)
        except RuntimeError:
            pass  # 卡片已被重建删除
        if not self._thumb_queue:
            self._thumb_timer.stop()

    def _gallery_columns(self) -> int:
        width = self.library_drawer.width() if hasattr(
            self, "library_drawer") else 800
        if width >= 900:
            return 4
        if width >= 620:
            return 3
        return 2

    def _fill_grid(self, grid: QGridLayout,
                   cards: list[TemplateGalleryCard]) -> None:
        while grid.count():
            grid.takeAt(0)
        columns = self._gallery_columns()
        for index, card in enumerate(cards):
            card.reset_base_geometry()
            grid.addWidget(card, index // columns, index % columns)
        for column in range(columns):
            grid.setColumnStretch(column, 1)

    def _relayout_gallery(self) -> None:
        if not hasattr(self, "builtin_grid"):
            return
        self._fill_grid(self.my_templates_grid, self._my_cards)
        self._fill_grid(
            self.builtin_grid,
            [self._style_buttons[b.key] for b in BUILTIN_TEMPLATES])

    def _gallery_target_geometry(self) -> QRect:
        win_w, win_h = self.win.width(), self.win.height()
        width = max(560, int(win_w * 0.70))
        return QRect(win_w - width - 14, 14, width, max(420, win_h - 28))

    def _position_library(self) -> None:
        self.library_scrim.setGeometry(self.win.rect())
        self.library_drawer.setGeometry(self._gallery_target_geometry())
        self._relayout_gallery()
        self.library_scrim.raise_()
        self.library_drawer.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "library_drawer") and self.library_drawer.isVisible():
            self._position_library()

    def _toggle_library(self) -> None:
        if self.library_drawer.isVisible():
            self._close_library()
        else:
            self._refresh_my_templates()
            self._refresh_library_selection()
            target = self._gallery_target_geometry()
            self.library_scrim.setGeometry(self.win.rect())
            self.library_scrim.setVisible(True)
            self.library_scrim.raise_()
            start = QRect(self.win.width() + 20, target.y(),
                          target.width(), target.height())
            self.library_drawer.setGeometry(start)
            self.library_drawer.setVisible(True)
            self.library_drawer.raise_()
            self._relayout_gallery()
            self._gallery_anim.stop()
            self._gallery_anim.setStartValue(start)
            self._gallery_anim.setEndValue(target)
            self._gallery_anim.start()
            if self._thumb_queue:
                self._thumb_timer.start()

    def _close_library(self) -> None:
        if hasattr(self, "library_drawer"):
            self._gallery_anim.stop()
            self.library_drawer.setVisible(False)
            self.library_scrim.setVisible(False)
            if hasattr(self, "hover_preview"):
                self.hover_preview.setVisible(False)

    def _refresh_library_selection(self) -> None:
        for builtin in BUILTIN_TEMPLATES:
            card = self._style_buttons.get(builtin.key)
            if card is not None:
                card.setChecked(self._template_name == builtin.name)
        for card in self._my_cards:
            card.setChecked(self._template_name == card.template_name)

    def _apply_from_library(self, builtin) -> None:
        self._apply_builtin(builtin)
        if self._style_buttons.get(builtin.key) and \
                self._style_buttons[builtin.key].isChecked():
            self._close_library()


    # ---------- 模板库 ----------
    def _refresh_my_templates(self) -> None:
        for card in self._my_cards:
            card.setParent(None)
            card.deleteLater()
        self._my_cards = []
        rows = self.win.db.list_my_templates()
        self.my_templates_hint.setVisible(not rows)
        for row in rows:
            template_id = int(row["id"])
            card = TemplateGalleryCard(
                row["name"], "#3348C5",
                lambda tid=template_id: self._apply_my_template(tid),
                actions=[
                    ("重命名", lambda _=False, tid=template_id, n=row["name"]:
                     self._rename_my_template(tid, n)),
                    ("删除", lambda _=False, tid=template_id, n=row["name"]:
                     self._delete_my_template(tid, n)),
                ], on_hover=self._card_hover)
            card.setFixedHeight(334)
            card.setToolTip(
                f"一键应用「{row['name']}」（不自动保存）\n"
                f"保存于 {row['updated_at'][:16]}")
            design = TemplateDesign.from_json(row["design_json"])
            if design is not None:
                subject, _text, body_html = render_design(design)
            else:
                subject, body_html = row["subject"], row["body_html"]
            self._queue_thumbnail(
                card, f"my:{template_id}:{row['updated_at']}",
                render(subject, name="张三",
                       email="zhangsan@example.com", phone="13800000000"),
                render(body_html, name="张三",
                       email="zhangsan@example.com", phone="13800000000"),
                "#3348C5")
            self._my_cards.append(card)
        self._relayout_gallery()
        self._refresh_library_selection()
        if self._thumb_queue and self.library_drawer.isVisible():
            self._thumb_timer.start()


    def _save_as_my_template(self) -> None:
        current = self._current_template()
        default = (self._template_name or current.subject or "我的模板")[:20]
        name, ok = QInputDialog.getText(
            self, "保存到模板库", "新模板名称：", text=default)
        if not ok or not name.strip():
            return
        self.win.db.save_my_template(name.strip(), current)
        self._refresh_my_templates()
        self._set_title_name(name.strip())
        self.status.setText(
            f"✓ 已新建模板「{name.strip()}」并保存到模板库，"
            "在模板库「我的模板」可一键应用。")

    def _apply_my_template(self, template_id: int) -> None:
        row = self.win.db.get_my_template(template_id)
        if row is None:
            QMessageBox.information(self, "提示", "这个模板已不存在。")
            self._refresh_my_templates()
            return
        if self._is_dirty() and QMessageBox.question(
                self, "覆盖未保存修改",
                f"当前模板有未保存的修改。应用「{row['name']}」会覆盖编辑区内容，"
                "确认继续？") != QMessageBox.StandardButton.Yes:
            return
        self._pre_apply_state = (
            self._mode, self._collect_design(), self._legacy_text,
            self._legacy_html, self.advanced_html_edit.toPlainText(),
            self.plain_text_edit.toPlainText(), self._attachment_path,
            self._attachment_name)
        self.undo_apply_button.setEnabled(True)
        design = TemplateDesign.from_json(row["design_json"])
        self._attachment_path = row["attachment_path"]
        self._attachment_name = row["attachment_name"]
        if design is not None:
            self._mode = "visual"
            self._load_design(design)
            self._sync_advanced()
        else:
            self._mode = "advanced"
            self._legacy_text = row["body_text"]
            self._legacy_html = row["body_html"]
            self.subject_edit.setText(row["subject"])
            self._loading = True
            try:
                self.advanced_html_edit.setPlainText(row["body_html"])
                self.plain_text_edit.setPlainText(row["body_text"])
                self.body_edit.setHtml(row["body_html"] or row["body_text"])
            finally:
                self._loading = False
        for button in self._style_buttons.values():
            button.setChecked(False)
        self._set_title_name(row["name"])
        self._refresh_attachment_label()
        self._close_library()
        self._update_preview(reset_scroll=True)
        self._refresh_dirty_badge()
        self._refresh_word_count()
        self.status.setText(
            f"已应用我的模板「{row['name']}」，点「保存模板」后对当前邮箱生效。")

    def _rename_my_template(self, template_id: int, old_name: str) -> None:
        name, ok = QInputDialog.getText(
            self, "重命名模板", "模板名称：", text=old_name)
        if not ok or not name.strip():
            return
        self.win.db.rename_my_template(template_id, name.strip())
        self._refresh_my_templates()
        self.status.setText(f"✓ 已重命名为「{name.strip()}」。")

    def _delete_my_template(self, template_id: int, name: str) -> None:
        if QMessageBox.question(
                self, "删除模板",
                f"删除我的模板「{name}」？删除后不能恢复。") != \
                QMessageBox.StandardButton.Yes:
            return
        self.win.db.delete_my_template(template_id)
        self._refresh_my_templates()
        self.status.setText(f"✓ 已删除我的模板「{name}」。")

    def _apply_builtin(self, builtin) -> None:
        if self._is_dirty():
            answer = QMessageBox.question(
                self, "覆盖未保存修改",
                f"当前模板有未保存的修改。应用「{builtin.name}」会覆盖编辑区内容，"
                "确认继续？")
            if answer != QMessageBox.StandardButton.Yes:
                for button in self._style_buttons.values():
                    button.setChecked(False)
                return
        self._pre_apply_state = (
            self._mode, self._collect_design(), self._legacy_text,
            self._legacy_html, self.advanced_html_edit.toPlainText(),
            self.plain_text_edit.toPlainText(), self._attachment_path,
            self._attachment_name)
        self.undo_apply_button.setEnabled(True)
        self._mode = "visual"
        applied = TemplateDesign.from_dict(builtin.design.to_dict())
        applied.name = builtin.name
        self._load_design(applied)
        self._set_title_name(builtin.name)
        self._sync_advanced()
        for key, button in self._style_buttons.items():
            button.setChecked(key == builtin.key)
        self._update_preview(reset_scroll=True)
        self._refresh_dirty_badge()
        self._refresh_word_count()
        self.status.setText(
            f"已应用「{builtin.name}」，把 [公司名称] 等占位文字改成实际内容后，"
            "点「保存模板」生效。")

    def _undo_apply(self) -> None:
        state = self._pre_apply_state
        if state is None:
            return
        (self._mode, design, self._legacy_text, self._legacy_html,
         advanced, plain, self._attachment_path,
         self._attachment_name) = state
        self._load_design(design)
        self._set_title_name(getattr(design, "name", ""))
        self._loading = True
        try:
            self.advanced_html_edit.setPlainText(advanced)
            self.plain_text_edit.setPlainText(plain)
        finally:
            self._loading = False
        self._refresh_attachment_label()
        for button in self._style_buttons.values():
            button.setChecked(False)
        self.undo_apply_button.setEnabled(False)
        self._pre_apply_state = None
        self._update_preview(reset_scroll=True)
        self._refresh_dirty_badge()
        self.status.setText("已撤销模板应用，恢复到应用前的内容。")

    # ---------- 操作 ----------
    def _choose_attachment(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择附件")
        if not path:
            return
        source = Path(path)
        size = source.stat().st_size
        if size > 20 * 1024 * 1024:
            answer = QMessageBox.warning(
                self, "附件较大",
                f"附件大小 {_format_size(size)}，超过 20 MB，"
                "很多邮箱会拒收或拦截。确认仍要使用这个附件？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        target_dir = attachments_dir(
            self.win.slot + ("-" + self.win.db.workspace_id(self.win.slot)[:8]
                             if self.win.db.workspace_id(self.win.slot) else ""),
            self.win.data_dir)
        target = target_dir / source.name
        shutil.copy(source, target)
        self._attachment_path = str(target)
        self._attachment_name = source.name
        self._refresh_attachment_label()
        self._update_preview()
        self._refresh_dirty_badge()
        self.status.setText("附件已复制进应用数据目录，保存模板后生效。")

    def _clear_attachment(self) -> None:
        self._attachment_path = ""
        self._attachment_name = ""
        self._refresh_attachment_label()
        self._update_preview()
        self._refresh_dirty_badge()

    def _save(self) -> None:
        if not self.subject_edit.text().strip():
            QMessageBox.warning(self, "提示", "邮件主题不能为空。")
            return
        current = self._current_template()
        unknown = unknown_variables(
            [current.subject, current.body_text, current.body_html],
            self.win.db.known_variable_columns(self.win.slot)
            + ["姓名", "邮箱", "手机号"])
        if unknown and QMessageBox.question(
                self, "变量未匹配",
                "模板里这些变量在当前名单中没有对应列："
                + "、".join("{" + v + "}" for v in unknown)
                + "。\n发送时会原样发出。仍要保存吗？",
        ) != QMessageBox.StandardButton.Yes:
            return
        self.win.db.save_template(current)
        self.refresh()
        self.status.setText(
            "✓ 模板已保存，之后发出的邮件都按当前保存的模板发送。")

    def _import_old_template(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入模板文件", "", "模板文件 (*.html *.htm *.txt)")
        if not path:
            return
        text = Path(path).read_text(encoding="utf-8-sig", errors="ignore")
        self._set_title_name(Path(path).stem)
        if Path(path).suffix.lower() in {".html", ".htm"}:
            self._mode = "advanced"
            self._loading = True
            try:
                self.advanced_html_edit.setPlainText(text)
                self.plain_text_edit.setPlainText(text_from_html(text))
                self.body_edit.setHtml(text)
            finally:
                self._loading = False
            self.advanced_toggle.setChecked(True)
            self.status.setText(
                "模板已载入，右侧为实际发送效果；可在高级区改代码，"
                "或从模板库选一套改成可视化编辑。保存后生效。")
        else:
            self._mode = "visual"
            design = TemplateDesign(
                layout="letter", subject=self.subject_edit.text(),
                greeting="", body_html=html_from_text(text), footer="")
            self._load_design(design)
            self._sync_advanced()
            self.status.setText("模板已载入正文，检查后点「保存模板」。")
        self._update_preview(reset_scroll=True)
        self._refresh_dirty_badge()

    def _send_test(self) -> None:
        account = self.win.db.get_account(self.win.slot)
        if not account:
            QMessageBox.warning(self, "提示", "当前邮箱尚未设置。")
            return
        secret = self.win.store.get(self.win.slot, account.email)
        if not secret:
            QMessageBox.warning(
                self, "提示",
                "找不到已保存的授权码，请到「设置」页重新保存并测试连接。")
            return
        if self._attachment_path and not Path(self._attachment_path).is_file():
            QMessageBox.warning(
                self, "附件不存在",
                f"模板附件不存在：{self._attachment_name}。请重新选择附件后再发测试邮件。")
            return
        recipient, ok = QInputDialog.getText(
            self, "发送测试邮件", "测试邮件收件人：", text=account.email)
        if not ok or "@" not in recipient.strip():
            return
        recipient = recipient.strip()
        tpl = self._current_template()
        self.status.setText(f"正在发送测试邮件到 {recipient}……")

        def task(_p, _i):
            return send_test_mail(account, secret, tpl, to_email=recipient)

        self._worker = FuncWorker(task)
        self._worker.done.connect(
            lambda result: self.status.setText(
                ("✓ " if result[0] else "✗ ") + result[1]))
        self._worker.failed.connect(lambda msg: self.status.setText(f"✗ {msg}"))
        self._worker.start()


class ExtractPage(QWidget):
    def __init__(self, window: "MainWindow") -> None:
        super().__init__()
        self.win = window
        self._worker: FuncWorker | None = None
        self._zip_path: Path | None = None
        self._result: ExtractResult | None = None
        self._cancel_event: threading.Event | None = None
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        title = QLabel("简历提取")
        _set_class(title, "pageTitle")
        layout.addWidget(title)
        hint = QLabel("ZIP 压缩包（图片 / PDF / DOCX / TXT），可拖入窗口。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        row = QHBoxLayout()
        self.zip_label = QLabel("尚未选择压缩包")
        self.choose_button = QPushButton("选择 ZIP 压缩包")
        self.choose_button.clicked.connect(self._choose_zip)
        self.start_button = QPushButton("开始识别")
        self.start_button.setEnabled(False)
        self.start_button.clicked.connect(self._start)
        self.cancel_button = QPushButton("中断识别")
        self.cancel_button.setEnabled(False)
        self.cancel_button.setToolTip(
            "中断后直接显示已提取的结果，未识别的不再处理")
        self.cancel_button.clicked.connect(self._cancel_extract)
        row.addWidget(self.zip_label)
        row.addWidget(self.choose_button)
        row.addWidget(self.start_button)
        row.addWidget(self.cancel_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.progress_bar = QProgressBar()
        layout.addWidget(self.progress_bar)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        filter_row = QHBoxLayout()
        self.extract_search = QLineEdit()
        self.extract_search.setPlaceholderText("搜索姓名 / 邮箱 / 来源文件")
        self.extract_search.setMinimumHeight(36)
        self.extract_search.setMinimumWidth(240)
        self.extract_search.textChanged.connect(lambda _t: self._fill_table())
        filter_row.addWidget(self.extract_search)
        self.extract_filter = QComboBox()
        self.extract_filter.addItem("全部分类", "")
        for cat_key, cat_label in EXTRACT_LABELS.items():
            self.extract_filter.addItem(cat_label, cat_key)
        self.extract_filter.setMinimumWidth(150)
        self.extract_filter.setMinimumHeight(36)
        self.extract_filter.currentIndexChanged.connect(
            lambda _i: self._fill_table())
        filter_row.addWidget(self.extract_filter)
        filter_row.addStretch(1)
        layout.addLayout(filter_row)
        self._visible_indices: list[int] = []
        self.table = QTableWidget(0, 6)
        self.table.setMinimumHeight(230)
        self.table.setAlternatingRowColors(True)
        self.table.setHorizontalHeaderLabels(
            ["姓名", "邮箱", "手机号", "分类", "原因", "来源文件"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows
        )
        self.table.setSelectionMode(
            QTableWidget.SelectionMode.ExtendedSelection
        )
        self.table.itemChanged.connect(self._on_cell_edited)
        for col, width in enumerate((110, 230, 140, 110, 220)):
            self.table.setColumnWidth(col, width)
        layout.addWidget(self.table, 1)
        buttons = QHBoxLayout()
        self.export_button = QPushButton("导出 Excel")
        self.export_button.setEnabled(False)
        self.export_button.clicked.connect(self._export)
        self.transfer_button = QPushButton("转入当前邮箱待发送名单")
        self.transfer_button.setEnabled(False)
        self.transfer_button.clicked.connect(self._transfer)
        buttons.addWidget(self.export_button)
        buttons.addWidget(self.transfer_button)
        self.delete_button = QPushButton("删除选中行")
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(self._delete_selected)
        buttons.addWidget(self.delete_button)
        self.undo_transfer_button = QPushButton("撤回转入")
        self.undo_transfer_button.setEnabled(False)
        self.undo_transfer_button.clicked.connect(self._undo_transfer)
        buttons.addWidget(self.undo_transfer_button)
        self.clear_result_button = QPushButton("清空结果")
        self.clear_result_button.setEnabled(False)
        self.clear_result_button.clicked.connect(self._clear_result)
        buttons.addWidget(self.clear_result_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

    def refresh(self) -> None:
        pass

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        for url in event.mimeData().urls():
            path = Path(url.toLocalFile())
            if path.suffix.lower() == ".zip":
                self._set_zip(path)
                break

    def _choose_zip(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择简历 ZIP", "", "ZIP 压缩包 (*.zip)")
        if path:
            self._set_zip(Path(path))

    def _set_zip(self, path: Path) -> None:
        self._zip_path = path
        self.zip_label.setText(path.name)
        self.start_button.setEnabled(True)

    def _start(self) -> None:
        if not self._zip_path:
            return
        self.start_button.setEnabled(False)
        self.choose_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.cancel_button.setText("中断识别")
        self.export_button.setEnabled(False)
        self.transfer_button.setEnabled(False)
        self.status.setText("正在识别……")
        zip_path = self._zip_path
        work_dir = extract_work_dir(self.win.data_dir)
        self._cancel_event = threading.Event()
        cancel_event = self._cancel_event

        def task(progress_emit, _info):
            return extract_zip(
                zip_path, work_dir,
                progress=lambda c, t, m: progress_emit(c, t, m),
                cancel_event=cancel_event,
            )

        self._worker = FuncWorker(task)
        self._worker.progress.connect(self._on_progress)
        self._worker.done.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _cancel_extract(self) -> None:
        if self._cancel_event is None:
            return
        self._cancel_event.set()
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText("正在中断……")
        self.status.setText(
            "正在中断：当前这一份识别完就停，已提取的会直接显示在下面。")

    def _on_progress(self, current: int, total: int, message: str) -> None:
        self.progress_bar.setMaximum(max(total, 1))
        self.progress_bar.setValue(current)
        self.status.setText(message)

    def _on_done(self, result: ExtractResult) -> None:
        self._result = result
        self._cancel_event = None
        self.start_button.setEnabled(True)
        self.choose_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText("中断识别")
        counts = result.counts
        self.win.db.record_extract_batch(
            self.win.slot, self._zip_path.name if self._zip_path else "", counts
        )
        if result.cancelled:
            total_files = result.total_files or counts["total"]
            self.status.setText(
                f"已中断：包内共 {total_files} 份，已识别 {counts['total']} 份，"
                f"其中成功 {counts['included']}，重复 {counts['duplicate']}，"
                f"需人工复核 {counts['review']}，"
                f"非简历/信息不足 {counts['excluded']}。"
                "下面就是已提取的结果，可直接导出或转入待发送。"
            )
        else:
            self.status.setText(
                f"提取完成：共 {counts['total']} 份，成功 {counts['included']}，"
                f"重复 {counts['duplicate']}，需人工复核 {counts['review']}，"
                f"非简历/信息不足 {counts['excluded']}。"
            )
        self._fill_table()
        self.export_button.setEnabled(bool(result.records))
        self.transfer_button.setEnabled(counts["included"] > 0)
        self.win.refresh_all(except_page=self)

    def _fill_table(self) -> None:
        result = self._result
        if result is None:
            return
        keyword = self.extract_search.text().strip().lower()
        wanted = self.extract_filter.currentData() or ""
        self._visible_indices = [
            i for i, r in enumerate(result.records)
            if (not wanted or r.category == wanted)
            and (not keyword or keyword in r.name.lower()
                 or keyword in r.email.lower()
                 or keyword in r.source_file.lower())
        ]
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._visible_indices))
        for row, record in enumerate(
                result.records[i] for i in self._visible_indices):
            values = [
                record.name, record.email, record.phone,
                EXTRACT_LABELS.get(record.category, record.category),
                record.reason, record.source_file,
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col >= 3:  # 分类/原因/来源只读，姓名邮箱手机号可修正
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if record.category == "review":
                    item.setBackground(QColor("#FBF3DF"))
                elif record.category == "excluded":
                    item.setForeground(QColor("#9AA1AF"))
                elif record.category == "duplicate":
                    item.setBackground(QColor("#EEF1F8"))
                self.table.setItem(row, col, item)
        self.table.blockSignals(False)
        self.table.resizeColumnsToContents()
        self.delete_button.setEnabled(bool(result.records))
        self.clear_result_button.setEnabled(bool(result.records))
        batch = self.win.db.last_import_batch(self.win.slot)
        self.undo_transfer_button.setEnabled(
            self.win.db.count_pending_import_batch(self.win.slot, batch) > 0)

    def _on_cell_edited(self, item) -> None:
        if self._result is None or item.column() >= 3:
            return
        record = self._result.records[self._visible_indices[item.row()]]
        value = item.text().strip()
        if item.column() == 0:
            record.name = value
        elif item.column() == 1:
            record.email = value
            if record.category == "review" and "@" in value:
                record.category = "included"
                record.reason = "已人工修正邮箱"
        else:
            record.phone = value
        counts = self._result.counts
        self.status.setText(
            f"已修正。当前：成功 {counts.get('included', 0)}，"
            f"重复 {counts.get('duplicate', 0)}，"
            f"需复核 {counts.get('review', 0)}，"
            f"未纳入 {counts.get('excluded', 0)}。"
        )
        self.transfer_button.setEnabled(counts.get("included", 0) > 0)
        self._fill_table()

    def _delete_selected(self) -> None:
        if self._result is None:
            return
        rows = sorted({self._visible_indices[i.row()]
                       for i in self.table.selectedItems()}, reverse=True)
        if not rows:
            QMessageBox.information(self, "提示", "请先选中要删除的行。")
            return
        if QMessageBox.question(
            self, "确认删除", f"删除选中的 {len(rows)} 行？此操作只影响本次提取结果。"
        ) != QMessageBox.StandardButton.Yes:
            return
        for row in rows:
            del self._result.records[row]
        self._fill_table()
        counts = self._result.counts
        self.transfer_button.setEnabled(counts.get("included", 0) > 0)
        self.status.setText(f"已删除 {len(rows)} 行，剩余 {counts['total']} 行。")

    def _on_failed(self, message: str) -> None:
        self._cancel_event = None
        self.start_button.setEnabled(True)
        self.choose_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.cancel_button.setText("中断识别")
        self.status.setText(f"✗ {message}")
        QMessageBox.warning(self, "提取未完成", message)

    def _export(self) -> None:
        if not self._result:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出提取结果", "简历提取结果.xlsx", "Excel 文件 (*.xlsx)"
        )
        if not path:
            return
        visible = [self._result.records[i] for i in self._visible_indices]
        if len(visible) == len(self._result.records) and \
                self._result.output_excel and Path(self._result.output_excel).exists():
            shutil.copy(self._result.output_excel, path)
        else:
            from openpyxl import Workbook
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "提取结果"
            sheet.append(["姓名", "邮箱", "手机号", "分类", "原因", "来源文件"])
            for record in visible:
                sheet.append([record.name, record.email, record.phone,
                              EXTRACT_LABELS.get(record.category, record.category),
                              record.reason, record.source_file])
            workbook.save(path)
        self.status.setText(f"✓ 已导出当前筛选 {len(visible)} 条：{path}")

    def _transfer(self) -> None:
        if not self._result:
            return
        included = self._result.counts["included"]
        answer = QMessageBox.question(
            self, "确认转入",
            f"把成功提取的 {included} 人转入 {_account_display_name(self.win.db, self.win.slot)} 的待发送名单？\n"
            "与两个邮箱的历史名单都会去重，重复/冲突/勿扰不会进入待发送。",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        inserted = transfer_to_recipients(self.win.db, self.win.slot, self._result.records)
        pending = inserted.get("pending", 0)
        others = sum(v for k, v in inserted.items() if k != "pending")
        self.status.setText(
            f"✓ 已转入：新增待发送 {pending} 人"
            + (f"，另有 {others} 人因重复/冲突/勿扰未进入待发送" if others else "")
            + "。到「批量发邮件」页选择数量发送。"
        )
        self._fill_table()
        self.win.refresh_all(except_page=self)

    def _undo_transfer(self) -> None:
        batch = self.win.db.last_import_batch(self.win.slot)
        count = self.win.db.count_pending_import_batch(self.win.slot, batch)
        if not count:
            QMessageBox.information(self, "提示", "没有可撤回的转入待发送记录。")
            return
        if QMessageBox.question(
                self, "撤回转入",
                f"删除本次转入且仍待发送的 {count} 条记录？\n"
                "已发送、失败、状态不确定的记录不会被删除。"
        ) != QMessageBox.StandardButton.Yes:
            return
        deleted = self.win.db.delete_pending_recipients(
            self.win.slot, import_batch=batch)
        self.win.db.set_last_import_batch(self.win.slot, "")
        self.status.setText(f"✓ 已撤回转入，删除待发送 {deleted} 条。")
        self._fill_table()
        self.win.refresh_all(except_page=self)

    def _clear_result(self) -> None:
        if not self._result or not self._result.records:
            return
        if QMessageBox.question(
                self, "清空结果",
                f"清空本次提取的 {len(self._result.records)} 条结果？"
                "已转入名单的不受影响。"
        ) != QMessageBox.StandardButton.Yes:
            return
        self._result = None
        self.table.setRowCount(0)
        self.export_button.setEnabled(False)
        self.transfer_button.setEnabled(False)
        self.delete_button.setEnabled(False)
        self.clear_result_button.setEnabled(False)
        self.status.setText("提取结果已清空。")


class BatchPage(QWidget):
    def __init__(self, window: "MainWindow") -> None:
        super().__init__()
        self.win = window
        self._worker: FuncWorker | None = None
        self._engine: SendEngine | None = None
        self._table_page = 0
        self._table_total = 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.page_scroll = scroll
        content = QWidget()
        content.setSizePolicy(QSizePolicy.Policy.Expanding,
                              QSizePolicy.Policy.Minimum)
        layout = QVBoxLayout(content)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        layout.setSpacing(6)
        title = QLabel("批量发邮件")
        _set_class(title, "pageTitle")
        layout.addWidget(title)

        grid = QGridLayout()
        self.cards: dict[str, QLabel] = {}
        for index, (key, label) in enumerate(
            [("sent", "已发送"), ("pending", "待发送"),
             ("failed", "发送失败"), ("today_sent", "今日已发")]
        ):
            box, value = _stat_card(label)
            self.cards[key] = value
            grid.addWidget(box, 0, index)
        layout.addLayout(grid)

        import_row = QHBoxLayout()
        import_button = QPushButton("导入 Excel 名单")
        import_button.clicked.connect(self._import_excel)
        import_hint = QLabel("Excel：姓名 / 邮箱 / 手机号")
        import_hint.setWordWrap(True)
        import_row.addWidget(import_button)
        import_row.addWidget(import_hint)
        import_row.addStretch(1)
        self.quota_badge = QLabel("")
        _set_class(self.quota_badge, "badge")
        self.quota_badge.setProperty("state", "busy")
        import_row.addWidget(self.quota_badge)
        layout.addLayout(import_row)

        qty_row = QHBoxLayout()
        qty_row.setSpacing(10)
        qty_row.addWidget(QLabel("这次发送多少封"))
        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(0, 0)
        self.qty_spin.valueChanged.connect(self._refresh_estimate)
        self.qty_spin_widget = _spin_widget(self.qty_spin, 110)
        qty_row.addWidget(self.qty_spin_widget)
        self.qty_buttons = []
        for amount in (10, 50, 100):
            button = QPushButton(str(amount))
            button.clicked.connect(lambda _=False, a=amount: self._set_qty(a))
            self.qty_buttons.append(button)
            qty_row.addWidget(button)
        all_button = QPushButton("全部待发送")
        all_button.clicked.connect(lambda: self._set_qty(10 ** 9))
        self.qty_buttons.append(all_button)
        qty_row.addWidget(all_button)
        qty_row.addWidget(QLabel("间隔（秒）"))
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(15, 600)
        self.interval_spin.setToolTip("发送间隔最少 15 秒，只能调大，不能调小")
        self.interval_spin.setValue(15)
        self.interval_spin.valueChanged.connect(self._refresh_estimate)
        qty_row.addWidget(_spin_widget(self.interval_spin, 82))
        qty_row.addStretch(1)
        layout.addLayout(qty_row)
        self.estimate_label = QLabel("")
        layout.addWidget(self.estimate_label)

        self.progress_bar = QProgressBar()
        layout.addWidget(self.progress_bar)
        self.status = QLabel("尚未开始发送。")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        send_row = QHBoxLayout()
        self.send_button = QPushButton("批量发送")
        self.send_button.clicked.connect(self._start_send)
        self.pause_button = QPushButton("暂停")
        self.pause_button.setEnabled(False)
        self.pause_button.clicked.connect(self._toggle_pause)
        self.stop_button = QPushButton("停止")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._stop_send)
        send_row.addWidget(self.send_button)
        send_row.addWidget(self.pause_button)
        send_row.addWidget(self.stop_button)
        send_row.addStretch(1)
        layout.addLayout(send_row)

        # 名单表格：看得见、找得到、改得了、删得掉、导得出
        table_head = QHBoxLayout()
        table_head.setSpacing(8)
        table_title = QLabel("名单")
        _set_class(table_title, "cardTitle")
        table_head.addWidget(table_title)
        self.recipient_search = QLineEdit()
        self.recipient_search.setPlaceholderText("搜索姓名 / 邮箱 / 手机号 / 来源")
        self.recipient_search.setMinimumHeight(36)
        self.recipient_search.setMinimumWidth(170)
        self.recipient_search.textChanged.connect(self._on_recipient_filter)
        table_head.addWidget(self.recipient_search)
        self.recipient_status_filter = QComboBox()
        self.recipient_status_filter.addItem("全部状态", "")
        for status_key in ("pending", "sent", "failed_permanent",
                           "failed_transient", "uncertain", "duplicate",
                           "conflict", "invalid", "blocked"):
            self.recipient_status_filter.addItem(
                STATUS_LABELS[status_key], status_key)
        self.recipient_status_filter.setMinimumWidth(150)
        self.recipient_status_filter.setMinimumHeight(36)
        self.recipient_status_filter.currentIndexChanged.connect(
            self._on_recipient_filter)
        table_head.addWidget(self.recipient_status_filter)
        table_head.addStretch(1)
        self.withdraw_import_button = QPushButton("撤回本次导入")
        self.withdraw_import_button.clicked.connect(self._withdraw_import)
        table_head.addWidget(self.withdraw_import_button)
        self.clear_pending_button = QPushButton("清空待发送")
        self.clear_pending_button.clicked.connect(self._clear_pending)
        table_head.addWidget(self.clear_pending_button)
        self.delete_selected_button = QPushButton("删除选中")
        self.delete_selected_button.clicked.connect(self._delete_selected_recipients)
        table_head.addWidget(self.delete_selected_button)
        self.export_recipients_button = QPushButton("导出当前筛选")
        self.export_recipients_button.clicked.connect(self._export_recipients)
        table_head.addWidget(self.export_recipients_button)
        layout.addLayout(table_head)
        self.recipient_table = QTableWidget(0, 5)
        self.recipient_table.setMinimumHeight(210)
        self.recipient_table.setAlternatingRowColors(True)
        self.recipient_table.setHorizontalHeaderLabels(
            ["姓名", "邮箱", "手机号", "状态", "来源"])
        self.recipient_table.verticalHeader().setVisible(False)
        self.recipient_table.horizontalHeader().setStretchLastSection(True)
        self.recipient_table.setSelectionBehavior(
            QTableWidget.SelectionBehavior.SelectRows)
        self.recipient_table.setSelectionMode(
            QTableWidget.SelectionMode.ExtendedSelection)
        self.recipient_table.setEditTriggers(
            QTableWidget.EditTrigger.NoEditTriggers)
        self.recipient_table.itemDoubleClicked.connect(
            lambda _i: self._edit_selected_recipient())
        for col, width in enumerate((130, 260, 140, 110)):
            self.recipient_table.setColumnWidth(col, width)
        self.recipient_table.verticalHeader().setDefaultSectionSize(30)
        layout.addWidget(self.recipient_table, 1)
        pager = QHBoxLayout()
        self.recipient_page_label = QLabel("")
        _set_class(self.recipient_page_label, "muted")
        pager.addWidget(self.recipient_page_label)
        pager.addStretch(1)
        self.recipient_prev_button = QPushButton("上一页")
        self.recipient_prev_button.clicked.connect(
            lambda: self._turn_recipient_page(-1))
        pager.addWidget(self.recipient_prev_button)
        self.recipient_next_button = QPushButton("下一页")
        self.recipient_next_button.clicked.connect(
            lambda: self._turn_recipient_page(1))
        pager.addWidget(self.recipient_next_button)
        edit_hint = QLabel("双击一行可编辑姓名 / 邮箱 / 手机号")
        _set_class(edit_hint, "muted")
        pager.addWidget(edit_hint)
        layout.addLayout(pager)

        manage = QGroupBox("名单处理")
        manage_layout = QVBoxLayout(manage)
        self.manage_label = QLabel("")
        self.manage_label.setWordWrap(True)
        manage_layout.addWidget(self.manage_label)
        manage_grid = QGridLayout()
        manage_grid.setSpacing(8)
        for index, (text, handler) in enumerate([
            ("不确定：标记已发送", lambda: self._bulk("uncertain", "sent")),
            ("不确定：确认未发送，放回待发送", lambda: self._bulk("uncertain", "pending")),
            ("临时失败放回待发送", lambda: self._bulk("failed_transient", "pending")),
            ("清理重复/冲突/无效记录", self._cleanup),
        ]):
            button = QPushButton(text)
            button.setMinimumHeight(34)
            button.clicked.connect(handler)
            manage_grid.addWidget(button, index // 4, index % 4)
        manage_layout.addLayout(manage_grid)
        layout.addWidget(manage)
        layout.addStretch(1)

    # ---------- 刷新 ----------
    def refresh(self) -> None:
        stats = self.win.db.stats(self.win.slot)
        stats["failed"] = stats["failed_permanent"] + stats["failed_transient"]
        for key, label in self.cards.items():
            label.setText(f"{stats.get(key, 0):,}")
        pending = stats["pending"]
        remaining = self.win.db.remaining_today(self.win.slot)
        self.quota_badge.setText(f"今日还可发 {remaining} 封")
        self.quota_badge.setProperty(
            "state", "error" if remaining == 0 else "busy"
        )
        _repolish(self.quota_badge)
        self.qty_spin.setMaximum(min(pending, remaining))
        if self.qty_spin.value() == 0 and pending and remaining:
            self.qty_spin.setValue(min(50, pending, remaining))
        qty_enabled = pending > 0 and remaining > 0
        if not pending:
            qty_tip = "没有待发送名单，先导入 Excel 或从简历提取转入，数量才能选"
        elif remaining == 0:
            qty_tip = "今日发送额度已用完，明天再发或在设置页调整每日上限"
        else:
            qty_tip = f"这次发送数量，上限 {min(pending, remaining)} 封（待发送与今日剩余额度取小）"
        self.qty_spin_widget.setEnabled(qty_enabled)
        self.qty_spin_widget.setToolTip(qty_tip)
        for button in self.qty_buttons:
            button.setEnabled(qty_enabled)
            button.setToolTip(qty_tip)
        saved_interval = self.win.db.get_setting(self.win.db.setting_key(self.win.slot, "interval"), "15")
        try:
            self.interval_spin.setValue(max(15, int(saved_interval)))
        except ValueError:
            self.interval_spin.setValue(15)
        active = getattr(self.win, "active_send_slot", "")
        if active and active != self.win.slot:
            self.send_button.setEnabled(False)
            self.status.setText(
                f"{_account_display_name(self.win.db, active, '另一个邮箱')} 正在发送，"
                "全软件同时只能跑一个发送任务，不能并行发送。"
                "请等当前批次结束后再发。"
            )
        elif not active:
            self.send_button.setEnabled(self.qty_spin.maximum() > 0)
        self._refresh_estimate()
        uncertain_note = (
            f"⚠ 状态不确定 {stats['uncertain']} 封：可能已经发送成功，"
            "与普通失败不同，不要直接放回待发送重发，以免对方收到两封。\n"
            if stats["uncertain"] else ""
        )
        self.manage_label.setText(
            uncertain_note
            + f"状态不确定 {stats['uncertain']} · 临时失败 {stats['failed_transient']} · "
            f"永久失败 {stats['failed_permanent']} · 重复 {stats['duplicate']} · "
            f"跨邮箱冲突 {stats['conflict']} · 无效 {stats['invalid']} · 勿扰 {stats['blocked']}"
        )
        self._refresh_recipient_table()
        batch = self.win.db.last_import_batch(self.win.slot)
        withdrawable = self.win.db.count_pending_import_batch(
            self.win.slot, batch)
        self.withdraw_import_button.setEnabled(withdrawable > 0)
        self.withdraw_import_button.setText(
            f"撤回本次导入（{withdrawable}）" if withdrawable else "撤回本次导入")
        self.clear_pending_button.setEnabled(stats["pending"] > 0)

    def _set_qty(self, amount: int) -> None:
        pending = self.win.db.stats(self.win.slot)["pending"]
        remaining = self.win.db.remaining_today(self.win.slot)
        self.qty_spin.setValue(clamp_quantity(amount, pending, remaining))

    def _refresh_estimate(self) -> None:
        stats = self.win.db.stats(self.win.slot)
        pending = stats["pending"]
        limit = self.win.db.get_daily_limit(self.win.slot)
        remaining = self.win.db.remaining_today(self.win.slot)
        qty = clamp_quantity(self.qty_spin.value(), pending, remaining)
        if not pending:
            text = "当前邮箱没有待发送名单，请先导入 Excel 或从简历提取转入。"
        elif remaining == 0:
            text = (
                f"⚠ 今日发送额度已用完（今日已发 {stats['today_sent']} 封，"
                f"每日上限 {limit} 封）。请明天再发，或在「设置」页调整每日上限"
                "（仍须遵守邮箱服务商限制）。"
            )
        else:
            from datetime import datetime, timedelta

            finish = datetime.now() + timedelta(
                seconds=max(qty - 1, 0) * self.interval_spin.value()
            )
            text = (
                f"待发送共 {pending} 封，今日已发 {stats['today_sent']} / "
                f"上限 {limit} 封（还可发 {remaining} 封），这次发 {qty} 封，"
                f"间隔 {self.interval_spin.value()} 秒（最少 15 秒），"
                f"{format_estimate(qty, self.interval_spin.value())}，"
                f"预计 {finish:%H:%M} 左右完成。"
            )
        self.estimate_label.setText(text)

    # ---------- 导入 ----------
    def _import_excel(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入 Excel 名单", "", "Excel 文件 (*.xlsx *.xlsm)"
        )
        if not path:
            return
        try:
            raw_rows = parse_excel(Path(path))
            preview = classify_rows(self.win.db, self.win.slot, raw_rows)
        except Exception as exc:
            QMessageBox.warning(self, "导入失败", str(exc))
            return
        if preview.existing_count:
            box = QMessageBox(self)
            box.setWindowTitle("导入预览")
            box.setText(
                preview.summary_text()
                + f"\n\n其中 {preview.existing_count} 人在本邮箱名单已存在。"
                "\n· 覆盖原记录：姓名/手机号/变量列与状态按新文件更新；"
                "新文件里是待发送的，覆盖后重新进入待发送，之后可能重复发送。"
                "\n· 跳过重复：已有记录保持原样，只导入新人。"
                f"\n\n确认导入到 {_account_display_name(self.win.db, self.win.slot)}？"
            )
            overwrite_btn = box.addButton(
                "覆盖原记录导入", QMessageBox.ButtonRole.AcceptRole)
            skip_btn = box.addButton(
                "跳过重复导入", QMessageBox.ButtonRole.ActionRole)
            box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(skip_btn)
            box.exec()
            if box.clickedButton() is overwrite_btn:
                preview = classify_rows(
                    self.win.db, self.win.slot, raw_rows,
                    overwrite_existing=True)
            elif box.clickedButton() is not skip_btn:
                self.status.setText("已取消导入，名单没有变化。")
                return
        else:
            answer = QMessageBox.question(
                self, "导入预览",
                preview.summary_text()
                + f"\n\n确认导入到 {_account_display_name(self.win.db, self.win.slot)}？已发送的不会重复发，"
                "重复/冲突/勿扰不会进入待发送。",
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.status.setText("已取消导入，名单没有变化。")
                return
        inserted = commit_import(
            self.win.db, self.win.slot, preview, source=f"Excel导入:{Path(path).name}"
        )
        labels = dict(STATUS_LABELS, overwritten="覆盖原记录")
        self.status.setText(
            "✓ 导入完成：" + "，".join(
                f"{labels.get(k, k)} {v}" for k, v in inserted.items())
            + "。如导入错了，可点「撤回本次导入」。"
            if inserted else "没有新增记录（可能全部已存在）。"
        )
        self.win.refresh_all()

    # ---------- 发送 ----------
    def _start_send(self) -> None:
        active = getattr(self.win, "active_send_slot", "")
        if active:
            QMessageBox.warning(
                self, "已有发送任务",
                f"{_account_display_name(self.win.db, active, '另一个邮箱')} 正在发送，"
                "全软件同时只能跑一个发送任务，不能并行发送。"
                "请等当前批次结束后再发。",
            )
            return
        slot = self.win.slot
        account = self.win.db.get_account(slot)
        if not account:
            QMessageBox.warning(self, "提示", "当前邮箱尚未设置。")
            return
        secret = self.win.store.get(slot, account.email)
        if not secret:
            QMessageBox.warning(
                self, "提示", "找不到已保存的授权码，请到「设置」页重新保存并测试连接。"
            )
            return
        pending = self.win.db.stats(slot)["pending"]
        remaining = self.win.db.remaining_today(slot)
        qty = clamp_quantity(self.qty_spin.value(), pending, remaining)
        if pending == 0:
            QMessageBox.information(self, "提示", "没有待发送名单。")
            return
        if remaining == 0:
            QMessageBox.warning(
                self, "今日额度已用完",
                "该邮箱今日发送额度已用完，请明天再发，或在「设置」页调整每日上限"
                "（仍须遵守邮箱服务商限制）。",
            )
            return
        if qty == 0:
            QMessageBox.information(self, "提示", "请先选择这次发送数量。")
            return
        template = self.win.db.get_template(slot)
        if template.attachment_path and not Path(template.attachment_path).is_file():
            QMessageBox.warning(
                self, "附件不存在",
                f"模板附件不存在：{template.attachment_name or template.attachment_path}。"
                "请在「邮件模板」页重新选择附件后再发送。",
            )
            return
        interval = max(15, self.interval_spin.value())
        from datetime import datetime, timedelta
        finish = datetime.now() + timedelta(seconds=max(qty - 1, 0) * interval)
        unknown = unknown_variables(
            [template.subject, template.body_text, template.body_html],
            self.win.db.known_variable_columns(slot)
            + ["姓名", "邮箱", "手机号"])
        unknown_line = (
            "⚠ 未匹配变量："
            + "、".join("{" + v + "}" for v in unknown)
            + "（名单中没有此列，将原样发出）\n" if unknown else "")
        answer = QMessageBox.question(
            self, "确认发送",
            f"发件邮箱：{account.email}\n"
            f"邮件主题：{template.subject}\n"
            f"附件：{template.attachment_name or '无'}\n"
            f"发送数量：{qty} 封（待发送共 {pending} 封，今日还可发 {remaining} 封）\n"
            f"发送间隔：{interval} 秒，{format_estimate(qty, interval)}，"
            f"预计 {finish:%H:%M} 左右完成\n"
            + unknown_line + "\n"
            "请核对以上信息无误，确认开始发送？",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.win.db.set_setting(self.win.db.setting_key(slot, "interval"), str(interval))
        self._engine = SendEngine(
            self.win.db, account, secret, template,
            interval_seconds=interval,
            on_progress=lambda info: self._worker.progress_info.emit(info)
            if self._worker else None,
        )
        engine = self._engine
        self.win.active_send_slot = slot
        self.send_button.setEnabled(False)
        self.pause_button.setEnabled(True)
        self.pause_button.setText("暂停")
        self.stop_button.setEnabled(True)
        self.progress_bar.setMaximum(qty)
        self.progress_bar.setValue(0)
        self.status.setText("正在发送……")

        def task(_progress, _info):
            return engine.run(qty)

        self._worker = FuncWorker(task)
        self._worker.progress_info.connect(self._on_send_progress)
        self._worker.done.connect(self._on_send_done)
        self._worker.failed.connect(self._on_send_failed)
        self._worker.start()

    def _on_send_progress(self, info: dict) -> None:
        event = info.get("event")
        if event == "pause_requested":
            self.status.setText("暂停请求已提交，正在完成当前封……")
            return
        if event == "paused":
            self.pause_button.setText("继续")
            self.status.setText("已暂停（当前封已处理完），可继续或停止。")
            return
        if event == "resumed":
            self.pause_button.setText("暂停")
            self.status.setText("已继续发送……")
            return
        self.progress_bar.setMaximum(info["total"])
        self.progress_bar.setValue(info["current"])
        percent = int(info["current"] * 100 / max(info["total"], 1))
        current_email = _mask_email(info.get("email", ""))
        self.status.setText(
            f"正在发送 {percent}%：第 {info['current']} / {info['total']} 封"
            + (f"（当前 {current_email}）" if current_email else "")
            + f"，成功 {info['succeeded']}，失败 {info['failed']}"
            + (f"，状态不确定 {info['uncertain']}" if info.get("uncertain") else "")
            + "。"
        )

    def _finish_send_ui(self) -> None:
        self.win.active_send_slot = ""
        self.send_button.setEnabled(True)
        self.pause_button.setEnabled(False)
        self.stop_button.setEnabled(False)
        self._engine = None
        self.win.refresh_all(except_page=self)
        self.refresh()

    def _on_send_done(self, summary) -> None:
        if summary.status in ("error", "rate_limited", "uncertain_stopped"):
            title = {
                "error": "发送停止",
                "rate_limited": "服务商限流，整批已暂停",
                "uncertain_stopped": "有状态不确定的邮件，整批已停止",
            }[summary.status]
            self.status.setText(f"✗ {title}：{summary.error}")
            QMessageBox.warning(self, title, summary.error)
        elif summary.status == "stopped":
            self.status.setText(
                f"已停止：成功 {summary.succeeded}，失败 {summary.failed}，"
                "未发的仍在待发送中，下次可继续。"
            )
        else:
            self.status.setText(
                f"✓ 发送完成：成功 {summary.succeeded}，失败 {summary.failed}。"
            )
        self._finish_send_ui()

    def _on_send_failed(self, message: str) -> None:
        self.status.setText(f"✗ 发送出错：{message}")
        self._finish_send_ui()

    def _toggle_pause(self) -> None:
        if not self._engine:
            return
        if self._engine.pause_requested:
            self._engine.resume()
            self.pause_button.setText("暂停")
            self.status.setText("已继续发送……")
        else:
            self._engine.pause()
            self.pause_button.setText("继续")
            # 当前封可能还没处理完：先显示请求已提交，引擎确认后再显示已暂停。
            self.status.setText("暂停请求已提交，正在完成当前封……")

    def _stop_send(self) -> None:
        if self._engine:
            self._engine.stop()
            self.status.setText("正在停止（当前这封处理完即停）……")

    # ---------- 名单处理 ----------
    def _bulk(self, from_status: str, to_status: str) -> None:
        count = self.win.db.stats(self.win.slot)[from_status]
        if not count:
            QMessageBox.information(self, "提示", "没有这类记录。")
            return
        if from_status == "uncertain" and to_status == "pending":
            answer = QMessageBox.warning(
                self, "二次确认：可能重复发送",
                f"这 {count} 封状态不确定，可能已经发送成功。\n"
                "放回待发送后会再次发送，对方可能收到两封。\n\n"
                "确认这些邮件确实没有发送成功，并放回待发送？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            changed = self.win.db.resolve_uncertain(self.win.slot, "pending")
            self.status.setText(
                f"✓ 已把 {changed} 条不确定记录放回待发送（已记录处理时间和原状态）。"
            )
        elif from_status == "uncertain" and to_status == "sent":
            answer = QMessageBox.question(
                self, "确认标记已发送",
                f"把这 {count} 封状态不确定的邮件标记为已发送？\n"
                "标记后不会再发送；处理时间和原状态会被记录。",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            changed = self.win.db.resolve_uncertain(self.win.slot, "sent")
            self.status.setText(
                f"✓ 已把 {changed} 条不确定记录标记为已发送（已记录处理时间和原状态）。"
            )
        else:
            answer = QMessageBox.question(
                self, "确认", f"把 {_account_display_name(self.win.db, self.win.slot)} 的 {count} 条记录处理为目标状态？"
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            changed = self.win.db.bulk_set_status(self.win.slot, from_status, to_status)
            self.status.setText(f"✓ 已处理 {changed} 条。")
        self.win.refresh_all()

    def _cleanup(self) -> None:
        answer = QMessageBox.question(
            self, "确认清理",
            f"删除 {_account_display_name(self.win.db, self.win.slot)} 的重复、跨邮箱冲突、无效记录？\n"
            "已发送和待发送记录不受影响。",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        deleted = self.win.db.delete_recipients_by_status(
            self.win.slot, ("duplicate", "conflict", "invalid")
        )
        self.status.setText(f"✓ 已清理 {deleted} 条。")
        self.win.refresh_all()

    # ---------- 名单表格 ----------
    _PAGE_SIZE = 100

    def _on_recipient_filter(self, *_args) -> None:
        self._table_page = 0
        self._refresh_recipient_table()

    def _turn_recipient_page(self, delta: int) -> None:
        pages = max(1, (self._table_total + self._PAGE_SIZE - 1) // self._PAGE_SIZE)
        self._table_page = max(0, min(pages - 1, self._table_page + delta))
        self._refresh_recipient_table()

    def _filtered_recipients(self, limit: int, offset: int):
        status = self.recipient_status_filter.currentData() or ""
        return self.win.db.list_recipients(
            self.win.slot, status=status,
            keyword=self.recipient_search.text(), limit=limit, offset=offset)

    def _refresh_recipient_table(self) -> None:
        if not hasattr(self, "recipient_table"):
            return
        rows, total = self._filtered_recipients(
            self._PAGE_SIZE, self._table_page * self._PAGE_SIZE)
        if not rows and total and self._table_page:
            self._table_page = 0
            rows, total = self._filtered_recipients(self._PAGE_SIZE, 0)
        self._table_total = total
        badge_colors = {
            "pending": ("#E6EAF9", "#3348C5"), "sent": ("#E3F2EA", "#1E7A4F"),
            "failed_permanent": ("#FBE9E9", "#B23A3A"),
            "failed_transient": ("#FBF3DF", "#8A6D1E"),
            "uncertain": ("#FBF3DF", "#8A6D1E"),
        }
        self.recipient_table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            values = [row["name"], row["email"], row["phone"],
                      STATUS_LABELS.get(row["status"], row["status"]),
                      row["source"]]
            for col, value in enumerate(values):
                item = QTableWidgetItem(str(value or ""))
                item.setToolTip(str(value or ""))
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, int(row["id"]))
                    item.setData(Qt.ItemDataRole.UserRole + 1, row["status"])
                if col == 3 and row["status"] in badge_colors:
                    bg, fg = badge_colors[row["status"]]
                    item.setBackground(QColor(bg))
                    item.setForeground(QColor(fg))
                self.recipient_table.setItem(row_index, col, item)
        pages = max(1, (total + self._PAGE_SIZE - 1) // self._PAGE_SIZE)
        self.recipient_page_label.setText(
            f"共 {total} 条 · 第 {self._table_page + 1} / {pages} 页"
            if total else "暂无名单，导入 Excel 或从简历提取转入后会显示在这里。")
        self.recipient_prev_button.setEnabled(self._table_page > 0)
        self.recipient_next_button.setEnabled(self._table_page < pages - 1)

    def _selected_recipient_rows(self) -> list[tuple[int, str]]:
        selected = []
        for index in self.recipient_table.selectionModel().selectedRows():
            item = self.recipient_table.item(index.row(), 0)
            if item is not None:
                selected.append((int(item.data(Qt.ItemDataRole.UserRole)),
                                 str(item.data(Qt.ItemDataRole.UserRole + 1))))
        return selected

    def _edit_selected_recipient(self) -> None:
        selected = self._selected_recipient_rows()
        if len(selected) != 1:
            QMessageBox.information(self, "提示", "请先选中一行再编辑。")
            return
        recipient_id = selected[0][0]
        row_index = self.recipient_table.currentRow()
        current = [self.recipient_table.item(row_index, c).text()
                   for c in range(3)]
        dialog = QDialog(self)
        dialog.setWindowTitle("编辑名单")
        form = QFormLayout(dialog)
        edits = []
        for label, value in zip(("姓名", "邮箱", "手机号"), current):
            edit = QLineEdit(value)
            edit.setMinimumWidth(300)
            form.addRow(label, edit)
            edits.append(edit)
        buttons = QHBoxLayout()
        save = QPushButton("保存")
        _set_class(save, "primary")
        cancel = QPushButton("取消")
        cancel.clicked.connect(dialog.reject)
        buttons.addWidget(save)
        buttons.addWidget(cancel)
        form.addRow(buttons)

        def do_save() -> None:
            try:
                self.win.db.update_recipient(
                    self.win.slot, recipient_id,
                    edits[0].text(), edits[1].text(), edits[2].text())
            except ValueError as exc:
                QMessageBox.warning(dialog, "无法保存", str(exc))
                return
            dialog.accept()
            self.status.setText("✓ 名单已更新。")
            self.win.refresh_all()

        save.clicked.connect(do_save)
        dialog.exec()

    def _withdraw_import(self) -> None:
        batch = self.win.db.last_import_batch(self.win.slot)
        count = self.win.db.count_pending_import_batch(self.win.slot, batch)
        if not count:
            QMessageBox.information(
                self, "提示", "没有可撤回的本次导入待发送记录。")
            return
        answer = QMessageBox.question(
            self, "撤回本次导入",
            f"删除本次导入且仍待发送的 {count} 条记录？\n"
            "已发送、失败、状态不确定的记录不会被删除。")
        if answer != QMessageBox.StandardButton.Yes:
            return
        deleted = self.win.db.delete_pending_recipients(
            self.win.slot, import_batch=batch)
        self.win.db.set_last_import_batch(self.win.slot, "")
        self.status.setText(f"✓ 已撤回本次导入，删除待发送 {deleted} 条。")
        self.win.refresh_all()

    def _clear_pending(self) -> None:
        count = self.win.db.stats(self.win.slot)["pending"]
        if not count:
            QMessageBox.information(self, "提示", "没有待发送记录。")
            return
        answer = QMessageBox.warning(
            self, "清空待发送",
            f"删除当前邮箱全部 {count} 条待发送记录？\n"
            "已发送、失败、状态不确定的记录不会被删除。此操作不可恢复。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        deleted = self.win.db.delete_pending_recipients(self.win.slot)
        self.status.setText(f"✓ 已清空待发送 {deleted} 条。")
        self.win.refresh_all()

    def _delete_selected_recipients(self) -> None:
        selected = self._selected_recipient_rows()
        if not selected:
            QMessageBox.information(self, "提示", "请先选中要删除的行。")
            return
        from collections import Counter

        by_status = Counter(status for _rid, status in selected)
        detail = "，".join(
            f"{STATUS_LABELS.get(k, k)} {v}" for k, v in by_status.items())
        history = sum(by_status.get(k, 0)
                      for k in ("sent", "uncertain"))
        warning = (
            "\n\n⚠ 选中包含已发送/状态不确定记录：删除等于删掉防重复历史，"
            "之后重新导入同一邮箱会被当新人，可能重复发送。"
            if history else "")
        answer = QMessageBox.warning(
            self, "删除选中",
            f"删除选中的 {len(selected)} 条记录（{detail}）？"
            f"{warning}\n此操作不可恢复（导入/发送前有自动备份，可在设置页恢复数据库）。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.win.db.auto_backup("before-delete-selected")
        deleted = self.win.db.delete_recipients(
            self.win.slot, ids=[rid for rid, _status in selected])
        self.status.setText(f"✓ 已删除选中 {deleted} 条（{detail}）。")
        self.win.refresh_all()

    def _export_recipients(self) -> None:
        rows, total = self._filtered_recipients(100000, 0)
        if not total:
            QMessageBox.information(self, "提示", "当前筛选没有可导出的名单。")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "导出名单", "名单.xlsx", "Excel 文件 (*.xlsx)")
        if not path:
            return
        from openpyxl import Workbook
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "名单"
        sheet.append(["姓名", "邮箱", "手机号", "状态", "来源"])
        for row in rows:
            sheet.append([row["name"], row["email"], row["phone"],
                          STATUS_LABELS.get(row["status"], row["status"]),
                          row["source"]])
        workbook.save(path)
        self.status.setText(f"✓ 已导出当前筛选 {total} 条：{path}")


class RecordsPage(QWidget):
    def __init__(self, window: "MainWindow") -> None:
        super().__init__()
        self.win = window
        layout = QVBoxLayout(self)
        title = QLabel("发送记录")
        _set_class(title, "pageTitle")
        layout.addWidget(title)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("状态"))
        self.status_filter = QComboBox()
        self.status_filter.addItems(["全部", "已完成", "已停止", "出错", "限流暂停"])
        self.status_filter.setMinimumWidth(168)
        self.status_filter.setMinimumHeight(40)
        self.status_filter.currentTextChanged.connect(lambda _t: self.refresh())
        filter_row.addWidget(self.status_filter)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索主题 / 邮箱 / 状态")
        self.search_edit.setMinimumWidth(240)
        self.search_edit.setMinimumHeight(40)
        self.search_edit.textChanged.connect(lambda _t: self.refresh())
        filter_row.addWidget(self.search_edit)
        filter_row.addStretch(1)
        layout.addLayout(filter_row)
        self.table = QTableWidget(0, 8)
        self.table.setMinimumHeight(280)
        self.table.setAlternatingRowColors(True)
        self.table.setHorizontalHeaderLabels(
            ["批次", "邮箱", "开始时间", "结束时间", "计划", "成功", "失败", "状态/主题"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemDoubleClicked.connect(lambda _i: self._show_detail())
        layout.addWidget(self.table, 1)
        row = QHBoxLayout()
        export_button = QPushButton("导出当前筛选 Excel")
        export_button.clicked.connect(self._export)
        log_button = QPushButton("打开日志目录")
        log_button.clicked.connect(
            lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(log_dir(self.win.data_dir)))
            )
        )
        row.addWidget(export_button)
        detail_button = QPushButton("查看批次详情")
        detail_button.clicked.connect(self._show_detail)
        row.addWidget(detail_button)
        self.retry_button = QPushButton("临时失败放回待发送")
        self.retry_button.clicked.connect(self._retry_transient)
        row.addWidget(self.retry_button)
        row.addWidget(log_button)
        row.addStretch(1)
        layout.addLayout(row)

    def refresh(self) -> None:
        batches = self._filtered_batches()
        self.table.setRowCount(len(batches))
        for row, b in enumerate(batches):
            values = [
                str(b["id"]),
                _account_display_name(self.win.db, b["slot"], "当前邮箱"),
                b["started_at"], b["finished_at"],
                str(b["planned"]), str(b["succeeded"]), str(b["failed"]),
                {'finished': '已完成', 'stopped': '已停止', 'error': '出错', 'rate_limited': '限流暂停', 'uncertain_stopped': '状态不确定', 'running': '发送中'}.get(b["status"], b["status"]) + " / " + b["template_subject"],
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                # 邮箱列显示 @ 前短名，悬停看完整地址。
                item.setToolTip(
                    _account_email(self.win.db, b["slot"], value)
                    if col == 1 else value)
                self.table.setItem(row, col, item)
        self.table.resizeColumnsToContents()

    def _filtered_batches(self):
        batches = self.win.db.list_batches(self.win.slot, limit=10000)
        wanted = {
            "已完成": {"completed", "done", "finished"},
            "已停止": {"stopped"},
            "出错": {"error", "uncertain_stopped"},
            "限流暂停": {"rate_limited"},
        }.get(self.status_filter.currentText())
        if wanted is not None:
            batches = [b for b in batches if b["status"] in wanted]
        keyword = self.search_edit.text().strip().lower()
        if keyword:
            batches = [
                b for b in batches
                if keyword in (b["template_subject"] or "").lower()
                or keyword in _account_email(
                    self.win.db, b["slot"], "").lower()
                or keyword in (b["status"] or "").lower()
            ]
        return batches

    def _show_detail(self) -> None:
        row = self.table.currentRow()
        batches = self._filtered_batches()
        if row < 0 or row >= len(batches):
            QMessageBox.information(self, "提示", "请先选中一个批次。")
            return
        batch = batches[row]
        attempts = self.win.db.list_batch_attempts(batch["id"])
        dialog = QDialog(self)
        dialog.setWindowTitle(
            f"批次 {batch['id']} 详情（计划 {batch['planned']}，"
            f"成功 {batch['succeeded']}，失败 {batch['failed']}）"
        )
        dialog.resize(720, 440)
        layout = QVBoxLayout(dialog)
        table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["收件邮箱", "结果", "说明", "时间"])
        table.verticalHeader().setVisible(False)
        table.setRowCount(len(attempts))
        labels = {"sent": "成功", "failed": "失败", "uncertain": "不确定",
                  "sending": "发送中"}
        for i, attempt in enumerate(attempts):
            values = [attempt["email"],
                      labels.get(attempt["status"], attempt["status"]),
                      attempt["detail"] or "", attempt["finished_at"] or ""]
            for col, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if attempt["status"] == "failed":
                    item.setBackground(QColor("#FBE9E9"))
                elif attempt["status"] == "uncertain":
                    item.setBackground(QColor("#FBF3DF"))
                table.setItem(i, col, item)
        table.horizontalHeader().setStretchLastSection(True)
        table.resizeColumnsToContents()
        layout.addWidget(table)
        if not attempts:
            layout.addWidget(QLabel("该批次没有逐封记录。"))
        close_button = QPushButton("关闭")
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button)
        dialog.exec()

    def _retry_transient(self) -> None:
        count = self.win.db.stats(self.win.slot)["failed_transient"]
        if not count:
            QMessageBox.information(self, "提示", "没有临时失败记录。")
            return
        if QMessageBox.question(
                self, "放回待发送",
                f"把 {count} 条临时失败记录放回待发送？下次批量发送时会重试。"
        ) != QMessageBox.StandardButton.Yes:
            return
        changed = self.win.db.bulk_set_status(
            self.win.slot, "failed_transient", "pending")
        QMessageBox.information(
            self, "完成", f"已放回待发送 {changed} 条，到「批量发邮件」页发送。")
        self.win.refresh_all()

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出发送记录", "发送记录.xlsx", "Excel 文件 (*.xlsx)"
        )
        if not path:
            return
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "发送记录"
        sheet.append(["批次", "邮箱", "开始时间", "结束时间", "计划", "尝试",
                      "成功", "失败", "状态", "模板主题"])
        for b in self._filtered_batches():
            sheet.append([
                b["id"], _account_email(self.win.db, b["slot"], "当前邮箱"),
                b["started_at"], b["finished_at"], b["planned"],
                b["attempted"], b["succeeded"], b["failed"], b["status"],
                b["template_subject"],
            ])
        workbook.save(path)
        QMessageBox.information(self, "完成", f"已导出：{path}")


class SettingsPage(QWidget):
    def __init__(self, window: "MainWindow") -> None:
        super().__init__()
        self.win = window
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.page_scroll = scroll
        content = QWidget()
        content.setSizePolicy(QSizePolicy.Policy.Expanding,
                              QSizePolicy.Policy.Minimum)
        layout = QVBoxLayout(content)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        self.title = QLabel("设置")
        _set_class(self.title, "pageTitle")
        layout.addWidget(self.title)
        columns = QHBoxLayout()
        columns.setSpacing(14)
        left_column = QVBoxLayout()
        right_column = QVBoxLayout()
        columns.addLayout(left_column, 55)
        columns.addLayout(right_column, 45)
        layout.addLayout(columns)
        layout.addStretch(1)
        self.account_box = QGroupBox("当前邮箱设置")
        account_layout = QVBoxLayout(self.account_box)
        self.account_form = AccountForm(window.db, window.store, window.slot, show_title=False)
        self.account_form.saved.connect(lambda _slot: window.refresh_all())
        account_layout.addWidget(self.account_form)
        replace_row = QHBoxLayout()
        self.replace_button = QPushButton("替换为其他邮箱")
        self.replace_button.clicked.connect(self._start_replace)
        replace_row.addWidget(self.replace_button)
        replace_row.addStretch(1)
        account_layout.addLayout(replace_row)
        left_column.addWidget(self.account_box)
        left_column.addStretch(1)

        data_box = QGroupBox("数据与备份")
        data_layout = QVBoxLayout(data_box)
        self.data_label = QLabel("")
        self.data_label.setWordWrap(True)
        data_layout.addWidget(self.data_label)
        row = QGridLayout()
        row.setSpacing(10)
        for index, (text, handler) in enumerate([
            ("备份数据库", self._backup),
            ("恢复数据库", self._restore),
            ("导入勿扰名单", self._import_do_not_contact),
            ("打开数据目录", self._open_data_dir),
        ]):
            button = QPushButton(text)
            button.clicked.connect(handler)
            row.addWidget(button, index // 2, index % 2)
        data_layout.addLayout(row)
        right_column.addWidget(data_box)

        limit_box = QGroupBox("每日发送上限（当前邮箱）")
        limit_layout = QVBoxLayout(limit_box)
        limit_row = QHBoxLayout()
        limit_row.addWidget(QLabel("每日最多发送（封）"))
        self.daily_limit_spin = QSpinBox()
        self.daily_limit_spin.setRange(1, 999)
        self.daily_limit_spin.setValue(300)
        limit_row.addWidget(_spin_widget(self.daily_limit_spin, 110))
        save_limit = QPushButton("保存每日上限")
        save_limit.clicked.connect(self._save_daily_limit)
        limit_row.addWidget(save_limit)
        limit_row.addStretch(1)
        limit_layout.addLayout(limit_row)
        limit_hint = QLabel("默认 300，上限 500。")
        limit_hint.setWordWrap(True)
        limit_layout.addWidget(limit_hint)
        self.limit_status = QLabel("")
        limit_layout.addWidget(self.limit_status)
        right_column.addWidget(limit_box)
        about_box = QGroupBox("关于")
        about_layout = QVBoxLayout(about_box)
        about_label = QLabel(
            f"{APP_NAME} 版本 {__version__}\n"
            "双邮箱工作区 · 简历提取 · 批量发邮件\n"
            "数据保存在本机，不上传云端。"
        )
        about_label.setWordWrap(True)
        about_layout.addWidget(about_label)
        right_column.addWidget(about_box)
        right_column.addStretch(1)

    def refresh(self) -> None:
        email = _account_email(self.win.db, self.win.slot)
        self.title.setText("设置")
        self.title.setToolTip(email)
        self.account_box.setTitle(f"{_short_email(email, 36)} 设置")
        self.account_box.setToolTip(email)
        self.account_form.set_slot(self.win.slot)
        self.daily_limit_spin.setValue(self.win.db.get_daily_limit(self.win.slot))
        self.limit_status.setText(
            f"{_account_display_name(self.win.db, self.win.slot)} 当前每日上限 "
            f"{self.win.db.get_daily_limit(self.win.slot)} 封，"
            f"今日还可发 {self.win.db.remaining_today(self.win.slot)} 封。"
        )
        self.data_label.setText(
            f"数据目录：{self.win.data_dir}\n勿扰名单：{self.win.db.do_not_contact_count()} 个邮箱"
        )

    def _start_replace(self) -> None:
        form = self.account_form
        form.email_edit.clear()
        form.code_edit.clear()
        form.host_edit.clear()
        form._set_badge("待替换", "busy")
        form.status_label.setText("填写新邮箱后保存。")
        form.email_edit.setFocus()

    def _save_daily_limit(self) -> None:
        try:
            value = self.win.db.set_daily_limit(
                self.win.slot, self.daily_limit_spin.value()
            )
        except ValueError as exc:
            QMessageBox.warning(self, "每日上限不接受", str(exc))
            self.daily_limit_spin.setValue(
                self.win.db.get_daily_limit(self.win.slot)
            )
            return
        self.limit_status.setText(f"✓ {_account_display_name(self.win.db, self.win.slot)} 每日上限已保存为 {value} 封。")
        self.win.refresh_all(except_page=self)

    def _backup(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "备份数据库", "Garfield to ZZZ备份.sqlite3", "SQLite 备份 (*.sqlite3)"
        )
        if not path:
            return
        self.win.db.backup_to(Path(path))
        QMessageBox.information(self, "完成", f"已备份到：{path}")

    def _restore(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "恢复数据库", "", "SQLite 备份 (*.sqlite3 *.db)"
        )
        if not path:
            return
        answer = QMessageBox.question(
            self, "确认恢复",
            "恢复后将用备份替换当前名单、模板和记录。"
            "恢复前会自动备份当前库到 Backup 子文件夹。确认？",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.win.db.restore_from(Path(path))
        except Exception as exc:
            QMessageBox.warning(self, "恢复失败", str(exc))
            return
        QMessageBox.information(self, "完成", "已恢复备份。")
        self.win.refresh_all()

    def _import_do_not_contact(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入勿扰名单", "", "名单文件 (*.xlsx *.xlsm *.txt)"
        )
        if not path:
            return
        try:
            emails = parse_email_list_file(Path(path))
        except Exception as exc:
            QMessageBox.warning(self, "导入失败", str(exc))
            return
        added = self.win.db.add_do_not_contact(emails, note=f"导入:{Path(path).name}")
        QMessageBox.information(
            self, "完成",
            f"读取 {len(emails)} 个邮箱，新增勿扰 {added} 个；"
            "名单中已有的待发送记录已改为勿扰，永不发送。",
        )
        self.win.refresh_all()

    def _open_data_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.win.data_dir)))



class AddAccountPage(QWidget):
    """首页内添加第二个邮箱。"""

    finished = Signal(str)
    cancelled = Signal()

    def __init__(self, db: Database, store: SecretStore) -> None:
        super().__init__()
        self.db = db
        self.store = store
        self.slot = "B"
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 20, 28, 20)
        outer.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        container = QWidget()
        container.setMaximumWidth(560)
        container.setMinimumWidth(480)
        box = QVBoxLayout(container)
        box.setSpacing(16)
        title = QLabel("添加邮箱")
        _set_class(title, "appTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(title)
        card = QFrame()
        _set_class(card, "card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(22, 18, 22, 18)
        self.form = AccountForm(db, store, self.slot)
        self.form.saved.connect(lambda slot: self.finished.emit(slot))
        card_layout.addWidget(self.form)
        box.addWidget(card)
        back = QPushButton("返回首页")
        back.clicked.connect(self.cancelled.emit)
        box.addWidget(back)
        row.addWidget(container, 10)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)

    def prepare(self, slot: str) -> None:
        self.slot = slot
        self.form.set_slot(slot)


class HelpFabButton(QPushButton):
    """右下角悬浮帮助按钮：圆形问号，可拖动，点按展开面板。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__("?", parent)
        self.setFixedSize(52, 52)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("帮助：点我提问")
        self.setStyleSheet(
            "QPushButton { background: #3348C5; color: #FFFFFF;"
            " border: none; border-radius: 26px;"
            " font-size: 24px; font-weight: 700; padding: 0; }"
            "QPushButton:hover { background: #2B3EB0; }"
            "QPushButton:pressed { background: #24358F; }")
        from PySide6.QtWidgets import QGraphicsDropShadowEffect
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(28, 35, 51, 90))
        self.setGraphicsEffect(shadow)
        self._drag_offset = None
        self._dragged = False
        self.user_moved = False

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.position().toPoint()
            self._dragged = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and \
                event.buttons() & Qt.MouseButton.LeftButton:
            parent = self.parentWidget()
            pos = self.mapTo(parent, event.position().toPoint()) \
                - self._drag_offset
            if (pos - self.pos()).manhattanLength() > 4:
                self._dragged = True
                self.user_moved = True
            x = max(8, min(pos.x(), parent.width() - self.width() - 8))
            y = max(8, min(pos.y(), parent.height() - self.height() - 8))
            self.move(x, y)
            window = parent.window()
            if hasattr(window, "_position_help_panel"):
                window._position_help_panel()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        dragged = self._dragged
        self._drag_offset = None
        self._dragged = False
        if dragged:
            event.accept()
            return
        super().mouseReleaseEvent(event)


class HelpPanel(QFrame):
    """悬浮帮助面板：空白对话框，提问后本地知识库自动回复。"""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.win = window
        self.setObjectName("helpPanel")
        self.setStyleSheet(
            "QFrame#helpPanel { background: #FFFFFF;"
            " border: 1px solid #D5D9E1; border-radius: 14px; }")
        from PySide6.QtWidgets import QGraphicsDropShadowEffect
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(30)
        shadow.setOffset(-4, 8)
        shadow.setColor(QColor(28, 35, 51, 80))
        self.setGraphicsEffect(shadow)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        head = QHBoxLayout()
        title = QLabel("帮助助手")
        _set_class(title, "cardTitle")
        head.addWidget(title)
        head.addStretch(1)
        self.close_button = QPushButton("关闭")
        self.close_button.setFixedHeight(32)
        self.close_button.clicked.connect(self._close_panel)
        head.addWidget(self.close_button)
        layout.addLayout(head)
        self.chat = QTextBrowser()
        self.chat.setOpenExternalLinks(False)
        self.chat.setOpenLinks(False)
        self.chat.anchorClicked.connect(self._on_suggestion_clicked)
        self.chat.setMinimumHeight(150)
        self.chat.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        layout.addWidget(self.chat, 1)
        self.thinking_label = QLabel("")
        _set_class(self.thinking_label, "muted")
        self.thinking_label.setVisible(False)
        layout.addWidget(self.thinking_label)
        input_row = QHBoxLayout()
        input_row.setSpacing(8)
        self.input = QLineEdit()
        self.input.setMinimumHeight(40)
        self.input.setPlaceholderText("输入问题")
        self.input.returnPressed.connect(self._ask_from_input)
        input_row.addWidget(self.input, 1)
        self.send_button = QPushButton("提问")
        _set_class(self.send_button, "primary")
        self.send_button.setMinimumHeight(40)
        self.send_button.clicked.connect(self._ask_from_input)
        input_row.addWidget(self.send_button)
        layout.addLayout(input_row)
        self._greeted = False
        # 回复延迟：None=按答案长度自动 0.8-2.5 秒；测试可设 0 立即回复
        self.reply_delay_ms: int | None = None
        self._pending_reply = None
        self._dots = 0
        self._reply_timer = QTimer(self)
        self._reply_timer.setSingleShot(True)
        self._reply_timer.timeout.connect(self._deliver_reply)
        self._dots_timer = QTimer(self)
        self._dots_timer.setInterval(320)
        self._dots_timer.timeout.connect(self._tick_dots)
        self.setVisible(False)

    def show_panel(self) -> None:
        if not self._greeted:
            self._append("助手", "你好，有什么可以帮你？")
            self._greeted = True
        self.setVisible(True)
        self.raise_()
        self.input.setFocus()

    def _append(self, who: str, text: str, suggestions=()) -> None:
        body = html_lib.escape(text).replace("\n", "<br>")
        color = "#3348C5" if who == "你" else "#1C2333"
        extra = ""
        if suggestions:
            from urllib.parse import quote
            links = "<br>".join(
                f'<a href="ask:{quote(q)}" style="color:#3348C5;">'
                f'{html_lib.escape(q)}</a>' for q in suggestions)
            extra = f'<p style="margin:2px 0 10px;">{links}</p>'
        self.chat.append(
            f'<p style="margin:0 0 10px;"><b style="color:{color};">'
            f'{who}：</b>{body}</p>{extra}')
        bar = self.chat.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _on_suggestion_clicked(self, url) -> None:
        from urllib.parse import unquote
        text = url.toString()
        if text.startswith("ask:"):
            self.ask(unquote(text[4:]))

    def _ask_from_input(self) -> None:
        question = self.input.text().strip()
        if question:
            self.input.clear()
            self.ask(question)

    def _close_panel(self) -> None:
        self._cancel_pending()
        self.hide()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._cancel_pending()
        super().hideEvent(event)

    def _cancel_pending(self) -> None:
        self._reply_timer.stop()
        self._dots_timer.stop()
        self._pending_reply = None
        self.thinking_label.setVisible(False)
        self.send_button.setEnabled(True)

    def _tick_dots(self) -> None:
        self._dots = self._dots % 3 + 1
        self.thinking_label.setText("助手正在思考" + "…" * self._dots)

    def ask(self, question: str) -> None:
        if self._pending_reply is not None:
            return  # 思考期间防重复提问，输入框仍可打字
        self._append("你", question)
        reply = answer_question(question, page=self.win.current_help_page())
        if self.reply_delay_ms is not None:
            delay = max(0, int(self.reply_delay_ms))
        else:
            delay = min(2500, 800 + len(reply.text) * 4)
        if delay <= 0:
            self._append("助手", reply.text, reply.suggestions)
            return
        self._pending_reply = reply
        self.send_button.setEnabled(False)
        self._dots = 1
        self.thinking_label.setText("助手正在思考…")
        self.thinking_label.setVisible(True)
        self._dots_timer.start()
        self._reply_timer.start(delay)

    def _deliver_reply(self) -> None:
        reply, self._pending_reply = self._pending_reply, None
        self._dots_timer.stop()
        self.thinking_label.setVisible(False)
        self.send_button.setEnabled(True)
        if reply is not None:
            self._append("助手", reply.text, reply.suggestions)


class MainWindow(QMainWindow):
    def __init__(self, db: Database, store: SecretStore, data_dir: Path) -> None:
        super().__init__()
        self.db = db
        self.store = store
        self.data_dir = Path(data_dir)
        configured = db.configured_slots()
        self.slot = configured[0] if configured else "A"
        self.active_send_slot = ""
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setWindowIcon(_app_icon())
        self.setStyleSheet(_app_style())
        self.resize(1180, 760)
        self.setMinimumSize(1024, 680)
        try:
            parts = [int(v) for v in
                     db.get_setting("window_geometry", "").split(",")]
            if len(parts) == 4 and parts[0] >= 1024 and parts[1] >= 680:
                self.resize(parts[0], parts[1])
                if parts[2] >= 0 and parts[3] >= 0:
                    self.move(parts[2], parts[3])
        except (ValueError, Exception):
            pass

        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.setup_page = SetupPage(db, store)
        self.setup_page.finished.connect(self._enter_home)
        self.stack.addWidget(self.setup_page)
        self.add_page = AddAccountPage(db, store)
        self.add_page.finished.connect(self._on_account_added)
        self.add_page.cancelled.connect(self._enter_home)
        self.stack.addWidget(self.add_page)

        home = QWidget()
        self.home_widget = home
        home_layout = QVBoxLayout(home)
        home_layout.setContentsMargins(0, 0, 0, 0)
        home_layout.setSpacing(0)
        top_bar = QFrame()
        _set_class(top_bar, "topBar")
        top = QHBoxLayout(top_bar)
        top.setContentsMargins(22, 13, 22, 13)
        top.setSpacing(14)
        app_label = QLabel(APP_NAME)
        _set_class(app_label, "cardTitle")
        top.addWidget(app_label)
        self.current_label = QLabel("")
        _set_class(self.current_label, "muted")
        top.addWidget(self.current_label)
        top.addStretch(1)
        self.switch_buttons: dict[str, QPushButton] = {}
        for slot in SLOTS:
            button = QPushButton("邮箱")
            _set_class(button, "segment")
            button.setCheckable(True)
            button.clicked.connect(lambda _=False, s=slot: self.switch_slot(s))
            self.switch_buttons[slot] = button
            top.addWidget(button)
        self.add_button = QPushButton("+ 添加邮箱")
        _set_class(self.add_button, "primary")
        self.add_button.clicked.connect(self._open_add_account)
        top.addWidget(self.add_button)
        home_layout.addWidget(top_bar)
        grad_line = QFrame()
        _set_class(grad_line, "gradLine")
        home_layout.addWidget(grad_line)

        body = QHBoxLayout()
        body.setContentsMargins(14, 16, 14, 16)
        body.setSpacing(16)
        self.nav = NavListWidget()
        _set_class(self.nav, "nav")
        self.nav.setFixedWidth(184)
        self.nav.setIconSize(QSize(20, 20))
        self.pages: list[QWidget] = [
            OverviewPage(self),
            TemplatePage(self),
            ExtractPage(self),
            BatchPage(self),
            RecordsPage(self),
            SettingsPage(self),
        ]
        for name, kind in [
            ("首页总览", "home"), ("邮件模板", "doc"), ("简历提取", "inbox"),
            ("批量发邮件", "send"), ("发送记录", "list"), ("设置", "gear"),
        ]:
            item = QListWidgetItem(_nav_icon(kind), name)
            self.nav.addItem(item)
        self.page_stack = QStackedWidget()
        for page in self.pages:
            if page.layout() is not None:
                page.layout().setContentsMargins(4, 2, 4, 4)
                if not isinstance(page, (TemplatePage, SettingsPage)):
                    page.layout().setSpacing(14)
            if isinstance(page, (TemplatePage, BatchPage, SettingsPage)):
                # 自带滚动区的页面直接放入，避免嵌套滚动把编辑控件压扁
                self.page_stack.addWidget(page)
                continue
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff
            )
            scroll.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAsNeeded
            )
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidget(page)
            self.page_stack.addWidget(scroll)
        self.nav.currentRowChanged.connect(self.page_stack.setCurrentIndex)
        self.nav.setCurrentRow(0)
        body.addWidget(self.nav)
        body.addWidget(self.page_stack, 1)
        home_layout.addLayout(body)
        self.stack.addWidget(home)

        # 主操作按钮统一主色（按文案识别，功能逻辑不变）
        primary_texts = {
            "保存模板", "开始识别", "转入当前邮箱待发送名单",
            "导入 Excel 名单", "批量发送", "保存每日上限",
        }
        danger_texts = {
            "删除选中行", "清空结果", "清空待发送", "删除选中", "停止",
        }
        for button in home.findChildren(QPushButton):
            if button.text() in danger_texts:
                _set_class(button, "danger")
                _repolish(button)
            if button.text() in primary_texts:
                _set_class(button, "primary")
                _repolish(button)
                if button.text() == "批量发送":
                    button.setMinimumSize(150, 42)

        self.help_panel = HelpPanel(self)
        self.help_button = HelpFabButton(self)
        self.help_button.clicked.connect(self._toggle_help)
        self._position_help()
        if db.any_account_configured():
            self._enter_home()
        else:
            self.stack.setCurrentWidget(self.setup_page)
        self._position_help()

    def _enter_home(self) -> None:
        self.stack.setCurrentWidget(self.home_widget)
        self.refresh_all()

    def current_help_page(self) -> str:
        if self.stack.currentWidget() is self.setup_page:
            return "setup"
        if self.stack.currentWidget() is self.add_page:
            return "add"
        return ("home", "template", "extract", "batch", "records",
                "settings")[max(0, min(self.nav.currentRow(), 5))]

    def _toggle_help(self) -> None:
        if self.help_panel.isVisible():
            self.help_panel.hide()
        else:
            self._position_help_panel()
            self.help_panel.show_panel()
            self.help_button.raise_()

    def _position_help(self) -> None:
        if not hasattr(self, "help_button"):
            return
        if not self.help_button.user_moved:
            self.help_button.move(
                max(8, self.width() - self.help_button.width() - 24),
                max(8, self.height() - self.help_button.height() - 24))
        else:
            self.help_button.move(
                max(8, min(self.help_button.x(),
                           self.width() - self.help_button.width() - 8)),
                max(8, min(self.help_button.y(),
                           self.height() - self.help_button.height() - 8)))
        self._position_help_panel()
        self.help_button.raise_()
        if self.help_panel.isVisible():
            self.help_panel.raise_()
            self.help_button.raise_()

    def _position_help_panel(self) -> None:
        if not hasattr(self, "help_panel"):
            return
        width = min(400, max(320, self.width() - 32))
        height = min(560, max(420, self.height() - 110))
        self.help_panel.resize(width, height)
        x = self.help_button.x() + self.help_button.width() - width
        y = self.help_button.y() - height - 12
        x = max(12, min(x, self.width() - width - 12))
        y = max(12, min(y, self.height() - height - 12))
        self.help_panel.move(x, y)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._position_help()

    def switch_slot(self, slot: str) -> None:
        if slot != self.slot and self.pages[1]._is_dirty():
            answer = QMessageBox.question(
                self, "模板未保存",
                "当前邮箱的邮件模板有未保存修改，切换邮箱后修改会丢失。确认切换？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.refresh_all()
                return
        self.slot = slot
        self.refresh_all()

    def _open_add_account(self) -> None:
        free = self.db.free_slot()
        if not free:
            return
        self.add_page.prepare(free)
        self.stack.setCurrentWidget(self.add_page)

    def _on_account_added(self, slot: str) -> None:
        self.slot = slot
        self._enter_home()

    def closeEvent(self, event) -> None:  # noqa: N802
        try:
            geo = self.geometry()
            self.db.set_setting(
                "window_geometry",
                f"{geo.width()},{geo.height()},{geo.x()},{geo.y()}",
            )
        except Exception:
            pass
        if getattr(self, "pages", None) and self.pages[1]._is_dirty():
            answer = QMessageBox.question(
                self, "模板未保存",
                "邮件模板有未保存修改，关闭窗口会丢失。确认关闭？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        busy = bool(getattr(self, "active_send_slot", ""))
        if not busy:
            for page in getattr(self, "pages", []):
                worker = getattr(page, "_worker", None)
                if worker is not None and worker.isRunning():
                    busy = True
                    break
        if busy:
            answer = QMessageBox.question(
                self, "任务进行中",
                "当前有任务正在进行，关闭窗口会中断它。确认关闭？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            batch = self.pages[3]
            if getattr(batch, "_engine", None) is not None:
                batch._engine.stop()
        event.accept()

    def refresh_all(self, except_page: QWidget | None = None) -> None:
        configured = self.db.configured_slots()
        if configured and self.slot not in configured:
            self.slot = configured[0]
        for slot, button in self.switch_buttons.items():
            button.setVisible(slot in configured)
            button.setChecked(slot == self.slot)
            account = self.db.get_account(slot)
            button.setText(_short_email(account.email, 30) if account else "邮箱")
            button.setToolTip(account.email if account else "")
        self.add_button.setVisible(len(configured) < len(SLOTS))
        account = self.db.get_account(self.slot)
        stats = self.db.stats(self.slot)
        email = account.email if account else "未设置邮箱"
        self.current_label.setText(
            f"{_short_email(email, 30)} · 今日已发 {stats['today_sent']} 封"
        )
        self.current_label.setToolTip(email)
        for page in self.pages:
            if page is not except_page and hasattr(page, "refresh"):
                page.refresh()
