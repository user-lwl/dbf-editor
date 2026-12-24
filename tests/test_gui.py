# -*- coding: utf-8 -*-
"""
界面冒烟测试（离屏运行，无需真实桌面）。

覆盖：打开文件、表格渲染、单元格编辑、NULL 展示、添加记录、删除标记、
SQL 查询执行、表结构页刷新、备注弹窗构造，确保界面逻辑与引擎联动正常。

运行：设置环境变量 QT_QPA_PLATFORM=offscreen 后执行
    python -m unittest tests.test_gui

@author user-lwl
@Date 2026-12-14 19:10
"""

from __future__ import annotations

import datetime
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PyQt5.QtGui import QMouseEvent, QTextCursor  # noqa: E402
from PyQt5.QtWidgets import (  # noqa: E402
    QAbstractButton,
    QApplication,
    QDialog,
    QMessageBox,
    QPushButton,
    QShortcut,
    QToolBar,
)

from app import registry_assoc  # noqa: E402
from app.cdx_engine import CdxIndexSpec  # noqa: E402
from app.dbf_engine import DbfField, DbfTable, create_table  # noqa: E402
from app.ui.dialogs import ExportDialog, IndexDialog, MemoDialog, ToolsDialog  # noqa: E402
from app.ui.main_window import MainWindow  # noqa: E402
from app.ui.model import DbfTableModel  # noqa: E402


def make_sample(path: str) -> None:
    """
    生成测试用 DBF 文件（含中文与备注）。

    @param path 文件路径
    @author user-lwl
    @Date 2026-12-14 19:12
    """
    fields = [
        DbfField("CODE", "C", 10, 0),
        DbfField("NAME", "C", 24, 0),
        DbfField("AMT", "N", 12, 2),
        DbfField("BIRTH", "D", 8, 0),
        DbfField("ACTIVE", "L", 1, 0),
        DbfField("NOTE", "M", 10, 0),
    ]
    table = create_table(path, fields, encoding="gbk")
    for index in range(20):
        table.append_record([
            f"CODE{index:03d}",
            f"客户{index}",
            index * 10.5,
            datetime.date(2020, 1, 1 + index % 20),
            index % 2 == 0,
            f"第 {index} 条备注",
        ])
    table.close()


class GuiSmokeTest(unittest.TestCase):
    """
    主窗口离屏冒烟测试。

    @author user-lwl
    @Date 2026-12-14 19:14
    """

    @classmethod
    def setUpClass(cls) -> None:
        """
        创建 QApplication。

        @author user-lwl
        @Date 2026-12-14 19:14
        """
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def setUp(self) -> None:
        """
        准备临时目录与样例文件。

        @author user-lwl
        @Date 2026-12-14 19:15
        """
        self.tmp = tempfile.mkdtemp(prefix="dfbeditor_gui_")
        self.path = os.path.join(self.tmp, "demo.dbf")
        make_sample(self.path)

    def tearDown(self) -> None:
        """
        清理临时文件。

        @author user-lwl
        @Date 2026-12-14 19:16
        """
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_open_and_browse(self) -> None:
        """
        打开文件后表格展示记录，标题与状态栏同步。

        @author user-lwl
        @Date 2026-12-14 19:18
        """
        window = MainWindow()
        try:
            window.open_file(self.path)
            self.assertIsNotNone(window.table)
            self.assertEqual(window.model.rowCount(), 20)
            self.assertEqual(window.model.columnCount(), 6)
            index = window.model.index(0, 1)
            self.assertEqual(window.model.data(index, Qt.DisplayRole), "客户0")
            self.assertIn("demo.dbf", window.title_label.text())
            self.assertEqual(window.model.data(window.model.index(0, 4), Qt.DisplayRole), "是")
            self.assertEqual(window.structure_table.rowCount(), 6)
            # SQL 示例语句中的表名不再加双引号
            self.assertIn("SELECT * FROM demo LIMIT 100;",
                          window.sql_editor.toPlainText())
        finally:
            window.close()

    def test_sidebar_refresh_after_file_deleted(self) -> None:
        """
        左侧文件被删除后，点击「刷新」重新扫描目录并移除失效条目。

        @author user-lwl
        @Date 2026-12-15 09:20
        """
        window = MainWindow()
        try:
            window.load_folder(self.tmp)
            names = [window.file_tree.topLevelItem(i).text(0)
                     for i in range(window.file_tree.topLevelItemCount())]
            self.assertIn("demo.dbf", names)
            os.remove(self.path)
            window.refresh_sidebar()
            names = [window.file_tree.topLevelItem(i).text(0)
                     for i in range(window.file_tree.topLevelItemCount())]
            self.assertNotIn("demo.dbf", names)
            self.assertEqual(window.folder_badge.text(), "未发现 DBF")
        finally:
            window.close()

    def test_close_current_file(self) -> None:
        """
        数据页「关闭」按钮可关闭当前文件并恢复未打开状态。

        @author user-lwl
        @Date 2026-12-15 00:34
        """
        window = MainWindow()
        try:
            window.open_file(self.path)
            self.assertIsNotNone(window.table)
            window.close_file()
            self.assertIsNone(window.table)
            self.assertEqual(window.model.rowCount(), 0)
            self.assertEqual(window.title_label.text(), "未打开文件")
            self.assertEqual(window.status_records.text(), "记录 0")
            self.assertFalse(window.close_btn.isEnabled())
            self.assertEqual(window.sql_table.rowCount(), 0)
        finally:
            window.close()

    def test_sql_run_selected_and_shortcuts(self) -> None:
        """
        SQL 页支持只执行选中片段，并提供 F5/F6 快捷键。

        @author user-lwl
        @Date 2026-12-15 00:36
        """
        window = MainWindow()
        try:
            window.open_file(self.path)
            window.tabs.setCurrentIndex(1)
            window.sql_editor.setPlainText(
                "SELECT COUNT(*) AS C FROM demo;\nSELECT 1 AS X;")
            cursor = window.sql_editor.textCursor()
            cursor.setPosition(0)
            cursor.movePosition(QTextCursor.EndOfLine, QTextCursor.KeepAnchor)
            window.sql_editor.setTextCursor(cursor)
            window.run_selected_sql()
            self.assertEqual(window.sql_table.rowCount(), 1)
            self.assertEqual(window.sql_table.columnCount(), 1)
            self.assertIn("查询成功", window.sql_message.text())
            shortcuts = [item.key().toString()
                         for item in window.tabs.widget(1).findChildren(QShortcut)]
            self.assertIn("F5", shortcuts)
            self.assertIn("F6", shortcuts)
        finally:
            window.close()

    def test_sql_error_and_empty_selection_notice(self) -> None:
        """
        未选中执行或执行失败时，结果区整块显示提示，且不残留表头。

        @author user-lwl
        @Date 2026-12-15 17:30
        """
        window = MainWindow()
        try:
            window.open_file(self.path)
            window.tabs.setCurrentIndex(1)
            # 先执行一次查询，让结果区出现表头，便于验证失败后会被清空
            window.sql_editor.setPlainText("SELECT CODE FROM demo")
            window.run_sql()
            self.assertIs(window.sql_result_stack.currentWidget(), window.sql_table)
            self.assertEqual(window.sql_table.columnCount(), 1)

            # 未选中任何文本时按 F6：结果区给出明显提示
            cursor = window.sql_editor.textCursor()
            cursor.clearSelection()
            window.sql_editor.setTextCursor(cursor)
            window.run_selected_sql()
            self.assertIs(window.sql_result_stack.currentWidget(), window.sql_notice)
            self.assertIn("未选中", window.sql_notice.text())
            self.assertEqual(window.sql_notice.property("tone"), "error")

            # 执行失败：红色报错，结果表格清空（无表头、无数据）
            window.sql_editor.setPlainText("SELECT * FROM no_such_table")
            window.run_sql()
            self.assertIs(window.sql_result_stack.currentWidget(), window.sql_notice)
            self.assertIn("执行失败", window.sql_notice.text())
            self.assertEqual(window.sql_notice.property("tone"), "error")
            self.assertEqual(window.sql_table.columnCount(), 0)
            self.assertEqual(window.sql_table.rowCount(), 0)
            self.assertFalse(window.sql_export_btn.isEnabled())
        finally:
            window.close()

    def test_sql_join_without_toggle(self) -> None:
        """
        同目录全部 DBF 默认载入内存库，无需勾选即可直接 JOIN 查询。

        @author user-lwl
        @Date 2026-12-15 00:48
        """
        make_sample(os.path.join(self.tmp, "other.dbf"))
        window = MainWindow()
        try:
            window.open_file(self.path)
            window.tabs.setCurrentIndex(1)
            window.sql_editor.setPlainText(
                "SELECT COUNT(*) AS C FROM demo a JOIN other b ON a.CODE = b.CODE")
            window.run_sql()
            self.assertEqual(window.sql_table.rowCount(), 1)
            self.assertEqual(window.sql_table.item(0, 0).text(), "20")
            self.assertFalse(hasattr(window, "load_all_check"))
        finally:
            window.close()

    def test_edit_add_and_delete(self) -> None:
        """
        单元格编辑、添加与删除标记均生效，且数据页不再提供过滤框。

        @author user-lwl
        @Date 2026-12-14 19:20
        """
        window = MainWindow()
        try:
            window.open_file(self.path)
            index = window.model.index(0, 1)
            ok = window.model.setData(index, "客户零", Qt.EditRole)
            self.assertTrue(ok)
            self.assertEqual(window.model.data(index, Qt.DisplayRole), "客户零")
            with DbfTable(self.path) as table:
                self.assertEqual(table.read_record(0)[1], "客户零")

            # 过滤功能已移除：窗口不再持有过滤控件，全表行数保持完整
            self.assertFalse(hasattr(window, "filter_edit"))
            self.assertEqual(window.model.rowCount(), 20)

            # 添加记录
            window.add_record()
            self.assertEqual(window.table.record_count, 21)

            # 删除标记与恢复
            window.data_view.selectRow(1)
            window.set_selected_deleted(True)
            self.assertTrue(window.table.is_deleted(1))
            window.set_selected_deleted(False)
            self.assertFalse(window.table.is_deleted(1))
        finally:
            window.close()

    def test_sql_query_and_writeback(self) -> None:
        """
        SQL 页执行查询与写操作，并回写 DBF。

        @author user-lwl
        @Date 2026-12-14 19:22
        """
        window = MainWindow()
        try:
            window.open_file(self.path)
            window.tabs.setCurrentIndex(1)
            window.sql_editor.setPlainText('SELECT COUNT(*) AS C FROM "demo"')
            window.run_sql()
            self.assertEqual(window.sql_table.rowCount(), 1)
            self.assertIn("查询成功", window.sql_message.text())

            window.sql_editor.setPlainText('UPDATE "demo" SET AMT = 88.88 WHERE CODE = \'CODE001\'')
            window.run_sql()
            self.assertIn("回写", window.sql_message.text())
            with DbfTable(self.path) as table:
                self.assertAlmostEqual(float(table.read_record(1)[2]), 88.88, places=2)

            # 写操作后内存库会重建，主窗口的当前表句柄必须保持可用
            window.sql_editor.setPlainText('SELECT COUNT(*) AS C FROM "demo"')
            window.run_sql()
            self.assertIn("查询成功", window.sql_message.text())
            self.assertEqual(window.model.data(window.model.index(1, 2), Qt.DisplayRole),
                             "88.88")
        finally:
            window.close()

    def test_model_rows_and_memo_dialog(self) -> None:
        """
        模型行数与记录号映射为一一对应，备注对话框可正常创建。

        @author user-lwl
        @Date 2026-12-14 19:24
        """
        model = DbfTableModel()
        table = DbfTable(self.path)
        try:
            model.set_table(table)
            self.assertEqual(model.rowCount(), 20)
            # 视图行号即记录号，全量导出应返回全部记录
            self.assertEqual(model.recno(5), 5)
            self.assertEqual(len(model.all_rows()), 20)
        finally:
            table.close()

        dialog = MemoDialog("备注", "内容")
        self.assertEqual(dialog.text(), "内容")
        dialog.close()

    def test_structure_tab_inline_edit(self) -> None:
        """
        表结构页就地勾选「可空」并保存后，字段标志与 _NULLFLAGS 位图写入文件。

        @author user-lwl
        @Date 2026-12-14 22:14
        """
        window = MainWindow()
        try:
            window.open_file(self.path)
            window.tabs.setCurrentIndex(2)
            table = window.structure_table
            self.assertEqual(table.rowCount(), 6)
            # 第 3 行是 AMT 字段，勾选「可空」后保存
            nullable_box = table.nullable_box(2)
            self.assertIsNotNone(nullable_box)
            nullable_box.setChecked(True)
            window.save_structure()
            with DbfTable(self.path) as check:
                names = [field.name for field in check.fields]
                self.assertIn("_NULLFLAGS", names)
                self.assertTrue(check.fields[names.index("AMT")].nullable)
                self.assertEqual(len(check.data_field_indexes), 6)
            # 位图字段不在数据视图与导出中出现
            self.assertEqual(window.model.columnCount(), 6)
            self.assertEqual(len(window.model.all_rows()[0]), 6)
            self.assertEqual(table.rowCount(), 6)

            # 可空字段置为 NULL 后，界面用灰色斜体 NULL 文本与空白区分
            index = window.model.index(0, 2)
            self.assertTrue(window.model.setData(index, "", Qt.EditRole))
            self.assertEqual(window.model.data(index, Qt.DisplayRole), "NULL")
            self.assertIsNotNone(window.model.data(index, Qt.FontRole))
            self.assertIsNotNone(window.model.data(index, Qt.ForegroundRole))
        finally:
            window.close()

    @patch("app.ui.main_window.QMessageBox.information")
    def test_index_tab_create_and_delete(self, info_mock) -> None:
        """
        索引页：空状态提示、重建索引、表格展示与删除（含删除最后一个索引）。

        索引写入成功后必须弹出结果提示，避免用户不知道是否成功。

        @author user-lwl
        @Date 2026-12-24 13:10
        """
        window = MainWindow()
        try:
            window.open_file(self.path)
            window.tabs.setCurrentIndex(3)
            self.assertIn("没有索引文件", window.index_title.text())
            self.assertEqual(window.index_table.rowCount(), 0)
            self.assertFalse(window.index_edit_btn.isEnabled())

            cdx_path = os.path.join(self.tmp, "demo.cdx")
            with patch("app.ui.main_window.QMessageBox.question",
                       return_value=QMessageBox.Yes):
                window._save_index_specs([CdxIndexSpec("BYNAME", "NAME"),
                                          CdxIndexSpec("BYCODE", "CODE", unique=True)],
                                         [])
            self.assertTrue(os.path.exists(cdx_path))
            self.assertEqual(window.index_table.rowCount(), 2)
            self.assertIn("2 个索引标签", window.index_title.text())
            # 表格按索引名排序，依次展示索引名、表达式、顺序、唯一与条目数
            self.assertEqual(window.index_table.item(0, 0).text(), "BYCODE")
            self.assertEqual(window.index_table.item(0, 1).text(), "CODE")
            self.assertEqual(window.index_table.item(0, 2).text(), "升序")
            self.assertEqual(window.index_table.item(0, 3).text(), "是")
            self.assertEqual(window.index_table.item(0, 4).text(), "20")
            self.assertEqual(window.index_table.item(1, 4).text(), "20")
            self.assertTrue(window.index_edit_btn.isEnabled())

            # 「新建索引」按钮走对话框：用假对话框返回定义，验证界面装配与重建
            class _FakeDialog:
                """替代真实对话框，固定返回预设的索引定义。"""

                Accepted = QDialog.Accepted
                next_spec: CdxIndexSpec | None = None

                def __init__(self, *args, **kwargs) -> None:
                    pass

                def exec_(self) -> int:
                    return QDialog.Accepted

                def spec(self):
                    return _FakeDialog.next_spec

            _FakeDialog.next_spec = CdxIndexSpec("BYAMT", "AMT", skip_empty=True)
            with patch("app.ui.main_window.IndexDialog", _FakeDialog):
                window._new_index()
            self.assertEqual(window.index_table.rowCount(), 3)
            names = [window.index_table.item(row, 0).text() for row in range(3)]
            self.assertEqual(names, ["BYAMT", "BYCODE", "BYNAME"])
            # 忽略空值的索引条目数（AMT 中唯一的 0 值记录被排除）
            self.assertEqual(window.index_table.item(0, 4).text(), "19")

            # 编辑选中的索引：改为唯一索引后重建
            window.index_table.setCurrentCell(0, 0)
            _FakeDialog.next_spec = CdxIndexSpec("BYAMT", "AMT", unique=True)
            with patch("app.ui.main_window.IndexDialog", _FakeDialog):
                window._edit_index()
            self.assertEqual(window.index_table.item(0, 3).text(), "是")

            # 重建索引：按当前数据整体刷新，标签数量不变
            with patch("app.ui.main_window.QMessageBox.question",
                       return_value=QMessageBox.Yes):
                window._rebuild_index()
            self.assertEqual(window.index_table.rowCount(), 3)

            # 每次写入索引都应给出结果提示；重建的提示要包含数量与条目数
            titles = [call[0][1] for call in info_mock.call_args_list]
            self.assertIn("保存索引", titles)
            self.assertIn("重建索引", titles)
            rebuild_call = next(call for call in info_mock.call_args_list
                                if call[0][1] == "重建索引")
            rebuild_text = rebuild_call[0][2]
            self.assertIn("索引重建完成", rebuild_text)
            self.assertIn("索引数量：3 个", rebuild_text)
            self.assertIn("索引条目：", rebuild_text)
            self.assertIn("耗时：", rebuild_text)

            # 逐个删除：前两次保留文件，最后一次连同 .cdx 一起移除
            for expected in (2, 1):
                window.index_table.setCurrentCell(0, 0)
                with patch("app.ui.main_window.QMessageBox.question",
                           return_value=QMessageBox.Yes):
                    window._delete_index()
                self.assertEqual(window.index_table.rowCount(), expected)
                self.assertTrue(os.path.exists(cdx_path))

            window.index_table.setCurrentCell(0, 0)
            with patch("app.ui.main_window.QMessageBox.question",
                       return_value=QMessageBox.Yes):
                window._delete_index()
            self.assertEqual(window.index_table.rowCount(), 0)
            self.assertFalse(os.path.exists(cdx_path))
            self.assertTrue(os.path.exists(cdx_path + ".bak"))
            self.assertIn("没有索引文件", window.index_title.text())
        finally:
            window.close()

    def test_index_dialog_validation(self) -> None:
        """
        索引对话框：索引名规范化、重名校验与「忽略大小写」仅对字符字段可用。

        @author user-lwl
        @Date 2026-12-24 13:12
        """
        window = MainWindow()
        try:
            window.open_file(self.path)
            dialog = IndexDialog(window.table.fields, None, ["BYNAME"], window)
            dialog.name_edit.setText(" byname ")
            with patch("app.ui.dialogs.QMessageBox.warning"):
                dialog.accept()
            self.assertIsNone(dialog.spec())

            dialog.name_edit.setText("bycode")
            dialog.accept()
            self.assertIsNotNone(dialog.spec())
            self.assertEqual(dialog.spec().name, "BYCODE")
            self.assertEqual(dialog.spec().field, "CODE")
            self.assertTrue(dialog.upper_check.isEnabled())

            # 数值字段不提供「忽略大小写」
            dialog.field_combo.setCurrentIndex(dialog.field_combo.findData("AMT"))
            self.assertFalse(dialog.upper_check.isEnabled())
            self.assertFalse(dialog.upper_check.isChecked())
            dialog.unique_check.setChecked(True)
            dialog.skip_check.setChecked(True)
            dialog.accept()
            spec = dialog.spec()
            self.assertEqual(spec.key_expr, "AMT")
            self.assertEqual(spec.filter_expr, "NOT EMPTY(AMT)")
            self.assertTrue(spec.unique)
            dialog.close()
        finally:
            window.close()

    def test_toolbar_and_buttons(self) -> None:
        """
        菜单栏已移除；「工具」「关于」在工具栏右侧，刷新/导出等按钮在各页签内。

        @author user-lwl
        @Date 2026-12-15 09:55
        """
        window = MainWindow()
        try:
            self.assertEqual(window.menuBar().actions(), [])

            toolbar = window.findChildren(QToolBar)[0]
            texts = [action.text() for action in toolbar.actions() if action.text()]
            self.assertEqual(texts, ["打开 DBF 文件…", "打开文件夹…", "新建 DBF 表…"])

            data_buttons = [button.text() for button in
                            window.tabs.widget(0).findChildren(QPushButton)]
            for label in ("刷新", "添加记录", "标记删除", "恢复", "打包", "导出", "关闭"):
                self.assertIn(label, data_buttons)

            # 表结构页不再重复「打包已删除记录」按钮
            struct_buttons = [button.text() for button in
                              window.tabs.widget(2).findChildren(QPushButton)]
            self.assertNotIn("打包已删除记录", struct_buttons)
            self.assertIn("保存修改", struct_buttons)

            # SQL 页同时提供「执行」与「执行选中」，按钮上直接标注快捷键
            sql_buttons = [button.text() for button in
                           window.tabs.widget(1).findChildren(QPushButton)]
            for label in ("执行SQL（F5）", "执行选中SQL（F6）", "导出结果"):
                self.assertIn(label, sql_buttons)

            # 侧边栏刷新按钮、工具栏右侧的「工具」「关于」
            self.assertTrue(window.sidebar_refresh_btn.isVisibleTo(window))
            self.assertEqual(window.tools_btn.text(), "工具")
            self.assertIs(window.tools_btn.parent(), toolbar)
            self.assertEqual(window.about_btn.text(), "关于")
            self.assertIs(window.about_btn.parent(), toolbar)
        finally:
            window.close()

    def test_tools_dialog_states(self) -> None:
        """
        工具对话框提供文件关联与本机安装按钮，文案随状态在设置/还原、安装/卸载间切换。

        @author user-lwl
        @Date 2026-12-15 09:56
        """
        dialog = ToolsDialog()
        try:
            self.assertIn("默认打开方式", dialog.assoc_btn.text())
            self.assertTrue(dialog.install_btn.text().startswith(("安装", "卸载")))
            self.assertTrue(dialog.assoc_status.text().startswith("当前："))
            self.assertTrue(dialog.install_status.text().startswith("当前："))
        finally:
            dialog.close()

    def test_tools_dialog_states_follow_registry(self) -> None:
        """
        工具对话框按真实状态切换「设为/取消」与「安装/卸载」文案。

        @author user-lwl
        @Date 2026-12-15 10:40
        """
        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "is_frozen", return_value=True), \
             patch.object(registry_assoc, "association_state", return_value="default"), \
             patch.object(registry_assoc, "is_installed", return_value=True):
            dialog = ToolsDialog()
            try:
                self.assertIn("取消并还原", dialog.assoc_btn.text())
                self.assertEqual(dialog.install_btn.text(), "卸载本机安装")
            finally:
                dialog.close()

        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "is_frozen", return_value=True), \
             patch.object(registry_assoc, "association_state", return_value="other"), \
             patch.object(registry_assoc, "is_installed", return_value=False):
            dialog = ToolsDialog()
            try:
                self.assertIn("设为", dialog.assoc_btn.text())
                self.assertIn("安装到本机", dialog.install_btn.text())
                self.assertIn("双击 .dbf 仍会由其它程序打开", dialog.assoc_status.text())
            finally:
                dialog.close()

    def test_uninstall_does_not_touch_association(self) -> None:
        """
        卸载本机安装只移除自身登记，不应调用取消文件关联。

        @author user-lwl
        @Date 2026-12-15 10:41
        """
        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "is_frozen", return_value=True), \
             patch.object(registry_assoc, "association_state", return_value="default"), \
             patch.object(registry_assoc, "is_installed", return_value=True), \
             patch.object(registry_assoc, "uninstall_from_local_appdata") as uninstall, \
             patch.object(registry_assoc, "unregister_file_association") as unregister, \
             patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
             patch.object(QMessageBox, "information"):
            dialog = ToolsDialog()
            try:
                dialog._toggle_install()
                uninstall.assert_called_once()
                unregister.assert_not_called()
            finally:
                dialog.close()

        # 卸载本身只移除安装登记，不调用取消默认打开方式
        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc.os.path, "exists", return_value=False), \
             patch.object(registry_assoc, "_delete_tree"), \
             patch.object(registry_assoc, "_remove_install_files"), \
             patch.object(registry_assoc, "unregister_open_with") as unregister_open_with, \
             patch.object(registry_assoc, "unregister_file_association") as unregister:
            registry_assoc.uninstall_from_local_appdata()
            unregister_open_with.assert_called_once()
            unregister.assert_not_called()

    def test_register_open_with_does_not_change_default(self) -> None:
        """
        登记「打开方式」时只写 Applications 与 OpenWithProgids，不改默认关联。

        @author user-lwl
        @Date 2026-12-15 14:25
        """
        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "_set_value") as set_value, \
             patch.object(registry_assoc, "_notify_shell"):
            exe = registry_assoc.register_open_with(r"C:\temp\DbfEditor.exe")
            self.assertEqual(exe.lower(), r"c:\temp\dbfeditor.exe")
            paths = [call.args[1] for call in set_value.call_args_list]
            self.assertIn(r"Software\Classes\Applications\DbfEditor.exe", paths)
            self.assertIn(r"Software\Classes\.dbf\OpenWithProgids", paths)
            self.assertNotIn(r"Software\Classes\.dbf", paths)

    def test_registry_state_and_install_detection(self) -> None:
        """
        默认程序状态优先看 UserChoice；是否安装以卸载登记项为准。

        @author user-lwl
        @Date 2026-12-15 10:42
        """
        def fake_get(value_map):
            return lambda root, path, name: value_map.get((path, name))

        user_choice = (registry_assoc.USER_CHOICE_ROOT, "ProgId")
        classes = (r"Software\Classes\.dbf", None)
        display = (registry_assoc.UNINSTALL_ROOT, "DisplayName")

        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "_get_value",
                          side_effect=fake_get({user_choice: registry_assoc.PROG_ID})):
            self.assertEqual(registry_assoc.association_state(), "default")

        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "_get_value",
                          side_effect=fake_get({user_choice: "SomeOther.Dbf"})):
            self.assertEqual(registry_assoc.association_state(), "other")

        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "_get_value",
                          side_effect=fake_get({classes: registry_assoc.PROG_ID})), \
             patch.object(registry_assoc, "_read_value_names", return_value=[]):
            self.assertEqual(registry_assoc.association_state(), "default")

        # FileExts 的 OpenWithProgids 中残留 VFP 时，即使 Classes 指向本程序也不算默认
        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "_get_value",
                          side_effect=fake_get({classes: registry_assoc.PROG_ID})), \
             patch.object(registry_assoc, "_read_value_names",
                          return_value=["Visual.FoxPro.Table"]):
            self.assertEqual(registry_assoc.association_state(), "other")

        # 只剩本程序时视为真正的默认程序
        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "_get_value", side_effect=fake_get({})), \
             patch.object(registry_assoc, "_read_value_names",
                          return_value=[registry_assoc.PROG_ID]):
            self.assertEqual(registry_assoc.association_state(), "default")

        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "_get_value", side_effect=fake_get({})), \
             patch.object(registry_assoc, "_read_value_names", return_value=[]):
            self.assertEqual(registry_assoc.association_state(), "none")

        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "_get_value",
                          side_effect=fake_get({display: "DBF 编辑器"})):
            self.assertTrue(registry_assoc.is_installed())

        with patch.object(registry_assoc, "is_windows", return_value=True), \
             patch.object(registry_assoc, "_get_value", side_effect=fake_get({})):
            self.assertFalse(registry_assoc.is_installed())

    def test_export_dialog_defaults_to_dbase_iii(self) -> None:
        """
        导出格式默认 dBASE III，DBF 版本置顶，且不包含 JSON 与 dBASE III/IV 备注版本。

        @author user-lwl
        @Date 2026-12-15 15:40
        """
        dialog = ExportDialog("demo", 10)
        try:
            labels = [dialog.format_combo.itemText(i)
                      for i in range(dialog.format_combo.count())]
            self.assertTrue(labels[0].startswith("DBF 表"))
            self.assertEqual(dialog.export_format(), "dbf")
            self.assertEqual(dialog.dbf_version(), 0x03)
            self.assertNotIn("JSON 文件", labels)
            self.assertFalse(any("dBASE III + 备注" in text or "dBASE IV + 备注" in text
                                 for text in labels))
        finally:
            dialog.close()

    def test_corner_double_click_fits_columns(self) -> None:
        """
        双击表格左上角后，各列按内容自动规整宽度（对齐 VFP 行为）。

        @author user-lwl
        @Date 2026-12-15 00:00
        """
        window = MainWindow()
        try:
            window.open_file(self.path)
            window.show()
            QApplication.processEvents()
            view = window.data_view
            for column in range(window.model.columnCount()):
                view.setColumnWidth(column, 40)
            self.assertEqual(view.columnWidth(0), 40)
            # 左上角是表格内部的“全选”按钮，双击事件由事件过滤器接管
            corner = view.findChild(QAbstractButton)
            self.assertIsNotNone(corner)
            event = QMouseEvent(QEvent.MouseButtonDblClick, QPointF(2, 2),
                                Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(corner, event)
            self.assertGreaterEqual(view.columnWidth(0), 64)
            self.assertGreater(view.columnWidth(0), 40)
        finally:
            window.close()

    def test_sql_editor_highlight_and_completion(self) -> None:
        """
        SQL 编辑器具备高亮器，并能联想关键字、表名与字段名。

        @author user-lwl
        @Date 2026-12-14 22:16
        """
        window = MainWindow()
        try:
            window.open_file(self.path)
            editor = window.sql_editor
            self.assertIsNotNone(editor.highlighter)
            self.assertIn("SELECT", editor.candidates)
            self.assertIn("demo", editor.candidates)
            self.assertIn("CODE", editor.candidates)

            editor.setPlainText("se")
            editor.moveCursor(QTextCursor.End)
            # 离屏平台无法显示弹出窗口，这里只验证候选筛选与插入逻辑
            self.assertEqual(editor._word_before_cursor(), "se")
            editor.completer.setCompletionPrefix("se")
            self.assertGreater(editor.completer.completionCount(), 0)
            first = str(editor.completer.completionModel().index(0, 0).data())
            self.assertTrue(first.upper().startswith("SE"))
            editor._insert_completion("SELECT")
            self.assertEqual(editor.toPlainText(), "SELECT")
        finally:
            window.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
