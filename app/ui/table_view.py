# -*- coding: utf-8 -*-
"""
表格视图：支持双击左上角按内容自适应列宽（与 VFP 一致）。

@author user-lwl
@Date 2026-12-14 23:50
"""

from __future__ import annotations

from PyQt5.QtCore import QEvent
from PyQt5.QtWidgets import QAbstractButton, QTableView

from .style import scaled


class DbfTableView(QTableView):
    """
    支持"双击左上角 → 所有列按最大内容自动规整"的表格视图。

    左上角区域实际是 QTableView 内部的"全选"按钮，因此通过事件过滤器
    接管它的双击事件，单击全选行为保持不变。

    @author user-lwl
    @Date 2026-12-14 23:50
    """

    def __init__(self, parent=None) -> None:
        """
        初始化视图并接管左上角按钮的双击事件。

        @param parent 父对象
        @author user-lwl
        @Date 2026-12-15 00:10
        """
        super().__init__(parent)
        self._corner_button = self.findChild(QAbstractButton)
        if self._corner_button is not None:
            self._corner_button.installEventFilter(self)
            self._corner_button.setToolTip("双击可按内容自动调整所有列宽")

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        """
        双击左上角（全选按钮）时按内容规整列宽。

        @param obj 事件来源
        @param event 事件对象
        @return True 表示事件已处理
        @author user-lwl
        @Date 2026-12-15 00:12
        """
        if obj is self._corner_button and event.type() == QEvent.MouseButtonDblClick:
            self.fit_columns_to_contents()
            return True
        return super().eventFilter(obj, event)

    def fit_columns_to_contents(self) -> None:
        """
        按表头与单元格内容的最大宽度规整所有列。

        宽度限制在 [72, 420] 逻辑像素之间，避免单列过窄或超长备注把表格撑爆。

        @author user-lwl
        @Date 2026-12-14 23:54
        """
        if self.model() is None:
            return
        self.resizeColumnsToContents()
        header = self.horizontalHeader()
        for column in range(header.count()):
            width = self.columnWidth(column) + scaled(12)
            self.setColumnWidth(column, max(scaled(72), min(width, scaled(420))))
