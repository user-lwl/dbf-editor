# -*- coding: utf-8 -*-
"""
界面主题：按屏幕分辨率/缩放比例自适应尺寸，并生成整体样式表与图标。

要点：
  * UI 尺寸不再写死，统一由 UI_SCALE 推导（小屏/高缩放下更紧凑，大屏不放大过度）；
  * 数值框上下箭头与复选框均由 QProxyStyle 矢量绘制，避免高 DPI 下被裁剪；
  * 全部控件样式集中在此文件，业务代码不散落样式字符串。

@author user-lwl
@Date 2026-12-14 20:30
"""

from __future__ import annotations

import re

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt5.QtWidgets import QProxyStyle, QStyle

# 主题配色
COLORS = {
    "primary": "#2E6BE6",
    "primary_dark": "#2557C0",
    "primary_light": "#EAF1FF",
    "bg": "#F5F7FB",
    "panel": "#FFFFFF",
    "border": "#E2E7F0",
    "text": "#1F2D3D",
    "text_weak": "#7A8699",
    "danger": "#D9534F",
    "warning": "#E8A33D",
    "success": "#2FA36B",
    "deleted": "#A6AEBB",
    "row_alt": "#FAFBFE",
    "selection": "#E6EFFF",
}

# 全局界面缩放系数（1.0 表示按 1440x900 及以上屏幕设计）
UI_SCALE = 1.0

# 自绘样式的全局引用：交给 QApplication 后仍需保留，避免 Python 对象被回收
_APP_STYLE: "DbfEditorStyle | None" = None

# 设计基准分辨率（逻辑像素）
DESIGN_WIDTH = 1440
DESIGN_HEIGHT = 900
# 缩放上下限：太小会难以点击，太大则失去紧凑感
SCALE_MIN = 0.72
SCALE_MAX = 1.0


def compute_ui_scale(available_width: int, available_height: int,
                     device_ratio: float = 1.0) -> float:
    """
    根据屏幕可用区域与缩放比例计算界面缩放系数。

    逻辑分辨率已经包含了 Windows 的缩放百分比（例如 1920x1080 @150% 时
    可用逻辑区域约为 1280x720），因此以可用区域为准可同时适配分辨率与缩放。

    @param available_width 屏幕可用宽度（逻辑像素）
    @param available_height 屏幕可用高度（逻辑像素）
    @param device_ratio 设备像素比（高 DPI 下大于 1）
    @return 界面缩放系数，范围 [0.72, 1.0]
    @author user-lwl
    @Date 2026-12-14 20:32
    """
    if available_width <= 0 or available_height <= 0:
        return 1.0
    by_size = min(available_width / DESIGN_WIDTH, available_height / DESIGN_HEIGHT)
    # DPI 缩放越高，界面元素物理尺寸越大，这里按缩放百分比再收紧一级
    if device_ratio >= 2.0:
        dpi_factor = 0.82
    elif device_ratio >= 1.5:
        dpi_factor = 0.90
    elif device_ratio >= 1.25:
        dpi_factor = 0.96
    else:
        dpi_factor = 1.0
    return max(SCALE_MIN, min(SCALE_MAX, min(by_size, dpi_factor)))


def ui_scale() -> float:
    """
    获取当前界面缩放系数。

    @return 缩放系数
    @author user-lwl
    @Date 2026-12-14 20:34
    """
    return UI_SCALE


def scaled(value: float, minimum: int = 1) -> int:
    """
    把设计尺寸按当前缩放系数换算为实际像素。

    @param value 设计尺寸
    @param minimum 最小像素值
    @return 实际像素
    @author user-lwl
    @Date 2026-12-14 20:35
    """
    return max(minimum, int(round(value * UI_SCALE)))


# ---------------------------------------------------------------- 自绘样式


class DbfEditorStyle(QProxyStyle):
    """
    程序主题样式（基于 Fusion），用矢量绘制数值框上下箭头。

    样式表里的图片在高 DPI 下会被按物理像素裁剪，只剩残缺的一角；
    这里直接用三角形绘制，任意缩放/DPI 下都完整清晰。

    @author user-lwl
    @Date 2026-12-14 23:12
    """

    def __init__(self) -> None:
        """
        以 Fusion 为基础样式。

        @author user-lwl
        @Date 2026-12-14 23:12
        """
        super().__init__("Fusion")

    def drawPrimitive(self, element, option, painter, widget=None) -> None:  # noqa: N802
        """
        自绘数值框的上下箭头，其余元素交给基础样式。

        @param element 绘制元素
        @param option 样式选项（含目标矩形与状态）
        @param painter 画笔
        @param widget 目标控件
        @author user-lwl
        @Date 2026-12-14 23:14
        """
        if element in (QStyle.PE_IndicatorSpinUp, QStyle.PE_IndicatorSpinDown):
            self._draw_spin_arrow(element == QStyle.PE_IndicatorSpinUp,
                                  option, painter)
            return
        if element == QStyle.PE_IndicatorCheckBox:
            self._draw_checkbox(option, painter)
            return
        super().drawPrimitive(element, option, painter, widget)

    def _draw_checkbox(self, option, painter) -> None:
        """
        矢量绘制复选框，保证禁用状态下依然清晰可见且适配高 DPI。

        @param option 样式选项（含目标矩形与状态）
        @param painter 画笔
        @author user-lwl
        @Date 2026-12-15 14:20
        """
        rect = QRectF(option.rect)
        if rect.width() < 6 or rect.height() < 6:
            return
        side = min(rect.width(), rect.height())
        box = QRectF(0, 0, side * 0.72, side * 0.72)
        box.moveCenter(rect.center())
        enabled = bool(option.state & QStyle.State_Enabled)
        checked = bool(option.state & QStyle.State_On)
        partial = bool(option.state & QStyle.State_NoChange)

        if checked:
            fill = QColor("#2E6BE6") if enabled else QColor("#A9BEE8")
            border = fill
        else:
            fill = QColor("#FFFFFF") if enabled else QColor("#F2F5FA")
            border = QColor("#97A5BA") if enabled else QColor("#BFC8D6")

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(fill)
        radius = max(2.0, side * 0.14)
        painter.drawRoundedRect(box, radius, radius)

        mark_color = QColor("#FFFFFF") if enabled else QColor("#F7FAFF")
        pen = QPen(mark_color, max(1.5, side * 0.10))
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        if partial:
            painter.drawLine(
                QPointF(box.left() + box.width() * 0.25, box.center().y()),
                QPointF(box.right() - box.width() * 0.25, box.center().y()))
        elif checked:
            points = [
                QPointF(box.left() + box.width() * 0.22, box.center().y()),
                QPointF(box.left() + box.width() * 0.42, box.bottom() - box.height() * 0.26),
                QPointF(box.right() - box.width() * 0.20, box.top() + box.height() * 0.28),
            ]
            painter.drawPolyline(QPolygonF(points))
        painter.restore()

    def _draw_spin_arrow(self, up: bool, option, painter) -> None:
        """
        在按钮区域内居中绘制实心三角形箭头。

        @param up True 向上，False 向下
        @param option 样式选项
        @param painter 画笔
        @author user-lwl
        @Date 2026-12-14 23:16
        """
        rect = QRectF(option.rect)
        if rect.width() < 5 or rect.height() < 5:
            return
        width = max(4.5, rect.width() * 0.68)
        height = max(3.0, rect.height() * 0.40)
        cx = rect.center().x()
        cy = rect.center().y()
        if up:
            points = [
                QPointF(cx, cy - height / 2),
                QPointF(cx - width / 2, cy + height / 2),
                QPointF(cx + width / 2, cy + height / 2),
            ]
        else:
            points = [
                QPointF(cx, cy + height / 2),
                QPointF(cx - width / 2, cy - height / 2),
                QPointF(cx + width / 2, cy - height / 2),
            ]
        enabled = bool(option.state & QStyle.State_Enabled)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#5A6779") if enabled else QColor("#B4BCC9"))
        painter.drawPolygon(QPolygonF(points))
        painter.restore()


# 样式表模板：%n% 表示按 UI_SCALE 缩放后的像素值，@FONT@ 等为字号占位符
_QSS_TEMPLATE = """
* {
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI";
    font-size: @FONT@pt;
    outline: none;
}
QWidget {
    color: #1F2D3D;
    background-color: #F5F7FB;
}
QMainWindow, QDialog {
    background-color: #F5F7FB;
}
/* 全局 QWidget 背景只用于容器；标签与选择控件保持透明，避免出现灰色底块 */
QLabel, QCheckBox, QRadioButton {
    background: transparent;
}
QWidget[role="toolbar-spacer"] {
    background: transparent;
}
QMenuBar {
    background: #FFFFFF;
    border-bottom: 1px solid #E2E7F0;
    padding: %2%px %4%px;
}
QMenuBar::item {
    padding: %4%px %8%px;
    border-radius: %5%px;
    background: transparent;
}
QMenuBar::item:selected {
    background: #EAF1FF;
    color: #2E6BE6;
}
QMenu {
    background: #FFFFFF;
    border: 1px solid #E2E7F0;
    border-radius: %7%px;
    padding: %4%px;
}
QMenu::item {
    padding: %5%px %20%px %5%px %9%px;
    border-radius: %4%px;
}
QMenu::item:selected {
    background: #EAF1FF;
    color: #2E6BE6;
}
QMenu::separator {
    height: 1px;
    background: #EEF1F7;
    margin: %4%px %6%px;
}
QToolBar {
    background: #FFFFFF;
    border: none;
    border-bottom: 1px solid #E2E7F0;
    padding: %4%px %8%px;
    spacing: %4%px;
}
QToolBar::separator {
    width: 1px;
    background: #EAEDF5;
    margin: %3%px %5%px;
}
QToolBar QToolButton {
    padding: %3%px %6%px;
    border-radius: %5%px;
    background: transparent;
}
QToolBar QToolButton:hover {
    background: #F2F6FF;
}
QToolBar QToolButton:pressed {
    background: #E6EFFF;
}
QPushButton {
    background: #FFFFFF;
    border: 1px solid #DCE3EF;
    border-radius: %5%px;
    padding: %3%px %10%px;
    min-height: %16%px;
}
QPushButton:hover {
    border-color: #B9C9E8;
    background: #F7FAFF;
}
QPushButton:pressed {
    background: #EDF3FF;
}
QPushButton:disabled {
    color: #B4BCC9;
    background: #F7F8FA;
    border-color: #E9ECF3;
}
QPushButton[accent="true"] {
    background: #2E6BE6;
    color: #FFFFFF;
    border: 1px solid #2E6BE6;
    font-weight: 600;
}
QPushButton[accent="true"]:hover {
    background: #2557C0;
    border-color: #2557C0;
}
QPushButton[accent="true"]:pressed {
    background: #1F4AA6;
}
QPushButton[danger="true"] {
    color: #D9534F;
    border-color: #F0C9C7;
    background: #FFF7F7;
}
QPushButton[danger="true"]:hover {
    background: #FDECEA;
}
QPushButton[flat="true"] {
    background: transparent;
    border: none;
    color: #2E6BE6;
    padding: %1%px %6%px;
    min-height: %14%px;
}
QPushButton[flat="true"]:hover {
    color: #1F4AA6;
    background: #F2F6FF;
}
QPushButton[flat="true"]:pressed {
    background: #E6EFFF;
}
QPushButton[flat="true"]:disabled {
    color: #B4BCC9;
    background: transparent;
}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QTextEdit {
    background: #FFFFFF;
    border: 1px solid #DCE3EF;
    border-radius: %5%px;
    padding: %2%px %6%px;
    min-height: %16%px;
    selection-background-color: #CFE0FF;
    selection-color: #1F2D3D;
}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus {
    border-color: #2E6BE6;
}
QLineEdit:disabled {
    background: #F4F6FA;
    color: #9AA5B5;
}
QPlainTextEdit#sqlEditor {
    font-family: "Cascadia Mono", "Consolas", "Courier New", "Microsoft YaHei UI";
    font-size: @MONO_FONT@pt;
    padding: %4%px %6%px;
}
QListView#sqlCompleter {
    background: #FFFFFF;
    border: 1px solid #DCE3EF;
    border-radius: %5%px;
    padding: %2%px;
    outline: none;
    selection-background-color: #EAF1FF;
    selection-color: #2E6BE6;
}
QComboBox {
    padding: %4%px %18%px %4%px %9%px;
}
QComboBox QAbstractItemView {
    background: #FFFFFF;
    border: 1px solid #DFE5F0;
    border-radius: %6%px;
    padding: %3%px;
    outline: none;
}
QComboBox QAbstractItemView::item {
    min-height: %24%px;
    padding-left: %9%px;
    padding-right: %9%px;
    border: none;
    border-radius: %4%px;
    color: #1F2D3D;
}
QComboBox QAbstractItemView::item:selected {
    background: #EAF1FF;
    color: #2E6BE6;
}
QComboBox QAbstractItemView::item:hover {
    background: #F2F6FF;
}
QSpinBox {
    padding-right: %15%px;
    min-width: %42%px;
}
QTableView, QTreeWidget, QListWidget, QTableWidget {
    background: #FFFFFF;
    border: 1px solid #E2E7F0;
    border-radius: %7%px;
    gridline-color: #F0F3F9;
    selection-background-color: #E6EFFF;
    selection-color: #1F2D3D;
    alternate-background-color: #FAFBFE;
}
QTableView::item, QTableWidget::item {
    padding: %1%px %5%px;
    border: none;
}
QTableView::item:selected, QTableWidget::item:selected {
    background: #E6EFFF;
    color: #1F2D3D;
}
QHeaderView::section {
    background: #F7F9FD;
    color: #5A6779;
    border: none;
    border-right: 1px solid #EEF1F7;
    border-bottom: 1px solid #E2E7F0;
    padding: %4%px %6%px;
    font-weight: 600;
}
QHeaderView::section:hover {
    background: #EFF4FE;
}
QTableCornerButton::section {
    background: #F7F9FD;
    border: none;
    border-right: 1px solid #EEF1F7;
    border-bottom: 1px solid #E2E7F0;
}
QTabWidget::pane {
    border: 1px solid #E2E7F0;
    border-radius: %7%px;
    background: #FFFFFF;
    top: -1px;
}
QTabBar::tab {
    background: transparent;
    color: #6B7789;
    padding: %5%px %13%px;
    margin-right: %3%px;
    border: 1px solid transparent;
    border-top-left-radius: %6%px;
    border-top-right-radius: %6%px;
}
QTabBar::tab:hover {
    color: #2E6BE6;
    background: #F2F6FF;
}
QTabBar::tab:selected {
    background: #FFFFFF;
    color: #2E6BE6;
    border: 1px solid #E2E7F0;
    border-bottom-color: #FFFFFF;
    font-weight: 600;
}
QTreeWidget {
    padding: %3%px;
}
QTreeWidget::item {
    padding: %4%px %3%px;
    border-radius: %4%px;
}
QTreeWidget::item:selected {
    background: #EAF1FF;
    color: #2E6BE6;
}
QTreeWidget::item:hover {
    background: #F3F7FF;
}
QSplitter::handle {
    background: #EDF0F6;
}
QSplitter::handle:horizontal {
    width: 1px;
}
QSplitter::handle:vertical {
    height: 1px;
}
QStatusBar {
    background: #FFFFFF;
    border-top: 1px solid #E2E7F0;
    color: #6B7789;
}
QStatusBar QLabel {
    color: #6B7789;
    padding: %1%px %5%px;
}
QGroupBox {
    border: 1px solid #E2E7F0;
    border-radius: %7%px;
    margin-top: %10%px;
    padding-top: %6%px;
    background: #FFFFFF;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: %9%px;
    padding: 0 %3%px;
    color: #5A6779;
}
QCheckBox {
    spacing: %5%px;
}
QScrollBar:vertical {
    background: transparent;
    width: %9%px;
    margin: %2%px;
}
QScrollBar::handle:vertical {
    background: #D4DBE8;
    border-radius: %4%px;
    min-height: %24%px;
}
QScrollBar::handle:vertical:hover {
    background: #B8C4D8;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar:horizontal {
    background: transparent;
    height: %9%px;
    margin: %2%px;
}
QScrollBar::handle:horizontal {
    background: #D4DBE8;
    border-radius: %4%px;
    min-width: %24%px;
}
QScrollBar::handle:horizontal:hover {
    background: #B8C4D8;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}
QToolTip {
    background: #2B3648;
    color: #FFFFFF;
    border: none;
    border-radius: %4%px;
    padding: %4%px %6%px;
}
QLabel[role="title"] {
    font-size: @TITLE_FONT@pt;
    font-weight: 600;
    color: #1F2D3D;
}
QLabel[role="subtitle"] {
    color: #7A8699;
    font-size: @SMALL_FONT@pt;
}
QLabel[role="hint"] {
    color: #7A8699;
    font-size: @SMALL_FONT@pt;
}
QLabel[role="sql-message"] {
    color: #7A8699;
    background: #FFFFFF;
    border: 1px solid #E2E7F0;
    border-radius: %7%px;
    padding: %14%px;
}
QLabel[role="sql-message"][tone="error"] {
    color: #D9534F;
    background: #FDF3F2;
    border: 1px solid #F3C9C6;
}
QLabel[role="sql-message"][tone="success"] {
    color: #2FA36B;
    background: #F4FBF7;
    border: 1px solid #CBE8D9;
}
QLabel[role="badge"] {
    color: #2E6BE6;
    background: #EAF1FF;
    border-radius: %8%px;
    padding: %1%px %8%px;
    font-size: @BADGE_FONT@pt;
}
QFrame[role="card"] {
    background: #FFFFFF;
    border: 1px solid #E2E7F0;
    border-radius: %7%px;
}
QFrame[role="toolbar"] {
    background: transparent;
    border: none;
}
"""


def build_qss(scale: float) -> str:
    """
    按缩放系数生成完整样式表。

    @param scale 界面缩放系数
    @return 样式表文本
    @author user-lwl
    @Date 2026-12-14 20:42
    """
    base_font = max(7.5, min(10.0, 9.5 * scale))
    text = _QSS_TEMPLATE
    text = text.replace("@FONT@", f"{base_font:.1f}")
    text = text.replace("@TITLE_FONT@", f"{base_font + 2.5:.1f}")
    text = text.replace("@SMALL_FONT@", f"{max(7.0, base_font - 0.8):.1f}")
    text = text.replace("@BADGE_FONT@", f"{max(7.0, base_font - 1.0):.1f}")
    # SQL 编辑器使用等宽字体，字号略小于正文，保证小屏下一行能显示更多字符
    text = text.replace("@MONO_FONT@", f"{max(7.5, base_font - 0.5):.1f}")

    def _sub(match: re.Match) -> str:
        return str(max(1, int(round(int(match.group(1)) * scale))))

    return re.sub(r"%(\d+)%", _sub, text)


def apply_theme(app) -> None:
    """
    计算界面缩放并应用主题样式。

    @param app QApplication 实例
    @author user-lwl
    @Date 2026-12-14 20:44
    """
    global UI_SCALE, _APP_STYLE
    screen = app.primaryScreen()
    if screen:
        available = screen.availableGeometry()
        UI_SCALE = compute_ui_scale(available.width(), available.height(),
                                    float(screen.devicePixelRatio() or 1.0))
    else:
        UI_SCALE = 1.0

    # 使用自绘样式：数值框箭头用矢量三角形，复选框勾选使用系统原生绘制
    if not isinstance(app.style(), DbfEditorStyle):
        _APP_STYLE = DbfEditorStyle()
        app.setStyle(_APP_STYLE)
    # 字号按缩放比例换算为点数，保证高 DPI 小屏下不臃肿
    point_size = max(7.5, min(10.0, 9.0 * UI_SCALE))
    font = QFont("Microsoft YaHei UI", int(point_size)) if point_size >= 8 \
        else QFont("Microsoft YaHei UI", 8)
    font.setPointSizeF(point_size)
    font.setStyleStrategy(QFont.PreferAntialias)
    app.setFont(font)
    app.setStyleSheet(build_qss(UI_SCALE))


def make_app_icon(size: int = 256) -> QIcon:
    """
    生成程序图标（深蓝渐变圆角底 + 白色数据表图形）。

    @param size 图标边长
    @return QIcon 对象
    @author user-lwl
    @Date 2026-12-14 20:46
    """
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)

    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor("#4B87F0"))
    gradient.setColorAt(1.0, QColor("#1F4AA6"))
    background = QPainterPath()
    radius = size * 0.22
    background.addRoundedRect(QRectF(2, 2, size - 4, size - 4), radius, radius)
    painter.fillPath(background, gradient)

    margin = size * 0.22
    table_rect = QRectF(margin, margin, size - margin * 2, size - margin * 2)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(255, 255, 255, 235))
    painter.drawRoundedRect(table_rect, size * 0.05, size * 0.05)

    header_rect = QRectF(table_rect.left(), table_rect.top(), table_rect.width(),
                         table_rect.height() * 0.26)
    header_path = QPainterPath()
    header_path.addRoundedRect(header_rect, size * 0.05, size * 0.05)
    painter.fillPath(header_path, QColor("#2E6BE6"))

    pen = QPen(QColor("#C9D8F5"))
    pen.setWidthF(max(1.0, size * 0.012))
    painter.setPen(pen)
    rows = 4
    for i in range(1, rows):
        y = table_rect.top() + table_rect.height() * (0.26 + (1 - 0.26) * i / rows)
        painter.drawLine(QPointF(table_rect.left() + size * 0.03, y),
                         QPointF(table_rect.right() - size * 0.03, y))
    for i in range(1, 3):
        x = table_rect.left() + table_rect.width() * i / 3
        painter.drawLine(QPointF(x, table_rect.top() + table_rect.height() * 0.30),
                         QPointF(x, table_rect.bottom() - size * 0.02))
    painter.end()
    return QIcon(pixmap)


def mono_font(size: int = 10) -> QFont:
    """
    获取等宽字体（SQL 编辑器使用）。

    @param size 字号
    @return 字体对象
    @author user-lwl
    @Date 2026-12-14 20:48
    """
    candidates = ["Cascadia Mono", "Consolas", "JetBrains Mono", "Courier New"]
    available = set(QFontDatabase().families())
    for name in candidates:
        if name in available:
            font = QFont(name, size)
            font.setStyleHint(QFont.Monospace)
            return font
    font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    font.setPointSize(size)
    return font
