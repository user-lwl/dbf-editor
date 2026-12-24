# -*- coding: utf-8 -*-
"""
各类对话框：表结构设计、新建表、备注编辑、导出设置、关于。

@author user-lwl
@Date 2026-12-14 16:20
"""

from __future__ import annotations

import os

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..cdx_engine import (
    INDEXABLE_TYPES,
    CdxError,
    CdxIndexSpec,
    validate_tag_name,
)
from ..dbf_engine import (
    CREATABLE_TYPES,
    FIELD_FLAG_NULLABLE,
    FIELD_TYPE_NAMES,
    DbfField,
)
from ..exporter import DBF_EXPORT_VERSIONS, EXPORT_FORMATS
from .. import registry_assoc
from .style import scaled

# 表设计可选的字段类型（含从旧表继承的非常用类型）
DESIGN_TYPES: list[tuple[str, str, int, int]] = list(CREATABLE_TYPES) + [
    ("I", "整型 I", 4, 0),
    ("B", "双精度 B", 8, 0),
    ("Y", "货币 Y", 8, 4),
    ("T", "日期时间 T", 8, 0),
    ("G", "通用 G", 10, 0),
]


class FieldTable(QTableWidget):
    """
    字段编辑表格（表设计与新建表共用）。

    @author user-lwl
    @Date 2026-12-14 16:22
    """

    def __init__(self, parent=None) -> None:
        """
        初始化字段表格。

        @param parent 父对象
        @author user-lwl
        @Date 2026-12-14 16:22
        """
        super().__init__(0, 5, parent)
        self.setHorizontalHeaderLabels(
            ["字段名", "类型", "长度", "小数位", "可空"]
        )
        self.verticalHeader().setDefaultSectionSize(scaled(30))
        self.verticalHeader().setVisible(False)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        header = self.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.Fixed)
        self.setColumnWidth(1, scaled(120))
        self.setColumnWidth(4, scaled(60))

    def set_fields(self, fields: list[DbfField]) -> None:
        """
        载入现有字段列表。

        @param fields 字段列表
        @author user-lwl
        @Date 2026-12-14 16:24
        """
        self.setRowCount(0)
        for field in fields:
            self.add_field(field)

    def add_field(self, field: DbfField | None = None) -> None:
        """
        追加一行字段定义。

        @param field 初始字段，None 表示使用默认值
        @author user-lwl
        @Date 2026-12-14 16:26
        """
        row = self.rowCount()
        self.insertRow(row)
        name = field.name if field else f"FIELD{row + 1}"
        item = QTableWidgetItem(name)
        self.setItem(row, 0, item)

        combo = QComboBox()
        for code, label, _length, _dec in DESIGN_TYPES:
            combo.addItem(label, code)
        current = field.type if field else "C"
        index = combo.findData(current)
        if index < 0:
            combo.addItem(f"{FIELD_TYPE_NAMES.get(current, current)} {current}", current)
            index = combo.count() - 1
        combo.setCurrentIndex(index)
        self.setCellWidget(row, 1, combo)

        length = QSpinBox()
        length.setRange(1, 254)
        length.setValue(field.length if field else 50)
        length.setMinimumWidth(scaled(64))
        self.setCellWidget(row, 2, length)

        decimals = QSpinBox()
        decimals.setRange(0, 18)
        decimals.setValue(field.decimals if field else 0)
        decimals.setMinimumWidth(scaled(60))
        self.setCellWidget(row, 3, decimals)

        # 「可空」列：勾选后写入字段标志 0x02，保存时自动维护 _NULLFLAGS 位图
        holder = QWidget()
        # 去除全局浅灰底，保持复选框所在单元格为表格本身的底色
        holder.setStyleSheet("background: transparent;")
        holder_layout = QHBoxLayout(holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.setAlignment(Qt.AlignCenter)
        nullable_box = QCheckBox()
        nullable_box.setChecked(bool(field.nullable) if field else False)
        nullable_box.setToolTip("勾选后该字段允许 NULL（通过隐藏字段 _NULLFLAGS 记录空值）")
        holder_layout.addWidget(nullable_box)
        self.setCellWidget(row, 4, holder)

        combo.currentIndexChanged.connect(
            lambda _idx, r=row: self._on_type_changed(r)
        )
        self.resizeRowsToContents()

    def _on_type_changed(self, row: int) -> None:
        """
        类型变化时给出推荐长度。

        @param row 行号
        @author user-lwl
        @Date 2026-12-14 16:28
        """
        combo = self.cellWidget(row, 1)
        length = self.cellWidget(row, 2)
        decimals = self.cellWidget(row, 3)
        if not isinstance(combo, QComboBox) or not isinstance(length, QSpinBox):
            return
        code = combo.currentData()
        for item_code, _label, item_length, item_decimals in DESIGN_TYPES:
            if item_code == code:
                length.setValue(item_length)
                if isinstance(decimals, QSpinBox):
                    decimals.setValue(item_decimals)
                break
        if code == "L":
            length.setValue(1)
        if code in {"D", "I", "B", "Y", "T"}:
            length.setValue({"D": 8, "I": 4, "B": 8, "Y": 8, "T": 8}[code])

    def nullable_box(self, row: int) -> QCheckBox | None:
        """
        获取某行的「可空」复选框。

        @param row 行号
        @return 复选框，行不存在时返回 None
        @author user-lwl
        @Date 2026-12-14 21:30
        """
        holder = self.cellWidget(row, 4)
        if not isinstance(holder, QWidget):
            return None
        return holder.findChild(QCheckBox)

    def remove_current(self) -> None:
        """
        删除当前选中行。

        @author user-lwl
        @Date 2026-12-14 16:30
        """
        row = self.currentRow()
        if row >= 0:
            self.removeRow(row)

    def move_current(self, offset: int) -> None:
        """
        上移或下移当前行。

        @param offset -1 上移，1 下移
        @author user-lwl
        @Date 2026-12-14 16:31
        """
        row = self.currentRow()
        target = row + offset
        if row < 0 or target < 0 or target >= self.rowCount():
            return
        values = self._row_snapshot(row)
        other = self._row_snapshot(target)
        self._apply_snapshot(row, other)
        self._apply_snapshot(target, values)
        self.setCurrentCell(target, 0)

    def _row_snapshot(self, row: int) -> tuple:
        """
        取出某行的编辑控件状态。

        @param row 行号
        @return (名称, 类型, 长度, 小数位, 可空)
        @author user-lwl
        @Date 2026-12-14 16:32
        """
        name_item = self.item(row, 0)
        combo = self.cellWidget(row, 1)
        length = self.cellWidget(row, 2)
        decimals = self.cellWidget(row, 3)
        nullable = self.nullable_box(row)
        return (
            name_item.text() if name_item else "",
            combo.currentData() if isinstance(combo, QComboBox) else "C",
            length.value() if isinstance(length, QSpinBox) else 10,
            decimals.value() if isinstance(decimals, QSpinBox) else 0,
            bool(nullable and nullable.isChecked()),
        )

    def _apply_snapshot(self, row: int, snapshot: tuple) -> None:
        """
        把状态写回某行的编辑控件。

        @param row 行号
        @param snapshot (名称, 类型, 长度, 小数位, 可空)
        @author user-lwl
        @Date 2026-12-14 16:33
        """
        name, code, length, decimals, nullable = snapshot
        name_item = self.item(row, 0)
        if name_item:
            name_item.setText(name)
        combo = self.cellWidget(row, 1)
        if isinstance(combo, QComboBox):
            index = combo.findData(code)
            if index >= 0:
                combo.setCurrentIndex(index)
        length_box = self.cellWidget(row, 2)
        if isinstance(length_box, QSpinBox):
            length_box.setValue(length)
        decimals_box = self.cellWidget(row, 3)
        if isinstance(decimals_box, QSpinBox):
            decimals_box.setValue(decimals)
        nullable_box = self.nullable_box(row)
        if nullable_box:
            nullable_box.setChecked(nullable)

    def fields(self) -> list[DbfField]:
        """
        收集并校验字段定义。

        @return 字段列表
        @raise ValueError 校验失败时抛出，消息可直接展示
        @author user-lwl
        @Date 2026-12-14 16:34
        """
        if self.rowCount() == 0:
            raise ValueError("请至少保留一个字段")
        result: list[DbfField] = []
        seen: set[str] = set()
        for row in range(self.rowCount()):
            name_item = self.item(row, 0)
            name = (name_item.text() if name_item else "").strip()
            if not name:
                raise ValueError(f"第 {row + 1} 行字段名不能为空")
            if len(name) > 10:
                raise ValueError(f"字段名「{name}」超过 10 个字符（DBF 限制）")
            if not all(ch.isascii() and (ch.isalnum() or ch == "_") for ch in name):
                raise ValueError(f"字段名「{name}」只能使用英文字母、数字和下划线")
            if not (name[0].isascii() and (name[0].isalpha() or name[0] == "_")):
                raise ValueError(f"字段名「{name}」必须以英文字母或下划线开头")
            if name.lower() in seen:
                raise ValueError(f"字段名「{name}」重复")
            seen.add(name.lower())
            combo = self.cellWidget(row, 1)
            length_box = self.cellWidget(row, 2)
            decimals_box = self.cellWidget(row, 3)
            code = combo.currentData() if isinstance(combo, QComboBox) else "C"
            length = length_box.value() if isinstance(length_box, QSpinBox) else 10
            decimals = decimals_box.value() if isinstance(decimals_box, QSpinBox) else 0
            if code in {"L"}:
                length = 1
            if code in {"D", "I", "B", "Y", "T"}:
                length = {"D": 8, "I": 4, "B": 8, "Y": 8, "T": 8}[code]
            if code == "N" and decimals >= length:
                raise ValueError(f"字段「{name}」的小数位不能大于等于长度")
            nullable_box = self.nullable_box(row)
            flags = FIELD_FLAG_NULLABLE if (nullable_box and nullable_box.isChecked()) else 0
            result.append(DbfField(name=name, type=code, length=length,
                                   decimals=min(decimals, 18), flags=flags))
        return result


class NewTableDialog(QDialog):
    """
    新建 DBF 表对话框。

    @author user-lwl
    @Date 2026-12-14 16:40
    """

    def __init__(self, parent=None) -> None:
        """
        初始化对话框。

        @param parent 父窗口
        @author user-lwl
        @Date 2026-12-14 16:40
        """
        super().__init__(parent)
        self.setWindowTitle("新建 DBF 表")
        self.resize(scaled(720), scaled(520))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(scaled(14), scaled(14), scaled(14), scaled(14))
        layout.setSpacing(10)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.name_edit = QLineEdit("新建表")
        self.encoding_combo = QComboBox()
        for label, code in (("简体中文 GBK", "gbk"), ("UTF-8", "utf-8"),
                            ("繁体中文 Big5", "cp950"), ("西欧 Windows-1252", "cp1252")):
            self.encoding_combo.addItem(label, code)
        form.addRow("表文件名：", self.name_edit)
        form.addRow("文本编码：", self.encoding_combo)
        layout.addLayout(form)

        tip = QLabel("表将保存到当前打开的目录；文件名无需输入 .dbf 后缀。")
        tip.setProperty("role", "hint")
        layout.addWidget(tip)

        self.fields_table = FieldTable()
        self.fields_table.add_field(DbfField("ID", "N", 10, 0))
        self.fields_table.add_field(DbfField("NAME", "C", 30, 0))
        layout.addWidget(self.fields_table, 1)

        tools = QHBoxLayout()
        add_btn = QPushButton("添加字段")
        remove_btn = QPushButton("删除字段")
        add_btn.clicked.connect(lambda: self.fields_table.add_field())
        remove_btn.setProperty("danger", True)
        remove_btn.clicked.connect(self.fields_table.remove_current)
        tools.addWidget(add_btn)
        tools.addWidget(remove_btn)
        tools.addStretch(1)
        layout.addLayout(tools)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("创建")
        buttons.button(QDialogButtonBox.Ok).setProperty("accent", True)
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        """
        校验文件名与字段。

        @author user-lwl
        @Date 2026-12-14 16:42
        """
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "新建表", "请输入表文件名")
            return
        if any(ch in name for ch in '\\/:*?"<>|'):
            QMessageBox.warning(self, "新建表", "文件名包含非法字符")
            return
        try:
            self.fields_table.fields()
        except ValueError as exc:
            QMessageBox.warning(self, "字段校验", str(exc))
            return
        self.accept()

    def table_name(self) -> str:
        """
        返回表文件名（不含扩展名）。

        @return 文件名
        @author user-lwl
        @Date 2026-12-14 16:43
        """
        name = self.name_edit.text().strip()
        return name[:-4] if name.lower().endswith(".dbf") else name

    def encoding(self) -> str:
        """
        返回选择的编码。

        @return 编码名
        @author user-lwl
        @Date 2026-12-14 16:44
        """
        return self.encoding_combo.currentData()

    def result_fields(self) -> list[DbfField]:
        """
        返回字段定义列表。

        @return 字段列表
        @author user-lwl
        @Date 2026-12-14 16:45
        """
        return self.fields_table.fields()


class ExportDialog(QDialog):
    """
    导出设置对话框。

    @author user-lwl
    @Date 2026-12-14 16:46
    """

    def __init__(self, suggested_name: str, row_count: int, parent=None) -> None:
        """
        初始化导出设置。

        @param suggested_name 建议文件名（不含扩展名）
        @param row_count 待导出行数
        @param parent 父窗口
        @author user-lwl
        @Date 2026-12-14 16:46
        """
        super().__init__(parent)
        self.setWindowTitle("导出数据")
        self.resize(scaled(520), scaled(240))
        self._suggested = suggested_name
        layout = QVBoxLayout(self)
        layout.setContentsMargins(scaled(14), scaled(14), scaled(14), scaled(14))
        layout.setSpacing(10)

        info = QLabel(f"共 {row_count} 行数据待导出。")
        info.setProperty("role", "hint")
        layout.addWidget(info)

        form = QFormLayout()
        self.format_combo = QComboBox()
        # DBF 各版本放在最前并作为默认，其次是文本格式
        self._entries = [
            {"label": f"DBF 表（{name}）", "ext": ".dbf",
             "filter": "DBF 数据表 (*.dbf)", "fmt": "dbf", "version": version}
            for name, version in DBF_EXPORT_VERSIONS
        ]
        self._entries += [
            {"label": label, "ext": ext, "filter": flt,
             "fmt": ext.lstrip("."), "version": None}
            for label, ext, flt in EXPORT_FORMATS
        ]
        for entry in self._entries:
            self.format_combo.addItem(entry["label"])
        self.csv_encoding = QComboBox()
        self.csv_encoding.addItem("UTF-8", "utf-8-sig")
        self.csv_encoding.addItem("GBK", "gbk")
        path_row = QWidget()
        path_layout = QHBoxLayout(path_row)
        path_layout.setContentsMargins(0, 0, 0, 0)
        self.path_edit = QLineEdit()
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse)
        path_layout.addWidget(self.path_edit, 1)
        path_layout.addWidget(browse)
        form.addRow("导出格式：", self.format_combo)
        form.addRow("文本编码：", self.csv_encoding)
        form.addRow("保存到：", path_row)
        layout.addLayout(form)
        layout.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("开始导出")
        buttons.button(QDialogButtonBox.Ok).setProperty("accent", True)
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.format_combo.currentIndexChanged.connect(self._sync_path)
        self._sync_path()

    def _sync_path(self) -> None:
        """
        根据格式自动补全扩展名，并控制文本编码项是否可用。

        @author user-lwl
        @Date 2026-12-14 16:48
        """
        entry = self._entries[max(0, self.format_combo.currentIndex())]
        ext = entry["ext"]
        base = self._suggested + ext
        current = self.path_edit.text().strip()
        if not current:
            folder = os.path.expanduser("~")
            self.path_edit.setText(os.path.join(folder, base))
        else:
            root, _ = os.path.splitext(current)
            self.path_edit.setText(root + ext)
        # CSV 与 DBF 都按文本编码写入；DBF 默认使用 GBK，兼容中文版 VFP/dBASE
        self.csv_encoding.setEnabled(ext in {".csv", ".dbf"})
        if ext == ".dbf":
            gbk_index = self.csv_encoding.findData("gbk")
            if gbk_index >= 0:
                self.csv_encoding.setCurrentIndex(gbk_index)

    def _browse(self) -> None:
        """
        选择保存路径。

        @author user-lwl
        @Date 2026-12-14 16:49
        """
        entry = self._entries[max(0, self.format_combo.currentIndex())]
        ext = entry["ext"]
        path, _ = QFileDialog.getSaveFileName(self, "保存导出文件",
                                              self.path_edit.text(), entry["filter"])
        if path:
            if not path.lower().endswith(ext):
                path += ext
            self.path_edit.setText(path)

    def _on_accept(self) -> None:
        """
        校验保存路径。

        @author user-lwl
        @Date 2026-12-14 16:50
        """
        if not self.path_edit.text().strip():
            QMessageBox.warning(self, "导出", "请选择保存路径")
            return
        self.accept()

    def export_format(self) -> str:
        """
        返回导出格式代码（csv/xlsx/sql/dbf）。

        @return 格式代码
        @author user-lwl
        @Date 2026-12-14 16:51
        """
        return self._entries[max(0, self.format_combo.currentIndex())]["fmt"]

    def dbf_version(self) -> int:
        """
        返回所选 DBF 版本的版本字节（非 DBF 格式时返回默认 dBASE III）。

        @return 版本字节
        @author user-lwl
        @Date 2026-12-15 00:05
        """
        entry = self._entries[max(0, self.format_combo.currentIndex())]
        return entry["version"] if entry["version"] is not None else 0x03

    def path(self) -> str:
        """
        返回保存路径。

        @return 路径
        @author user-lwl
        @Date 2026-12-14 16:52
        """
        return self.path_edit.text().strip()

    def csv_encoding_value(self) -> str:
        """
        返回文本编码（CSV 与 DBF 共用）。

        @return 编码名
        @author user-lwl
        @Date 2026-12-14 16:53
        """
        return self.csv_encoding.currentData()


class MemoDialog(QDialog):
    """
    备注字段编辑对话框。

    @author user-lwl
    @Date 2026-12-14 16:54
    """

    def __init__(self, title: str, text: str, parent=None) -> None:
        """
        初始化备注编辑框。

        @param title 标题（含字段名）
        @param text 当前内容
        @param parent 父窗口
        @author user-lwl
        @Date 2026-12-14 16:54
        """
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(scaled(600), scaled(430))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(scaled(14), scaled(14), scaled(14), scaled(14))
        layout.setSpacing(10)
        tip = QLabel("备注字段内容可能较长，编辑完成后点击「保存」写入 DBF。")
        tip.setProperty("role", "hint")
        layout.addWidget(tip)
        self.editor = QPlainTextEdit()
        self.editor.setPlainText(text or "")
        layout.addWidget(self.editor, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("保存")
        buttons.button(QDialogButtonBox.Save).setProperty("accent", True)
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def text(self) -> str:
        """
        返回编辑后的备注内容。

        @return 文本
        @author user-lwl
        @Date 2026-12-14 16:55
        """
        return self.editor.toPlainText()


class AboutDialog(QDialog):
    """
    关于对话框。

    @author user-lwl
    @Date 2026-12-14 16:56
    """

    def __init__(self, version: str, parent=None) -> None:
        """
        初始化关于信息。

        @param version 版本号
        @param parent 父窗口
        @author user-lwl
        @Date 2026-12-14 16:56
        """
        super().__init__(parent)
        self.setWindowTitle("关于 DBF 编辑器")
        self.resize(scaled(600), scaled(450))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(scaled(20), scaled(20), scaled(20), scaled(16))
        layout.setSpacing(12)

        title = QLabel("DBF 编辑器")
        title.setProperty("role", "title")
        layout.addWidget(title)
        subtitle = QLabel(f"版本 {version}")
        subtitle.setProperty("role", "subtitle")
        layout.addWidget(subtitle)

        text = QLabel(
            "<p style='line-height:160%'>"
            "<b>功能</b>：数据浏览与编辑、SQL 查询、表结构设计、索引（.cdx）管理、"
            "数据导出、.dbf 默认打开方式。<br>"
            "<b>格式</b>：dBASE III / dBASE IV / FoxPro 2.x / Visual FoxPro（含 .dbt/.fpt 备注）。<br>"
            "<b>驱动</b>：内置原生 DBF 引擎，<b>无需安装 VFPODBC 或任何 ODBC 驱动</b>，"
            "在未安装 Visual FoxPro 的电脑上同样可用。<br>"
            "<b>编码</b>：自动识别 GBK / UTF-8 / Big5 等，避免中文乱码。"
            "</p>"
        )
        text.setWordWrap(True)
        layout.addWidget(text)

        # 作者信息：主页与 GitHub 用可点击的链接展示
        author = QLabel(
            "<p style='line-height:170%'>"
            "作者：user-lwl<br>"
            "主页：<a href='https://www.user-lwl.cn/'>https://www.user-lwl.cn/</a><br>"
            "GitHub：<a href='https://github.com/user-lwl'>https://github.com/user-lwl</a>"
            "</p>"
        )
        author.setWordWrap(True)
        author.setOpenExternalLinks(True)
        author.setTextInteractionFlags(Qt.TextBrowserInteraction)
        layout.addWidget(author)

        # 版权行：与 exe 文件属性中的 LegalCopyright 保持一致
        copyright_label = QLabel("DBF Editor ©2026 by user-lwl")
        copyright_label.setProperty("role", "hint")
        layout.addWidget(copyright_label)

        status = QLabel(
            "文件关联："
            + ("已设置为本程序打开 .dbf" if registry_assoc.is_registered() else "未设置")
        )
        status.setProperty("role", "hint")
        layout.addWidget(status)

        layout.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(self.accept)
        layout.addWidget(buttons)


class ToolsDialog(QDialog):
    """
    工具设置对话框：集中管理 .dbf 默认打开方式与本机安装。

    按钮文案随状态切换：
      * 未关联 → 「设为 .dbf 默认打开方式」，已关联 → 「取消并还原默认打开方式」；
      * 未安装 → 「安装到本机（创建快捷方式）」，已安装 → 「卸载本机安装」。

    @author user-lwl
    @Date 2026-12-15 09:45
    """

    def __init__(self, parent=None) -> None:
        """
        初始化工具对话框。

        @param parent 父窗口
        @author user-lwl
        @Date 2026-12-15 09:45
        """
        super().__init__(parent)
        self.setWindowTitle("工具")
        self.resize(scaled(560), scaled(390))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(scaled(18), scaled(18), scaled(18), scaled(14))
        layout.setSpacing(10)

        # ---------------- 文件打开方式
        assoc_title = QLabel("文件打开方式")
        assoc_title.setProperty("role", "subtitle")
        layout.addWidget(assoc_title)
        self.assoc_status = QLabel("")
        self.assoc_status.setProperty("role", "hint")
        self.assoc_status.setWordWrap(True)
        layout.addWidget(self.assoc_status)
        self.assoc_btn = QPushButton("")
        self.assoc_btn.clicked.connect(self._toggle_association)
        layout.addWidget(self.assoc_btn)
        assoc_tip = QLabel("仅对当前用户生效，无需管理员权限。")
        assoc_tip.setProperty("role", "hint")
        assoc_tip.setWordWrap(True)
        layout.addWidget(assoc_tip)

        # ---------------- 本机安装
        install_title = QLabel("本机安装")
        install_title.setProperty("role", "subtitle")
        layout.addWidget(install_title)
        self.install_status = QLabel("")
        self.install_status.setProperty("role", "hint")
        self.install_status.setWordWrap(True)
        layout.addWidget(self.install_status)
        self.install_btn = QPushButton("")
        self.install_btn.clicked.connect(self._toggle_install)
        layout.addWidget(self.install_btn)
        install_tip = QLabel("安装会把程序复制到用户目录，创建开始菜单和桌面快捷方式，"
                             "并登记到「打开方式」列表；卸载不会改动默认打开方式。")
        install_tip.setProperty("role", "hint")
        install_tip.setWordWrap(True)
        layout.addWidget(install_tip)

        layout.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("关闭")
        buttons.rejected.connect(self.reject)
        buttons.clicked.connect(self.accept)
        layout.addWidget(buttons)
        self._refresh()

    def _refresh(self) -> None:
        """
        按注册表与安装状态刷新说明文字和按钮文案。

        @author user-lwl
        @Date 2026-12-15 09:46
        """
        state = registry_assoc.association_state()
        if state == "default":
            self.assoc_status.setText(
                "当前：本程序是 .dbf 的默认打开方式，双击 .dbf 会用本程序打开。")
            self.assoc_btn.setText("取消并还原默认打开方式")
        elif state == "other":
            self.assoc_status.setText(
                "当前：双击 .dbf 仍会由其它程序打开。")
            self.assoc_btn.setText("设为 .dbf 默认打开方式")
        else:
            self.assoc_status.setText(
                "当前：未设置，双击 .dbf 由系统当前默认程序打开。")
            self.assoc_btn.setText("设为 .dbf 默认打开方式")
        self.assoc_btn.setEnabled(registry_assoc.is_windows())

        installed = registry_assoc.is_installed()
        self.install_status.setText(
            "当前：已安装到用户目录，开始菜单和桌面已有快捷方式。"
            if installed else
            "当前：未安装，正在以便携方式运行。")
        self.install_btn.setText(
            "卸载本机安装" if installed else "安装到本机（创建快捷方式）")
        # 源码运行时不能安装；已经安装过则允许卸载
        installable = installed or registry_assoc.is_frozen()
        self.install_btn.setEnabled(installable)
        self.install_btn.setToolTip(
            "" if installable else
            f"请使用打包后的 {registry_assoc.APP_KEY_NAME} 执行安装")

    def _toggle_association(self) -> None:
        """
        设置或取消 .dbf 默认打开方式，并立即刷新按钮状态。

        @author user-lwl
        @Date 2026-12-15 09:47
        """
        if not registry_assoc.is_windows():
            QMessageBox.information(self, "文件关联", "仅支持 Windows 系统")
            return
        state = registry_assoc.association_state()
        try:
            if state == "default":
                registry_assoc.unregister_file_association()
                message = "已取消默认打开方式，并尽量还原原来的默认程序。"
            else:
                exe = registry_assoc.register_file_association()
                message = f"已设为 .dbf 默认打开方式。\n\n程序路径：{exe}"
        except Exception as exc:
            QMessageBox.critical(self, "设置失败", str(exc))
            return
        self._refresh()
        QMessageBox.information(self, "文件关联", message)

    def _toggle_install(self) -> None:
        """
        安装到本机或卸载本机安装，并立即刷新按钮状态。

        @author user-lwl
        @Date 2026-12-15 09:48
        """
        if registry_assoc.is_installed():
            warning = ""
            if registry_assoc.association_state() == "default":
                warning = ("注意：当前 .dbf 仍由本程序打开，卸载后该关联将失效，"
                           "建议先取消默认打开方式。\n\n")
            answer = QMessageBox.question(
                self, "卸载本机安装",
                warning
                + "将删除快捷方式、应用和功能登记以及安装目录中的程序文件。\n\n"
                "本操作不会改动 .dbf 默认打开方式。\n\n是否继续？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            )
            if answer != QMessageBox.Yes:
                return
            try:
                registry_assoc.uninstall_from_local_appdata()
            except Exception as exc:
                QMessageBox.critical(self, "卸载失败", str(exc))
                return
            self._refresh()
            QMessageBox.information(
                self, "卸载完成",
                "已删除快捷方式、卸载登记和程序文件；默认打开方式未改动。"
            )
            return

        if not registry_assoc.is_frozen():
            QMessageBox.information(
                self, "安装",
                "当前以源码方式运行。\n\n"
                f"请使用打包后的 {registry_assoc.APP_KEY_NAME} 执行安装。"
            )
            return
        answer = QMessageBox.question(
            self, "安装到本机",
            "将把程序复制到当前用户目录，并在开始菜单/桌面创建快捷方式。\n\n"
            "本操作不会修改 .dbf 默认打开方式，可在上方单独设置。\n\n是否继续？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes
        )
        if answer != QMessageBox.Yes:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            destination = registry_assoc.install_to_local_appdata()
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "安装失败", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._refresh()
        QMessageBox.information(
            self, "安装完成",
            f"已安装到：\n{destination}\n\n"
            "已创建快捷方式，并登记到「打开方式」列表；默认打开方式未改动。"
        )


class IndexDialog(QDialog):
    """
    索引标签的新建 / 编辑对话框。

    VFP 原生的索引设置需要理解 INDEX ON、TAG、FOR、UNIQUE 等命令，这里简化为
    「索引名 + 排序字段 + 忽略大小写 + 唯一 + 忽略空值」，表达式由程序自动生成
    并在对话框中实时预览（例如 UPPER(NAME)），普通用户无需书写任何表达式。

    @author user-lwl
    @Date 2026-12-24 11:10
    """

    def __init__(self, fields: list[DbfField], spec: CdxIndexSpec | None = None,
                 existing_names: list[str] | None = None, parent=None) -> None:
        """
        初始化索引编辑对话框。

        @param fields 当前表的字段列表（仅展示可建立索引的类型）
        @param spec 待编辑的索引定义，None 表示新建
        @param existing_names 已占用的索引名（编辑时应排除自身）
        @param parent 父窗口
        @author user-lwl
        @Date 2026-12-24 11:12
        """
        super().__init__(parent)
        self._fields = [field for field in fields if field.type in INDEXABLE_TYPES]
        self._existing = list(existing_names or [])
        self._result: CdxIndexSpec | None = None

        self.setWindowTitle("编辑索引" if spec else "新建索引")
        self.resize(scaled(480), scaled(330))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(scaled(18), scaled(16), scaled(18), scaled(12))
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)
        form.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)

        self.name_edit = QLineEdit(spec.name if spec else "")
        self.name_edit.setMaxLength(10)
        self.name_edit.setPlaceholderText("如 BYNAME（字母、数字、下划线，最多 10 位）")
        self.name_edit.editingFinished.connect(self._normalize_name)
        form.addRow("索引名", self.name_edit)

        self.field_combo = QComboBox()
        for field in self._fields:
            self.field_combo.addItem(
                f"{field.name}（{INDEXABLE_TYPES[field.type]} {field.type}）", field.name)
        if spec:
            index = self.field_combo.findData(spec.field.upper())
            if index >= 0:
                self.field_combo.setCurrentIndex(index)
        self.field_combo.currentIndexChanged.connect(self._on_field_changed)
        form.addRow("排序字段", self.field_combo)

        self.upper_check = QCheckBox("忽略大小写（键按 UPPER(字段) 生成）")
        self.upper_check.setToolTip("字符型字段才可用；勾选后「abc」与「ABC」视为同一个键")
        form.addRow("忽略大小写", self.upper_check)

        self.unique_check = QCheckBox("唯一索引（相同值只保留第一条记录）")
        self.unique_check.setToolTip("对应 VFP 的 UNIQUE：重复值仅保留记录号最小的一条")
        form.addRow("唯一", self.unique_check)

        self.skip_check = QCheckBox("忽略空值（对应 VFP 的 FOR NOT EMPTY(字段)）")
        self.skip_check.setToolTip("空字符、数值 0、空日期、未填写的逻辑值不会进入索引")
        form.addRow("忽略空值", self.skip_check)

        layout.addLayout(form)

        self.preview = QLabel("")
        self.preview.setProperty("role", "hint")
        self.preview.setWordWrap(True)
        layout.addWidget(self.preview)

        tip = QLabel("提示：保存后会重建该表的结构复合索引（.cdx），原索引自动备份为 "
                     ".cdx.bak；索引只影响查询速度与排序，不会改动表里的数据。")
        tip.setProperty("role", "hint")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        layout.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("确定")
        buttons.button(QDialogButtonBox.Ok).setProperty("accent", True)
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if spec:
            self.upper_check.setChecked(spec.upper)
            self.unique_check.setChecked(spec.unique)
            self.skip_check.setChecked(spec.skip_empty)
        if not self._fields:
            self.field_combo.setEnabled(False)
            buttons.button(QDialogButtonBox.Ok).setEnabled(False)
        self._on_field_changed()

    # -------------------------------------------------- 交互
    def _normalize_name(self) -> None:
        """
        索引名统一转为大写（VFP 标签名不区分大小写）。

        @author user-lwl
        @Date 2026-12-24 11:14
        """
        self.name_edit.setText(self.name_edit.text().strip().upper())
        self._refresh_preview()

    def _on_field_changed(self, _index: int = -1) -> None:
        """
        切换排序字段时同步「忽略大小写」可用状态并刷新预览。

        @param _index 下拉框序号（未使用）
        @author user-lwl
        @Date 2026-12-24 11:16
        """
        field = self._current_field()
        char_field = bool(field and field.type in {"C", "V"})
        self.upper_check.setEnabled(char_field)
        if not char_field:
            self.upper_check.setChecked(False)
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        """
        刷新表达式预览文字。

        @author user-lwl
        @Date 2026-12-24 11:18
        """
        field = self._current_field()
        if not field:
            self.preview.setText("当前表没有可作为索引键的字段")
            return
        name = self.name_edit.text().strip().upper() or "（未命名）"
        key_text = f"UPPER({field.name})" if self.upper_check.isChecked() else field.name
        extra = []
        if self.unique_check.isChecked():
            extra.append("唯一")
        if self.skip_check.isChecked():
            extra.append("忽略空值")
        suffix = f"（{' · '.join(extra)}）" if extra else ""
        self.preview.setText(f"预览：TAG {name} ON {key_text}{suffix}")

    def _current_field(self) -> DbfField | None:
        """
        当前选中的字段定义。

        @return 字段对象，无可用字段时返回 None
        @author user-lwl
        @Date 2026-12-24 11:20
        """
        name = self.field_combo.currentData()
        if not name:
            return None
        for field in self._fields:
            if field.name.upper() == str(name).upper():
                return field
        return None

    def _collect(self) -> CdxIndexSpec:
        """
        收集并校验对话框内容。

        @return 索引定义
        @raise CdxError 校验失败时抛出
        @author user-lwl
        @Date 2026-12-24 11:22
        """
        field = self._current_field()
        if not field:
            raise CdxError("当前表没有可作为索引键的字段")
        name = validate_tag_name(self.name_edit.text(), self._existing)
        return CdxIndexSpec(
            name=name,
            field=field.name.upper(),
            upper=self.upper_check.isChecked() and self.upper_check.isEnabled(),
            unique=self.unique_check.isChecked(),
            skip_empty=self.skip_check.isChecked(),
        )

    def accept(self) -> None:
        """
        点击「确定」时先校验，校验通过后关闭对话框。

        @author user-lwl
        @Date 2026-12-24 11:24
        """
        try:
            self._result = self._collect()
        except CdxError as exc:
            QMessageBox.warning(self, "索引设置", str(exc))
            return
        super().accept()

    def spec(self) -> CdxIndexSpec | None:
        """
        返回校验通过后的索引定义。

        @return 索引定义，取消时为 None
        @author user-lwl
        @Date 2026-12-24 11:26
        """
        return self._result
