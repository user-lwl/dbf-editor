# -*- coding: utf-8 -*-
"""
DBF 代码页映射与文本编码识别工具。

DBF 文件头第 29 字节记录语言驱动（Language Driver ID），本模块负责把该字节映射为
Python 编码名称，并在文件头信息不可靠（很多国产系统生成的 DBF 直接写 0x03）时，
通过样本字节做启发式探测，避免出现中文乱码。

@author user-lwl
@Date 2026-12-14 10:20
"""

from __future__ import annotations

# 语言驱动 ID -> (Python 编码名, 中文说明)
# 参考 dBASE / FoxPro 的语言驱动表
CODEPAGE_MAP: dict[int, tuple[str, str]] = {
    0x01: ("cp437", "DOS 美国/西欧"),
    0x02: ("cp850", "DOS 西欧"),
    0x03: ("cp1252", "Windows 西欧"),
    0x04: ("mac_roman", "Mac 罗马"),
    0x08: ("cp865", "DOS 北欧"),
    0x09: ("cp437", "DOS 荷兰"),
    0x0A: ("cp850", "DOS 荷兰"),
    0x0B: ("cp437", "DOS 挪威"),
    0x0D: ("cp437", "DOS 瑞典"),
    0x0E: ("cp850", "DOS 瑞典"),
    0x0F: ("cp437", "DOS 芬兰"),
    0x10: ("cp850", "DOS 芬兰"),
    0x11: ("cp437", "DOS 丹麦"),
    0x12: ("cp850", "DOS 丹麦"),
    0x13: ("cp437", "DOS 冰岛"),
    0x14: ("cp850", "DOS 冰岛"),
    0x15: ("cp437", "DOS 西班牙"),
    0x16: ("cp850", "DOS 西班牙"),
    0x17: ("cp437", "DOS 意大利"),
    0x18: ("cp850", "DOS 意大利"),
    0x19: ("cp437", "DOS 瑞士"),
    0x1A: ("cp850", "DOS 瑞士"),
    0x1B: ("cp437", "DOS 比利时"),
    0x1C: ("cp850", "DOS 比利时"),
    0x1D: ("cp437", "DOS 奥地利"),
    0x1E: ("cp850", "DOS 奥地利"),
    0x1F: ("cp852", "DOS 捷克"),
    0x22: ("cp852", "DOS 波兰"),
    0x23: ("cp852", "DOS 匈牙利"),
    0x24: ("cp852", "DOS 南斯拉夫"),
    0x25: ("cp869", "DOS 希腊"),
    0x26: ("cp866", "DOS 俄文"),
    0x37: ("cp850", "DOS 西欧"),
    0x40: ("cp852", "DOS 中欧"),
    0x4D: ("gbk", "简体中文 GBK"),
    0x4E: ("gbk", "简体中文"),
    0x4F: ("cp949", "韩文"),
    0x50: ("cp874", "泰文"),
    0x57: ("cp1252", "Windows ANSI"),
    0x58: ("cp1252", "Windows 西欧"),
    0x59: ("cp1252", "Windows 西欧"),
    0x64: ("cp852", "Windows 中欧"),
    0x65: ("cp865", "DOS 北欧"),
    0x66: ("cp866", "DOS 俄文"),
    0x67: ("cp861", "DOS 冰岛"),
    0x6A: ("cp737", "DOS 希腊"),
    0x6B: ("cp857", "DOS 土耳其"),
    0x78: ("cp950", "繁体中文 Big5"),
    0x79: ("cp949", "韩文"),
    0x7A: ("gbk", "简体中文 GBK"),
    0x7B: ("cp932", "日文"),
    0x7C: ("cp874", "泰文"),
    0x7D: ("cp1255", "Windows 希伯来"),
    0x7E: ("cp1256", "Windows 阿拉伯"),
    0x86: ("cp737", "DOS 希腊"),
    0x87: ("cp852", "DOS 中欧"),
    0x88: ("cp857", "DOS 土耳其"),
    0xC8: ("cp1250", "Windows 中欧"),
    0xC9: ("cp1251", "Windows 俄文"),
    0xCA: ("cp1254", "Windows 土耳其"),
    0xCB: ("cp1253", "Windows 希腊"),
    0xCC: ("cp1257", "Windows 波罗的海"),
    0xEE: ("cp1252", "Windows 西欧"),
}

# 中文编码使用的语言驱动值（用于新建表时回写文件头）
ENCODING_TO_LANGID: dict[str, int] = {
    "gbk": 0x4D,
    "gb18030": 0x4D,
    "utf-8": 0x00,
    "cp1252": 0x03,
    "cp950": 0x78,
    "cp932": 0x7B,
    "cp949": 0x79,
    "cp874": 0x50,
    "cp1250": 0xC8,
    "cp1251": 0xC9,
    "cp1253": 0xCB,
    "cp1254": 0xCA,
    "cp1257": 0xCC,
}

# 界面下拉框可选项：显示名称 -> Python 编码
ENCODING_CHOICES: list[tuple[str, str]] = [
    ("自动识别", "auto"),
    ("GBK", "gbk"),
    ("GB18030", "gb18030"),
    ("UTF-8", "utf-8"),
    ("Big5", "cp950"),
    ("Shift-JIS", "cp932"),
    ("EUC-KR", "cp949"),
    ("Windows-1252", "cp1252"),
    ("Windows-1251", "cp1251"),
    ("Windows-1250", "cp1250"),
    ("Windows-1254", "cp1254"),
    ("Windows-1253", "cp1253"),
    ("Windows-1255", "cp1255"),
    ("Windows-1256", "cp1256"),
]


def encoding_from_langid(langid: int) -> str | None:
    """
    根据语言驱动 ID 获取编码名。

    @param langid DBF 文件头第 29 字节的语言驱动 ID
    @return Python 编码名，未知时返回 None
    @author user-lwl
    @Date 2026-12-14 10:22
    """
    info = CODEPAGE_MAP.get(langid)
    return info[0] if info else None


def langid_from_encoding(encoding: str) -> int:
    """
    根据编码名获取应写入文件头的语言驱动 ID。

    @param encoding Python 编码名
    @return 语言驱动 ID，未知时返回 0
    @author user-lwl
    @Date 2026-12-14 10:22
    """
    return ENCODING_TO_LANGID.get(encoding, 0)


def _try_decode(data: bytes, encoding: str) -> bool:
    """
    尝试用指定编码严格解码，判断是否可行。

    @param data 待解码字节
    @param encoding 编码名
    @return 是否可成功解码
    @author user-lwl
    @Date 2026-12-14 10:24
    """
    try:
        data.decode(encoding)
        return True
    except (UnicodeDecodeError, LookupError):
        return False


def detect_encoding(sample: bytes, langid: int | None = None) -> str:
    """
    探测 DBF 文本字段的编码。

    判定顺序：UTF-8（含 BOM）→ GBK（含中文特征）→ 文件头语言驱动 → 西欧编码兜底。
    这样既尊重文件头声明，又能兼容"文件头写 0x03 但实际存 GBK"的国产 DBF。

    @param sample 文本字段样本字节（建议取字符型字段的实际内容）
    @param langid 文件头语言驱动 ID，可为 None
    @return Python 编码名
    @author user-lwl
    @Date 2026-12-14 10:26
    """
    if not sample:
        return encoding_from_langid(langid or 0) or "cp1252"

    # 去掉纯空格填充，避免空格干扰判断
    trimmed = sample.strip(b" \x00\r\n\x1a")
    if not trimmed:
        return encoding_from_langid(langid or 0) or "cp1252"

    # 1) UTF-8 带 BOM
    if trimmed.startswith(b"\xef\xbb\xbf"):
        return "utf-8"

    # 2) 纯 ASCII 时沿用文件头声明，便于后续写入
    if all(b < 0x80 for b in trimmed):
        return encoding_from_langid(langid or 0) or "cp1252"

    # 3) 优先按 UTF-8 判断（中文 GBK 数据几乎不可能通过 UTF-8 严格校验）
    if _try_decode(trimmed, "utf-8"):
        return "utf-8"

    # 4) 按 GBK 判断，命中率高且不会破坏中文
    if _try_decode(trimmed, "gbk"):
        return "gbk"

    # 5) 其他语言的数据库：信任文件头
    declared = encoding_from_langid(langid or 0)
    if declared and _try_decode(trimmed, declared):
        return declared

    # 6) 兜底：西欧编码，无法解码的字符用替换符显示，不抛异常
    return "cp1252"


def decode_text(data: bytes, encoding: str) -> str:
    """
    按指定编码解码文本，非法字节用替换符占位，保证界面不崩溃。

    @param data 原始字节
    @param encoding 编码名
    @return 解码后的字符串
    @author user-lwl
    @Date 2026-12-14 10:28
    """
    try:
        return data.decode(encoding)
    except (UnicodeDecodeError, LookupError):
        try:
            return data.decode("gbk", errors="replace")
        except LookupError:
            return data.decode("latin-1", errors="replace")


def encode_text(text: str, encoding: str, length: int) -> bytes:
    """
    按指定编码把文本编码为定长字节串，超长时按字符边界截断并补空格。

    @param text 待编码文本
    @param encoding 编码名
    @param length 字段长度（字节）
    @return 定长字节串
    @author user-lwl
    @Date 2026-12-14 10:30
    """
    text = text if text is not None else ""
    result = b""
    for ch in text:
        try:
            b = ch.encode(encoding)
        except (UnicodeEncodeError, LookupError):
            b = b"?"
        if len(result) + len(b) > length:
            break
        result += b
    if len(result) < length:
        result += b" " * (length - len(result))
    return result[:length]
