# -*- coding: utf-8 -*-
"""
程序入口：初始化 Qt、主题、单实例通信与命令行参数处理。

支持的启动方式：
    DbfEditor.exe                  打开空界面
    DbfEditor.exe D:\\data\\a.dbf   直接打开文件（文件关联默认方式）
    DbfEditor.exe --selftest       无界面自检（用于打包后验证，返回码 0 表示通过）

@author user-lwl
@Date 2026-12-14 18:40
"""

from __future__ import annotations

import os
import sys
import time


def _app_data_dir() -> str:
    """
    获取程序日志目录（当前用户的 LOCALAPPDATA\\DbfEditor）。

    @return 目录路径
    @author user-lwl
    @Date 2026-12-14 20:10
    """
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    directory = os.path.join(base, "DbfEditor")
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError:
        directory = os.path.expanduser("~")
    return directory


def _open_log_stream():
    """
    打开运行时日志流；日志不可写时退回空设备。

    某些受限环境（目录权限受限、被安全软件拦截）下文件句柄虽然打开成功，
    但真正写入时才报 OSError，进而让 print 抛异常、退出时 flush 失败导致
    进程以异常码结束，因此这里先试写一行确认句柄可用。

    @return 可用于替换 stdout/stderr 的输出流
    @author user-lwl
    @Date 2026-12-14 21:05
    """
    log_path = os.path.join(_app_data_dir(), "runtime.log")
    try:
        stream = open(log_path, "a", encoding="utf-8", buffering=1)
        # 试写一个换行，确认句柄真正可写（失败会抛 OSError）
        stream.write("\n")
        stream.flush()
        return stream
    except OSError:
        return open(os.devnull, "w", encoding="utf-8")


def _install_crash_guard() -> None:
    """
    安装全局异常钩子：把未处理异常写入日志并弹窗提示。

    打包为无控制台的 exe 后，Qt 槽函数中的异常若直接抛到 stderr 会导致进程
    静默退出（用户看到的就是"闪退"），因此必须先捕获再提示。

    @author user-lwl
    @Date 2026-12-14 20:12
    """
    import traceback

    log_path = os.path.join(_app_data_dir(), "error.log")

    def _hook(exc_type, exc_value, exc_tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n{text}")
        except OSError:
            pass
        try:
            from PyQt5.QtWidgets import QApplication, QMessageBox

            # 自检等无界面场景没有 QApplication，此时弹窗会触发 Qt 致命错误直接 abort
            if QApplication.instance() is not None:
                QMessageBox.critical(
                    None, "程序异常",
                    f"出现未处理的异常，程序已记录日志并继续运行：\n{log_path}\n\n"
                    f"{exc_type.__name__}: {exc_value}"
                )
        except Exception:
            pass

    sys.excepthook = _hook


def _ensure_package_path() -> None:
    """
    确保以源码方式运行时可导入 app 包。

    @author user-lwl
    @Date 2026-12-14 18:41
    """
    base = os.path.dirname(os.path.abspath(__file__))
    if base not in sys.path:
        sys.path.insert(0, base)


_ensure_package_path()

# 单实例通信使用的本地套接字名称
SINGLE_INSTANCE_KEY = "DbfEditor.SingleInstance.LWL"


def _handle_new_connection(server, window) -> None:
    """
    接收第二个实例传来的文件路径并在已打开的窗口中打开。

    @param server QLocalServer 实例
    @param window 主窗口
    @author user-lwl
    @Date 2026-12-14 18:42
    """
    from PyQt5.QtWidgets import QApplication

    socket = server.nextPendingConnection()
    if not socket:
        return
    socket.waitForReadyRead(300)
    payload = bytes(socket.readAll()).decode("utf-8", "replace").strip()
    socket.disconnectFromServer()
    if payload:
        path = payload.splitlines()[0].strip('"')
        if path and os.path.exists(path):
            window.open_file(path)
    window.setWindowState(window.windowState() & ~0x2)  # 取消最小化
    window.show()
    window.raise_()
    window.activateWindow()
    QApplication.processEvents()


def main(argv: list[str] | None = None) -> int:
    """
    程序主入口。

    @param argv 命令行参数，None 表示使用 sys.argv
    @return 进程退出码
    @author user-lwl
    @Date 2026-12-14 18:44
    """
    args = list(sys.argv[1:] if argv is None else argv)

    # 无控制台运行时 stdout/stderr 为 None，任何 print 都会抛异常导致闪退
    if sys.stdout is None or sys.stderr is None:
        stream = _open_log_stream()
        if sys.stdout is None:
            sys.stdout = stream
        if sys.stderr is None:
            sys.stderr = stream

    _install_crash_guard()

    if "--selftest" in args:
        from app.selftest import run_selftest

        return run_selftest()

    from PyQt5.QtCore import Qt, QTimer
    from PyQt5.QtNetwork import QLocalServer, QLocalSocket
    from PyQt5.QtWidgets import QApplication

    from app.ui.main_window import MainWindow
    from app.ui.style import apply_theme, make_app_icon

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setApplicationName("DBF 编辑器")
    app.setApplicationDisplayName("DBF 编辑器")
    app.setOrganizationName("LWL")
    app.setWindowIcon(make_app_icon(128))
    apply_theme(app)

    files = [arg for arg in args if not arg.startswith("-")]
    startup = files[0] if files else None

    # 已有实例在运行：把文件路径转发过去后退出
    probe = QLocalSocket()
    probe.connectToServer(SINGLE_INSTANCE_KEY)
    if probe.waitForConnected(300):
        probe.write((os.path.abspath(startup) if startup else "").encode("utf-8"))
        probe.flush()
        probe.waitForBytesWritten(500)
        probe.disconnectFromServer()
        return 0

    QLocalServer.removeServer(SINGLE_INSTANCE_KEY)
    server = QLocalServer()
    server.listen(SINGLE_INSTANCE_KEY)

    window = MainWindow(os.path.abspath(startup) if startup else None)
    server.newConnection.connect(lambda: _handle_new_connection(server, window))
    window.show()

    # 首次启动稍后提示可设置默认打开方式（仅未关联时提示一次）
    def _maybe_hint() -> None:
        try:
            from app import registry_assoc

            if registry_assoc.is_windows() and not registry_assoc.is_registered():
                window.statusBar().showMessage(
                    "提示：可点击右上角「工具」把本程序设为 .dbf 默认打开方式", 12000
                )
        except Exception:
            pass

    QTimer.singleShot(1200, _maybe_hint)
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
