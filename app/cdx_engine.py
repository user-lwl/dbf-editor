# -*- coding: utf-8 -*-
"""
Visual FoxPro 复合索引文件（.cdx）读写引擎。

设计目标：让不熟悉 VFP 索引命令的用户也能安全地查看与维护索引。
  * 读取：解析 .cdx 的标签目录与 B+ 树，得到索引名、键表达式、顺序、唯一、条目数；
  * 写入：按简化后的索引定义（单字段 + 可选 UPPER + 唯一 + 忽略空值）重建整个
    .cdx 文件，写入前把原文件备份为 .cdx.bak，因此即使索引写入失败也不会影响
    DBF 中的数据（索引随时可由 VFP 或本程序重建）。

CDX 结构与 Visual FoxPro 保持一致：
  * 文件头固定 1024 字节：前 512 字节为目录标签头，后 512 字节为表达式池；
  * 每个索引标签占 1024 字节（标签头 + 表达式池），其后紧跟该标签的 B+ 树页面；
  * 页面固定 512 字节，叶子页类型 2、分支页类型 0，根页额外置位 0x01；
  * 页面内的页类型、条目数、左右兄弟页为小端；标签头与页内「记录号 + 子页偏移」
    为大端（与 VFP 的磁盘格式一致）。
  * 索引键按机器排序规则（machine collation）即字节序比较，因此字符型字段直接
    使用原始字节，不经过任何编码转换，中文（GBK）数据不会出现乱码或排序错误。

@author user-lwl
@Date 2026-12-24 09:30
"""

from __future__ import annotations

import math
import os
import re
import shutil
import struct
from dataclasses import dataclass

# 索引页大小（VFP 固定 512 字节）
CDX_PAGE_SIZE = 512
# 叶子页可容纳「条目信息 + 键数据」的字节数（页头固定 24 字节）
CDX_LEAF_CAPACITY = CDX_PAGE_SIZE - 24
# VFP 单个索引键的最大长度
CDX_MAX_KEY_LENGTH = 240
# 索引标签名长度（VFP 限制 10 个字符）
CDX_TAG_NAME_LENGTH = 10
# 目录树中标签名的键长度
CDX_DIRECTORY_KEY_LENGTH = 10
# 索引文件的页类型
PAGE_TYPE_BRANCH = 0
PAGE_TYPE_LEAF = 2
PAGE_ROOT_FLAG = 0x01

# 可作为索引键的字段类型 -> 中文说明（备注、通用等变长类型不能直接建索引）
INDEXABLE_TYPES: dict[str, str] = {
    "C": "字符",
    "N": "数值",
    "F": "浮点",
    "I": "整型",
    "D": "日期",
    "L": "逻辑",
    "T": "日期时间",
}

# 空值判断时视为「空白」的字节集合
_BLANK_BYTES = b" \x00"


class CdxError(Exception):
    """CDX 索引读写异常。"""


@dataclass
class CdxTag:
    """
    已存在于 .cdx 中的索引标签（只读解析结果）。

    @author user-lwl
    @Date 2026-12-24 09:36
    """

    name: str
    key_expr: str
    filter_expr: str
    unique: bool
    descending: bool
    key_length: int
    entry_count: int

    @property
    def order_text(self) -> str:
        """
        排序方向的展示文字。

        @return 升序 / 降序
        @author user-lwl
        @Date 2026-12-24 09:38
        """
        return "降序" if self.descending else "升序"

    @property
    def kind_text(self) -> str:
        """
        键类型的展示文字。

        @return 字符键（字符型）、数值键（数值/日期等）或空
        @author user-lwl
        @Date 2026-12-24 09:40
        """
        if self.key_length == 10:
            return "字符键"
        if self.key_length in {4, 8}:
            return "数值键"
        return ""


@dataclass
class CdxIndexSpec:
    """
    面向用户的简化索引定义：一个字段 + 可选大写转换 + 唯一 + 忽略空值。

    与 VFP 的 INDEX ON 命令对应关系：
        name  -> TAG <name>
        field -> 键表达式（upper 时为大写转换后的字段，即 UPPER(field)）
        unique -> UNIQUE
        skip_empty -> FOR NOT EMPTY(field)

    @author user-lwl
    @Date 2026-12-24 09:42
    """

    name: str
    field: str
    upper: bool = False
    unique: bool = False
    skip_empty: bool = False

    @property
    def key_expr(self) -> str:
        """
        写入 .cdx 的键表达式文本。

        @return 形如 NAME 或 UPPER(NAME) 的表达式
        @author user-lwl
        @Date 2026-12-24 09:44
        """
        return f"UPPER({self.field})" if self.upper else self.field

    @property
    def filter_expr(self) -> str:
        """
        写入 .cdx 的筛选表达式文本。

        @return 形如 NOT EMPTY(NAME) 的表达式，未启用时为空串
        @author user-lwl
        @Date 2026-12-24 09:45
        """
        return f"NOT EMPTY({self.field})" if self.skip_empty else ""

    def describe(self) -> str:
        """
        生成供界面展示的一行说明。

        @return 形如 UPPER(NAME) · 唯一 · 忽略空值 的文本
        @author user-lwl
        @Date 2026-12-24 09:46
        """
        parts = [self.key_expr]
        if self.unique:
            parts.append("唯一")
        if self.skip_empty:
            parts.append("忽略空值")
        return " · ".join(parts)


# ---------------------------------------------------------------- 路径与名称


def cdx_path_for(dbf_path: str) -> str:
    """
    计算与 DBF 同名的结构复合索引文件路径（默认小写扩展名）。

    @param dbf_path DBF 文件路径
    @return 索引文件路径
    @author user-lwl
    @Date 2026-12-24 09:48
    """
    base, ext = os.path.splitext(dbf_path)
    return base + (".CDX" if ext.isupper() else ".cdx")


def find_cdx(dbf_path: str) -> str | None:
    """
    查找当前表的结构复合索引文件（兼容大写扩展名）。

    @param dbf_path DBF 文件路径
    @return 索引文件路径，不存在时返回 None
    @author user-lwl
    @Date 2026-12-24 09:50
    """
    base, _ext = os.path.splitext(dbf_path)
    for candidate in (base + ".cdx", base + ".CDX"):
        if os.path.exists(candidate):
            return candidate
    return None


def validate_tag_name(name: str, existing: list[str] | None = None) -> str:
    """
    校验索引标签名并将其规范为大写。

    @param name 用户输入的名称
    @param existing 已存在的索引名列表（大小写不敏感比较）
    @return 规范化后的大写名称
    @raise CdxError 名称不合法或重复时抛出，消息可直接展示给用户
    @author user-lwl
    @Date 2026-12-24 09:52
    """
    text = (name or "").strip().upper()
    if not text:
        raise CdxError("索引名不能为空")
    if len(text) > CDX_TAG_NAME_LENGTH:
        raise CdxError(f"索引名「{text}」超过 {CDX_TAG_NAME_LENGTH} 个字符（VFP 限制）")
    if not all(ch.isascii() and (ch.isalnum() or ch == "_") for ch in text):
        raise CdxError(f"索引名「{text}」只能使用英文字母、数字和下划线")
    if not (text[0].isascii() and (text[0].isalpha() or text[0] == "_")):
        raise CdxError(f"索引名「{text}」必须以英文字母或下划线开头")
    for item in existing or []:
        if item.upper() == text:
            raise CdxError(f"索引名「{text}」已存在")
    return text


# ---------------------------------------------------------------- 键编码


def _numeric_key(value: float) -> bytes:
    """
    把双精度浮点数转换成 VFP 的 8 字节可排序键。

    正数把最高位置 1，负数整体取反，使字节序比较结果与数值大小一致。

    @param value 数值
    @return 8 字节键
    @author user-lwl
    @Date 2026-12-24 09:54
    """
    packed = struct.pack(">d", value)
    if packed[0] & 0x80:
        return bytes(byte ^ 0xFF for byte in packed)
    return bytes([packed[0] | 0x80]) + packed[1:]


def _julian_day(year: int, month: int, day: int) -> int:
    """
    公历日期转儒略日序号（与 VFP 的日期键一致）。

    @param year 年
    @param month 月
    @param day 日
    @return 儒略日序号
    @author user-lwl
    @Date 2026-12-24 09:56
    """
    a = (14 - month) // 12
    y = year + 4800 - a
    m = month + 12 * a - 3
    return (day + (153 * m + 2) // 5 + 365 * y + y // 4 - y // 100 + y // 400 - 32045)


def _date_bytes_key(chunk: bytes) -> bytes:
    """
    日期字段（YYYYMMDD 文本）转 8 字节数值键。

    @param chunk 8 字节原始字段内容
    @return 8 字节键，空日期按 0 处理
    @author user-lwl
    @Date 2026-12-24 09:58
    """
    try:
        year = int(chunk[0:4])
        month = int(chunk[4:6])
        day = int(chunk[6:8])
    except (ValueError, IndexError):
        return _numeric_key(0.0)
    if month == 0 or day == 0:
        return _numeric_key(0.0)
    return _numeric_key(float(_julian_day(year, month, day)))


def _numeric_field_key(chunk: bytes) -> bytes:
    """
    数值/浮点字段（文本形式）转 8 字节数值键。

    @param chunk 原始字段内容
    @return 8 字节键，空值按 0 处理，溢出（****）按正无穷处理（与 VFP 一致）
    @author user-lwl
    @Date 2026-12-24 10:00
    """
    text = chunk.strip()
    if not text:
        return _numeric_key(0.0)
    try:
        return _numeric_key(float(text))
    except ValueError:
        return _numeric_key(math.inf)


def _integer_field_key(chunk: bytes) -> bytes:
    """
    整型字段（4 字节小端有符号整数）转 4 字节偏置大端键。

    @param chunk 原始字段内容
    @return 4 字节键
    @author user-lwl
    @Date 2026-12-24 10:02
    """
    value = int.from_bytes(chunk[:4].ljust(4, b"\x00"), "little", signed=True)
    return ((value + 0x80000000) & 0xFFFFFFFF).to_bytes(4, "big")


def _datetime_field_key(chunk: bytes) -> bytes:
    """
    日期时间字段（儒略日 + 毫秒）转 8 字节数值键。

    @param chunk 原始字段内容
    @return 8 字节键
    @author user-lwl
    @Date 2026-12-24 10:04
    """
    if len(chunk) < 8:
        return _numeric_key(0.0)
    julian, milliseconds = struct.unpack("<ii", chunk[:8])
    if julian == 0:
        return _numeric_key(0.0)
    seconds = julian * 86400 + (milliseconds + 500) // 1000
    return _numeric_key(seconds * (1.0 / 86400.0))


def _key_encoder(field_type: str, length: int) -> tuple:
    """
    按字段类型返回（键编码函数, 键长度, 尾部填充字节）。

    @param field_type 字段类型字符
    @param length 字段长度
    @return (编码函数, 键长度, 填充字节)
    @author user-lwl
    @Date 2026-12-24 10:06
    """
    if field_type in {"C", "V"}:
        width = min(length, CDX_MAX_KEY_LENGTH)
        return (lambda chunk: chunk[:width].ljust(width, b" "), width, b" ")
    if field_type in {"N", "F"}:
        return (_numeric_field_key, 8, b"\x00")
    if field_type == "I":
        return (_integer_field_key, 4, b"\x00")
    if field_type == "D":
        return (_date_bytes_key, 8, b"\x00")
    if field_type == "L":
        return (lambda chunk: b"T" if chunk[:1] in (b"T", b"t", b"Y", b"y") else b"F",
                1, b" ")
    if field_type == "T":
        return (_datetime_field_key, 8, b"\x00")
    raise CdxError(f"字段类型 {field_type} 不能作为索引键")


def _is_empty_value(field_type: str, chunk: bytes) -> bool:
    """
    按 VFP 的 EMPTY() 语义判断字段值是否为空（供「忽略空值」筛选使用）。

    @param field_type 字段类型字符
    @param chunk 原始字段内容
    @return 是否为空值
    @author user-lwl
    @Date 2026-12-24 10:08
    """
    if field_type == "I":
        return int.from_bytes(chunk[:4].ljust(4, b"\x00"), "little", signed=True) == 0
    if field_type == "D":
        return not chunk.strip(b" 0\x00")
    if field_type == "L":
        return chunk[:1] in {b"?", b" ", b"\x00", b""}
    if field_type == "T":
        return not chunk[:8].strip(b"\x00")
    if field_type in {"N", "F"}:
        text = chunk.strip()
        if not text:
            return True
        try:
            return float(text) == 0.0
        except ValueError:
            return False
    return not chunk.strip(_BLANK_BYTES)


# ASCII 大写转换表（仅 a-z 转 A-Z，其余字节保持原值）
_UPPER_TABLE = bytes(
    (byte - 0x20) if 0x61 <= byte <= 0x7A else byte for byte in range(256)
)


def _upper_bytes(chunk: bytes) -> bytes:
    """
    对字符型键做 ASCII 大写转换（UPPER 的简化实现）。

    仅转换 a-z，中文字节（>=0x80）保持不变，正好与 VFP 机器排序规则下
    GBK/UTF-8 文本的大写结果一致；带重音的西欧字符按字节保留原样。

    @param chunk 原始字节
    @return 大写后的字节
    @author user-lwl
    @Date 2026-12-24 10:10
    """
    return chunk.translate(_UPPER_TABLE)


# ---------------------------------------------------------------- DBF 原始数据读取


class _DbfSource:
    """
    CDX 生成用的 DBF 只读访问器。

    直接用二进制方式读取记录原始字节，避免字符编码转换影响索引键；
    与 DbfTable 解耦，便于单独测试，也不会干扰主窗口已打开的表句柄。

    @author user-lwl
    @Date 2026-12-24 10:12
    """

    def __init__(self, path: str) -> None:
        """
        打开 DBF 并解析字段布局。

        @param path DBF 文件路径
        @raise CdxError 文件不存在或结构异常时抛出
        @author user-lwl
        @Date 2026-12-24 10:14
        """
        self.path = path
        try:
            self._fh = open(path, "rb")
        except OSError as exc:
            raise CdxError(f"无法打开数据表：{path}（{exc}）") from exc
        try:
            head = self._fh.read(32)
            if len(head) < 32:
                raise CdxError("文件过小，不是有效的 DBF 文件")
            self.record_count = struct.unpack("<I", head[4:8])[0]
            self.header_length = struct.unpack("<H", head[8:10])[0]
            self.record_length = struct.unpack("<H", head[10:12])[0]
            if self.header_length < 33 or self.record_length < 1:
                raise CdxError("DBF 文件头损坏：表头长度或记录长度非法")
            self.fields: dict[str, tuple[str, int, int]] = {}
            self._fh.seek(32)
            raw = self._fh.read(max(0, self.header_length - 32))
            position = 0
            offset = 1  # 每条记录第 0 字节为删除标记
            while position + 32 <= len(raw) and raw[position] != 0x0D:
                block = raw[position:position + 32]
                name = block[:11].split(b"\x00")[0].decode("latin-1").strip().upper()
                field_type = chr(block[11]) if block[11] else "C"
                length = max(1, block[16])
                if name:
                    self.fields[name] = (field_type, offset, length)
                offset += length
                position += 32
            if not self.fields:
                raise CdxError("未能解析出任何字段，可能不是标准 DBF 文件")
        except Exception:
            self._fh.close()
            raise

    def record(self, index: int) -> bytes | None:
        """
        读取一条原始记录。

        @param index 记录序号（从 0 开始）
        @return 记录字节，越界或读取不足时返回 None
        @author user-lwl
        @Date 2026-12-24 10:16
        """
        if index < 0 or index >= self.record_count:
            return None
        self._fh.seek(self.header_length + index * self.record_length)
        data = self._fh.read(self.record_length)
        return data if len(data) == self.record_length else None

    def close(self) -> None:
        """
        关闭文件句柄。

        @author user-lwl
        @Date 2026-12-24 10:18
        """
        try:
            self._fh.close()
        except OSError:
            pass

    def __enter__(self) -> "_DbfSource":
        """
        支持 with 语法。

        @return 自身
        @author user-lwl
        @Date 2026-12-24 10:20
        """
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        """
        退出 with 时关闭文件。

        @param exc_type 异常类型
        @param exc 异常对象
        @param tb 调用栈
        @author user-lwl
        @Date 2026-12-24 10:20
        """
        self.close()


# ---------------------------------------------------------------- 写入：B+ 树


def _pack_leaf(buffer: bytearray, offset: int, items: list[tuple[int, int, int, bytes]],
               key_length: int, recno_bits: int, info_bytes: int) -> None:
    """
    序列化一个叶子页。

    @param buffer 目标缓冲区
    @param offset 页起始偏移
    @param items (记录号, 前缀重复长度, 尾部裁剪长度, 键片段) 列表
    @param key_length 键长度
    @param recno_bits 记录号占用位数
    @param info_bytes 每个条目信息占用的字节数
    @author user-lwl
    @Date 2026-12-24 10:22
    """
    dup_bits = trail_bits = key_length.bit_length()
    key_total = sum(len(item[3]) for item in items)
    free = CDX_LEAF_CAPACITY - len(items) * info_bytes - key_total
    struct.pack_into(
        "<HHiiHIBBBBBB", buffer, offset,
        PAGE_TYPE_LEAF, len(items), -1, -1, free, (1 << recno_bits) - 1,
        (1 << dup_bits) - 1, (1 << trail_bits) - 1,
        recno_bits, dup_bits, trail_bits, info_bytes,
    )
    info_position = offset + 24
    key_position = offset + CDX_PAGE_SIZE
    dup_shift = recno_bits
    trail_shift = recno_bits + dup_bits
    for recno, dup, trail, segment in items:
        packed = recno | (dup << dup_shift) | (trail << trail_shift)
        buffer[info_position:info_position + info_bytes] = packed.to_bytes(info_bytes, "little")
        info_position += info_bytes
        key_position -= len(segment)
        buffer[key_position:key_position + len(segment)] = segment


def _build_tree(buffer: bytearray, entries: list[tuple[bytes, int]],
                key_length: int, pad_byte: bytes) -> int:
    """
    把有序键值列表构造成 B+ 树并追加到缓冲区末尾。

    页面固定 512 字节，键从页尾向前（倒序）存放，页首 24 字节为页头与条目信息。
    叶子页之间用左右兄弟链连接，最后自底向上生成分支页，返回根页偏移。

    @param buffer 目标缓冲区（页面追加在末尾，因此得到的偏移就是文件内绝对偏移）
    @param entries (键, 记录号) 列表，必须已按 VFP 机器排序规则升序排列
    @param key_length 键长度
    @param pad_byte 键的尾部填充字节（字符型为空格，数值型为 0）
    @return 根页偏移
    @author user-lwl
    @Date 2026-12-24 10:26
    """
    dup_bits = key_length.bit_length()
    max_recno = max((recno for _key, recno in entries), default=1)
    info_bytes = max(1, (max_recno.bit_length() + 2 * dup_bits + 7) // 8)
    recno_bits = info_bytes * 8 - 2 * dup_bits
    pad_value = pad_byte[0]

    leaf_pages: list[tuple[int, bytes, int]] = []
    pending: list[tuple[int, int, int, bytes]] = []
    page_keys: list[tuple[bytes, int]] = []
    pending_free = CDX_LEAF_CAPACITY
    previous_key = b""
    previous_effective = 0

    def flush_leaf() -> None:
        """把当前待写条目输出为一个叶子页。"""
        offset = len(buffer)
        buffer.extend(bytes(CDX_PAGE_SIZE))
        _pack_leaf(buffer, offset, pending, key_length, recno_bits, info_bytes)
        last_key, last_recno = page_keys[-1]
        leaf_pages.append((offset, last_key, last_recno))

    for key, recno in entries:
        # 尾部填充字节不落盘，读取时按键长度补齐
        trail = 0
        while trail < key_length and key[key_length - 1 - trail] == pad_value:
            trail += 1
        effective = key_length - trail
        # 与同页前一条键的公共前缀做压缩
        dup = 0
        limit = min(effective, previous_effective) if previous_key else 0
        while dup < limit and key[dup] == previous_key[dup]:
            dup += 1
        segment = key[dup:effective]
        if info_bytes + len(segment) > pending_free:
            flush_leaf()
            pending = []
            page_keys = []
            pending_free = CDX_LEAF_CAPACITY
            dup = 0
            segment = key[:effective]
        pending.append((recno, dup, trail, segment))
        page_keys.append((key, recno))
        pending_free -= info_bytes + len(segment)
        previous_key = key
        previous_effective = effective

    if not entries:
        # 空标签：一个空叶子页同时作为根页
        offset = len(buffer)
        buffer.extend(bytes(CDX_PAGE_SIZE))
        _pack_leaf(buffer, offset, [], key_length, recno_bits, info_bytes)
        struct.pack_into("<H", buffer, offset, PAGE_TYPE_LEAF | PAGE_ROOT_FLAG)
        return offset
    if pending:
        flush_leaf()

    # 逐层向上：先连好兄弟链，再生成上一层分支页
    level = leaf_pages
    while True:
        for position, (offset, _key, _recno) in enumerate(level):
            left = level[position - 1][0] if position > 0 else -1
            right = level[position + 1][0] if position < len(level) - 1 else -1
            struct.pack_into("<ii", buffer, offset + 4, left, right)
        if len(level) == 1:
            root = level[0][0]
            page_type = struct.unpack_from("<H", buffer, root)[0]
            struct.pack_into("<H", buffer, root, page_type | PAGE_ROOT_FLAG)
            return root
        capacity = max(2, (CDX_PAGE_SIZE - 12) // (key_length + 8))
        parents: list[tuple[int, bytes, int]] = []
        for start in range(0, len(level), capacity):
            group = level[start:start + capacity]
            offset = len(buffer)
            buffer.extend(bytes(CDX_PAGE_SIZE))
            struct.pack_into("<HHii", buffer, offset, PAGE_TYPE_BRANCH, len(group), -1, -1)
            position = offset + 12
            for child_offset, child_key, child_recno in group:
                buffer[position:position + key_length] = child_key
                struct.pack_into(">II", buffer, position + key_length,
                                 child_recno, child_offset)
                position += key_length + 8
            parents.append((offset, group[-1][1], group[-1][2]))
        level = parents


def _write_tag_header(buffer: bytearray, offset: int, root: int, key_length: int,
                      options: int, key_expr: bytes, filter_expr: bytes) -> None:
    """
    写入标签头（512 字节）与表达式池（512 字节）。

    @param buffer 目标缓冲区
    @param offset 标签头起始偏移
    @param root 该标签 B+ 树的根页偏移
    @param key_length 键长度
    @param options 索引选项位（0x40 复合 + 0x20 紧凑 + 0x08 带 FOR + 0x01 唯一）
    @param key_expr 键表达式字节
    @param filter_expr 筛选表达式字节（无筛选时为空）
    @author user-lwl
    @Date 2026-12-24 10:30
    """
    struct.pack_into("<iiIHBB", buffer, offset, root, 0, 0, key_length, options, 0x01)
    key_pool_length = len(key_expr) + 1
    filter_pool_length = len(filter_expr) + 1
    # 502：排序方向（0 升序）；504/506：键表达式与筛选表达式的长度
    struct.pack_into("<HHHHH", buffer, offset + 502,
                     0, key_pool_length, filter_pool_length, 0, key_pool_length)
    pool = key_expr + b"\x00" + filter_expr + b"\x00"
    if len(pool) > CDX_PAGE_SIZE:
        raise CdxError("键表达式与筛选表达式合计超过 512 字节，无法写入索引")
    buffer[offset + CDX_PAGE_SIZE:offset + CDX_PAGE_SIZE + len(pool)] = pool


def _collect_entries(source: _DbfSource, spec: CdxIndexSpec) -> tuple[list, int, bytes]:
    """
    按索引定义扫描全部记录，生成（键, 记录号）列表。

    VFP 的索引包含被逻辑删除的记录，这里保持一致。

    @param source DBF 只读访问器
    @param spec 索引定义
    @return (有序条目列表, 键长度, 填充字节)
    @raise CdxError 字段不存在或类型不支持时抛出
    @author user-lwl
    @Date 2026-12-24 10:32
    """
    name = (spec.field or "").strip().upper()
    if name not in source.fields:
        raise CdxError(f"字段「{spec.field}」不存在于当前表")
    field_type, offset, length = source.fields[name]
    if field_type not in INDEXABLE_TYPES:
        raise CdxError(f"字段「{name}」的类型 {field_type} 不能作为索引键")
    encode, key_length, pad_byte = _key_encoder(field_type, length)
    upper = spec.upper and field_type in {"C", "V"}

    entries: list[tuple[bytes, int]] = []
    for index in range(source.record_count):
        record = source.record(index)
        if record is None:
            continue
        chunk = record[offset:offset + length]
        if spec.skip_empty and _is_empty_value(field_type, chunk):
            continue
        key = encode(_upper_bytes(chunk) if upper else chunk)
        entries.append((key, index + 1))
    entries.sort()

    if spec.unique:
        unique_entries: list[tuple[bytes, int]] = []
        last_key = None
        for key, recno in entries:
            if key != last_key:
                unique_entries.append((key, recno))
                last_key = key
        entries = unique_entries
    return entries, key_length, pad_byte


def build_cdx(dbf_path: str, specs: list[CdxIndexSpec],
              cdx_path: str | None = None) -> str:
    """
    按索引定义重建整个复合索引文件（原文件自动备份为 .cdx.bak）。

    @param dbf_path DBF 文件路径
    @param specs 索引定义列表
    @param cdx_path 目标索引路径，None 表示与 DBF 同名的结构复合索引
    @return 实际写入的索引文件路径
    @raise CdxError 定义非法或索引文件写入失败时抛出
    @author user-lwl
    @Date 2026-12-24 10:36
    """
    if not specs:
        raise CdxError("至少需要一个索引")
    names = [spec.name for spec in specs]
    if len(set(name.upper() for name in names)) != len(names):
        raise CdxError("索引名重复，请修改后再保存")
    for name in names:
        validate_tag_name(name)

    target = cdx_path or cdx_path_for(dbf_path)
    with _DbfSource(dbf_path) as source:
        # 文件头 1024 字节：目录标签头 + 表达式池
        buffer = bytearray(1024)
        directory: list[tuple[bytes, int]] = []
        for spec in specs:
            entries, key_length, pad_byte = _collect_entries(source, spec)
            header_offset = len(buffer)
            # 先预留标签头与表达式池，B+ 树页面从其后开始，偏移天然是绝对偏移
            buffer.extend(bytes(2 * CDX_PAGE_SIZE))
            root = _build_tree(buffer, entries, key_length, pad_byte)
            options = 0x60
            if spec.filter_expr:
                options |= 0x08
            if spec.unique:
                options |= 0x01
            _write_tag_header(buffer, header_offset, root, key_length, options,
                              spec.key_expr.encode("ascii", "replace"),
                              spec.filter_expr.encode("ascii", "replace"))
            directory.append(
                (spec.name.upper().encode("ascii").ljust(CDX_DIRECTORY_KEY_LENGTH, b" "),
                 header_offset)
            )

        # 目录树按标签名排序，最后写文件头（0xE0 表示结构复合索引）
        directory.sort()
        directory_root = _build_tree(buffer, directory, CDX_DIRECTORY_KEY_LENGTH, b" ")
        _write_tag_header(buffer, 0, directory_root, CDX_DIRECTORY_KEY_LENGTH,
                          0xE0, b"", b"")

    temp_path = target + ".tmp"
    try:
        with open(temp_path, "wb") as handle:
            handle.write(bytes(buffer))
            handle.flush()
            os.fsync(handle.fileno())
        if os.path.exists(target):
            # 覆盖前先备份，写坏索引时仍可用旧文件恢复
            shutil.copy2(target, target + ".bak")
        os.replace(temp_path, target)
    except OSError as exc:
        try:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        except OSError:
            pass
        raise CdxError(f"写入索引文件失败：{exc}") from exc

    set_structural_flag(dbf_path, True)
    # 写 DBF 头标志会刷新数据文件的修改时间，这里把索引的时间同步到最新，
    # 避免界面刚建好索引就误判「索引已过期」
    try:
        os.utime(target, None)
    except OSError:
        pass
    return target


def delete_cdx(dbf_path: str) -> bool:
    """
    删除当前表的结构复合索引文件（先备份为 .cdx.bak，并清除 DBF 头标志）。

    @param dbf_path DBF 文件路径
    @return True 表示已删除，False 表示本来就没有索引文件
    @raise CdxError 删除失败时抛出
    @author user-lwl
    @Date 2026-12-24 10:40
    """
    target = find_cdx(dbf_path)
    if not target:
        return False
    try:
        shutil.copy2(target, target + ".bak")
        os.remove(target)
    except OSError as exc:
        raise CdxError(f"删除索引文件失败：{exc}") from exc
    set_structural_flag(dbf_path, False)
    return True


def set_structural_flag(dbf_path: str, present: bool) -> None:
    """
    设置 / 清除 DBF 头第 28 字节的「结构复合索引存在」标志。

    不清除该标志时，VFP 打开表会尝试加载已经不存在的 .cdx；设置该标志后，
    双击表时索引会随表一起打开。

    @param dbf_path DBF 文件路径
    @param present True 表示存在结构复合索引
    @author user-lwl
    @Date 2026-12-24 10:42
    """
    try:
        with open(dbf_path, "r+b") as handle:
            handle.seek(28)
            data = handle.read(1)
            if not data:
                return
            flag = data[0]
            new_flag = (flag | 0x01) if present else (flag & ~0x01)
            if new_flag == flag:
                return
            handle.seek(28)
            handle.write(bytes([new_flag]))
    except OSError:
        # DBF 只读（或正被其它程序独占）时忽略，索引文件本身仍然可用
        pass


# ---------------------------------------------------------------- 读取


def _read_page(handle, offset: int) -> bytes:
    """
    读取一个 512 字节索引页。

    @param handle 已打开的索引文件句柄
    @param offset 页偏移
    @return 页内容
    @raise CdxError 偏移越界或页不完整时抛出
    @author user-lwl
    @Date 2026-12-24 10:44
    """
    if offset < 0:
        raise CdxError("索引文件结构异常：页偏移为负")
    handle.seek(offset)
    page = handle.read(CDX_PAGE_SIZE)
    if len(page) < CDX_PAGE_SIZE:
        raise CdxError("索引文件不完整，可能已损坏")
    return page


def _walk_entries(handle, header_offset: int, key_length: int) -> list[tuple[bytes, int]]:
    """
    遍历一个标签的 B+ 树，按顺序返回全部（键片段, 记录号）。

    先沿最左侧分支下到叶子，再顺着右兄弟链扫描所有叶子页。
    键采用前缀压缩与尾部裁剪，因此完整键需要由调用方按需还原。

    @param handle 索引文件句柄
    @param header_offset 标签头偏移
    @param key_length 键长度
    @return 条目列表
    @raise CdxError 页结构异常时抛出
    @author user-lwl
    @Date 2026-12-24 10:46
    """
    header = _read_page(handle, header_offset)
    root = struct.unpack_from("<i", header, 0)[0]
    node = _read_page(handle, root)
    # 向下走到最左叶子页（页类型最低位 0x02 表示叶子）
    guard = 0
    while not (struct.unpack_from("<H", node, 0)[0] & PAGE_TYPE_LEAF):
        count = struct.unpack_from("<H", node, 2)[0]
        if count <= 0:
            return []
        child = struct.unpack_from(">I", node, 12 + key_length + 4)[0]
        node = _read_page(handle, child)
        guard += 1
        if guard > 64:
            raise CdxError("索引文件结构异常：分支层级过深")

    entries: list[tuple[bytes, int]] = []
    guard = 0
    while True:
        _type, count, _left, right = struct.unpack_from("<HHii", node, 0)
        recno_mask = struct.unpack_from("<I", node, 14)[0]
        dup_mask, trail_mask, recno_bits, dup_bits, _trail_bits, info_bytes = node[18:24]
        if info_bytes <= 0:
            raise CdxError("索引文件结构异常：条目信息长度为 0")
        info_position = 24
        key_position = CDX_PAGE_SIZE
        previous = b""
        for _index in range(count):
            packed = int.from_bytes(node[info_position:info_position + info_bytes], "little")
            info_position += info_bytes
            recno = packed & recno_mask
            dup = (packed >> recno_bits) & dup_mask
            trail = (packed >> (recno_bits + dup_bits)) & trail_mask
            segment_length = max(0, key_length - dup - trail)
            key_position -= segment_length
            key = previous[:dup] + node[key_position:key_position + segment_length]
            previous = key
            entries.append((key, recno))
        if right == -1:
            return entries
        node = _read_page(handle, right)
        guard += 1
        if guard > 1_000_000:
            raise CdxError("索引文件结构异常：叶子页链条过长")


def read_tags(cdx_path: str) -> list[CdxTag]:
    """
    解析索引文件，返回全部索引标签。

    @param cdx_path 索引文件路径
    @return 标签列表（按索引名排序）
    @raise CdxError 文件无法解析时抛出，消息可直接展示给用户
    @author user-lwl
    @Date 2026-12-24 10:50
    """
    try:
        handle = open(cdx_path, "rb")
    except OSError as exc:
        raise CdxError(f"无法打开索引文件：{exc}") from exc
    tags: list[CdxTag] = []
    with handle:
        for name_key, header_offset in _walk_entries(handle, 0, CDX_DIRECTORY_KEY_LENGTH):
            header = _read_page(handle, header_offset)
            key_length, options = struct.unpack_from("<HB", header, 12)
            if key_length <= 0 or key_length > CDX_MAX_KEY_LENGTH:
                raise CdxError("索引文件结构异常：键长度不合法")
            descending = struct.unpack_from("<H", header, 502)[0] != 0
            handle.seek(header_offset + CDX_PAGE_SIZE)
            pool = handle.read(CDX_PAGE_SIZE)
            key_expr, _sep, rest = pool.partition(b"\x00")
            filter_expr = rest.split(b"\x00")[0]
            entries = _walk_entries(handle, header_offset, key_length)
            tags.append(CdxTag(
                name=name_key.rstrip(b" ").decode("latin-1").strip(),
                key_expr=key_expr.decode("latin-1").strip(),
                filter_expr=filter_expr.decode("latin-1").strip(),
                unique=bool(options & 0x01),
                descending=descending,
                key_length=key_length,
                entry_count=len(entries),
            ))
    tags.sort(key=lambda tag: tag.name.upper())
    return tags


# 键表达式中允许的字段名（UPPER 可选）
_FIELD_EXPR_RE = re.compile(
    r"^(?:UPPER\s*\(\s*([A-Z_][A-Z0-9_]*)\s*\)|([A-Z_][A-Z0-9_]*))$"
)
# 筛选表达式中允许的形式：NOT EMPTY(F) / .NOT. EMPTY(F) / EMPTY(F) = .F.
_SKIP_EMPTY_RE = re.compile(
    r"^(?:NOT\s+EMPTY\s*\(\s*([A-Z_][A-Z0-9_]*)\s*\)"
    r"|\.NOT\.\s*EMPTY\s*\(\s*([A-Z_][A-Z0-9_]*)\s*\)"
    r"|EMPTY\s*\(\s*([A-Z_][A-Z0-9_]*)\s*\)\s*=\s*\.F\.)$"
)


def spec_from_tag(tag: CdxTag) -> CdxIndexSpec | None:
    """
    把已存在的索引标签还原成可编辑的简化定义。

    只有「单字段 / UPPER(单字段) 键 + 无筛选或忽略空值筛选 + 升序」的索引可以
    还原；复合表达式、多字段键、降序等复杂索引返回 None（界面按只读展示）。

    @param tag 索引标签
    @return 简化定义，无法还原时返回 None
    @author user-lwl
    @Date 2026-12-24 10:54
    """
    if tag.descending:
        return None
    key_text = tag.key_expr.strip().upper()
    match = _FIELD_EXPR_RE.match(key_text)
    if not match:
        return None
    field = match.group(1) or match.group(2)
    upper = match.group(1) is not None
    skip_empty = False
    filter_text = tag.filter_expr.strip().upper()
    if filter_text:
        filter_match = _SKIP_EMPTY_RE.match(filter_text)
        if not filter_match:
            return None
        filter_field = filter_match.group(1) or filter_match.group(2) or filter_match.group(3)
        if filter_field != field:
            return None
        skip_empty = True
    return CdxIndexSpec(name=tag.name.upper(), field=field, upper=upper,
                        unique=tag.unique, skip_empty=skip_empty)


def specs_from_tags(tags: list[CdxTag]) -> tuple[list[CdxIndexSpec], list[CdxTag]]:
    """
    批量还原索引定义。

    @param tags 标签列表
    @return (可编辑的定义列表, 无法还原的标签列表)
    @author user-lwl
    @Date 2026-12-24 10:56
    """
    specs: list[CdxIndexSpec] = []
    unsupported: list[CdxTag] = []
    for tag in tags:
        spec = spec_from_tag(tag)
        if spec is None:
            unsupported.append(tag)
        else:
            specs.append(spec)
    return specs, unsupported
