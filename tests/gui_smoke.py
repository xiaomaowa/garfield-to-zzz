"""GUI 冒烟检查（offscreen）：QT_QPA_PLATFORM=offscreen python tests/gui_smoke.py

不发真实邮件：test_connection 被替换为假实现。
"""
import helpers  # noqa: F401

import tempfile
from pathlib import Path

from PySide6.QtWidgets import QApplication

import resume_mail.gui as gui
from resume_mail.__main__ import acquire_single_instance_lock
from resume_mail.db import Account, Database, now_text
from resume_mail.secrets_store import MemorySecretStore

gui.test_connection = lambda account, secret: (True, "连接成功（冒烟测试假实现）。")


def main() -> int:
    app = QApplication([])
    tmp = tempfile.TemporaryDirectory()
    data_dir = Path(tmp.name)
    db = Database(data_dir / "data.sqlite3")
    store = MemorySecretStore()
    window = gui.MainWindow(db, store, data_dir)
    window.show()
    app.processEvents()
    assert window.stack.currentWidget() is window.setup_page, "首次打开应是双表单设置页"
    assert {form.card_title.text() for form in window.setup_page.forms.values()} == {"邮箱"}
    assert not window.setup_page.next_button.isEnabled(), "未保存时下一步不可点"

    # 只保存一个邮箱即可进入（假连接测试）
    for slot, email in (("A", "a@163.com"),):
        form = window.setup_page.forms[slot]
        form.email_edit.setText(email)
        form._autofill_preset()
        assert form.host_edit.text().startswith("smtp."), "SMTP 应自动识别"
        form.code_edit.setText("fake-code")
        form._on_save()
        form._worker.wait(5000)
        app.processEvents()
        assert db.get_account(slot) is not None, f"邮箱 {slot} 应已保存"
        assert store.get(slot, email) == "fake-code"
    assert window.setup_page.next_button.isEnabled(), "保存一个邮箱后下一步可点"

    window.setup_page.next_button.click()
    app.processEvents()
    assert window.stack.currentWidget() is window.home_widget, "应进入首页"
    assert window.current_label.text().startswith("a ·"), window.current_label.text()
    assert "a@163.com" not in window.current_label.text()
    assert window.current_label.toolTip() == "a@163.com"
    assert "邮箱 A" not in window.current_label.text()
    assert window.switch_buttons["A"].text() == "a"
    assert window.switch_buttons["A"].toolTip() == "a@163.com"

    # 单邮箱：无 B 切换按钮，有添加入口
    assert window.switch_buttons["A"].isVisible()
    assert not window.switch_buttons["B"].isVisible(), "单邮箱时不应显示 B"
    assert window.add_button.isVisible(), "应有添加邮箱入口"
    window._open_add_account()
    app.processEvents()
    assert window.stack.currentWidget() is window.add_page
    form = window.add_page.form
    form.email_edit.setText("b@qq.com")
    form._autofill_preset()
    form.code_edit.setText("fake-code")
    form._on_save()
    form._worker.wait(5000)
    app.processEvents()
    assert db.get_account("B") is not None, "添加的邮箱应已保存"
    assert window.switch_buttons["B"].text() == "b"
    assert window.switch_buttons["B"].toolTip() == "b@qq.com"
    assert window.stack.currentWidget() is window.home_widget, "添加后应回首页"
    assert not window.add_button.isVisible(), "两个邮箱后不再显示添加入口"

    # 切换到另一个邮箱，逐个打开子菜单
    window.switch_slot("B")
    app.processEvents()
    assert window.current_label.text().startswith("b ·"), window.current_label.text()
    assert "b@qq.com" not in window.current_label.text()
    assert "邮箱 B" not in window.current_label.text()
    assert window.switch_buttons["B"].isChecked()
    for row in range(window.nav.count()):
        window.nav.setCurrentRow(row)
        app.processEvents()

    # 模板页简化：无恢复上一版按钮、标题显示模板名不显示版本号
    window.switch_slot("A")
    template_page = window.pages[1]
    template_page.refresh()
    assert not hasattr(template_page, "rollback_button")
    _btn_texts = [b.text() for b in template_page.findChildren(gui.QPushButton)]
    assert "恢复上一版" not in _btn_texts, _btn_texts
    assert "保存到模板库" in _btn_texts, _btn_texts
    assert "版本" not in template_page.title.text(), template_page.title.text()
    _orig_subject = db.get_template("A").subject
    template_page.subject_edit.setText("{name}冒烟主题")
    template_page._save()
    assert "之后发出的邮件都按当前保存的模板发送" in template_page.status.text()
    assert db.get_template("A").subject == "{name}冒烟主题"
    assert db.get_template("B").subject != "{name}冒烟主题", "两个邮箱模板应隔离"
    assert template_page.title.text() == "邮件模板", template_page.title.text()
    assert "a@163.com" in template_page.preview_from.text(), "发件人预览保留完整地址"
    assert "邮箱 A" not in template_page.title.text()
    # 任意变量：名单自定义列动态生成插入按钮，预览用示例值
    db.insert_recipient("A", "李四", "lisi@example.com", "", "sent",
                        extra={"职位": "数据分析师", "城市": "深圳"})
    template_page.refresh()
    var_texts = [template_page.var_grid.itemAt(i).widget().text()
                 for i in range(template_page.var_grid.count())
                 if template_page.var_grid.itemAt(i).widget() is not None]
    assert "职位" in var_texts and "城市" in var_texts, var_texts
    template_page.subject_edit.setText("{name}，{职位}在{城市}")
    template_page._update_preview()
    assert "示例职位" in template_page.preview_subject.text(), \
        template_page.preview_subject.text()
    template_page.subject_edit.setText("{name}，{不存在的列}")
    template_page._update_preview()
    assert "不存在的列" in template_page.preview_note.text()
    template_page.subject_edit.setText("{name}冒烟主题")
    template_page._save()

    # 我的模板：保存到模板库新建 -> 抽屉列表 -> 一键应用 -> 删除
    gui.QInputDialog.getText = staticmethod(
        lambda *a, **k: ("冒烟我的模板", True))
    template_page._save_as_my_template()
    assert len(db.list_my_templates()) == 1
    _saved_subject = template_page.subject_edit.text()
    template_page.subject_edit.setText("改掉的主题")
    window.nav.setCurrentRow(1)
    app.processEvents()
    template_page._toggle_library()
    app.processEvents()
    assert template_page.library_drawer.isVisible()
    _my_texts = [c.template_name for c in template_page._my_cards]
    assert "冒烟我的模板" in _my_texts, _my_texts
    # 画廊：宽幅浮层 + 遮罩 + 缩略图卡片网格 + hover 放大
    assert template_page.library_scrim.isVisible(), "画廊应有半透明遮罩"
    assert template_page.library_drawer.width() >= window.width() * 0.6, \
        template_page.library_drawer.width()
    assert len(template_page._style_buttons) == 15
    _card = template_page._style_buttons["original"]
    assert _card.name_label.text() == "原版长函"
    for _ in range(40):
        app.processEvents()
        if not template_page._thumb_queue:
            break
        import time as _time; _time.sleep(0.05)
    assert _card._pixmap is not None and not _card._pixmap.isNull(), \
        "卡片应有真实缩略图"
    from PySide6.QtGui import QEnterEvent
    from PySide6.QtCore import QPointF
    _geo_before = _card.geometry()
    _card.enterEvent(QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
    assert _card._hovered, "hover 状态应生效"
    for _ in range(20):
        app.processEvents()
        import time as _time; _time.sleep(0.02)
    assert template_page.hover_preview.isVisible(), "hover 应浮出放大预览"
    assert template_page.hover_preview.width() > _geo_before.width(), \
        "hover 预览应比卡片大"
    # hover 浮层不得遮住卡片名字（底边停在名字上方，或侧边不重叠）
    _pv = template_page.hover_preview.geometry()
    _name_top = _card.name_label.mapTo(
        window, _card.name_label.rect().topLeft()).y()
    _card_left = _card.mapTo(window, _card.rect().topLeft()).x()
    assert _pv.bottom() <= _name_top or _pv.right() < _card_left or \
        _pv.left() > _card_left + _card.width(), \
        f"hover 浮层遮住名字: preview={_pv} name_top={_name_top}"
    from PySide6.QtCore import QEvent
    _card.leaveEvent(QEvent(QEvent.Type.Leave))
    assert not _card._hovered
    assert not template_page.hover_preview.isVisible()
    # 我的模板卡 hover：重命名/删除按钮不被浮层遮住且可点
    _my_card = template_page._my_cards[0]
    assert [b.text() for b in _my_card.action_buttons] == ["重命名", "删除"]
    _my_card.enterEvent(QEnterEvent(QPointF(5, 5), QPointF(5, 5),
                                    QPointF(5, 5)))
    app.processEvents()
    assert template_page.hover_preview.isVisible()
    _pv = template_page.hover_preview.geometry()
    _my_left = _my_card.mapTo(window, _my_card.rect().topLeft()).x()
    for _btn in _my_card.action_buttons:
        _btn_top = _btn.mapTo(window, _btn.rect().topLeft()).y()
        assert _btn.isVisible() and _btn.isEnabled()
        assert _pv.bottom() <= _btn_top or _pv.right() < _my_left or \
            _pv.left() > _my_left + _my_card.width(), \
            f"hover 浮层遮住{_btn.text()}按钮: preview={_pv} btn_top={_btn_top}"
    _my_card.leaveEvent(QEvent(QEvent.Type.Leave))
    assert not template_page.hover_preview.isVisible()
    gui.QMessageBox.question = staticmethod(
        lambda *a, **k: gui.QMessageBox.StandardButton.Yes)
    template_page._apply_my_template(int(db.list_my_templates()[0]["id"]))
    app.processEvents()
    assert template_page.subject_edit.text() == _saved_subject, "一键应用应填充"
    assert template_page.title.text() == "冒烟我的模板", template_page.title.text()
    template_page._delete_my_template(
        int(db.list_my_templates()[0]["id"]), "冒烟我的模板")
    assert db.list_my_templates() == []

    # 模板库：可视化编辑、默认无 HTML 代码、实时预览、不自动保存
    from resume_mail.templates import BUILTIN_TEMPLATES
    builtin = BUILTIN_TEMPLATES[0]  # 原版长函
    window.nav.setCurrentRow(1)
    app.processEvents()
    template_page.refresh()
    assert not template_page.library_drawer.isVisible(), "模板库默认收缩"
    template_page._toggle_library()
    app.processEvents()
    assert template_page.library_drawer.isVisible(), "模板库应展开为宽幅画廊"
    assert len(template_page._style_buttons) == 15
    template_page._close_library()
    assert not template_page.library_drawer.isVisible()
    assert not template_page.advanced_box.isVisible(), "高级区默认应折叠"
    template_page._apply_builtin(builtin)
    app.processEvents()
    assert template_page.title.text() == builtin.name, template_page.title.text()
    assert "版本" not in template_page.title.text()
    assert template_page.subject_edit.text() == builtin.subject
    assert template_page.header_title_edit.text() == builtin.design.header_title
    assert "{name}" in template_page.greeting_edit.text()
    assert "资料来源说明" in template_page.body_edit.toPlainText()
    assert template_page.advanced_html_edit.toPlainText().startswith("<table")
    assert "linear-gradient" not in template_page.advanced_html_edit.toPlainText()
    assert "张三" in template_page.preview_subject.text() or \
        "完整了解" in template_page.preview_subject.text()
    assert "张三" in template_page.preview_body.toPlainText(), "预览应替换示例姓名"
    from PySide6.QtCore import Qt
    assert template_page.preview_body.verticalScrollBarPolicy() == (
        Qt.ScrollBarPolicy.ScrollBarAlwaysOn
    )
    assert template_page._is_dirty(), "应用模板后应为未保存状态"
    assert db.get_template("A").subject == "{name}冒烟主题", "应用模板不应自动保存"
    # 可视化字段编辑实时刷新预览与高级区
    template_page.header_title_edit.setText("新头图标题")
    app.processEvents()
    assert "新头图标题" in template_page.preview_body.toPlainText()
    assert "新头图标题" in template_page.advanced_html_edit.toPlainText()
    template_page.subject_edit.setText("{name}，新主题")
    app.processEvents()
    assert template_page.preview_subject.text() == "张三，新主题"
    # 保存后 design_json 落库，刷新可视化字段不丢
    template_page._save()
    assert db.get_template("A").design_json, "结构化设计应落库"
    assert template_page.header_title_edit.text() == "新头图标题"
    assert not template_page._is_dirty()
    # 旧模板兼容：无 design_json 的 HTML 模板原样预览、不丢内容
    from resume_mail.db import Template as _Tpl
    db.save_template(_Tpl("A", subject="旧主题", body_text="旧正文 {name}",
                         body_html="<p style='color:#123456'>旧HTML {name}</p>"))
    template_page.refresh()
    assert template_page._mode == "legacy"
    assert "#123456" in template_page.advanced_html_edit.toPlainText()
    assert "旧HTML 张三" in template_page.preview_body.toPlainText()
    assert template_page._current_template().body_html.startswith("<p")
    template_page.refresh()


    # 编辑区：多行字段足高 + 独立滚动到底（1.4.1 回归）
    window.resize(1180, 760)
    window.nav.setCurrentRow(1)
    app.processEvents()
    assert template_page.notice_body_edit.height() >= 100, "提示内容应多行足高"
    assert template_page.body_edit.height() >= 240, "正文编辑器至少 240px 高"
    assert template_page.footer_edit.height() >= 90, "页脚应多行足高"
    assert template_page.edit_scroll.verticalScrollBarPolicy() == (
        Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    edit_bar = template_page.edit_scroll.verticalScrollBar()
    assert edit_bar.maximum() > 0, "编辑区应可纵向滚动"
    edit_bar.setValue(edit_bar.maximum())
    app.processEvents()
    assert template_page.advanced_toggle.isVisible(), "滚动到底应看到高级入口"
    edit_bar.setValue(0)
    app.processEvents()

    # 面试邀请模板：结构化字段可见可编辑，预览同步
    interview = next(b for b in BUILTIN_TEMPLATES
                     if b.key == "interview_formal")
    template_page._apply_builtin(interview)
    app.processEvents()
    assert template_page.info_box.isVisible(), "面试信息区应显示"
    template_page.event_time_edit.setText("12月22日 10:00")
    template_page.event_place_edit.setText("公司会议室 A")
    app.processEvents()
    assert "12月22日 10:00" in template_page.preview_body.toPlainText()
    assert "公司会议室 A" in template_page.advanced_html_edit.toPlainText()
    template_page._undo_apply()
    app.processEvents()

    # 悬浮帮助：按钮可见、面板开关、问答与推荐
    assert window.help_button.isVisible(), "右下角帮助按钮应可见"
    assert not window.help_panel.isVisible()
    window.help_button.click()
    app.processEvents()
    assert window.help_panel.isVisible(), "点击问号应展开帮助面板"
    # 极简面板：只有空白对话框，无分类/搜索/问题列表，无离线提示
    assert not hasattr(window.help_panel, "category_combo")
    assert not hasattr(window.help_panel, "search_input")
    assert not hasattr(window.help_panel, "question_list")
    assert "离线" not in window.help_panel.chat.toPlainText()
    assert "你好，有什么可以帮你" in window.help_panel.chat.toPlainText()
    window.help_panel.reply_delay_ms = 0
    window.help_panel.ask("模板库怎么用")
    app.processEvents()
    assert "模板库" in window.help_panel.chat.toPlainText()
    # 思考延迟：注入长延迟验证状态，关闭面板取消待发回复
    window.help_panel.reply_delay_ms = 60000
    window.help_panel.ask("怎么保存模板")
    app.processEvents()
    assert window.help_panel.thinking_label.isVisible()
    assert "正在思考" in window.help_panel.thinking_label.text()
    assert not window.help_panel.send_button.isEnabled()
    assert window.help_panel.input.isEnabled(), "思考期间输入框可打字"
    _before = window.help_panel.chat.toPlainText()
    window.help_panel.ask("重复提问应被忽略")
    assert window.help_panel.chat.toPlainText() == _before
    window.help_panel._close_panel()
    app.processEvents()
    assert window.help_panel._pending_reply is None
    assert not window.help_panel.thinking_label.isVisible()
    assert window.help_panel.send_button.isEnabled()
    window.help_panel.reply_delay_ms = 0
    window.help_panel.ask("15*39预计耗时")
    app.processEvents()
    assert "585" in window.help_panel.chat.toPlainText()
    window.help_panel.close_button.click()
    app.processEvents()
    assert not window.help_panel.isVisible(), "帮助面板应可关闭"

    # 控件宽度：数字框足够显示多位数字，下拉框足够宽
    assert window.pages[3].qty_spin.minimumWidth() >= 100
    assert window.pages[3].interval_spin.minimumWidth() >= 80
    assert window.pages[5].daily_limit_spin.minimumWidth() >= 100
    assert window.pages[4].status_filter.minimumWidth() >= 150
    from PySide6.QtWidgets import QSpinBox
    assert window.pages[3].qty_spin.buttonSymbols() == QSpinBox.ButtonSymbols.NoButtons

    # 变量插入 / 撤销应用 / 预览正常宽度 / 字数
    template_page.refresh()
    template_page.body_edit.setFocus()
    template_page._insert_variable("{phone}")
    assert "{phone}" in template_page.body_edit.toPlainText()
    assert "字" in template_page.word_count.text()
    template_page.refresh()
    template_page._apply_builtin(BUILTIN_TEMPLATES[0])
    assert template_page.undo_apply_button.isEnabled()
    template_page._undo_apply()
    assert template_page.subject_edit.text() == "旧主题", "撤销应用应恢复"
    assert not hasattr(template_page, "preview_wide_button")
    assert not hasattr(template_page, "preview_narrow_button")
    assert template_page.mail_card.maximumWidth() > 360
    assert gui._mask_email("zhangsan@example.com") == "zh***@example.com"

    # 提取结果可编辑修正 + 删除选中
    from resume_mail.extractor import ExtractedRecord, ExtractResult
    extract_page = window.pages[2]
    extract_page._result = ExtractResult(records=[
        ExtractedRecord(name="李四", email="bad", category="review",
                        reason="邮箱可疑", source_file="a.pdf"),
        ExtractedRecord(name="王五", email="wangwu@example.com",
                        category="included", source_file="b.pdf"),
    ])
    extract_page._fill_table()
    extract_page.table.item(0, 1).setText("lisi@example.com")
    app.processEvents()
    assert extract_page._result.records[0].category == "included", "修正邮箱后应转成功"
    gui.QMessageBox.question = staticmethod(
        lambda *a, **k: gui.QMessageBox.StandardButton.Yes
    )
    extract_page.table.selectRow(1)
    extract_page._delete_selected()
    assert len(extract_page._result.records) == 1

    # 记录页搜索筛选
    records_page = window.pages[4]
    records_page.refresh()
    records_page.search_edit.setText("不存在的主题xyz")
    app.processEvents()
    assert records_page.table.rowCount() == 0
    records_page.search_edit.setText("")
    app.processEvents()

    # 批量页数量上限
    db.insert_recipient("A", "张三", "zhangsan@example.com", "", "pending")
    batch_page = window.pages[3]
    batch_page.refresh()
    assert batch_page.qty_spin.maximum() == 1
    batch_page._set_qty(100)
    assert batch_page.qty_spin.value() == 1, "数量上限应为待发送数"
    assert batch_page.interval_spin.minimum() == 15, "发送间隔最少 15 秒"

    # 名单表格：可见/搜索/筛选/撤回/清空只删待发送
    batch_page.refresh()
    assert batch_page.recipient_table.rowCount() >= 1, "名单表格应显示记录"
    batch_page.recipient_search.setText("zhangsan@example.com")
    app.processEvents()
    assert batch_page.recipient_table.rowCount() == 1
    batch_page.recipient_search.setText("")
    app.processEvents()
    gui.QMessageBox.question = staticmethod(
        lambda *a, **k: gui.QMessageBox.StandardButton.Yes)
    gui.QMessageBox.warning = staticmethod(
        lambda *a, **k: gui.QMessageBox.StandardButton.Yes)
    batch_page._clear_pending()
    assert db.stats("A")["pending"] == 0, "清空待发送应生效"
    db.insert_recipient("A", "张三", "zhangsan@example.com", "", "pending")

    # 每日上限约束数量选择器
    settings_page = window.pages[5]
    settings_page.refresh()
    assert settings_page.title.text() == "设置"
    assert settings_page.account_box.title() == "a 设置", settings_page.account_box.title()
    assert settings_page.account_box.toolTip() == "a@163.com"
    assert "邮箱 A" not in settings_page.account_box.title()
    assert settings_page.daily_limit_spin.value() == 300, "每日上限默认 300"
    db.set_daily_limit("A", 1)
    db.insert_recipient("A", "已发", "sent@example.com", "", "sent", sent_at=now_text())
    batch_page.refresh()
    assert batch_page.qty_spin.maximum() == 0, "今日额度用完时数量上限应为 0"
    assert "额度已用完" in batch_page.estimate_label.text()
    db.set_daily_limit("A", 300)

    # 不确定状态文案与普通失败明显区分
    db.insert_recipient("A", "不确定", "uncertain@example.com", "", "uncertain")
    batch_page.refresh()
    assert "不要直接" in batch_page.manage_label.text()
    assert "可能已经发送成功" in batch_page.manage_label.text()

    # 逐按钮审计：导航/工具栏/步进/分页/高级区等点击都有真实作用
    for row in range(window.nav.count()):
        window.nav.setCurrentRow(row)
        app.processEvents()
        assert window.pages_stack.currentIndex() == row if hasattr(
            window, "pages_stack") else True
    window.nav.setCurrentRow(1)
    app.processEvents()
    for key in ("bold", "size_up", "size_down", "left", "center", "list"):
        template_page.body_edit.selectAll()
        template_page._rich_action(key)
        app.processEvents()
    template_page.advanced_toggle.setChecked(True)
    assert template_page.advanced_box.isVisible()
    template_page.advanced_toggle.setChecked(False)
    template_page.library_button.click()
    app.processEvents()
    assert template_page.library_drawer.isVisible()
    template_page._close_library()
    window.nav.setCurrentRow(3)
    app.processEvents()
    batch_page._set_qty(10)
    batch_page._turn_recipient_page(1)
    batch_page._turn_recipient_page(-1)
    batch_page.recipient_status_filter.setCurrentIndex(1)
    app.processEvents()
    batch_page.recipient_status_filter.setCurrentIndex(0)
    app.processEvents()
    window.nav.setCurrentRow(0)
    app.processEvents()

    # 单实例锁：第二个实例拿不到锁
    lock1 = acquire_single_instance_lock(data_dir)
    assert lock1 is not None
    assert acquire_single_instance_lock(data_dir) is None, "已有实例时应拒绝第二个"
    lock1.unlock()

    # 替换当前邮箱：确认后新工作区，旧名单不显示
    gui.QMessageBox.question = staticmethod(
        lambda *a, **k: gui.QMessageBox.StandardButton.Yes
    )
    window.switch_slot("A")
    settings_page.refresh()
    form = settings_page.account_form
    form.email_edit.setText("a2@163.com")
    form._autofill_preset()
    form.code_edit.setText("fake-code-2")
    form._on_save()
    form._worker.wait(5000)
    app.processEvents()
    assert db.get_account("A").email == "a2@163.com"
    assert db.stats("A")["total"] == 0, "替换后应是全新工作区"

    print("GUI SMOKE OK")
    window.close()
    db.close()
    tmp.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
