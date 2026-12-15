# -*- coding: utf-8 -*-
"""
Windows 注册表关联与"一键安装"模块。

职责：
  * 把 .dbf 的默认打开方式指向本程序（仅写入 HKCU，无需管理员权限）；
  * 安装前备份原有的 .dbf 关联，卸载时可完整还原；
  * 提供安装到当前用户目录（%LOCALAPPDATA%\\Programs\\DbfEditor）与开始菜单快捷方式；
  * 通知资源管理器刷新文件关联图标。

@author user-lwl
@Date 2026-12-14 14:20
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

try:
    import winreg
except ImportError:  # 非 Windows 平台时不影响模块导入（便于测试）
    winreg = None  # type: ignore

PROG_ID = "DbfEditor.DbfFile"
APP_KEY_NAME = "DbfEditor.exe"
APP_DISPLAY_NAME = "DBF 编辑器"
TYPE_DISPLAY_NAME = "DBF 数据表"
BACKUP_ROOT = r"Software\DbfEditor\Backup"
# Win10/11 真正决定双击行为的用户选择项（优先级高于 Software\Classes）
FILE_EXTS_ROOT = r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.dbf"
USER_CHOICE_ROOT = FILE_EXTS_ROOT + r"\UserChoice"
OPENWITH_PROGIDS_ROOT = FILE_EXTS_ROOT + r"\OpenWithProgids"
UNINSTALL_ROOT = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\DbfEditor"

# 更名前（DbfReader 命名）的残留项：安装/卸载时一并清理，避免桌面与「打开方式」里还留着旧程序
LEGACY_PROG_ID = "DbfReader.DbfFile"
LEGACY_APP_KEY_NAME = "DbfReader.exe"
LEGACY_UNINSTALL_ROOT = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\DbfReader"
LEGACY_DISPLAY_NAMES = ("DBF 阅读器", "DbfReader")


def is_windows() -> bool:
    """
    当前系统是否为 Windows。

    @return 是否 Windows
    @author user-lwl
    @Date 2026-12-14 14:22
    """
    return os.name == "nt" and winreg is not None


def is_frozen() -> bool:
    """
    当前是否以打包后的 exe 运行。

    @return 是否冻结（PyInstaller 打包）
    @author user-lwl
    @Date 2026-12-14 14:23
    """
    return getattr(sys, "frozen", False)


def current_exe() -> str:
    """
    获取当前可执行文件路径（打包后为 exe，开发时为 python.exe）。

    @return 可执行文件路径
    @author user-lwl
    @Date 2026-12-14 14:24
    """
    return os.path.abspath(sys.executable)


def open_command(target_exe: str | None = None) -> str:
    """
    生成 shell/open/command 的完整命令行。

    @param target_exe 目标 exe 路径，None 表示当前程序
    @return 命令行字符串
    @author user-lwl
    @Date 2026-12-14 14:25
    """
    exe = target_exe or current_exe()
    if is_frozen():
        return f'"{exe}" "%1"'
    # 源码方式运行时用 python + main.py，方便开发阶段测试关联
    main_py = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "main.py")
    return f'"{exe}" "{main_py}" "%1"'


def install_dir() -> str:
    """
    本程序在用户目录下的安装路径。

    @return 安装目录
    @author user-lwl
    @Date 2026-12-14 14:26
    """
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Programs", "DbfEditor")


def installed_exe() -> str:
    """
    已安装版本的可执行文件路径。

    @return exe 路径
    @author user-lwl
    @Date 2026-12-14 14:27
    """
    return os.path.join(install_dir(), APP_KEY_NAME)


# ---------------------------------------------------------------- 注册表操作


def _set_value(root, path: str, name: str | None, value: str | bytes,
               value_type: int | None = None) -> None:
    """
    写入注册表值（默认按字符串写入）。

    @param root 根键
    @param path 子键路径
    @param name 值名称，None 表示默认值
    @param value 值内容
    @param value_type 值类型，None 表示 REG_SZ
    @author user-lwl
    @Date 2026-12-14 14:28
    """
    if value_type is None:
        value_type = winreg.REG_SZ
    with winreg.CreateKeyEx(root, path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name or "", 0, value_type, value)


def _get_value(root, path: str, name: str | None):
    """
    读取注册表字符串值。

    @param root 根键
    @param path 子键路径
    @param name 值名称
    @return 值内容，不存在返回 None
    @author user-lwl
    @Date 2026-12-14 14:29
    """
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ) as key:
            value, _type = winreg.QueryValueEx(key, name or "")
            return value
    except OSError:
        return None


def _delete_tree(root, path: str) -> None:
    """
    递归删除注册表键（不存在时忽略）。

    @param root 根键
    @param path 子键路径
    @author user-lwl
    @Date 2026-12-14 14:30
    """
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS) as key:
            while True:
                try:
                    sub = winreg.EnumKey(key, 0)
                except OSError:
                    break
                _delete_tree(root, f"{path}\\{sub}")
        winreg.DeleteKey(root, path)
    except OSError:
        pass


def _delete_value(root, path: str, name: str) -> None:
    """
    删除注册表键下的单个值（不存在时忽略）。

    @param root 根键
    @param path 子键路径
    @param name 值名称
    @author user-lwl
    @Date 2026-12-15 10:55
    """
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS) as key:
            winreg.DeleteValue(key, name)
    except OSError:
        pass


def _read_value_names(root, path: str) -> list[str]:
    """
    读取注册表键下全部值的名称。

    @param root 根键
    @param path 子键路径
    @return 值名称列表
    @author user-lwl
    @Date 2026-12-15 10:56
    """
    names: list[str] = []
    try:
        with winreg.OpenKey(root, path) as key:
            index = 0
            while True:
                try:
                    name, _data, _type = winreg.EnumValue(key, index)
                except OSError:
                    break
                names.append(name)
                index += 1
    except OSError:
        pass
    return names


def _backup_openwith_progids() -> None:
    """
    备份 FileExts 中 .dbf 的 OpenWithProgids 值名称。

    这些值会覆盖 Software\\Classes 的默认关联（实测 VFP 就是靠这里抢占双击），
    设置默认打开方式时需要临时清空，取消时再还原。

    @author user-lwl
    @Date 2026-12-15 10:57
    """
    names = _read_value_names(winreg.HKEY_CURRENT_USER, OPENWITH_PROGIDS_ROOT)
    _set_value(winreg.HKEY_CURRENT_USER, BACKUP_ROOT, "openwith_progids",
               json.dumps(names, ensure_ascii=False))


def _restore_openwith_progids() -> None:
    """
    还原 FileExts 中 .dbf 的 OpenWithProgids 值。

    @author user-lwl
    @Date 2026-12-15 10:58
    """
    raw = _get_value(winreg.HKEY_CURRENT_USER, BACKUP_ROOT, "openwith_progids")
    try:
        names = json.loads(str(raw)) if raw else []
    except (ValueError, TypeError):
        names = []
    for name in _read_value_names(winreg.HKEY_CURRENT_USER, OPENWITH_PROGIDS_ROOT):
        _delete_value(winreg.HKEY_CURRENT_USER, OPENWITH_PROGIDS_ROOT, name)
    for name in names:
        _set_value(winreg.HKEY_CURRENT_USER, OPENWITH_PROGIDS_ROOT, str(name), b"",
                   winreg.REG_NONE)


def _notify_shell() -> None:
    """
    通知资源管理器刷新文件关联（SHChangeNotify）。

    @author user-lwl
    @Date 2026-12-14 14:31
    """
    try:
        import ctypes

        SHCNE_ASSOCCHANGED = 0x08000000
        ctypes.windll.shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, 0, None, None)
    except Exception:
        pass


def user_choice_progid() -> str:
    """
    读取 Win10/11 记录在 UserChoice 中的 .dbf 默认程序 ProgID。

    @return ProgID，未设置时返回空串
    @author user-lwl
    @Date 2026-12-15 10:20
    """
    if not is_windows():
        return ""
    value = _get_value(winreg.HKEY_CURRENT_USER, USER_CHOICE_ROOT, "ProgId")
    return str(value) if value else ""


def association_state() -> str:
    """
    返回 .dbf 当前默认打开方式状态。

    返回值说明：
      * "default"：本程序是真正的默认打开方式；
      * "other"：系统里已有其它默认程序（UserChoice 指向别处）；
      * "none"：尚未设置默认打开方式。

    @return 状态字符串
    @author user-lwl
    @Date 2026-12-15 10:21
    """
    if not is_windows():
        return "none"
    choice = user_choice_progid()
    if choice:
        return "default" if choice == PROG_ID else "other"
    # UserChoice 不存在时，系统会参考 FileExts 的 OpenWithProgids；
    # 若其中还有其它程序（例如 VFP 残留），双击仍会由那个程序打开。
    progids = [name for name in
               _read_value_names(winreg.HKEY_CURRENT_USER, OPENWITH_PROGIDS_ROOT)
               if name]
    others = [name for name in progids if name != PROG_ID]
    if others:
        return "other"
    if PROG_ID in progids:
        return "default"
    value = _get_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf", None)
    return "default" if value == PROG_ID else "none"


def is_registered() -> bool:
    """
    判断 .dbf 当前是否真正由本程序默认打开。

    @return 是否已关联
    @author user-lwl
    @Date 2026-12-14 14:32
    """
    if association_state() != "default":
        return False
    command = _get_value(winreg.HKEY_CURRENT_USER,
                         rf"Software\Classes\{PROG_ID}\shell\open\command", None)
    return bool(command)


def register_open_with(target_exe: str | None = None) -> str:
    """
    把本程序登记到「打开方式」列表，但不改变 .dbf 默认打开方式。

    @param target_exe 指定登记的 exe 路径，None 表示当前程序
    @return 登记使用的 exe 路径
    @author user-lwl
    @Date 2026-12-15 14:10
    """
    if not is_windows():
        raise RuntimeError("仅支持 Windows 系统")
    exe = os.path.abspath(target_exe or current_exe())
    if target_exe is None and not is_frozen():
        exe = current_exe()
    # 显式传入目标 exe（如安装后的程序）时直接调用；源码运行时才带 main.py 参数
    if target_exe is None and not is_frozen():
        command_line = open_command(exe)
    else:
        command_line = f'"{exe}" "%1"'

    _set_value(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{PROG_ID}", None,
               TYPE_DISPLAY_NAME)
    _set_value(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{PROG_ID}\DefaultIcon", None,
               f'"{exe}",0')
    _set_value(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{PROG_ID}\shell", None, "open")
    _set_value(winreg.HKEY_CURRENT_USER,
               rf"Software\Classes\{PROG_ID}\shell\open\command", None,
               command_line)

    app_key = rf"Software\Classes\Applications\{APP_KEY_NAME}"
    _set_value(winreg.HKEY_CURRENT_USER, app_key, "FriendlyAppName", APP_DISPLAY_NAME)
    _set_value(winreg.HKEY_CURRENT_USER, rf"{app_key}\shell\open\command", None,
               command_line)
    _set_value(winreg.HKEY_CURRENT_USER, rf"{app_key}\SupportedTypes\.dbf", None, "")

    _set_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf\OpenWithProgids",
               PROG_ID, b"", winreg.REG_NONE)
    _set_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf\OpenWithList", None,
               APP_KEY_NAME)
    _set_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf\OpenWithList\a", None,
               APP_KEY_NAME)
    _notify_shell()
    return exe


def register_file_association(target_exe: str | None = None) -> str:
    """
    把 .dbf 默认打开方式设置为本程序，并登记"打开方式"列表。

    @param target_exe 指定关联的 exe 路径，None 表示当前程序
    @return 关联使用的 exe 路径
    @author user-lwl
    @Date 2026-12-14 14:34
    """
    if not is_windows():
        raise RuntimeError("仅支持 Windows 系统")
    exe = register_open_with(target_exe)

    # 备份原有 .dbf 关联，供取消关联时还原
    previous = _get_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf", None)
    if previous is not None:
        _set_value(winreg.HKEY_CURRENT_USER, BACKUP_ROOT, "dbf_progid", str(previous))
    else:
        _set_value(winreg.HKEY_CURRENT_USER, BACKUP_ROOT, "dbf_progid", "")

    _set_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf", None, PROG_ID)

    # FileExts 的 OpenWithProgids 会压过 Classes 默认值（VFP 等程序就靠它抢占双击），
    # 先备份再清空，只保留本程序，确保双击真的用本程序打开
    _backup_openwith_progids()
    for name in _read_value_names(winreg.HKEY_CURRENT_USER, OPENWITH_PROGIDS_ROOT):
        _delete_value(winreg.HKEY_CURRENT_USER, OPENWITH_PROGIDS_ROOT, name)
    _set_value(winreg.HKEY_CURRENT_USER, OPENWITH_PROGIDS_ROOT, PROG_ID, b"",
               winreg.REG_NONE)
    # Win10/11 的 UserChoice 优先级最高；删除它才能让上面的关联生效。
    # 不直接伪造 UserChoice（需要系统私有哈希），删除后资源管理器会回退到 Classes。
    _delete_tree(winreg.HKEY_CURRENT_USER, USER_CHOICE_ROOT)
    _notify_shell()
    return exe


def unregister_file_association() -> None:
    """
    取消本程序的 .dbf 关联，并尽量还原原来的默认程序。

    @author user-lwl
    @Date 2026-12-14 14:36
    """
    if not is_windows():
        return
    previous = _get_value(winreg.HKEY_CURRENT_USER, BACKUP_ROOT, "dbf_progid")
    current = _get_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf", None)
    # UserChoice 指向本程序时先删除，系统才会回退到还原后的 Classes 关联
    if user_choice_progid() == PROG_ID:
        _delete_tree(winreg.HKEY_CURRENT_USER, USER_CHOICE_ROOT)
    # 仅当 .dbf 当前仍由本程序接管时才还原，避免覆盖用户后来选择的其它程序
    if current == PROG_ID:
        if previous:
            _set_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf", None,
                       str(previous))
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf", 0,
                                    winreg.KEY_ALL_ACCESS) as key:
                    # 仅删除默认值，保留系统/其他程序登记的 ProgID
                    winreg.DeleteValue(key, "")
            except OSError:
                pass

    for path in (
        rf"Software\Classes\{PROG_ID}",
        rf"Software\Classes\Applications\{APP_KEY_NAME}",
    ):
        _delete_tree(winreg.HKEY_CURRENT_USER, path)
    for path, name in (
        (r"Software\Classes\.dbf\OpenWithProgids", PROG_ID),
        (r"Software\Classes\.dbf\OpenWithList\a", None),
        (r"Software\Classes\.dbf\OpenWithList", None),
    ):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_ALL_ACCESS) as key:
                winreg.DeleteValue(key, name or "")
        except OSError:
            pass
    # 还原 FileExts 中 .dbf 的 OpenWithProgids（设置默认时被临时清空）
    _restore_openwith_progids()
    _notify_shell()


def unregister_open_with() -> None:
    """
    移除本程序在「打开方式」列表中的登记，不改变 .dbf 默认打开方式。

    @author user-lwl
    @Date 2026-12-15 14:12
    """
    if not is_windows():
        return
    _delete_tree(winreg.HKEY_CURRENT_USER, rf"Software\Classes\Applications\{APP_KEY_NAME}")
    _delete_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf\OpenWithProgids",
                  PROG_ID)
    if _get_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf\OpenWithList",
                  None) == APP_KEY_NAME:
        _delete_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf\OpenWithList", "")
    _delete_value(winreg.HKEY_CURRENT_USER,
                  r"Software\Classes\.dbf\OpenWithList\a", "")
    # FileExts 中只移除本程序条目，其它程序的关联保持不动
    _delete_value(winreg.HKEY_CURRENT_USER, OPENWITH_PROGIDS_ROOT, PROG_ID)
    # 默认打开方式仍指向本程序时保留 ProgID，避免把当前关联弄坏
    if association_state() != "default":
        _delete_tree(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{PROG_ID}")
    _notify_shell()


# ---------------------------------------------------------------- 安装/卸载


def _create_shortcut(link_path: str, target: str) -> None:
    """
    通过 PowerShell 创建 .lnk 快捷方式（无需额外依赖）。

    @param link_path 快捷方式路径
    @param target 目标 exe 路径
    @author user-lwl
    @Date 2026-12-14 14:38
    """
    os.makedirs(os.path.dirname(link_path), exist_ok=True)
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{link_path}'); "
        f"$s.TargetPath = '{target}'; "
        f"$s.WorkingDirectory = '{os.path.dirname(target)}'; "
        f"$s.IconLocation = '{target},0'; "
        f"$s.Description = '{APP_DISPLAY_NAME}'; "
        "$s.Save()"
    )
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _shortcut_paths() -> list[str]:
    """
    当前程序在开始菜单与桌面上的快捷方式路径。

    @return 快捷方式路径列表
    @author user-lwl
    @Date 2026-12-15 18:10
    """
    start_menu = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows",
                              "Start Menu", "Programs")
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    return [os.path.join(start_menu, f"{APP_DISPLAY_NAME}.lnk"),
            os.path.join(desktop, f"{APP_DISPLAY_NAME}.lnk")]


def _legacy_shortcut_paths() -> list[str]:
    """
    更名前各显示名称对应的快捷方式路径，用于安装/卸载时清理旧版本。

    @return 快捷方式路径列表
    @author user-lwl
    @Date 2026-12-15 18:11
    """
    start_menu = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows",
                              "Start Menu", "Programs")
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    paths: list[str] = []
    for name in LEGACY_DISPLAY_NAMES:
        paths.append(os.path.join(start_menu, f"{name}.lnk"))
        paths.append(os.path.join(desktop, f"{name}.lnk"))
    return paths


def _remove_legacy_entries() -> None:
    """
    清理更名前（DbfReader 命名）留下的注册表项、安装目录与快捷方式。

    程序从 DBF 阅读器改名为 DBF 编辑器后，旧的 ProgID、卸载登记、安装目录
    仍然存在，会让「打开方式」里出现两个同名程序、双击仍拉起旧版程序，
    因此安装与卸载时一并清理。

    @author user-lwl
    @Date 2026-12-15 18:12
    """
    if not is_windows():
        return
    import shutil

    # 旧 ProgID 与「打开方式」登记
    _delete_tree(winreg.HKEY_CURRENT_USER, rf"Software\Classes\{LEGACY_PROG_ID}")
    _delete_tree(winreg.HKEY_CURRENT_USER,
                 rf"Software\Classes\Applications\{LEGACY_APP_KEY_NAME}")
    _delete_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf\OpenWithProgids",
                  LEGACY_PROG_ID)
    _delete_value(winreg.HKEY_CURRENT_USER, OPENWITH_PROGIDS_ROOT, LEGACY_PROG_ID)
    # 默认关联仍指向旧 ProgID 时先清空，避免指向已被删除的旧程序
    if _get_value(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf", None) == LEGACY_PROG_ID:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\.dbf", 0,
                                winreg.KEY_ALL_ACCESS) as key:
                winreg.DeleteValue(key, "")
        except OSError:
            pass
    if user_choice_progid() == LEGACY_PROG_ID:
        _delete_tree(winreg.HKEY_CURRENT_USER, USER_CHOICE_ROOT)
    # 旧卸载登记项与安装目录
    _delete_tree(winreg.HKEY_CURRENT_USER, LEGACY_UNINSTALL_ROOT)
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    legacy_dir = os.path.join(base, "Programs", "DbfReader")
    if os.path.isdir(legacy_dir):
        shutil.rmtree(legacy_dir, ignore_errors=True)
    # 旧名称的快捷方式
    for link in _legacy_shortcut_paths():
        try:
            if os.path.exists(link):
                os.remove(link)
        except OSError:
            pass
    _notify_shell()


def install_to_local_appdata(source_exe: str | None = None) -> str:
    """
    把当前 exe 安装到用户目录，并创建开始菜单/桌面快捷方式。

    安装会把程序登记到「打开方式」列表，但不会修改 .dbf 默认打开方式；
    默认程序必须由用户在工具页显式设置。

    @param source_exe 源 exe，None 表示当前程序（必须是打包后的 exe）
    @return 安装后的 exe 路径
    @author user-lwl
    @Date 2026-12-14 14:40
    """
    if not is_frozen() and source_exe is None:
        raise RuntimeError(f"请使用打包后的 {APP_KEY_NAME} 执行安装")
    source = os.path.abspath(source_exe or current_exe())
    destination = installed_exe()
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    if os.path.normcase(source) != os.path.normcase(destination):
        # 等待自身文件句柄释放后再覆盖（同版本覆盖时忽略错误）
        try:
            import shutil

            shutil.copy2(source, destination)
        except PermissionError:
            pass

    # 先清理更名前版本留下的安装，避免出现两个同名程序
    _remove_legacy_entries()
    for link in _shortcut_paths():
        folder = os.path.dirname(link)
        if folder and os.path.isdir(folder):
            _create_shortcut(link, destination)

    _set_value(winreg.HKEY_CURRENT_USER, UNINSTALL_ROOT,
               "DisplayName", APP_DISPLAY_NAME)
    _set_value(winreg.HKEY_CURRENT_USER, UNINSTALL_ROOT,
               "InstallLocation", os.path.dirname(destination))
    # 登记到「打开方式」列表，便于用户在系统里选择本程序；不改变默认程序
    register_open_with(destination)
    return destination


def uninstall_from_local_appdata() -> None:
    """
    卸载本机安装：删除快捷方式、卸载登记项和安装目录中的程序文件。

    注意：本操作不影响 .dbf 默认打开方式；如需取消关联请使用
    「取消并还原默认打开方式」。

    @author user-lwl
    @Date 2026-12-14 14:42
    """
    if not is_windows():
        return
    # 同时清理改名前的历史快捷方式，避免升级后残留
    for link in _shortcut_paths() + _legacy_shortcut_paths():
        try:
            if os.path.exists(link):
                os.remove(link)
        except OSError:
            pass
    _delete_tree(winreg.HKEY_CURRENT_USER, UNINSTALL_ROOT)
    # 只移除安装时登记的「打开方式」条目，默认程序保持用户选择不变
    unregister_open_with()
    _remove_install_files()
    _remove_legacy_entries()


def _remove_install_files() -> None:
    """
    删除安装目录中的程序文件。

    如果当前正运行安装目录里的 exe，程序文件无法自我删除，
    改为启动一个隐藏的 cmd，在进程退出后删除 exe 与安装目录。

    @author user-lwl
    @Date 2026-12-15 10:30
    """
    target_dir = install_dir()
    if not os.path.isdir(target_dir):
        return
    exe = installed_exe()
    running = os.path.normcase(current_exe())
    if os.path.normcase(exe) != running:
        try:
            import shutil

            shutil.rmtree(target_dir, ignore_errors=True)
        except Exception:
            pass
        return
    # 延迟删除正在运行的 exe 及其目录（CREATE_NO_WINDOW 避免弹出黑窗口）
    command = (f'ping -n 3 127.0.0.1 >nul & del /f /q "{exe}" '
               f'& rmdir /s /q "{target_dir}"')
    try:
        subprocess.Popen(["cmd", "/c", command], creationflags=0x08000000)
    except Exception:
        pass


def is_installed() -> bool:
    """
    判断是否已安装到用户目录。

    以「应用和功能」卸载登记项为准：卸载后即使安装目录还没删净，
    也会立即显示为未安装。

    @return 是否已安装
    @author user-lwl
    @Date 2026-12-14 14:43
    """
    if not is_windows():
        return False
    value = _get_value(winreg.HKEY_CURRENT_USER, UNINSTALL_ROOT, "DisplayName")
    return bool(value)
