# -*- coding: utf-8 -*-
"""
数据表格模型：把 DBF 记录适配为 Qt 表格视图。

特性：
  * 按需读取（只读当前行），打开大文件不卡顿；
  * 单元格直接编辑并即时写回 DBF；
  * 逻辑删除的行以灰色删除线显示，可直接恢复。

@author user-lwl
@Date 2026-12-14 15:30
"""

from __future__ import annotations

import datetime
from collections import OrderedDict

from PyQt5.QtCore import QAbstractTableModel, QModelIndex, Qt, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QFont

from ..dbf_engine import DbfField, DbfTable
from .style import COLORS

# 自定义角色：返回记录号，供右键菜单/行操作使用
RECNO_ROLE = Qt.UserRole + 1


def format_value(field: DbfField, value) -> str:
    """
    把字段值格式化为界面显示文本。

    @param field 字段定义
    @param value 字段值
    @return 显示文本
    @author user-lwl
    @Date 2026-12-14 15:32
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, datetime.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, datetime.date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, bytes):
        return f"<二进制 {len(value)} 字节>"
    if isinstance(value, float):
        text = f"{value:.10f}".rstrip("0").rstrip(".")
        return text or "0"
    if field.type in {"M", "G"}:
        text = str(value).replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
        if len(text) > 160:
            text = text[:160] + "…"
        return text
    return str(value)


def parse_value(field: DbfField, text: str):
    """
    把用户输入的文本解析为字段可接受的值。

    @param field 字段定义
    @param text 用户输入
    @return 解析后的值
    @raise ValueError 输入非法时抛出
    @author user-lwl
    @Date 2026-12-14 15:34
    """
    text = (text or "").strip()
    if text == "":
        return None
    if field.type in {"C", "V", "M"}:
        return text
    if field.type in {"N", "F"}:
        cleaned = text.replace(",", "").replace("，", "")
        try:
            number = float(cleaned)
        except ValueError as exc:
            raise ValueError("请输入数字") from exc
        if field.decimals == 0 and "." not in cleaned:
            return int(number)
        return number
    if field.type == "D":
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d", "%Y.%m.%d"):
            try:
                return datetime.datetime.strptime(text, fmt).date()
            except ValueError:
                continue
        raise ValueError("日期格式应为 2026-12-14")
    if field.type == "L":
        upper = text.upper()
        if upper in {"是", "T", "TRUE", "Y", "1"}:
            return True
        if upper in {"否", "F", "FALSE", "N", "0"}:
            return False
        raise ValueError("逻辑值请输入 是/否")
    if field.type in {"I", "+"}:
        try:
            return int(float(text))
        except ValueError as exc:
            raise ValueError("请输入整数") from exc
    if field.type in {"B", "Y", "O"}:
        try:
            return float(text)
        except ValueError as exc:
            raise ValueError("请输入数字") from exc
    if field.type == "T":
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return datetime.datetime.strptime(text, fmt)
            except ValueError:
                continue
        raise ValueError("时间格式应为 2026-12-14 09:30:00")
    if field.type == "G":
        return text.encode("utf-8")
    return text


class DbfTableModel(QAbstractTableModel):
    """
    DBF 数据表模型。

    @author user-lwl
    @Date 2026-12-14 15:36
    """

    # 编辑校验失败时通知界面弹出提示
    edit_failed = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        """
        初始化模型。

        @param parent 父对象
        @author user-lwl
        @Date 2026-12-14 15:36
        """
        super().__init__(parent)
        self.table: DbfTable | None = None
        self._cache: OrderedDict[int, list] = OrderedDict()
        self._cache_limit = 2000

    # -------------------------------------------------- 装载
    def set_table(self, table: DbfTable | None) -> None:
        """
        绑定新的 DBF 表并重置视图。

        @param table 表对象，None 表示清空
        @author user-lwl
        @Date 2026-12-14 15:38
        """
        self.beginResetModel()
        self.table = table
        self._cache.clear()
        self.endResetModel()

    # -------------------------------------------------- 基础接口
    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        """
        返回行数。

        @param parent 父索引（表格模型忽略）
        @return 行数
        @author user-lwl
        @Date 2026-12-14 15:42
        """
        if parent.isValid() or not self.table:
            return 0
        return self.table.record_count

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        """
        返回列数。

        @param parent 父索引（表格模型忽略）
        @return 列数
        @author user-lwl
        @Date 2026-12-14 15:42
        """
        if parent.isValid() or not self.table:
            return 0
        return len(self.table.data_field_indexes)

    def field_index(self, column: int) -> int:
        """
        把视图列号转换为 DBF 字段下标（跳过空值位图等系统字段）。

        @param column 视图列号
        @return 字段下标，越界返回 -1
        @author user-lwl
        @Date 2026-12-14 21:26
        """
        if not self.table:
            return -1
        indexes = self.table.data_field_indexes
        if 0 <= column < len(indexes):
            return indexes[column]
        return -1

    def recno(self, row: int) -> int:
        """
        返回视图行号对应的 DBF 记录号（两者一一对应）。

        @param row 视图行号
        @return 记录号
        @author user-lwl
        @Date 2026-12-14 15:44
        """
        return row

    def _row_values(self, recno: int) -> list:
        """
        读取并缓存一行数据。

        @param recno 记录号
        @return 值列表
        @author user-lwl
        @Date 2026-12-14 15:46
        """
        cached = self._cache.get(recno)
        if cached is not None:
            self._cache.move_to_end(recno)
            return cached
        row = self.table.read_record(recno)
        self._cache[recno] = row
        if len(self._cache) > self._cache_limit:
            self._cache.popitem(last=False)
        return row

    def data(self, index: QModelIndex, role=Qt.DisplayRole):
        """
        提供单元格数据、对齐、颜色等。

        @param index 单元格索引
        @param role 角色
        @return 对应数据
        @author user-lwl
        @Date 2026-12-14 15:48
        """
        if not index.isValid() or not self.table:
            return None
        recno = self.recno(index.row())
        if recno < 0 or recno >= self.table.record_count:
            return None
        try:
            row = self._row_values(recno)
        except Exception:
            return None
        field_index = self.field_index(index.column())
        if field_index < 0:
            return None
        field = self.table.fields[field_index]
        value = row[field_index]
        # 可空字段的 NULL 与空白字符串在界面上必须能区分：
        # NULL 显示为灰色斜体 NULL 文本，空白仍显示为空白
        is_null = value is None and field.nullable

        if role == Qt.DisplayRole:
            if is_null:
                return "NULL"
            return format_value(field, value)
        if role == Qt.EditRole:
            if value is None:
                return ""
            if isinstance(value, bool):
                return "是" if value else "否"
            if isinstance(value, (datetime.date, datetime.datetime)):
                return format_value(field, value)
            if isinstance(value, bytes):
                return ""
            return str(value)
        if role == Qt.TextAlignmentRole:
            if is_null:
                return int(Qt.AlignCenter)
            if field.type in {"N", "F", "I", "B", "Y", "O", "+"}:
                return int(Qt.AlignRight | Qt.AlignVCenter)
            if field.type in {"D", "T", "L"}:
                return int(Qt.AlignCenter)
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        if role == Qt.ForegroundRole:
            if self.table.is_deleted(recno):
                return QBrush(QColor(COLORS["deleted"]))
            if is_null:
                return QBrush(QColor(COLORS["text_weak"]))
            return None
        if role == Qt.FontRole:
            if self.table.is_deleted(recno):
                font = QFont()
                font.setStrikeOut(True)
                return font
            if is_null:
                font = QFont()
                font.setItalic(True)
                return font
            return None
        if role == Qt.ToolTipRole:
            if is_null:
                return "NULL：该字段为空值，区别于空白字符串"
            if field.type in {"M", "G"} and value:
                text = value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
                return text[:1000]
            text = format_value(field, value)
            return text if len(text) > 20 else None
        if role == RECNO_ROLE:
            return recno
        return None

    def setData(self, index: QModelIndex, value, role=Qt.EditRole) -> bool:  # noqa: N802
        """
        编辑单元格并立即写入 DBF。

        @param index 单元格索引
        @param value 新值（文本）
        @param role 角色
        @return 是否成功
        @author user-lwl
        @Date 2026-12-14 15:50
        """
        if not index.isValid() or not self.table or role != Qt.EditRole:
            return False
        recno = self.recno(index.row())
        field_index = self.field_index(index.column())
        if field_index < 0:
            return False
        field = self.table.fields[field_index]
        try:
            parsed = parse_value(field, str(value))
            self.table.update_cell(recno, field_index, parsed)
        except Exception as exc:
            self.last_error = str(exc)
            self.edit_failed.emit(str(exc))
            return False
        self._cache.pop(recno, None)
        self.dataChanged.emit(index, index, [Qt.DisplayRole, Qt.EditRole])
        return True

    def headerData(self, section: int, orientation, role=Qt.DisplayRole):  # noqa: N802
        """
        表头：横向为字段名，纵向为记录号（已删除加 *）。

        @param section 行号或列号
        @param orientation 方向
        @param role 角色
        @return 表头数据
        @author user-lwl
        @Date 2026-12-14 15:52
        """
        if not self.table:
            return None
        if orientation == Qt.Horizontal:
            field_index = self.field_index(section)
            if field_index < 0:
                return None
            if role == Qt.DisplayRole:
                return self.table.fields[field_index].name
            if role == Qt.ToolTipRole:
                field = self.table.fields[field_index]
                return f"{field.name}（{field.type_name}，长度 {field.length}" \
                       f"{'，小数 ' + str(field.decimals) if field.decimals else ''}）"
            return None
        recno = self.recno(section)
        if role == Qt.DisplayRole:
            if recno < 0:
                return ""
            return f"{recno + 1}{'*' if self.table.is_deleted(recno) else ''}"
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ToolTipRole:
            return f"记录号 {recno + 1}"
        return None

    def flags(self, index: QModelIndex):
        """
        单元格是否可编辑。

        @param index 索引
        @return 标志位
        @author user-lwl
        @Date 2026-12-14 15:54
        """
        if not index.isValid() or not self.table:
            return Qt.NoItemFlags
        field_index = self.field_index(index.column())
        if field_index < 0:
            return Qt.NoItemFlags
        field = self.table.fields[field_index]
        base = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        # 备注/通用字段内容较长，改用弹窗编辑；系统字段不允许编辑
        if field.type in {"0", "Q", "G", "M"} or not self.table.writable:
            return base
        return base | Qt.ItemIsEditable

    # -------------------------------------------------- 行操作
    def refresh(self) -> None:
        """
        重新加载全部数据。

        @author user-lwl
        @Date 2026-12-14 15:56
        """
        self.beginResetModel()
        self._cache.clear()
        self.endResetModel()

    def refresh_row(self, row: int) -> None:
        """
        刷新指定行（用于恢复删除等操作后重绘）。

        @param row 视图行号
        @author user-lwl
        @Date 2026-12-14 15:57
        """
        if not self.table:
            return
        recno = self.recno(row)
        self._cache.pop(recno, None)
        if self.rowCount() > 0:
            left = self.index(row, 0)
            right = self.index(row, self.columnCount() - 1)
            self.dataChanged.emit(left, right)
            self.headerDataChanged.emit(Qt.Vertical, row, row)

    def append_row(self) -> int:
        """
        追加一条空记录。

        @return 新记录号
        @author user-lwl
        @Date 2026-12-14 15:58
        """
        if not self.table:
            return -1
        row = self.table.record_count
        self.beginInsertRows(QModelIndex(), row, row)
        recno = self.table.append_record(None)
        self.endInsertRows()
        return recno

    def set_deleted(self, rows: list[int], deleted: bool) -> int:
        """
        批量设置/取消删除标记。

        @param rows 视图行号列表
        @param deleted True 删除，False 恢复
        @return 实际处理数量
        @author user-lwl
        @Date 2026-12-14 16:00
        """
        if not self.table:
            return 0
        count = 0
        for row in rows:
            recno = self.recno(row)
            if recno < 0:
                continue
            self.table.delete_record(recno, deleted)
            self.refresh_row(row)
            count += 1
        return count

    def deleted_selected_count(self, rows: list[int]) -> int:
        """
        统计选中行中已删除的数量。

        @param rows 视图行号列表
        @return 已删除数量
        @author user-lwl
        @Date 2026-12-14 16:02
        """
        if not self.table:
            return 0
        return sum(1 for row in rows if self.table.is_deleted(self.recno(row)))

    def current_row_values(self, row: int) -> list:
        """
        获取某行的值。

        @param row 视图行号
        @return 值列表
        @author user-lwl
        @Date 2026-12-14 16:03
        """
        recno = self.recno(row)
        if not self.table or recno < 0:
            return []
        return self._visible_row(self._row_values(recno))

    def _visible_row(self, row: list) -> list:
        """
        去掉空值位图等系统字段，返回与视图列一致的单元格值。

        @param row 完整字段值列表
        @return 仅含展示字段的值列表
        @author user-lwl
        @Date 2026-12-14 21:28
        """
        if not self.table:
            return list(row)
        return [row[i] for i in self.table.data_field_indexes if i < len(row)]

    def all_rows(self) -> list[list]:
        """
        导出用：返回整张表的全部行数据。

        @return 二维值列表（已剔除系统字段）
        @author user-lwl
        @Date 2026-12-14 16:04
        """
        if not self.table:
            return []
        rows = self.table.read_records(0, self.table.record_count)
        return [self._visible_row(row) for row in rows]
