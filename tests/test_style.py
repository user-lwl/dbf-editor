# -*- coding: utf-8 -*-
"""
界面自适应尺寸与自绘样式测试。

覆盖：缩放系数计算（不同分辨率/缩放百分比）、样式表布局量换算、
数值框箭头自绘样式。

@author user-lwl
@Date 2026-12-14 20:55
"""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication  # noqa: E402

from app.ui import style  # noqa: E402
from app.ui.style import (  # noqa: E402
    DbfEditorStyle,
    build_qss,
    compute_ui_scale,
    scaled,
)


class UiScaleTest(unittest.TestCase):
    """
    缩放系数与样式表测试。

    @author user-lwl
    @Date 2026-12-14 20:56
    """

    @classmethod
    def setUpClass(cls) -> None:
        """
        创建离屏 QApplication。

        @author user-lwl
        @Date 2026-12-14 20:56
        """
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_small_screen_scale(self) -> None:
        """
        1366x768 一类的笔记本屏幕应缩小到 0.8 左右。

        @author user-lwl
        @Date 2026-12-14 20:57
        """
        self.assertAlmostEqual(compute_ui_scale(1280, 720), 0.8, places=2)
        self.assertAlmostEqual(compute_ui_scale(1366, 728), 0.809, places=2)

    def test_large_screen_keeps_design_scale(self) -> None:
        """
        大屏保持 1.0，不因分辨率高而无限放大。

        @author user-lwl
        @Date 2026-12-14 20:58
        """
        self.assertEqual(compute_ui_scale(1920, 1040), 1.0)
        self.assertEqual(compute_ui_scale(2560, 1400), 1.0)

    def test_high_dpi_scale(self) -> None:
        """
        高缩放下进一步收紧，避免字号臃肿。

        @author user-lwl
        @Date 2026-12-14 20:59
        """
        self.assertAlmostEqual(compute_ui_scale(1920, 1080, 2.0), 0.82, places=2)
        self.assertAlmostEqual(compute_ui_scale(1920, 1080, 1.5), 0.90, places=2)
        self.assertAlmostEqual(compute_ui_scale(1920, 1080, 1.25), 0.96, places=2)

    def test_minimum_scale(self) -> None:
        """
        极小屏幕不低于下限，保证仍可点击。

        @author user-lwl
        @Date 2026-12-14 21:00
        """
        self.assertEqual(compute_ui_scale(1024, 600), 0.72)
        self.assertEqual(compute_ui_scale(0, 0), 1.0)

    def test_scaled_helper(self) -> None:
        """
        scaled() 按全局系数换算尺寸。

        @author user-lwl
        @Date 2026-12-14 21:01
        """
        origin = style.UI_SCALE
        try:
            style.UI_SCALE = 0.8
            self.assertEqual(scaled(100), 80)
            self.assertEqual(scaled(1), 1)
            style.UI_SCALE = 1.0
            self.assertEqual(scaled(26), 26)
        finally:
            style.UI_SCALE = origin

    def test_qss_tokens_replaced(self) -> None:
        """
        样式表模板中的占位符必须全部替换干净。

        @author user-lwl
        @Date 2026-12-14 21:02
        """
        qss = build_qss(0.8)
        self.assertNotIn("@FONT@", qss)
        self.assertNotIn("@MONO_FONT@", qss)
        self.assertNotRegex(qss, r"%\d+%")
        # 0.8 倍时字号约 7.6pt
        self.assertIn("font-size: 7.6pt", qss)

    def test_apply_theme_uses_custom_style(self) -> None:
        """
        apply_theme 使用自绘样式，并写入缩放后的字号。

        @author user-lwl
        @Date 2026-12-14 21:04
        """
        style.apply_theme(self.app)
        # 设置样式表后 app.style() 会被 Qt 包装为 QStyleSheetStyle，
        # 这里通过模块内保留的引用确认自绘样式已安装
        self.assertIsInstance(style._APP_STYLE, DbfEditorStyle)
        qss = self.app.styleSheet()
        self.assertNotRegex(qss, r"%\d+%")
        self.assertGreaterEqual(style.ui_scale(), 0.72)
        self.assertLessEqual(style.ui_scale(), 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
