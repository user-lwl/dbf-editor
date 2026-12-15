# -*- coding: utf-8 -*-
"""
主窗口：文件浏览、数据编辑、SQL 查询、表结构设计、导出与系统集成。

@author user-lwl
@Date 2026-12-14 17:10
"""

from __future__ import annotations

import os

from PyQt5.QtCore import QSettings, QSize, Qt, QTimer
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QAction,
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QProgressDialog,
    QShortcut,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolBar,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..codepages import ENCODING_CHOICES
from ..dbf_engine import (
    DbfError,
    DbfField,
    DbfTable,
    describe_version,
)
from ..exporter import export_data
from ..sql_bridge import SqlBridge, sanitize_identifier
from .dialogs import (
    AboutDialog,
    ExportDialog,
    FieldTable,
    MemoDialog,
    NewTableDialog,
    ToolsDialog,
)
from .model import DbfTableModel, format_value
from .sql_editor import SqlEditor
from .style import make_app_icon, scaled, ui_scale
from .table_view import DbfTableView

# 侧边栏最多展示的 DBF 文件数量，避免超大目录卡顿
MAX_SIDEBAR_FILES = 5000
# SQL 结果表格最多展示行数
MAX_SQL_DISPLAY_ROWS = 5000


class MainWindow(QMainWindow):
    """
    DBF 编辑器主窗口。

    @author user-lwl
    @Date 2026-12-14 17:12
    """

    VERSION = "2.1.1"

    def __init__(self, startup_path: str | None = None) -> None:
        """
        初始化主窗口。

        @param startup_path 启动时自动打开的文件路径（由命令行/文件关联传入）
        @author user-lwl
        @Date 2026-12-14 17:12
        """
        super().__init__()
        self.settings = QSettings("LWL", "DbfEditor")
        self.table: DbfTable | None = None
        self.current_path: str = ""
        self.current_folder: str = ""
        self.sidebar_folder: str = ""
        self.sql_bridge: SqlBridge | None = None
        self.bridge_dirty = True
        self._sql_columns: list[str] = []
        self._sql_rows: list[list] = []
        self._loading = False
        # 打开文件期间为 True，防止用户重复点击触发多次加载
        self._opening = False
        # 打开文件期间显示的忙碌提示框
        self._open_progress: QProgressDialog | None = None

        self.model = DbfTableModel(self)
        self.model.edit_failed.connect(self._on_edit_failed)

        self.setWindowTitle("DBF 编辑器")
        self.setWindowIcon(make_app_icon(128))
        self.setAcceptDrops(True)
        self.setMinimumSize(scaled(860), scaled(540))
        self._apply_initial_geometry()

        self._build_menu()
        self._build_toolbar()
        self._build_central()
        self._build_statusbar()
        self._restore_state()
        self._update_actions_state()

        if startup_path:
            QTimer.singleShot(60, lambda: self.open_file(startup_path))

    # -------------------------------------------------- 界面搭建
    def _apply_initial_geometry(self) -> None:
        """
        按屏幕可用区域与缩放系数计算初始窗口大小并居中。

        小屏（如 1366x768 或 1920x1080@150%）下窗口自动收窄，
        大屏则保持设计尺寸，不盲目铺满整屏。

        @author user-lwl
        @Date 2026-12-14 17:13
        """
        screen = QApplication.primaryScreen()
        if not screen:
            self.resize(scaled(1180), scaled(780))
            return
        available = screen.availableGeometry()
        width = min(int(available.width() * 0.92), scaled(1180))
        height = min(int(available.height() * 0.92), scaled(780))
        width = max(width, scaled(860))
        height = max(height, scaled(540))
        self.resize(width, height)
        self.move(available.x() + (available.width() - width) // 2,
                  available.y() + (available.height() - height) // 2)

    def _build_menu(self) -> None:
        """
        构建全局动作。

        菜单栏已移除，这些动作主要用于保留快捷键；
        系统集成（文件关联、安装/卸载）收进工具栏的「工具」按钮。

        @author user-lwl
        @Date 2026-12-14 17:14
        """
        # 工具栏动作：只在工具栏展示
        self.act_open = QAction("打开 DBF 文件…", self)
        self.act_open.setShortcut(QKeySequence.Open)
        self.act_open.triggered.connect(self.choose_file)

        self.act_open_folder = QAction("打开文件夹…", self)
        self.act_open_folder.setShortcut("Ctrl+Shift+O")
        self.act_open_folder.triggered.connect(self.choose_folder)

        self.act_new = QAction("新建 DBF 表…", self)
        self.act_new.setShortcut("Ctrl+N")
        self.act_new.triggered.connect(self.create_new_table)

        # 数据页动作：按钮在"数据浏览"页签，动作仅用于保留快捷键
        self.act_add_row = QAction("添加记录", self)
        self.act_add_row.setShortcut("Ctrl+Shift+N")
        self.act_add_row.triggered.connect(self.add_record)

        self.act_delete_row = QAction("标记删除选中记录", self)
        self.act_delete_row.setShortcut(QKeySequence.Delete)
        self.act_delete_row.triggered.connect(lambda: self.set_selected_deleted(True))

        self.act_restore_row = QAction("恢复选中记录", self)
        self.act_restore_row.setShortcut("Shift+Delete")
        self.act_restore_row.triggered.connect(lambda: self.set_selected_deleted(False))

        self.act_pack = QAction("打包（物理删除已标记记录）", self)
        self.act_pack.triggered.connect(self.pack_records)

        # 动作挂到窗口上，保证不显示菜单时 Delete / Shift+Delete 等快捷键仍可用
        for action in (self.act_add_row, self.act_delete_row,
                       self.act_restore_row, self.act_pack):
            self.addAction(action)

        self.act_refresh = QAction("刷新数据", self)
        self.act_refresh.triggered.connect(self.refresh_data)

        self.act_export = QAction("导出数据…", self)
        self.act_export.setShortcut("Ctrl+E")
        self.act_export.triggered.connect(self.export_current)

        # 刷新/导出按钮在各页签内，动作挂到窗口上仅用于保留 Ctrl+E 等快捷键
        for action in (self.act_refresh, self.act_export):
            self.addAction(action)

    def _build_toolbar(self) -> None:
        """
        构建顶部工具栏。

        @author user-lwl
        @Date 2026-12-14 17:16
        """
        toolbar = QToolBar("主工具栏", self)
        toolbar.setIconSize(QSize(scaled(18), scaled(18)))
        toolbar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        style = self.style()
        self.act_open.setIcon(style.standardIcon(QStyle.SP_DialogOpenButton))
        self.act_open_folder.setIcon(style.standardIcon(QStyle.SP_DirOpenIcon))
        self.act_new.setIcon(style.standardIcon(QStyle.SP_FileDialogNewFolder))

        # 工具栏用短标签，避免小屏下按钮被折叠进「»」菜单
        self.act_open.setIconText("打开")
        self.act_open_folder.setIconText("文件夹")
        self.act_new.setIconText("新建表")

        # 刷新/导出/记录操作统一放在对应页签，工具栏不再重复
        toolbar.addAction(self.act_open)
        toolbar.addAction(self.act_open_folder)
        toolbar.addAction(self.act_new)

        # 「关于」以文字按钮放在工具栏最右侧
        spacer = QWidget()
        spacer.setProperty("role", "toolbar-spacer")
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        toolbar.addWidget(spacer)
        # 「工具」与「关于」并排放在工具栏最右侧
        self.tools_btn = QPushButton("工具")
        self.tools_btn.setProperty("flat", True)
        self.tools_btn.setCursor(Qt.PointingHandCursor)
        self.tools_btn.setToolTip("文件关联与安装设置")
        self.tools_btn.clicked.connect(self.show_tools)
        toolbar.addWidget(self.tools_btn)
        self.about_btn = QPushButton("关于")
        self.about_btn.setProperty("flat", True)
        self.about_btn.setCursor(Qt.PointingHandCursor)
        self.about_btn.setToolTip("关于 DBF 编辑器（作者 user-lwl）")
        self.about_btn.clicked.connect(self.show_about)
        toolbar.addWidget(self.about_btn)

    def _build_central(self) -> None:
        """
        构建中央区域（左侧文件栏 + 右侧标签页）。

        @author user-lwl
        @Date 2026-12-14 17:18
        """
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_sidebar())
        splitter.addWidget(self._build_content())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([scaled(240), scaled(940)])
        self.splitter = splitter
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(scaled(8), scaled(8), scaled(8), scaled(4))
        layout.addWidget(splitter)
        self.setCentralWidget(container)

    def _build_sidebar(self) -> QWidget:
        """
        构建左侧文件浏览栏。

        @return 侧边栏部件
        @author user-lwl
        @Date 2026-12-14 17:20
        """
        panel = QFrame()
        panel.setProperty("role", "card")
        panel.setMinimumWidth(scaled(200))
        panel.setMaximumWidth(scaled(420))
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(scaled(10), scaled(10), scaled(10), scaled(10))
        layout.setSpacing(8)

        title_row = QHBoxLayout()
        title = QLabel("DBF 文件")
        title.setStyleSheet("font-weight:600;color:#1F2D3D;")
        self.folder_badge = QLabel("未选择目录")
        self.folder_badge.setProperty("role", "badge")
        title_row.addWidget(title)
        title_row.addStretch(1)
        title_row.addWidget(self.folder_badge)
        layout.addLayout(title_row)

        search_row = QHBoxLayout()
        search_row.setSpacing(6)
        self.sidebar_search = QLineEdit()
        self.sidebar_search.setPlaceholderText("按文件名筛选…")
        self.sidebar_search.setClearButtonEnabled(True)
        self.sidebar_search.textChanged.connect(self._filter_sidebar)
        # 文件列表刷新：重新扫描目录，及时移除已被删除或移动的文件
        self.sidebar_refresh_btn = QPushButton("刷新")
        self.sidebar_refresh_btn.setProperty("flat", True)
        self.sidebar_refresh_btn.setCursor(Qt.PointingHandCursor)
        self.sidebar_refresh_btn.setFixedWidth(scaled(52))
        self.sidebar_refresh_btn.setToolTip("重新扫描当前目录，移除已删除或移动的文件")
        self.sidebar_refresh_btn.clicked.connect(self.refresh_sidebar)
        search_row.addWidget(self.sidebar_search, 1)
        search_row.addWidget(self.sidebar_refresh_btn)
        layout.addLayout(search_row)

        self.file_tree = QTreeWidget()
        self.file_tree.setHeaderHidden(True)
        self.file_tree.setRootIsDecorated(False)
        self.file_tree.setUniformRowHeights(True)
        # 单列铺满侧边栏，避免文件名被过早省略
        self.file_tree.header().setStretchLastSection(True)
        self.file_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.file_tree.itemDoubleClicked.connect(self._open_tree_item)
        layout.addWidget(self.file_tree, 1)

        self.recent_label = QLabel("最近打开")
        self.recent_label.setProperty("role", "hint")
        layout.addWidget(self.recent_label)
        self.recent_list = QListWidget()
        self.recent_list.setMaximumHeight(150)
        self.recent_list.itemDoubleClicked.connect(self._open_recent_item)
        layout.addWidget(self.recent_list)

        return panel

    def _build_content(self) -> QWidget:
        """
        构建右侧内容区（标题卡片 + 标签页）。

        @return 内容区部件
        @author user-lwl
        @Date 2026-12-14 17:22
        """
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(scaled(6), 0, 0, 0)
        layout.setSpacing(10)

        # 文件信息卡片
        header = QFrame()
        header.setProperty("role", "card")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(scaled(14), scaled(10), scaled(14), scaled(10))
        header_layout.setSpacing(scaled(10))

        icon_label = QLabel()
        icon_label.setPixmap(make_app_icon(40).pixmap(scaled(30), scaled(30)))
        header_layout.addWidget(icon_label)

        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        self.title_label = QLabel("未打开文件")
        self.title_label.setProperty("role", "title")
        self.path_label = QLabel("可从左侧选择文件，或按 Ctrl+O 打开")
        self.path_label.setProperty("role", "subtitle")
        text_box.addWidget(self.title_label)
        text_box.addWidget(self.path_label)
        header_layout.addLayout(text_box, 1)

        self.record_badge = QLabel("记录 0")
        self.record_badge.setProperty("role", "badge")
        self.deleted_badge = QLabel("已删除 0")
        self.deleted_badge.setProperty("role", "badge")
        for badge in (self.record_badge, self.deleted_badge):
            header_layout.addWidget(badge, 0, Qt.AlignVCenter)

        encoding_box = QVBoxLayout()
        encoding_box.setSpacing(2)
        encoding_caption = QLabel("文本编码")
        encoding_caption.setProperty("role", "hint")
        self.encoding_combo = QComboBox()
        self.encoding_combo.setMinimumWidth(scaled(140))
        for label, code in ENCODING_CHOICES:
            self.encoding_combo.addItem(label, code)
        self.encoding_combo.currentIndexChanged.connect(self._on_encoding_changed)
        encoding_box.addWidget(encoding_caption)
        encoding_box.addWidget(self.encoding_combo)
        header_layout.addLayout(encoding_box)

        layout.addWidget(header)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_data_tab(), "数据浏览")
        self.tabs.addTab(self._build_sql_tab(), "SQL 查询")
        self.tabs.addTab(self._build_structure_tab(), "表结构")
        # 切换标签页时收起 SQL 补全弹框，避免弹框残留在其他页面上方
        self.tabs.currentChanged.connect(
            lambda _index: self.sql_editor.completer.popup().hide())
        layout.addWidget(self.tabs, 1)
        return container

    def _build_data_tab(self) -> QWidget:
        """
        构建数据浏览标签页。

        @return 标签页部件
        @author user-lwl
        @Date 2026-12-14 17:24
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(scaled(10), scaled(10), scaled(10), scaled(10))
        layout.setSpacing(8)

        tools = QHBoxLayout()
        tools.setSpacing(8)

        refresh_btn = QPushButton("刷新")
        refresh_btn.setToolTip("重新读取当前文件的数据")
        refresh_btn.clicked.connect(self.refresh_data)
        add_btn = QPushButton("添加记录")
        add_btn.clicked.connect(self.add_record)
        del_btn = QPushButton("标记删除")
        del_btn.setProperty("danger", True)
        del_btn.clicked.connect(lambda: self.set_selected_deleted(True))
        restore_btn = QPushButton("恢复")
        restore_btn.clicked.connect(lambda: self.set_selected_deleted(False))
        pack_btn = QPushButton("打包")
        pack_btn.setToolTip("物理删除所有已标记删除的记录（原文件自动备份为 .bak）")
        pack_btn.clicked.connect(self.pack_records)
        export_btn = QPushButton("导出")
        export_btn.clicked.connect(self.export_current)
        # 关闭当前文件放在按钮行最右侧（右上角）
        self.close_btn = QPushButton("关闭")
        self.close_btn.setToolTip("关闭当前 DBF 文件（不退出程序）")
        self.close_btn.clicked.connect(self.close_file)

        tools.addWidget(refresh_btn)
        tools.addWidget(add_btn)
        tools.addWidget(del_btn)
        tools.addWidget(restore_btn)
        tools.addWidget(pack_btn)
        tools.addWidget(export_btn)
        tools.addStretch(1)
        tools.addWidget(self.close_btn)
        layout.addLayout(tools)

        self.data_view = DbfTableView()
        self.data_view.setModel(self.model)
        self.data_view.setAlternatingRowColors(True)
        self.data_view.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.data_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.data_view.setEditTriggers(
            QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed
            | QAbstractItemView.AnyKeyPressed
        )
        self.data_view.setWordWrap(False)
        self.data_view.setTextElideMode(Qt.ElideRight)
        self.data_view.setShowGrid(True)
        self.data_view.verticalHeader().setDefaultSectionSize(scaled(26))
        self.data_view.verticalHeader().setMinimumWidth(scaled(48))
        self.data_view.horizontalHeader().setHighlightSections(False)
        self.data_view.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.data_view.horizontalHeader().setDefaultSectionSize(scaled(120))
        self.data_view.doubleClicked.connect(self._on_cell_double_clicked)
        layout.addWidget(self.data_view, 1)

        hint = QLabel("提示：双击单元格可直接修改；备注字段双击打开独立编辑窗口；"
                      "灰色带删除线的行为已标记删除，可选中后点击「恢复」。")
        hint.setProperty("role", "hint")
        layout.addWidget(hint)
        return page

    def _build_sql_tab(self) -> QWidget:
        """
        构建 SQL 查询标签页。

        @return 标签页部件
        @author user-lwl
        @Date 2026-12-14 17:26
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(scaled(10), scaled(10), scaled(10), scaled(10))
        layout.setSpacing(8)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        caption = QLabel("SQL 控制台（本目录全部表已载入，支持 JOIN）")
        caption.setProperty("role", "hint")
        self.run_btn = QPushButton("执行SQL（F5）")
        self.run_btn.setProperty("accent", True)
        self.run_btn.setToolTip("执行编辑器中的全部 SQL（F5）")
        self.run_btn.clicked.connect(self.run_sql)
        self.run_selected_btn = QPushButton("执行选中SQL（F6）")
        self.run_selected_btn.setToolTip("只执行编辑器中选中的 SQL 片段（F6）")
        self.run_selected_btn.clicked.connect(self.run_selected_sql)
        clear_btn = QPushButton("清空")
        clear_btn.clicked.connect(self._clear_sql)
        self.sql_export_btn = QPushButton("导出结果")
        self.sql_export_btn.clicked.connect(self.export_sql_result)
        self.sql_export_btn.setEnabled(False)
        tools.addWidget(caption, 1)
        tools.addWidget(clear_btn)
        tools.addWidget(self.run_btn)
        tools.addWidget(self.run_selected_btn)
        tools.addWidget(self.sql_export_btn)
        layout.addLayout(tools)

        splitter = QSplitter(Qt.Vertical)
        self.sql_editor = SqlEditor()
        self.sql_editor.setPlaceholderText(
            '示例：SELECT * FROM 表名 ORDER BY 1 DESC\n'
            "输入 se 会自动补全 SELECT，表名与字段名同样可联想。\n"
            "支持 SELECT / UPDATE / INSERT / DELETE，写操作会自动回写到 DBF 文件。\n"
            "F5 执行全部，F6 执行选中片段，Ctrl+Enter 同样执行。"
        )
        self.sql_editor.setMinimumHeight(scaled(110))
        splitter.addWidget(self.sql_editor)

        result_box = QWidget()
        result_layout = QVBoxLayout(result_box)
        result_layout.setContentsMargins(0, 0, 0, 0)
        result_layout.setSpacing(6)
        self.sql_table = QTableWidget(0, 0)
        self.sql_table.setAlternatingRowColors(True)
        self.sql_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.sql_table.verticalHeader().setDefaultSectionSize(scaled(24))
        self.sql_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        # 结果区在「数据表格」与「文字提示」之间切换：查询失败或未选中 SQL 时只显示提示，
        # 避免残留上一次的表头让用户误以为查询有结果
        self.sql_notice = QLabel("等待执行…")
        self.sql_notice.setProperty("role", "sql-message")
        self.sql_notice.setProperty("tone", "info")
        self.sql_notice.setWordWrap(True)
        self.sql_notice.setAlignment(Qt.AlignCenter)
        self.sql_notice.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.sql_result_stack = QStackedWidget()
        self.sql_result_stack.addWidget(self.sql_table)
        self.sql_result_stack.addWidget(self.sql_notice)
        self.sql_result_stack.setCurrentWidget(self.sql_notice)
        result_layout.addWidget(self.sql_result_stack, 1)
        self.sql_message = QLabel("等待执行…")
        self.sql_message.setProperty("role", "hint")
        self.sql_message.setWordWrap(True)
        result_layout.addWidget(self.sql_message)
        splitter.addWidget(result_box)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([scaled(180), scaled(420)])
        layout.addWidget(splitter, 1)

        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self.sql_editor)
        shortcut.activated.connect(self.run_sql)
        shortcut2 = QShortcut(QKeySequence("Ctrl+Enter"), self.sql_editor)
        shortcut2.activated.connect(self.run_sql)
        # F5/F6 只在 SQL 页签内生效，避免与其它页面的操作冲突
        for key, handler in (("F5", self.run_sql), ("F6", self.run_selected_sql)):
            page_shortcut = QShortcut(QKeySequence(key), page)
            page_shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            page_shortcut.activated.connect(handler)
        return page

    def _build_structure_tab(self) -> QWidget:
        """
        构建表结构标签页：字段可就地编辑，点击「保存修改」才写盘。

        @return 标签页部件
        @author user-lwl
        @Date 2026-12-14 22:02
        """
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(scaled(10), scaled(10), scaled(10), scaled(10))
        layout.setSpacing(8)

        tools = QHBoxLayout()
        tip = QLabel("双击单元格即可修改字段定义，点「保存修改」才写入文件；"
                     "勾选「可空」后由隐藏字段 _NULLFLAGS 自动记录空值位图。")
        tip.setProperty("role", "hint")
        tip.setWordWrap(True)
        self.struct_tip = tip
        tools.addWidget(tip, 1)
        layout.addLayout(tools)

        # 表信息单独一行右对齐，避免与提示文字挤在一起
        self.struct_title = QLabel("")
        self.struct_title.setProperty("role", "hint")
        title_row = QHBoxLayout()
        title_row.addStretch(1)
        title_row.addWidget(self.struct_title)
        layout.addLayout(title_row)

        self.structure_table = FieldTable()
        layout.addWidget(self.structure_table, 1)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.struct_add_btn = QPushButton("添加字段")
        self.struct_add_btn.clicked.connect(lambda: self.structure_table.add_field())
        self.struct_remove_btn = QPushButton("删除字段")
        self.struct_remove_btn.setProperty("danger", True)
        self.struct_remove_btn.clicked.connect(self.structure_table.remove_current)
        self.struct_up_btn = QPushButton("上移")
        self.struct_up_btn.clicked.connect(
            lambda: self.structure_table.move_current(-1))
        self.struct_down_btn = QPushButton("下移")
        self.struct_down_btn.clicked.connect(
            lambda: self.structure_table.move_current(1))
        self.struct_reset_btn = QPushButton("还原")
        self.struct_reset_btn.clicked.connect(self._refresh_structure_tab)
        self.struct_save_btn = QPushButton("保存修改")
        self.struct_save_btn.setProperty("accent", True)
        self.struct_save_btn.clicked.connect(self.save_structure)
        for button in (self.struct_add_btn, self.struct_remove_btn,
                       self.struct_up_btn, self.struct_down_btn,
                       self.struct_reset_btn):
            actions.addWidget(button)
        actions.addStretch(1)
        actions.addWidget(self.struct_save_btn)
        layout.addLayout(actions)
        return page

    def _build_statusbar(self) -> None:
        """
        构建状态栏信息。

        @author user-lwl
        @Date 2026-12-14 17:30
        """
        bar = self.statusBar()
        self.status_records = QLabel("记录 0")
        self.status_encoding = QLabel("编码 -")
        self.status_version = QLabel("版本 -")
        self.status_size = QLabel("大小 -")
        for label in (self.status_records, self.status_encoding,
                      self.status_version, self.status_size):
            bar.addPermanentWidget(label)
        bar.showMessage("就绪")

    # -------------------------------------------------- 状态与设置
    def _restore_state(self) -> None:
        """
        恢复窗口几何、分隔条位置与最近打开列表。

        @author user-lwl
        @Date 2026-12-14 17:32
        """
        geometry = self.settings.value("window/geometry")
        if geometry:
            self.restoreGeometry(geometry)
        state = self.settings.value("window/state")
        if state:
            self.restoreState(state)
        splitter_state = self.settings.value("window/splitter")
        if splitter_state:
            self.splitter.restoreState(splitter_state)
        # 分辨率变化后，把窗口限制在当前屏幕可见区域内
        screen = QApplication.primaryScreen()
        if screen:
            available = screen.availableGeometry()
            geometry = self.frameGeometry()
            width = min(geometry.width(), available.width())
            height = min(geometry.height(), available.height())
            x = min(max(geometry.x(), available.x()),
                    available.x() + available.width() - width)
            y = min(max(geometry.y(), available.y()),
                    available.y() + available.height() - height)
            self.setGeometry(x, y, width, height)
        self._refresh_recent()

    def _save_state(self) -> None:
        """
        保存窗口状态与最近打开列表。

        @author user-lwl
        @Date 2026-12-14 17:33
        """
        self.settings.setValue("window/geometry", self.saveGeometry())
        self.settings.setValue("window/state", self.saveState())
        self.settings.setValue("window/splitter", self.splitter.saveState())

    def _recent_files(self) -> list[str]:
        """
        读取最近打开的文件列表。

        @return 文件路径列表
        @author user-lwl
        @Date 2026-12-14 17:34
        """
        value = self.settings.value("recent/files", [])
        if isinstance(value, str):
            value = [value]
        return [str(item) for item in (value or []) if item]

    def _refresh_recent(self) -> None:
        """
        刷新左侧"最近打开"列表。

        @author user-lwl
        @Date 2026-12-14 17:35
        """
        files = [path for path in self._recent_files() if os.path.exists(path)]
        self.recent_list.clear()
        for path in files[:8]:
            item = QListWidgetItem(os.path.basename(path))
            item.setToolTip(path)
            item.setData(Qt.UserRole, path)
            self.recent_list.addItem(item)

    def _add_recent(self, path: str) -> None:
        """
        记录最近打开的文件。

        @param path 文件路径
        @author user-lwl
        @Date 2026-12-14 17:36
        """
        files = [path] + [p for p in self._recent_files()
                          if os.path.normcase(p) != os.path.normcase(path)]
        self.settings.setValue("recent/files", files[:12])
        self._refresh_recent()

    # -------------------------------------------------- 打开文件
    def choose_file(self) -> None:
        """
        弹出文件选择框打开 DBF。

        @author user-lwl
        @Date 2026-12-14 17:38
        """
        start_dir = self.current_folder or self.settings.value("last/dir", "")
        path, _ = QFileDialog.getOpenFileName(
            self, "打开 DBF 文件", str(start_dir or ""),
            "DBF 数据表 (*.dbf);;所有文件 (*.*)"
        )
        if path:
            self.open_file(path)

    def choose_folder(self) -> None:
        """
        选择目录并在左侧列出其中全部 DBF 文件。

        @author user-lwl
        @Date 2026-12-14 17:40
        """
        start_dir = self.current_folder or self.settings.value("last/dir", "")
        folder = QFileDialog.getExistingDirectory(self, "选择 DBF 所在目录", str(start_dir or ""))
        if folder:
            self.load_folder(folder)

    def load_folder(self, folder: str) -> None:
        """
        扫描目录（含子目录）并填充左侧文件树。

        @param folder 目录路径
        @author user-lwl
        @Date 2026-12-14 17:41
        """
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            entries: list[tuple[str, int]] = []
            for root, dirs, files in os.walk(folder):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower()
                           not in {"node_modules", "__pycache__", "system volume information"}]
                depth = root[len(folder):].count(os.sep)
                if depth >= 2:
                    dirs[:] = []
                for name in files:
                    if name.lower().endswith(".dbf"):
                        full = os.path.join(root, name)
                        try:
                            size = os.path.getsize(full)
                        except OSError:
                            size = 0
                        entries.append((full, size))
                if len(entries) >= MAX_SIDEBAR_FILES:
                    break
            entries.sort(key=lambda item: item[0].lower())
        finally:
            QApplication.restoreOverrideCursor()

        self.current_folder = folder
        self.sidebar_folder = folder
        self.settings.setValue("last/dir", folder)
        self.file_tree.clear()
        for full, size in entries:
            relative = os.path.relpath(full, folder)
            # 侧边栏只显示文件名，文件大小放到提示里，避免长文本被省略号截断
            item = QTreeWidgetItem([relative])
            item.setData(0, Qt.UserRole, full)
            item.setToolTip(0, f"{full}\n大小：{self._size_text(size)}")
            self.file_tree.addTopLevelItem(item)
        self.folder_badge.setText(f"{len(entries)} 个文件"
                                  if entries else "未发现 DBF")
        self.statusBar().showMessage(f"目录：{folder}，共 {len(entries)} 个 DBF 文件", 6000)
        self._filter_sidebar(self.sidebar_search.text())

    def refresh_sidebar(self) -> None:
        """
        重新扫描左侧文件列表所在目录。

        文件被其他程序删除或移动后，列表不会自动更新；点击「刷新」可重新扫描，
        未选择目录时则转为选择目录。

        @author user-lwl
        @Date 2026-12-14 23:40
        """
        if self.sidebar_folder and os.path.isdir(self.sidebar_folder):
            self.load_folder(self.sidebar_folder)
            self.statusBar().showMessage("文件列表已刷新", 3000)
            return
        self.choose_folder()

    def _filter_sidebar(self, text: str) -> None:
        """
        按关键字过滤左侧文件列表。

        @param text 关键字
        @author user-lwl
        @Date 2026-12-14 17:42
        """
        keyword = (text or "").strip().lower()
        for index in range(self.file_tree.topLevelItemCount()):
            item = self.file_tree.topLevelItem(index)
            item.setHidden(bool(keyword) and keyword not in item.text(0).lower())

    def _open_tree_item(self, item: QTreeWidgetItem, _column: int = 0) -> None:
        """
        打开左侧树中选中的文件。

        说明：打开新文件会重建左侧列表，旧节点可能已被 Qt 释放，
        因此这里必须捕获 RuntimeError，避免双击时二次信号导致程序退出。

        @param item 树节点
        @param _column 列号（未使用）
        @author user-lwl
        @Date 2026-12-14 17:43
        """
        try:
            path = item.data(0, Qt.UserRole)
        except RuntimeError:
            return
        if not path:
            return
        path = str(path)
        if not os.path.isfile(path):
            # 文件已被删除或移动：立即从列表移除，并提示手工刷新
            self._remove_tree_path(path)
            QMessageBox.information(
                self, "文件不存在",
                f"{path}\n\n文件可能已被删除或移动，已从列表移除。\n"
                "如需重新扫描目录，可点击左侧「刷新」。"
            )
            return
        self.open_file(path)

    def _remove_tree_path(self, path: str) -> None:
        """
        从左侧文件树中移除指定路径的节点。

        @param path 文件路径
        @author user-lwl
        @Date 2026-12-14 23:42
        """
        target = os.path.normcase(path)
        for index in range(self.file_tree.topLevelItemCount() - 1, -1, -1):
            item = self.file_tree.topLevelItem(index)
            if os.path.normcase(str(item.data(0, Qt.UserRole))) == target:
                self.file_tree.takeTopLevelItem(index)
        self.folder_badge.setText(
            f"{self.file_tree.topLevelItemCount()} 个文件"
            if self.file_tree.topLevelItemCount() else "未发现 DBF"
        )

    def _open_recent_item(self, item: QListWidgetItem) -> None:
        """
        打开最近文件列表中的文件。

        说明：刷新最近列表会清空并重建列表项，双击产生的第二个信号可能拿到
        已被销毁的 C++ 对象，这里同样需要捕获 RuntimeError。

        @param item 列表项
        @author user-lwl
        @Date 2026-12-14 17:44
        """
        try:
            path = item.data(Qt.UserRole)
        except RuntimeError:
            return
        if path and os.path.exists(str(path)):
            self.open_file(str(path))
        else:
            QMessageBox.information(self, "打开文件", "文件已不存在，已从列表移除")
            self._refresh_recent()

    def open_file(self, path: str, encoding: str | None = None) -> None:
        """
        打开 DBF 文件：显示加载提示并防止重复点击，再执行实际加载。

        @param path 文件路径
        @param encoding 指定编码，None 表示自动识别
        @author user-lwl
        @Date 2026-12-15 15:30
        """
        if self._opening:
            return
        self._opening = True
        name = os.path.basename(path)
        # 进度对话框为忙碌状态：既提示用户正在加载，也阻止重复点击
        progress = QProgressDialog(f"正在打开 {name}…", "", 0, 0, self)
        progress.setWindowTitle("正在打开")
        progress.setWindowModality(Qt.WindowModal)
        progress.setCancelButton(None)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.show()
        self._open_progress = progress
        self.statusBar().showMessage(f"正在打开 {name}…")
        QApplication.processEvents()
        try:
            self._open_file_impl(path, encoding)
        finally:
            self._dismiss_open_progress()
            self._opening = False

    def _dismiss_open_progress(self) -> None:
        """
        关闭「正在打开」提示框。

        打开失败等场景需要在提示框存续期间弹出消息框，而忙碌提示框是窗口模态的，
        会阻塞父窗口的子对话框，因此弹框前先关闭它。

        @author user-lwl
        @Date 2026-12-15 16:05
        """
        progress = self._open_progress
        if progress is None:
            return
        self._open_progress = None
        progress.close()
        progress.deleteLater()

    def _open_file_impl(self, path: str, encoding: str | None = None) -> None:
        """
        实际打开 DBF 文件并刷新全部界面。

        @param path 文件路径
        @param encoding 指定编码，None 表示自动识别
        @author user-lwl
        @Date 2026-12-14 17:46
        """
        path = os.path.abspath(path)
        if not os.path.isfile(path):
            self._dismiss_open_progress()
            QMessageBox.warning(
                self, "文件不存在",
                f"{path}\n\n文件可能已被删除或移动，可点击左侧「刷新」重新扫描目录。"
            )
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            table = DbfTable(path, encoding=encoding, writable=True)
        except DbfError as exc:
            QApplication.restoreOverrideCursor()
            self._dismiss_open_progress()
            QMessageBox.critical(self, "打开失败", str(exc))
            return
        except PermissionError:
            try:
                table = DbfTable(path, encoding=encoding, writable=False)
            except DbfError as exc:
                QApplication.restoreOverrideCursor()
                self._dismiss_open_progress()
                QMessageBox.critical(self, "打开失败", str(exc))
                return
        except OSError as exc:
            QApplication.restoreOverrideCursor()
            self._dismiss_open_progress()
            QMessageBox.critical(self, "打开失败", f"{exc}")
            return
        QApplication.restoreOverrideCursor()

        self._close_current()
        self.table = table
        self.current_path = path
        self.current_folder = os.path.dirname(path)
        self.settings.setValue("last/dir", self.current_folder)
        self.bridge_dirty = True

        # 左侧文件树未指向该目录时自动加载，保证文件列表与当前文件一致
        if self.current_folder != getattr(self, "sidebar_folder", ""):
            self.load_folder(self.current_folder)

        self.model.set_table(table)
        self._refresh_header()
        self._refresh_structure_tab()
        self._sync_encoding_combo()
        self._load_sql_editor_sample()
        self._refresh_sql_candidates()
        self._update_actions_state()
        self._add_recent(path)
        self._select_tree_path(path)
        self.statusBar().showMessage(
            f"已打开 {os.path.basename(path)}，共 {table.record_count} 条记录", 8000
        )

        # 打开文件后按内容规整列宽；之后双击表格左上角可随时重排
        self.data_view.fit_columns_to_contents()

    def _select_tree_path(self, path: str) -> None:
        """
        在左侧文件树中定位并选中当前文件。

        @param path 文件路径
        @author user-lwl
        @Date 2026-12-14 17:48
        """
        for index in range(self.file_tree.topLevelItemCount()):
            item = self.file_tree.topLevelItem(index)
            if os.path.normcase(str(item.data(0, Qt.UserRole))) == os.path.normcase(path):
                self.file_tree.setCurrentItem(item)
                break

    def _close_current(self) -> None:
        """
        关闭当前表与 SQL 连接，释放文件句柄。

        @author user-lwl
        @Date 2026-12-14 17:49
        """
        if self.sql_bridge:
            self.sql_bridge.close()
            self.sql_bridge = None
        if self.table:
            try:
                self.table.close()
            except DbfError:
                pass
        self.table = None
        self.model.set_table(None)
        self.bridge_dirty = True

    def close_file(self) -> None:
        """
        关闭当前 DBF 文件，恢复到未打开状态（不退出程序）。

        同时清空 SQL 页的编辑器与查询结果，避免后续操作继续引用已关闭的表。

        @author user-lwl
        @Date 2026-12-15 00:18
        """
        if not self.table:
            return
        self._close_current()
        self.current_path = ""
        self.current_folder = ""
        self._sql_columns = []
        self._sql_rows = []
        self._clear_sql_table()
        self.sql_message.setText("等待执行…")
        self._show_sql_notice("等待执行…", "info")
        self.sql_editor.clear()
        self._refresh_sql_candidates()
        # 编码下拉框回到「自动识别」，下次打开文件时重新同步
        self._loading = True
        try:
            auto_index = self.encoding_combo.findData("auto")
            if auto_index >= 0:
                self.encoding_combo.setCurrentIndex(auto_index)
        finally:
            self._loading = False
        self._refresh_header()
        self._refresh_structure_tab()
        self._update_actions_state()
        self.statusBar().showMessage("已关闭当前文件", 3000)

    def _sync_encoding_combo(self) -> None:
        """
        让编码下拉框与当前文件实际编码保持一致。

        @author user-lwl
        @Date 2026-12-14 17:50
        """
        if not self.table:
            return
        self._loading = True
        try:
            current = self.table.encoding_override
            target = "auto" if not current else current
            index = self.encoding_combo.findData(target)
            if index < 0:
                label = next((name for name, code in ENCODING_CHOICES if code == target),
                             current or "自动识别")
                self.encoding_combo.addItem(label, target)
                index = self.encoding_combo.count() - 1
            self.encoding_combo.setCurrentIndex(index)
        finally:
            self._loading = False

    def _on_encoding_changed(self, _index: int) -> None:
        """
        切换编码后重新以新编码打开当前文件。

        @param _index 下拉框序号（未使用）
        @author user-lwl
        @Date 2026-12-14 17:51
        """
        if self._loading or not self.table or not self.current_path:
            return
        code = self.encoding_combo.currentData()
        encoding = None if code == "auto" else code
        if encoding == self.table.encoding_override:
            return
        self.open_file(self.current_path, encoding=encoding)
        self.statusBar().showMessage(f"已按编码 {self.table.encoding} 重新读取文件", 6000)

    # -------------------------------------------------- 界面刷新
    def _refresh_header(self) -> None:
        """
        刷新标题、路径与记录数徽标。

        @author user-lwl
        @Date 2026-12-14 17:53
        """
        if not self.table:
            self.title_label.setText("未打开文件")
            self.path_label.setText("可从左侧选择文件，或按 Ctrl+O 打开")
            self.path_label.setToolTip("")
            self.record_badge.setText("记录 0")
            self.deleted_badge.setText("已删除 0")
            self.status_records.setText("记录 0")
            self.status_encoding.setText("编码 -")
            self.status_version.setText("版本 -")
            self.status_size.setText("大小 -")
            return
        self.title_label.setText(os.path.basename(self.current_path))
        readonly = "" if self.table.writable else " · 只读"
        self.path_label.setText(f"{self.current_folder}{readonly}")
        self.path_label.setToolTip(self.current_path)
        self.record_badge.setText(f"记录 {self.table.record_count}")
        try:
            deleted = self.table.deleted_count()
        except DbfError:
            deleted = 0
        self.deleted_badge.setText(f"已删除 {deleted}")
        self.status_records.setText(f"记录 {self.table.record_count}")
        self.status_encoding.setText(f"编码 {self.table.encoding}")
        self.status_version.setText(describe_version(self.table.version))
        try:
            size = os.path.getsize(self.current_path)
        except OSError:
            size = 0
        self.status_size.setText(f"大小 {self._size_text(size)}")

    def _refresh_structure_tab(self) -> None:
        """
        刷新表结构页显示（隐藏 _NULLFLAGS 等系统字段）。

        @author user-lwl
        @Date 2026-12-14 22:04
        """
        fields = [field for field in self.table.fields if field.type != "0"] \
            if self.table else []
        self.structure_table.set_fields(fields)
        if not self.table:
            self.struct_title.setText("")
            return
        nullable = sum(1 for field in fields if field.nullable)
        nullable_text = f"（可空 {nullable}）" if nullable else ""
        self.struct_title.setText(
            f"{describe_version(self.table.version)} · {len(fields)} 个字段"
            f"{nullable_text} · 记录长度 {self.table.record_length} 字节"
        )

    def _update_actions_state(self) -> None:
        """
        根据是否打开文件启用/禁用相关操作。

        @author user-lwl
        @Date 2026-12-14 17:55
        """
        has_table = self.table is not None
        editable = has_table and self.table.writable
        self.close_btn.setEnabled(has_table)
        for action in (self.act_add_row, self.act_delete_row, self.act_restore_row,
                       self.act_pack, self.act_export, self.act_refresh):
            action.setEnabled(has_table)
        self.act_add_row.setEnabled(editable)
        self.act_delete_row.setEnabled(editable)
        self.act_restore_row.setEnabled(editable)
        self.act_pack.setEnabled(editable)
        # 表结构页：只读文件仍正常显示结构（复选框/下拉框保持清晰），
        # 仅禁用保存等写操作，并提示只读原因
        self.structure_table.setEnabled(True)
        self.structure_table.setEditTriggers(
            QAbstractItemView.NoEditTriggers if not editable else
            (QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed))
        self.struct_tip.setText(
            "当前文件为只读（可能被其它程序占用），结构仅可查看，不能保存。"
            if has_table and not editable else
            "双击单元格即可修改字段定义，点「保存修改」才写入文件；"
            "勾选「可空」后由隐藏字段 _NULLFLAGS 自动记录空值位图。")
        for widget in (self.struct_add_btn, self.struct_remove_btn,
                       self.struct_up_btn, self.struct_down_btn,
                       self.struct_reset_btn, self.struct_save_btn):
            widget.setEnabled(editable)

    def _size_text(self, size: int) -> str:
        """
        把字节数格式化为易读文本。

        @param size 字节数
        @return 形如 1.2 MB 的文本
        @author user-lwl
        @Date 2026-12-14 17:56
        """
        value = float(size)
        for unit in ("B", "KB", "MB", "GB"):
            if value < 1024 or unit == "GB":
                return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
            value /= 1024
        return f"{size} B"

    # -------------------------------------------------- 数据操作
    def _on_edit_failed(self, message: str) -> None:
        """
        单元格编辑失败时给出提示。

        @param message 错误消息
        @author user-lwl
        @Date 2026-12-14 18:00
        """
        self.statusBar().showMessage(f"修改失败：{message}", 6000)

    def _on_cell_double_clicked(self, index) -> None:
        """
        双击单元格：备注字段弹出编辑窗口，其余字段进入常规编辑。

        @param index 单元格索引
        @author user-lwl
        @Date 2026-12-14 18:01
        """
        if not self.table or not index.isValid():
            return
        field_index = self.model.field_index(index.column())
        if field_index < 0:
            return
        field = self.table.fields[field_index]
        if field.type != "M":
            return
        recno = self.model.recno(index.row())
        value = self.table.read_record(recno)[field_index]
        dialog = MemoDialog(f"编辑备注 - {field.name}（记录 {recno + 1}）",
                            "" if value is None else str(value), self)
        if dialog.exec_() == dialog.Accepted:
            try:
                self.table.update_cell(recno, field_index, dialog.text())
                self.model.refresh_row(index.row())
                self.bridge_dirty = True
                self.statusBar().showMessage("备注已保存", 4000)
            except DbfError as exc:
                QMessageBox.critical(self, "保存失败", str(exc))

    def _selected_rows(self) -> list[int]:
        """
        获取当前选中的视图行号（去重、排序）。

        @return 行号列表
        @author user-lwl
        @Date 2026-12-14 18:02
        """
        rows = sorted({index.row() for index in self.data_view.selectionModel().selectedIndexes()})
        if not rows:
            current = self.data_view.currentIndex()
            if current.isValid():
                rows = [current.row()]
        return rows

    def add_record(self) -> None:
        """
        在表末尾添加一条空记录并定位到该行。

        @author user-lwl
        @Date 2026-12-14 18:03
        """
        if not self.table or not self.table.writable:
            return
        recno = self.model.append_row()
        self.bridge_dirty = True
        self._refresh_header()
        # 视图行号与记录号一一对应
        row = recno
        if row >= 0:
            self.data_view.scrollToBottom()
            index = self.model.index(row, 0)
            self.data_view.setCurrentIndex(index)
            self.data_view.edit(index)
        self.statusBar().showMessage(f"已添加第 {recno + 1} 号记录", 4000)

    def set_selected_deleted(self, deleted: bool) -> None:
        """
        批量标记删除/恢复选中记录。

        @param deleted True 删除，False 恢复
        @author user-lwl
        @Date 2026-12-14 18:04
        """
        if not self.table or not self.table.writable:
            return
        rows = self._selected_rows()
        if not rows:
            QMessageBox.information(self, "提示", "请先选择要操作的记录行")
            return
        count = self.model.set_deleted(rows, deleted)
        self.bridge_dirty = True
        self._refresh_header()
        self.statusBar().showMessage(
            f"已{'标记删除' if deleted else '恢复'} {count} 条记录", 4000
        )

    def pack_records(self) -> None:
        """
        物理删除所有已标记的记录（打包），操作前二次确认。

        @author user-lwl
        @Date 2026-12-14 18:05
        """
        if not self.table or not self.table.writable:
            return
        deleted = self.table.deleted_count()
        if deleted <= 0:
            QMessageBox.information(self, "打包", "当前没有已标记删除的记录")
            return
        answer = QMessageBox.question(
            self, "打包确认",
            f"将永久删除 {deleted} 条已标记记录，并重建文件（原文件备份为 .bak）。\n是否继续？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No
        )
        if answer != QMessageBox.Yes:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            removed = self.table.pack()
        except DbfError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "打包失败", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.model.refresh()
        self._refresh_header()
        self._refresh_structure_tab()
        self.bridge_dirty = True
        self.statusBar().showMessage(f"打包完成，已物理删除 {removed} 条记录", 6000)

    def refresh_data(self) -> None:
        """
        重新读取当前文件数据。

        @author user-lwl
        @Date 2026-12-14 18:06
        """
        if not self.table:
            return
        path = self.current_path
        encoding = self.table.encoding_override
        self.open_file(path, encoding=encoding)
        self.statusBar().showMessage("已刷新", 3000)

    # -------------------------------------------------- 导出
    def _export_payload(self) -> tuple[list[str], list[list], str]:
        """
        收集待导出的列名、数据与建议文件名。

        @return (列名, 数据行, 建议文件名)
        @author user-lwl
        @Date 2026-12-14 18:08
        """
        if not self.table:
            return [], [], "export"
        columns = [self.table.fields[i].name for i in self.table.data_field_indexes]
        rows = self.model.all_rows()
        base = os.path.splitext(os.path.basename(self.current_path))[0]
        return columns, rows, base

    def export_current(self) -> None:
        """
        导出当前表的全部记录。

        @author user-lwl
        @Date 2026-12-14 18:09
        """
        if not self.table:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            columns, rows, base = self._export_payload()
        finally:
            QApplication.restoreOverrideCursor()
        if not rows:
            QMessageBox.information(self, "导出", "当前没有可导出的数据")
            return
        dialog = ExportDialog(base, len(rows), self)
        if dialog.exec_() != dialog.Accepted:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            count = export_data(dialog.export_format(), columns, rows, dialog.path(),
                                table_name=base, csv_encoding=dialog.csv_encoding_value(),
                                dbf_version=dialog.dbf_version(),
                                dbf_encoding=dialog.csv_encoding_value())
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "导出失败", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.statusBar().showMessage(f"已导出 {count} 行到 {dialog.path()}", 8000)
        QMessageBox.information(self, "导出完成",
                                f"已导出 {count} 行数据。\n\n{dialog.path()}")

    def export_sql_result(self) -> None:
        """
        导出 SQL 查询结果。

        @author user-lwl
        @Date 2026-12-14 18:10
        """
        if not self._sql_columns:
            return
        base = os.path.splitext(os.path.basename(self.current_path))[0] if self.current_path \
            else "query"
        dialog = ExportDialog(f"{base}_查询结果", len(self._sql_rows), self)
        if dialog.exec_() != dialog.Accepted:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            count = export_data(dialog.export_format(), self._sql_columns, self._sql_rows,
                                dialog.path(), table_name=f"{base}_查询结果",
                                csv_encoding=dialog.csv_encoding_value(),
                                dbf_version=dialog.dbf_version(),
                                dbf_encoding=dialog.csv_encoding_value())
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "导出失败", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.statusBar().showMessage(f"查询结果已导出 {count} 行", 8000)

    # -------------------------------------------------- SQL
    def _refresh_sql_candidates(self) -> None:
        """
        刷新 SQL 编辑器的补全候选（表名与字段名）。

        内存库可用时使用全部已装载的表，否则只提供当前表，保证打开文件后即可联想。

        @author user-lwl
        @Date 2026-12-14 22:08
        """
        tables: dict[str, list[str]] = {}
        if self.sql_bridge and not self.bridge_dirty:
            for name in self.sql_bridge.loaded_tables():
                tables[name] = self.sql_bridge.columns_of(name)
        elif self.table:
            name = os.path.splitext(os.path.basename(self.current_path))[0]
            tables[sanitize_identifier(name)] = \
                [self.table.fields[i].name for i in self.table.data_field_indexes]
        self.sql_editor.set_metadata(tables)

    def _load_sql_editor_sample(self) -> None:
        """
        在 SQL 编辑器中填入当前表的示例语句。

        @author user-lwl
        @Date 2026-12-14 18:12
        """
        if not self.table:
            return
        name = os.path.splitext(os.path.basename(self.current_path))[0]
        table_name = sanitize_identifier(name)
        # 表名已转换为合法标识符，示例语句中无需再加双引号
        sample = (f'-- 当前表：{name}\n'
                  f'SELECT * FROM {table_name} LIMIT 100;\n')
        self.sql_editor.setPlainText(sample)
        self.sql_message.setText("等待执行…")

    def _ensure_bridge(self) -> bool:
        """
        准备 SQL 内存库（必要时重新装载当前表/目录全部表）。

        @return 是否准备成功
        @author user-lwl
        @Date 2026-12-14 18:13
        """
        if not self.table:
            return False
        if self.sql_bridge and not self.bridge_dirty:
            return True
        if self.sql_bridge:
            # 保留当前表的文件句柄，内存库重建后数据视图仍可继续读写
            self.sql_bridge.close(keep=self.table)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        bridge = SqlBridge()
        try:
            bridge.load_table(self.table)
            # 始终加载当前目录下其它 DBF，SQL 页可直接 JOIN，无需额外开关
            if self.current_folder:
                for entry in sorted(os.listdir(self.current_folder)):
                    if not entry.lower().endswith(".dbf"):
                        continue
                    path = os.path.join(self.current_folder, entry)
                    if os.path.normcase(path) == os.path.normcase(self.current_path):
                        continue
                    try:
                        other = DbfTable(path, writable=True)
                    except DbfError:
                        continue
                    bridge.load_table(other)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            bridge.close(keep=self.table)
            QMessageBox.critical(self, "SQL 准备失败", str(exc))
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self.sql_bridge = bridge
        self.bridge_dirty = False
        self._refresh_sql_candidates()
        return True

    def _show_sql_notice(self, text: str, tone: str = "info") -> None:
        """
        在结果区显示文字提示，代替数据表格。

        查询失败、未选中 SQL 等场景没有数据可展示，用整块提示替代空表格，
        避免残留表头让用户误以为查询有结果。

        @param text 提示内容
        @param tone 提示类型：info 普通、success 成功、error 失败（红色）
        @author user-lwl
        @Date 2026-12-15 17:20
        """
        self.sql_notice.setText(text)
        self.sql_notice.setProperty("tone", tone)
        # 动态属性变化需要重新应用样式表才会生效
        style = self.sql_notice.style()
        style.unpolish(self.sql_notice)
        style.polish(self.sql_notice)
        self.sql_result_stack.setCurrentWidget(self.sql_notice)

    def _clear_sql_table(self) -> None:
        """
        清空 SQL 结果表格（含表头）并丢弃已保存的查询结果。

        @author user-lwl
        @Date 2026-12-15 17:21
        """
        self.sql_table.clear()
        self.sql_table.setRowCount(0)
        self.sql_table.setColumnCount(0)
        self._sql_columns = []
        self._sql_rows = []
        self.sql_export_btn.setEnabled(False)

    def run_sql(self) -> None:
        """
        执行 SQL 编辑器中的全部语句并展示结果。

        @author user-lwl
        @Date 2026-12-14 18:14
        """
        sql = self.sql_editor.toPlainText().strip()
        if not sql:
            self._clear_sql_table()
            self._show_sql_notice("编辑器中没有 SQL 语句，请先输入要执行的语句", "error")
            self.sql_message.setText("请输入 SQL 语句")
            return
        self._execute_sql(sql)

    def run_selected_sql(self) -> None:
        """
        只执行 SQL 编辑器中选中的片段，便于分段调试脚本。

        @author user-lwl
        @Date 2026-12-15 00:22
        """
        cursor = self.sql_editor.textCursor()
        # selectedText() 用 U+2029 表示换行，这里还原为真实换行
        sql = cursor.selectedText().replace("\u2029", "\n").strip()
        if not sql:
            self._clear_sql_table()
            self._show_sql_notice(
                "未选中 SQL 片段：请先在编辑区选中要执行的语句，"
                "再按 F6 或点击「执行选中SQL（F6）」",
                "error",
            )
            self.sql_message.setText("未选中要执行的 SQL 片段")
            self.statusBar().showMessage("未选中 SQL 片段，请先选中再按 F6", 6000)
            return
        self._execute_sql(sql)

    def _execute_sql(self, sql: str) -> None:
        """
        执行给定的 SQL 语句并展示结果。

        @param sql 待执行的 SQL
        @author user-lwl
        @Date 2026-12-15 00:23
        """
        if not self.table:
            QMessageBox.information(self, "SQL", "请先打开一个 DBF 文件")
            return
        if not self._ensure_bridge():
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            result = self.sql_bridge.execute(sql)
        finally:
            QApplication.restoreOverrideCursor()

        if result.kind == "error":
            # 失败时不展示任何数据：清空表格（含表头），结果区整块显示红色报错
            self._clear_sql_table()
            message = f"执行失败：{result.message}"
            self.sql_message.setText(message)
            self._show_sql_notice(message, "error")
            self.statusBar().showMessage(message, 8000)
            return

        if result.kind == "query":
            self._sql_columns = result.columns
            self._sql_rows = result.rows
            display = result.rows[:MAX_SQL_DISPLAY_ROWS]
            self.sql_table.clear()
            self.sql_table.setColumnCount(len(result.columns))
            self.sql_table.setHorizontalHeaderLabels(result.columns)
            self.sql_table.setRowCount(len(display))
            for row_index, row in enumerate(display):
                for column, value in enumerate(row):
                    item = QTableWidgetItem(
                        format_value(DbfField("x", "C", 254), value)
                        if not isinstance(value, (int, float)) else str(value)
                    )
                    if isinstance(value, (int, float)):
                        item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    self.sql_table.setItem(row_index, column, item)
            self.sql_table.resizeColumnsToContents()
            header = self.sql_table.horizontalHeader()
            for index in range(self.sql_table.columnCount()):
                header.resizeSection(index, max(80, min(260, header.sectionSize(index) + 12)))
            note = "" if len(result.rows) <= MAX_SQL_DISPLAY_ROWS else \
                f"（仅显示前 {MAX_SQL_DISPLAY_ROWS} 行，导出仍包含全部数据）"
            self.sql_message.setText(
                f"查询成功：{len(result.rows)} 行，耗时 {result.elapsed_ms} ms{note}"
            )
            self.sql_export_btn.setEnabled(bool(self._sql_rows))
            self.sql_result_stack.setCurrentWidget(self.sql_table)
            return

        # DML：刷新数据视图，并把内存库标记为需要重新装载
        self._clear_sql_table()
        self.sql_message.setText(result.message)
        self._show_sql_notice(result.message, "success")
        self.bridge_dirty = True
        self.model.refresh()
        self._refresh_header()
        self._refresh_structure_tab()
        self.statusBar().showMessage(result.message, 8000)

    def _clear_sql(self) -> None:
        """
        清空 SQL 编辑器与结果。

        @author user-lwl
        @Date 2026-12-14 18:15
        """
        self.sql_editor.clear()
        self._clear_sql_table()
        self.sql_message.setText("等待执行…")
        self._show_sql_notice("等待执行…", "info")

    # -------------------------------------------------- 结构设计
    def save_structure(self) -> None:
        """
        校验表结构页的编辑内容，按新结构重建表文件（原文件备份为 .bak）。

        @author user-lwl
        @Date 2026-12-14 22:06
        """
        if not self.table:
            return
        if not self.table.writable:
            QMessageBox.information(self, "表结构", "当前文件为只读，无法修改结构")
            return
        try:
            fields = self.structure_table.fields()
        except ValueError as exc:
            QMessageBox.warning(self, "字段校验", str(exc))
            return

        def _signature(field: DbfField) -> tuple:
            return (field.name.lower(), field.type, field.length,
                    field.decimals, field.nullable)

        current = [field for field in self.table.fields if field.type != "0"]
        if [_signature(f) for f in fields] == [_signature(f) for f in current]:
            self.statusBar().showMessage("结构未变化", 3000)
            return

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.table.rebuild(fields)
        except DbfError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "结构修改失败", f"{exc}\n\n原文件已保留。")
            return
        finally:
            QApplication.restoreOverrideCursor()

        # 字段数量可能变化，直接重建模型绑定并同步各页显示
        self.model.set_table(self.table)
        self._refresh_header()
        self._refresh_structure_tab()
        self._update_actions_state()
        self._refresh_sql_candidates()
        self.bridge_dirty = True
        self.statusBar().showMessage("表结构已保存，原文件已备份为 .bak", 8000)

    def create_new_table(self) -> None:
        """
        新建 DBF 表并自动打开。

        @author user-lwl
        @Date 2026-12-14 18:18
        """
        dialog = NewTableDialog(self)
        if dialog.exec_() != dialog.Accepted:
            return
        folder = self.current_folder or str(self.settings.value("last/dir", ""))
        if not folder or not os.path.isdir(folder):
            folder = QFileDialog.getExistingDirectory(self, "选择保存目录")
            if not folder:
                return
        path = os.path.join(folder, dialog.table_name() + ".dbf")
        if os.path.exists(path):
            QMessageBox.warning(self, "新建表", "同名文件已存在，请更换名称")
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            table = DbfTable.create(path, dialog.result_fields(),
                                   encoding=dialog.encoding(), version=0x30)
            table.close()
        except (DbfError, OSError) as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "创建失败", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.load_folder(folder)
        self.open_file(path)
        self.statusBar().showMessage(f"已创建 {os.path.basename(path)}", 6000)

    # -------------------------------------------------- 系统集成
    def show_tools(self) -> None:
        """
        打开工具对话框，集中处理 .dbf 默认打开方式与本机安装/卸载。

        @author user-lwl
        @Date 2026-12-15 09:42
        """
        dialog = ToolsDialog(self)
        dialog.exec_()

    def show_about(self) -> None:
        """
        显示关于对话框。

        @author user-lwl
        @Date 2026-12-14 18:27
        """
        AboutDialog(self.VERSION, self).exec_()

    # -------------------------------------------------- 拖拽与关闭
    def dragEnterEvent(self, event) -> None:  # noqa: N802
        """
        接受拖入的 DBF 文件。

        @param event 拖拽事件
        @author user-lwl
        @Date 2026-12-14 18:28
        """
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else []
        if urls and any(url.toLocalFile().lower().endswith(".dbf") for url in urls):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        """
        打开拖入的第一个 DBF 文件。

        @param event 拖拽事件
        @author user-lwl
        @Date 2026-12-14 18:29
        """
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path.lower().endswith(".dbf"):
                self.open_file(path)
                event.acceptProposedAction()
                return

    def closeEvent(self, event) -> None:  # noqa: N802
        """
        退出前保存状态并关闭文件句柄。

        @param event 关闭事件
        @author user-lwl
        @Date 2026-12-14 18:30
        """
        self._save_state()
        self._close_current()
        super().closeEvent(event)
