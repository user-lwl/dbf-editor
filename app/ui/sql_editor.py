# -*- coding: utf-8 -*-
"""
SQL 编辑器：语法高亮 + 关键字/表名/字段名自动补全。

交互与 Navicat 一致：
  * 输入字母或中文表名即弹出候选列表，回车/Tab 采纳，上下键切换，Esc 关闭；
  * 关键字、函数、字符串、数字、注释使用不同颜色，等宽字体保证空格清晰；
  * 候选来源为已装载到内存库的表及其字段，打开文件或执行 SQL 后自动刷新。

@author user-lwl
@Date 2026-12-14 21:34
"""

from __future__ import annotations

import re

from PyQt5.QtCore import QRegularExpression, QStringListModel, Qt
from PyQt5.QtGui import (
    QColor,
    QFont,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
)
from PyQt5.QtWidgets import QCompleter, QPlainTextEdit

from .style import mono_font, scaled

# SQL 关键字（高亮与补全共用，补全时统一输出大写）
SQL_KEYWORDS: list[str] = [
    "SELECT", "FROM", "WHERE", "AND", "OR", "NOT", "IN", "LIKE", "BETWEEN",
    "IS", "NULL", "ORDER", "BY", "GROUP", "HAVING", "LIMIT", "OFFSET",
    "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "FULL", "CROSS", "ON", "USING",
    "AS", "DISTINCT", "UNION", "ALL", "EXCEPT", "INTERSECT", "EXISTS",
    "INSERT", "INTO", "VALUES", "UPDATE", "SET", "DELETE", "REPLACE",
    "CREATE", "TABLE", "INDEX", "VIEW", "DROP", "ALTER", "ADD", "COLUMN",
    "RENAME", "TO", "PRIMARY", "KEY", "FOREIGN", "REFERENCES", "DEFAULT",
    "UNIQUE", "CHECK", "CONSTRAINT", "AUTOINCREMENT", "TEMP", "TEMPORARY",
    "CASE", "WHEN", "THEN", "ELSE", "END", "ASC", "DESC", "NULLS", "FIRST",
    "LAST", "TRUE", "FALSE", "GLOB", "REGEXP", "COLLATE", "ESCAPE",
    "ISNULL", "NOTNULL", "WITH", "RECURSIVE", "CAST", "EXPLAIN", "QUERY",
    "PLAN", "PRAGMA", "ATTACH", "DATABASE", "DETACH", "BEGIN", "COMMIT",
    "ROLLBACK", "TRANSACTION", "VACUUM", "ANALYZE",
]

# 常用 SQL 函数（补全时保持原样）
SQL_FUNCTIONS: list[str] = [
    "COUNT", "SUM", "AVG", "MIN", "MAX", "TOTAL", "ROUND", "ABS", "RANDOM",
    "COALESCE", "IFNULL", "NULLIF", "LENGTH", "LOWER", "UPPER", "TRIM",
    "LTRIM", "RTRIM", "SUBSTR", "REPLACE", "INSTR", "PRINTF", "HEX",
    "TYPEOF", "GROUP_CONCAT", "DATE", "TIME", "DATETIME", "JULIANDAY",
    "STRFTIME", "LAST_INSERT_ROWID", "CHANGES",
]

# 光标前的单词（字母、数字、下划线、中文表名等）
_WORD_PATTERN = re.compile(r"\w+$")
# 可直接插入的标识符（无需加双引号）
_PLAIN_IDENTIFIER = re.compile(r"[^\W\d]\w*$", re.UNICODE)


class SqlHighlighter(QSyntaxHighlighter):
    """
    SQL 语法高亮器。

    颜色约定：关键字蓝色加粗、函数紫色、字符串绿色、数字橙色、
    双引号标识符青色、注释灰色斜体。

    @author user-lwl
    @Date 2026-12-14 21:36
    """

    def __init__(self, document) -> None:
        """
        初始化高亮规则。

        @param document 关联的文本对象
        @author user-lwl
        @Date 2026-12-14 21:36
        """
        super().__init__(document)
        self._rules: list[tuple[QRegularExpression, QTextCharFormat]] = []

        keyword_format = QTextCharFormat()
        keyword_format.setForeground(QColor("#1F4AA6"))
        keyword_format.setFontWeight(QFont.Bold)
        keywords = "|".join(SQL_KEYWORDS)
        self._rules.append((
            QRegularExpression(rf"\b({keywords})\b",
                               QRegularExpression.CaseInsensitiveOption),
            keyword_format,
        ))

        function_format = QTextCharFormat()
        function_format.setForeground(QColor("#7C3AED"))
        functions = "|".join(SQL_FUNCTIONS)
        self._rules.append((
            QRegularExpression(rf"\b({functions})\b(?=\s*\()",
                               QRegularExpression.CaseInsensitiveOption),
            function_format,
        ))

        number_format = QTextCharFormat()
        number_format.setForeground(QColor("#C05621"))
        self._rules.append((QRegularExpression(r"\b\d+(\.\d+)?\b"), number_format))

        string_format = QTextCharFormat()
        string_format.setForeground(QColor("#2F855A"))
        self._rules.append((QRegularExpression(r"'([^']|'')*'"), string_format))

        identifier_format = QTextCharFormat()
        identifier_format.setForeground(QColor("#0F766E"))
        self._rules.append((QRegularExpression(r'"[^"]*"'), identifier_format))

        self._comment_format = QTextCharFormat()
        self._comment_format.setForeground(QColor("#8A94A6"))
        self._comment_format.setFontItalic(True)
        # 单行注释放在最后，避免被关键字规则覆盖
        self._rules.append((QRegularExpression(r"--[^\n]*"), self._comment_format))

    def highlightBlock(self, text: str) -> None:  # noqa: N802
        """
        对单行文本应用高亮规则。

        @param text 行文本
        @author user-lwl
        @Date 2026-12-14 21:38
        """
        for pattern, char_format in self._rules:
            iterator = pattern.globalMatch(text)
            while iterator.hasNext():
                match = iterator.next()
                self.setFormat(match.capturedStart(), match.capturedLength(),
                               char_format)
        self._highlight_block_comment(text)

    def _highlight_block_comment(self, text: str) -> None:
        """
        处理跨行的 /* ... */ 块注释。

        @param text 行文本
        @author user-lwl
        @Date 2026-12-14 21:40
        """
        self.setCurrentBlockState(0)
        start = 0 if self.previousBlockState() == 1 else text.find("/*")
        while start >= 0:
            end = text.find("*/", start + 2)
            if end < 0:
                self.setCurrentBlockState(1)
                length = len(text) - start
            else:
                length = end - start + 2
            self.setFormat(start, length, self._comment_format)
            start = text.find("/*", start + length)


class SqlEditor(QPlainTextEdit):
    """
    带语法高亮与自动补全的 SQL 编辑器。

    @author user-lwl
    @Date 2026-12-14 21:42
    """

    def __init__(self, parent=None) -> None:
        """
        初始化编辑器与补全器。

        @param parent 父对象
        @author user-lwl
        @Date 2026-12-14 21:42
        """
        super().__init__(parent)
        # objectName 供样式表精确指定等宽字体，避免被全局中文字体覆盖
        self.setObjectName("sqlEditor")
        self.setFont(mono_font(10))

        self.highlighter = SqlHighlighter(self.document())
        self.candidates: list[str] = []

        self.completer = QCompleter(self)
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.setCompletionMode(QCompleter.PopupCompletion)
        self.completer.setMaxVisibleItems(12)
        # 必须绑定控件，否则 complete() 计算弹出位置时会崩溃
        self.completer.setWidget(self)
        self._model = QStringListModel([], self.completer)
        self.completer.setModel(self._model)
        self.completer.activated[str].connect(self._insert_completion)
        self.completer.popup().setObjectName("sqlCompleter")

        self.set_candidates(SQL_KEYWORDS + SQL_FUNCTIONS)

    # -------------------------------------------------- 候选维护
    def set_candidates(self, items: list[str]) -> None:
        """
        设置补全候选列表。

        @param items 候选文本列表（已去重）
        @author user-lwl
        @Date 2026-12-14 21:44
        """
        self.candidates = list(items)
        self._model.setStringList(self.candidates)

    def set_metadata(self, tables: dict[str, list[str]]) -> None:
        """
        根据内存库中的表结构刷新候选：关键字 + 函数 + 表名 + 字段名。

        @param tables 表名 -> 列名列表
        @author user-lwl
        @Date 2026-12-14 21:46
        """
        items = list(SQL_KEYWORDS) + list(SQL_FUNCTIONS)
        for table, columns in tables.items():
            if table:
                items.append(table)
            for column in columns:
                # __recno 与 _NULLFLAGS 是程序内部列，不参与联想
                if column and column not in {"__recno", "_NULLFLAGS"}:
                    items.append(column)
        seen: set[str] = set()
        unique: list[str] = []
        for item in items:
            key = item.lower()
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
        self.set_candidates(unique)

    # -------------------------------------------------- 按键与补全
    def keyPressEvent(self, event) -> None:  # noqa: N802
        """
        按键处理：弹出框可见时接管确认/关闭/翻选，其余交给默认行为后再触发补全。

        @param event 按键事件
        @author user-lwl
        @Date 2026-12-14 21:48
        """
        popup = self.completer.popup()
        if popup.isVisible():
            key = event.key()
            if key in (Qt.Key_Enter, Qt.Key_Return, Qt.Key_Tab):
                index = popup.currentIndex()
                text = str(index.data()) if index.isValid() else \
                    self.completer.currentCompletion()
                if text:
                    self._insert_completion(text)
                else:
                    popup.hide()
                event.accept()
                return
            if key == Qt.Key_Escape:
                popup.hide()
                event.accept()
                return
            if key in (Qt.Key_Up, Qt.Key_Down, Qt.Key_PageUp, Qt.Key_PageDown):
                self._move_completion(key)
                event.accept()
                return

        super().keyPressEvent(event)
        # 常规输入或退格后刷新候选；其他按键（如方向键）不打扰弹出框
        if event.text() or event.key() == Qt.Key_Backspace:
            self._show_completion()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        """
        失去焦点时收起补全弹框，避免弹框停留在界面上。

        @param event 焦点事件
        @author user-lwl
        @Date 2026-12-14 23:42
        """
        self.completer.popup().hide()
        super().focusOutEvent(event)

    def _word_before_cursor(self) -> str:
        """
        获取光标前的单词（字母/数字/下划线/中文，不允许以数字开头）。

        @return 单词文本，无有效单词时为空串
        @author user-lwl
        @Date 2026-12-14 21:50
        """
        cursor = self.textCursor()
        text = cursor.block().text()[:cursor.positionInBlock()]
        match = _WORD_PATTERN.search(text)
        if not match:
            return ""
        word = match.group(0)
        if word[0].isdigit():
            return ""
        return word

    def _show_completion(self) -> None:
        """
        根据光标前的单词显示补全弹出框。

        @author user-lwl
        @Date 2026-12-14 21:52
        """
        popup = self.completer.popup()
        word = self._word_before_cursor()
        if not word:
            popup.hide()
            return
        self.completer.setCompletionPrefix(word)
        if self.completer.completionCount() == 0:
            popup.hide()
            return
        popup.setCurrentIndex(self.completer.completionModel().index(0, 0))
        rect = self.cursorRect()
        width = popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width()
        rect.setWidth(min(max(width + scaled(20), scaled(160)), scaled(420)))
        self.completer.complete(rect)

    def _move_completion(self, key: int) -> None:
        """
        在弹出列表中上下移动或翻页。

        @param key 按键值
        @author user-lwl
        @Date 2026-12-14 21:54
        """
        popup = self.completer.popup()
        model = popup.model()
        if model is None or model.rowCount() == 0:
            return
        row = popup.currentIndex().row()
        last = model.rowCount() - 1
        if key == Qt.Key_Down:
            row = 0 if row < 0 else (row + 1) % model.rowCount()
        elif key == Qt.Key_Up:
            row = last if row < 0 else (row - 1) % model.rowCount()
        elif key == Qt.Key_PageDown:
            row = min(last, max(0, row) + 8)
        else:
            row = max(0, row - 8)
        popup.setCurrentIndex(model.index(row, 0))

    def _insert_completion(self, text: str) -> None:
        """
        用选中候选替换光标前的单词；含特殊字符的表名自动加双引号。

        @param text 候选文本
        @author user-lwl
        @Date 2026-12-14 21:56
        """
        if not text:
            return
        cursor = self.textCursor()
        word = self._word_before_cursor()
        if word:
            cursor.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, len(word))
        start = cursor.position()
        quote_before = self._char_before(start) == '"'
        if _PLAIN_IDENTIFIER.match(text):
            insert_text = text
        elif quote_before:
            insert_text = text
        else:
            insert_text = f'"{text}"'
        cursor.insertText(insert_text)
        self.setTextCursor(cursor)
        self.completer.popup().hide()

    def _char_before(self, position: int) -> str:
        """
        获取指定位置前一个字符。

        @param position 文档位置
        @return 单个字符，位于开头时返回空串
        @author user-lwl
        @Date 2026-12-14 21:58
        """
        if position <= 0:
            return ""
        cursor = QTextCursor(self.document())
        cursor.setPosition(position - 1)
        cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor)
        return cursor.selectedText()
