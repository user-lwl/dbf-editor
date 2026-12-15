# -*- coding: utf-8 -*-
"""
原生 DBF 读写引擎（不依赖任何 ODBC 驱动）。

支持格式：
  * dBASE III / dBASE III+备注（.dbt）
  * dBASE IV / dBASE IV+备注（.dbt）
  * FoxPro 2.x / FoxPro 2.x+备注（.fpt）
  * Visual FoxPro（.fpt，含整型、双精度、日期时间、货币、备注、通用字段）

功能：读取、单元格级更新、追加、逻辑删除/恢复、物理打包、结构变更（加/删/改字段）、
新建表、编码自动识别。所有写操作均直接落到二进制文件，无需安装 VFPODBC 驱动。

@author user-lwl
@Date 2026-12-14 10:35
"""

from __future__ import annotations

import datetime
import decimal
import os
import shutil
import struct
from dataclasses import dataclass, replace

from .codepages import (
    decode_text,
    detect_encoding,
    encode_text,
    encoding_from_langid,
    langid_from_encoding,
)

# ---------------------------------------------------------------- 常量定义

# 文件头版本字节 -> 中文描述
VERSION_NAMES: dict[int, str] = {
    0x02: "FoxBASE",
    0x03: "dBASE III",
    0x04: "dBASE IV",
    0x05: "dBASE V",
    0x30: "Visual FoxPro",
    0x31: "Visual FoxPro(自增)",
    0x32: "Visual FoxPro(Varchar)",
    0x43: "dBASE IV SQL 表",
    0x63: "dBASE IV SQL 系统表",
    0x83: "dBASE III + 备注",
    0x8B: "dBASE IV + 备注",
    0xCB: "dBASE IV SQL 表 + 备注",
    0xF5: "FoxPro 2.x + 备注",
}

# 带备注文件的版本
MEMO_VERSIONS = {0x83, 0x8B, 0xCB, 0xF5, 0x30, 0x31, 0x32}

# FoxPro 系列（备注指针为 4 字节整数，备注文件为 .fpt）
FOXPRO_VERSIONS = {0xF5, 0x30, 0x31, 0x32}

# 字段类型 -> 中文说明
FIELD_TYPE_NAMES: dict[str, str] = {
    "C": "字符",
    "N": "数值",
    "F": "浮点",
    "L": "逻辑",
    "D": "日期",
    "M": "备注",
    "G": "通用",
    "I": "整型",
    "B": "双精度",
    "Y": "货币",
    "T": "日期时间",
    "O": "双精度",
    "@": "日期时间(旧)",
    "+": "自增",
    "0": "空值标记",
    "V": "变长字符",
    "Q": "变长二进制",
}

# 数值型字段（用于界面右对齐与导出判断）
NUMERIC_TYPES = {"N", "F", "I", "B", "Y", "O", "+"}

# 字段标志字节中的"允许 NULL"位（Visual FoxPro 约定）
FIELD_FLAG_NULLABLE = 0x02

# VFP 隐藏的 NULL 位图字段：类型为 '0'，每个可空字段占 1 个二进制位
NULLFLAGS_NAME = "_NULLFLAGS"
# 位图字段自身的标志（系统字段）
NULLFLAGS_FLAGS = 0x01

# 允许在"表设计"中新建的字段类型（长度、小数位）
CREATABLE_TYPES: list[tuple[str, str, int, int]] = [
    ("C", "字符 C", 50, 0),
    ("N", "数值 N", 10, 0),
    ("F", "浮点 F", 12, 2),
    ("L", "逻辑 L", 1, 0),
    ("D", "日期 D", 8, 0),
    ("M", "备注 M", 10, 0),
]


class DbfError(Exception):
    """DBF 读写异常。"""


# ---------------------------------------------------------------- 字段与数值转换


@dataclass
class DbfField:
    """
    DBF 字段定义。

    @author user-lwl
    @Date 2026-12-14 10:40
    """

    name: str
    type: str
    length: int
    decimals: int = 0
    # 字段标志字节（位于描述区第 18 字节），0x02 表示允许 NULL
    flags: int = 0

    @property
    def nullable(self) -> bool:
        """
        字段是否允许 NULL。

        @return True 表示允许 NULL
        @author user-lwl
        @Date 2026-12-14 21:10
        """
        return bool(self.flags & FIELD_FLAG_NULLABLE)

    @property
    def type_name(self) -> str:
        """
        字段类型的中文名称。

        @return 中文类型名
        @author user-lwl
        @Date 2026-12-14 10:40
        """
        return FIELD_TYPE_NAMES.get(self.type, self.type)

    def clone(self) -> "DbfField":
        """
        复制字段定义，避免结构编辑时互相影响。

        @return 字段副本
        @author user-lwl
        @Date 2026-12-14 10:41
        """
        return replace(self)


def _prepare_fields(fields: list[DbfField]) -> list[DbfField]:
    """
    整理字段列表：剔除旧的空值位图系统字段，并按需重新追加 _NULLFLAGS。

    存在可空字段时，VFP 会在字段描述区末尾追加一个类型为 '0' 的隐藏字段，
    其内容是按位记录各字段是否为 NULL 的位图，位长度按字段数量向上取整。

    @param fields 原始字段列表（可能含 _NULLFLAGS）
    @return 用于写文件头的字段列表
    @author user-lwl
    @Date 2026-12-14 21:12
    """
    result = [f.clone() for f in fields
              if f.type != "0" and f.name.upper() != NULLFLAGS_NAME]
    if not result:
        raise DbfError("至少需要一个字段")
    if any(f.nullable for f in result):
        bitmap_length = max(1, (len(result) + 7) // 8)
        result.append(DbfField(NULLFLAGS_NAME, "0", bitmap_length, 0,
                               flags=NULLFLAGS_FLAGS))
    return result


def _julian_to_date(julian: int) -> datetime.date | None:
    """
    儒略日转公历日期（VFP DateTime 字段使用）。

    @param julian 儒略日序号
    @return 日期对象
    @author user-lwl
    @Date 2026-12-14 10:42
    """
    if julian <= 0:
        return None
    # 以 1721425 为公元 1 年 1 月 1 日的儒略日
    return datetime.date(1, 1, 1) + datetime.timedelta(days=julian - 1721426)


def _date_to_julian(value: datetime.date) -> int:
    """
    公历日期转儒略日序号。

    @param value 日期
    @return 儒略日序号
    @author user-lwl
    @Date 2026-12-14 10:43
    """
    return (value - datetime.date(1, 1, 1)).days + 1721426


# ---------------------------------------------------------------- 备注文件


class MemoFile:
    """
    DBF 备注文件（.dbt / .fpt）读写封装。

    dBASE III 与 dBASE IV 使用 .dbt（块大小 512 或文件头声明），FoxPro/Visual FoxPro
    使用 .fpt（块头含类型与长度，大端存储）。

    @author user-lwl
    @Date 2026-12-14 10:45
    """

    def __init__(self, path: str, kind: str, block_size: int = 512,
                 writable: bool = True) -> None:
        """
        打开备注文件。

        @param path 备注文件路径
        @param kind 类型：dbt3 / dbt4 / fpt
        @param block_size 块大小（字节）
        @param writable 是否可写
        @author user-lwl
        @Date 2026-12-14 10:46
        """
        self.path = path
        self.kind = kind
        self.block_size = max(512, block_size)
        self.writable = writable
        self.encoding = "gbk"
        mode = "r+b" if writable else "rb"
        try:
            self._fh = open(path, mode)
        except OSError as exc:
            raise DbfError(f"无法打开备注文件：{path}（{exc}）") from exc

    # -------------------------------------------------- 读取
    def read(self, block: int, general: bool = False) -> str | bytes | None:
        """
        读取指定备注块内容。

        @param block 备注块号
        @param general 是否为通用（二进制）字段
        @return 文本内容或二进制内容，空块返回 None
        @author user-lwl
        @Date 2026-12-14 10:48
        """
        if block <= 0:
            return None
        try:
            if self.kind == "fpt":
                self._fh.seek(block * self.block_size)
                head = self._fh.read(8)
                if len(head) < 8:
                    return None
                _mtype, length = struct.unpack(">II", head)
                if length <= 0 or length > 64 * 1024 * 1024:
                    return None
                data = self._fh.read(length)
                if general:
                    return data
                return decode_text(data, self.encoding or "gbk")
            # dBASE III / IV：备注块以 0x1A 0x1A 结束
            self._fh.seek(block * self.block_size)
            data = self._fh.read(self.block_size)
            end = data.find(b"\x1a\x1a")
            if end >= 0:
                data = data[:end]
            data = data.rstrip(b"\x1a\x00")
            return data if general else decode_text(data, self.encoding or "gbk")
        except (OSError, struct.error):
            return None

    # -------------------------------------------------- 写入
    def write(self, value: str | bytes, general: bool = False) -> int:
        """
        追加写入备注内容，返回新的块号。

        @param value 文本或二进制内容
        @param general 是否为通用（二进制）字段
        @return 新分配的块号
        @author user-lwl
        @Date 2026-12-14 10:50
        """
        if not self.writable:
            raise DbfError("备注文件以只读方式打开，无法写入")
        if isinstance(value, str):
            data = value.encode(self.encoding or "gbk", errors="replace")
        else:
            data = value or b""
        if not data:
            return 0
        self._fh.seek(0, os.SEEK_END)
        if self.kind == "fpt":
            # 对齐到块边界
            size = self._fh.tell()
            if size % self.block_size:
                self._fh.write(b"\x00" * (self.block_size - size % self.block_size))
            block = self._fh.tell() // self.block_size
            self._fh.write(struct.pack(">II", 0 if general else 1, len(data)))
            self._fh.write(data)
            pad = (-(len(data) + 8)) % self.block_size
            if pad:
                self._fh.write(b"\x00" * pad)
            self._fh.flush()
            return block
        # dBASE：按块追加，结尾写 0x1A 0x1A
        size = self._fh.tell()
        if size % self.block_size:
            self._fh.write(b"\x00" * (self.block_size - size % self.block_size))
        block = self._fh.tell() // self.block_size
        payload = data + b"\x1a\x1a"
        self._fh.write(payload)
        pad = (-len(payload)) % self.block_size
        if pad:
            self._fh.write(b"\x00" * pad)
        self._fh.flush()
        return block

    def close(self) -> None:
        """
        关闭备注文件句柄。

        @author user-lwl
        @Date 2026-12-14 10:52
        """
        try:
            self._fh.close()
        except OSError:
            pass


def _open_memo(table_path: str, kind_hint: str | None, writable: bool) -> MemoFile | None:
    """
    根据表文件路径查找并打开对应的备注文件。

    @param table_path DBF 文件路径
    @param kind_hint 期望的备注类型（fpt/dbt），None 表示按存在文件判断
    @param writable 是否可写
    @return MemoFile 或 None
    @author user-lwl
    @Date 2026-12-14 10:54
    """
    base, _ext = os.path.splitext(table_path)
    candidates: list[tuple[str, str]] = []
    if kind_hint == "fpt":
        candidates = [(base + ".fpt", "fpt"), (base + ".FPT", "fpt")]
    elif kind_hint == "dbt":
        candidates = [(base + ".dbt", "dbt"), (base + ".DBT", "dbt")]
    else:
        candidates = [
            (base + ".fpt", "fpt"),
            (base + ".FPT", "fpt"),
            (base + ".dbt", "dbt"),
            (base + ".DBT", "dbt"),
        ]
    for path, ext in candidates:
        if os.path.exists(path):
            if ext == "fpt":
                block_size, kind = _fpt_block_size(path)
                memo = MemoFile(path, kind, block_size, writable)
            else:
                block_size, kind = _dbt_block_size(path)
                memo = MemoFile(path, kind, block_size, writable)
            return memo
    return None


def _fpt_block_size(path: str) -> tuple[int, str]:
    """
    读取 .fpt 文件头中的块大小。

    @param path 备注文件路径
    @return (块大小, 类型标识)
    @author user-lwl
    @Date 2026-12-14 10:56
    """
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
        if len(head) >= 8:
            size = struct.unpack(">H", head[6:8])[0]
            if 512 <= size <= 65535:
                return size, "fpt"
    except OSError:
        pass
    return 512, "fpt"


def _dbt_block_size(path: str) -> tuple[int, str]:
    """
    判断 .dbt 是 dBASE III 还是 dBASE IV，并返回块大小。

    @param path 备注文件路径
    @return (块大小, 类型标识 dbt3/dbt4)
    @author user-lwl
    @Date 2026-12-14 10:58
    """
    try:
        with open(path, "rb") as fh:
            head = fh.read(32)
            size = os.path.getsize(path)
        if len(head) >= 22:
            block = struct.unpack("<H", head[20:22])[0]
            # dBASE IV 的块大小在头部第 20 字节，且文件大小能被整除
            if 512 <= block <= 65535 and size % block == 0:
                return block, "dbt4"
    except OSError:
        pass
    return 512, "dbt3"


# ---------------------------------------------------------------- DBF 表


class DbfTable:
    """
    DBF 表对象：负责文件头解析、记录读写、结构维护。

    典型用法：
        with DbfTable(path) as table:
            rows = [table.read_record(i) for i in range(table.record_count)]

    @author user-lwl
    @Date 2026-12-14 11:00
    """

    def __init__(self, path: str, encoding: str | None = None,
                 writable: bool = True) -> None:
        """
        打开一个 DBF 文件。

        @param path DBF 文件路径
        @param encoding 指定编码，None 或 "auto" 表示自动识别
        @param writable 是否以可写方式打开
        @author user-lwl
        @Date 2026-12-14 11:02
        """
        if not os.path.exists(path):
            raise DbfError(f"文件不存在：{path}")
        self.path = os.path.abspath(path)
        self.version: int = 0x03
        self.record_count: int = 0
        self.header_length: int = 0
        self.record_length: int = 0
        self.fields: list[DbfField] = []
        self.field_offsets: list[int] = []
        # 空值位图字段（_NULLFLAGS）在字段列表中的下标，None 表示不存在
        self._nullflags_index: int | None = None
        self.langid: int = 0
        self.encoding_override = encoding if encoding and encoding != "auto" else None
        self.encoding: str = self.encoding_override or "gbk"
        self.memo: MemoFile | None = None
        self.has_memo: bool = False
        self.writable = writable
        self._modified = False
        self._deleted_flags: bytes | bytearray | None = None
        self._fh = open(self.path, "r+b" if writable else "rb")
        try:
            self._read_header()
            self.encoding = self.encoding_override or self._detect_encoding()
            if self.memo:
                self.memo.encoding = self.encoding
        except Exception:
            self._fh.close()
            raise

    # -------------------------------------------------- 打开与关闭
    def __enter__(self) -> "DbfTable":
        """
        支持 with 语法。

        @return 表对象自身
        @author user-lwl
        @Date 2026-12-14 11:04
        """
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        """
        退出 with 时关闭文件。

        @param exc_type 异常类型
        @param exc 异常对象
        @param tb 调用栈
        @author user-lwl
        @Date 2026-12-14 11:04
        """
        self.close()

    def close(self) -> None:
        """
        关闭表文件与备注文件，必要时回写文件头。

        @author user-lwl
        @Date 2026-12-14 11:06
        """
        if self._fh and not self._fh.closed:
            try:
                if self._modified and self.writable:
                    self._write_header()
            except OSError:
                pass
            try:
                self._fh.close()
            except OSError:
                pass
        if self.memo:
            self.memo.close()
            self.memo = None

    # -------------------------------------------------- 头部解析
    def _read_header(self) -> None:
        """
        解析 32 字节文件头与字段描述区。

        @author user-lwl
        @Date 2026-12-14 11:08
        """
        self._fh.seek(0)
        head = self._fh.read(32)
        if len(head) < 32:
            raise DbfError("文件过小，不是有效的 DBF 文件")
        self.version = head[0]
        self.record_count = struct.unpack("<I", head[4:8])[0]
        self.header_length = struct.unpack("<H", head[8:10])[0]
        self.record_length = struct.unpack("<H", head[10:12])[0]
        self.langid = head[29]

        if self.header_length < 33 or self.record_length < 1:
            raise DbfError("DBF 文件头损坏：表头长度或记录长度非法")

        self._fh.seek(32)
        raw = self._fh.read(max(0, self.header_length - 32))
        fields: list[DbfField] = []
        pos = 0
        while pos + 32 <= len(raw):
            block = raw[pos:pos + 32]
            if block[0] == 0x0D:
                break
            name = block[:11].split(b"\x00")[0].decode("latin-1").strip()
            ftype = chr(block[11]) if block[11] else "C"
            length = block[16]
            decimals = block[17]
            # 第 18 字节为字段标志位，0x02 表示允许 NULL（VFP 约定）
            flags = block[18]
            if not name:
                break
            # 数值型长度不合理时按 10 位修正，避免读出乱码
            if ftype in {"N", "F"} and length == 0:
                length = 10
            fields.append(DbfField(name=name, type=ftype, length=max(1, length),
                                   decimals=decimals, flags=flags))
            pos += 32
        if not fields:
            raise DbfError("未能解析出任何字段，可能不是标准 DBF 文件")
        self.fields = fields
        # 记录空值位图字段的位置（类型 '0' 或约定名称）
        self._nullflags_index = next(
            (i for i, f in enumerate(fields)
             if f.type == "0" or f.name.upper() == NULLFLAGS_NAME),
            None,
        )
        self._recalc_layout()
        # 头部重新解析后删除标记缓存失效
        self._deleted_flags = None

        # 备注字段
        self.has_memo = self.version in MEMO_VERSIONS and any(
            f.type in {"M", "G"} for f in self.fields
        )
        self.memo = None
        if self.has_memo:
            hint = "fpt" if self.version in FOXPRO_VERSIONS else "dbt"
            self.memo = _open_memo(self.path, hint, self.writable)
            if self.memo:
                self.memo.encoding = self.encoding
            else:
                self.has_memo = False

    def _recalc_layout(self) -> None:
        """
        根据字段长度计算每个字段在记录中的偏移。

        @author user-lwl
        @Date 2026-12-14 11:10
        """
        offsets: list[int] = []
        offset = 1  # 第 0 字节为删除标记
        total = 1
        for field in self.fields:
            offsets.append(offset)
            offset += field.length
            total += field.length
        self.field_offsets = offsets
        # 记录长度以文件头为准，若字段累计长度不一致则以文件头长度为准（防越界）
        if self.record_length <= 0:
            self.record_length = total

    @property
    def data_field_indexes(self) -> list[int]:
        """
        数据浏览与导出使用的字段下标列表。

        类型为 '0' 的空值位图等系统字段只在读写记录时使用，不对用户展示。

        @return 字段下标列表
        @author user-lwl
        @Date 2026-12-14 21:24
        """
        return [i for i, f in enumerate(self.fields) if f.type != "0"]

    def _detect_encoding(self) -> str:
        """
        采样字符型字段内容，自动识别编码。

        @return 识别出的编码名
        @author user-lwl
        @Date 2026-12-14 11:12
        """
        sample = bytearray()
        text_indexes = [i for i, f in enumerate(self.fields) if f.type in {"C", "V"}]
        if not text_indexes:
            return encoding_from_langid(self.langid) or "cp1252"
        limit = min(self.record_count, 60)
        for rec in range(limit):
            raw = self._read_raw_record(rec)
            if raw is None:
                continue
            for idx in text_indexes:
                field = self.fields[idx]
                start = self.field_offsets[idx]
                chunk = raw[start:start + field.length]
                if chunk.strip(b" \x00"):
                    sample += chunk[:200]
            if len(sample) > 4000:
                break
        return detect_encoding(bytes(sample), self.langid)

    # -------------------------------------------------- 记录读取
    def _record_offset(self, index: int) -> int:
        """
        计算记录在文件中的字节偏移。

        @param index 记录序号（从 0 开始）
        @return 文件偏移
        @author user-lwl
        @Date 2026-12-14 11:14
        """
        return self.header_length + index * self.record_length

    def _read_raw_record(self, index: int) -> bytes | None:
        """
        读取一条原始记录（含删除标记）。

        @param index 记录序号
        @return 原始字节，越界返回 None
        @author user-lwl
        @Date 2026-12-14 11:15
        """
        if index < 0 or index >= self.record_count:
            return None
        self._fh.seek(self._record_offset(index))
        data = self._fh.read(self.record_length)
        if len(data) < self.record_length:
            return None
        return data

    def is_deleted(self, index: int) -> bool:
        """
        判断记录是否被逻辑删除（删除标记按块缓存，避免逐格读取磁盘）。

        @param index 记录序号
        @return 是否已删除
        @author user-lwl
        @Date 2026-12-14 11:16
        """
        if index < 0 or index >= self.record_count:
            return False
        if self._deleted_flags is None or len(self._deleted_flags) != self.record_count:
            self._load_deleted_flags()
        return self._deleted_flags[index] == ord("*")

    def _load_deleted_flags(self) -> None:
        """
        一次性加载全部记录的删除标记。

        按约 1MB 为一块顺序读取记录区，再用步长切片（bytearray 的 C 层实现）
        一次取出每块中每条记录的首字节，避免逐条 seek/read 造成打开大表卡顿。

        @author user-lwl
        @Date 2026-12-14 11:17
        """
        if self.record_count <= 0:
            self._deleted_flags = bytearray()
            return
        flags = bytearray(self.record_count)
        # 每块记录数：保证一次读取的数据量约 1MB
        per_chunk = max(1, 1048576 // self.record_length)
        start = 0
        while start < self.record_count:
            count = min(per_chunk, self.record_count - start)
            self._fh.seek(self._record_offset(start))
            data = self._fh.read(count * self.record_length)
            if not data:
                break
            # 步长切片取出本块全部删除标记（'*' 表示已删除，' ' 表示正常）
            marks = data[0::self.record_length]
            flags[start:start + len(marks)] = marks
            start += count
        self._deleted_flags = flags

    def read_record(self, index: int) -> list:
        """
        读取一条记录并转换为 Python 值列表。

        @param index 记录序号
        @return 按字段顺序排列的值列表
        @author user-lwl
        @Date 2026-12-14 11:18
        """
        raw = self._read_raw_record(index)
        if raw is None:
            raise DbfError(f"记录 {index} 超出范围（共 {self.record_count} 条）")
        values = []
        for idx, field in enumerate(self.fields):
            start = self.field_offsets[idx]
            chunk = raw[start:start + field.length]
            values.append(self._decode_value(field, chunk))
        return self._apply_null_flags(raw, values)

    def read_records(self, start: int = 0, count: int | None = None) -> list[list]:
        """
        批量读取记录，供表格分页加载使用。

        @param start 起始记录序号
        @param count 读取条数，None 表示读到末尾
        @return 二维值列表
        @author user-lwl
        @Date 2026-12-14 11:20
        """
        if count is None:
            count = self.record_count - start
        end = min(self.record_count, start + max(0, count))
        rows = []
        for index in range(start, end):
            raw = self._read_raw_record(index)
            if raw is None:
                rows.append([""] * len(self.fields))
                continue
            row = []
            for idx, field in enumerate(self.fields):
                begin = self.field_offsets[idx]
                row.append(self._decode_value(field, raw[begin:begin + field.length]))
            rows.append(self._apply_null_flags(raw, row))
        return rows

    # -------------------------------------------------- 空值位图（NULLFLAGS）
    def _apply_null_flags(self, raw: bytes, values: list) -> list:
        """
        按 _NULLFLAGS 位图把对应字段的值替换为 None。

        位图按字段顺序编号（跳过所有类型为 '0' 的系统字段），低位在前，
        即第 i 个数据字段对应第 i//8 字节的第 i%8 位。

        @param raw 整条记录的原始字节
        @param values 已解码的值列表
        @return 应用空值位图后的值列表
        @author user-lwl
        @Date 2026-12-14 21:16
        """
        index = self._nullflags_index
        if index is None:
            return values
        begin = self.field_offsets[index]
        bitmap = raw[begin:begin + self.fields[index].length]
        bit = 0
        for position, field in enumerate(self.fields):
            if field.type == "0":
                continue
            byte = bit // 8
            if byte < len(bitmap) and bitmap[byte] & (1 << (bit % 8)):
                values[position] = None
            bit += 1
        return values

    def _build_null_flags(self, values: list) -> bytes:
        """
        根据值列表生成 _NULLFLAGS 位图字节。

        只有标记了"可空"且值为 None 的字段才会置位；位图长度取字段定义长度，
        字段进位后多出的位保持为 0。

        @param values 与字段顺序一致的值列表
        @return 位图字节，无位图字段时返回空字节串
        @author user-lwl
        @Date 2026-12-14 21:18
        """
        index = self._nullflags_index
        if index is None:
            return b""
        bitmap = bytearray(self.fields[index].length)
        bit = 0
        for position, field in enumerate(self.fields):
            if field.type == "0":
                continue
            byte = bit // 8
            if (field.nullable and position < len(values)
                    and values[position] is None and byte < len(bitmap)):
                bitmap[byte] |= 1 << (bit % 8)
            bit += 1
        return bytes(bitmap)

    def _write_null_flags(self, index: int, field_index: int, value) -> None:
        """
        修改单个单元格后，同步更新该字段在 _NULLFLAGS 位图中的位。

        @param index 记录序号
        @param field_index 字段序号
        @param value 新值，None 表示置为空值位
        @author user-lwl
        @Date 2026-12-14 21:20
        """
        bitmap_index = self._nullflags_index
        if bitmap_index is None:
            return
        field = self.fields[field_index]
        if not field.nullable or field.type == "0":
            return
        # 计算该字段对应第几位（跳过所有 '0' 类型系统字段）
        bit = 0
        for position, item in enumerate(self.fields):
            if position == field_index:
                break
            if item.type != "0":
                bit += 1
        bitmap_field = self.fields[bitmap_index]
        byte = bit // 8
        if byte >= bitmap_field.length:
            return
        offset = self._record_offset(index) + self.field_offsets[bitmap_index] + byte
        self._fh.seek(offset)
        current = self._fh.read(1)
        mask = 1 << (bit % 8)
        data = current[0] if current else 0
        data = (data | mask) if value is None else (data & ~mask)
        self._fh.seek(offset)
        self._fh.write(bytes([data]))

    def _write_null_flags_into(self, payload: bytearray, values: list) -> None:
        """
        把空值位图写入待写出的记录缓冲区。

        @param payload 记录缓冲区（长度等于记录长度）
        @param values 与字段顺序一致的值列表
        @author user-lwl
        @Date 2026-12-14 21:22
        """
        index = self._nullflags_index
        if index is None:
            return
        bitmap = self._build_null_flags(values)
        begin = self.field_offsets[index]
        payload[begin:begin + len(bitmap)] = bitmap

    # -------------------------------------------------- 值解码/编码
    def _decode_value(self, field: DbfField, chunk: bytes):
        """
        将字段原始字节转换为 Python 值。

        @param field 字段定义
        @param chunk 字段原始字节
        @return 转换后的值
        @author user-lwl
        @Date 2026-12-14 11:22
        """
        ftype = field.type
        if ftype in {"C", "V"}:
            return decode_text(chunk, self.encoding).rstrip(" \x00")
        if ftype in {"N", "F"}:
            text = chunk.decode("latin-1").strip().strip("\x00")
            if not text or text in {".", "-", "*"}:
                return None
            try:
                if field.decimals == 0 and "." not in text:
                    return int(text)
                return float(text)
            except ValueError:
                return text
        if ftype == "D":
            text = chunk.decode("latin-1").strip("\x00 ")
            if len(text) < 8 or not text.isdigit():
                return None
            try:
                return datetime.date(int(text[0:4]), int(text[4:6]), int(text[6:8]))
            except ValueError:
                return None
        if ftype == "L":
            mark = chunk[:1]
            if mark in {b"T", b"t", b"Y", b"y"}:
                return True
            if mark in {b"F", b"f", b"N", b"n"}:
                return False
            return None
        if ftype == "I" or ftype == "+":
            if len(chunk) < 4:
                return None
            return struct.unpack("<i", chunk[:4])[0]
        if ftype in {"B", "O"}:
            if len(chunk) < 8:
                return None
            return struct.unpack("<d", chunk[:8])[0]
        if ftype == "Y":
            if len(chunk) < 8:
                return None
            raw = struct.unpack("<q", chunk[:8])[0]
            return float(decimal.Decimal(raw) / 10000)
        if ftype in {"M", "G"}:
            return self._read_memo(field, chunk)
        if ftype == "T":
            if len(chunk) < 8:
                return None
            julian, millis = struct.unpack("<ii", chunk[:8])
            day = _julian_to_date(julian)
            if not day:
                return None
            return datetime.datetime.combine(day, datetime.time()) + datetime.timedelta(
                milliseconds=millis
            )
        if ftype == "0":
            return chunk.hex().upper()
        if ftype == "@":
            if len(chunk) < 8:
                return None
            raw = struct.unpack("<d", chunk[:8])[0]
            if not raw:
                return None
            day = _julian_to_date(int(raw))
            if not day:
                return None
            fraction = raw - int(raw)
            return datetime.datetime.combine(day, datetime.time()) + datetime.timedelta(
                seconds=fraction * 86400
            )
        # 未知类型：按文本展示，避免界面空白
        return decode_text(chunk, self.encoding).rstrip(" \x00")

    def _read_memo(self, field: DbfField, chunk: bytes) -> str | bytes | None:
        """
        读取备注/通用字段内容。

        @param field 字段定义
        @param chunk 字段原始字节（存放备注块号）
        @return 文本或二进制内容
        @author user-lwl
        @Date 2026-12-14 11:24
        """
        if not self.memo:
            return None
        if self.version in FOXPRO_VERSIONS and field.length >= 4:
            block = struct.unpack("<i", chunk[:4])[0]
        else:
            text = chunk.decode("latin-1").strip(" \x00")
            if not text.isdigit():
                return None
            block = int(text)
        if block <= 0:
            # 空备注：文本字段返回空串，通用字段返回 None，便于界面区分
            return None if field.type == "G" else ""
        return self.memo.read(block, general=(field.type == "G"))

    def _encode_value(self, field: DbfField, value) -> bytes:
        """
        将 Python 值编码为定长字段字节。

        @param field 字段定义
        @param value Python 值
        @return 定长字节串
        @author user-lwl
        @Date 2026-12-14 11:26
        """
        ftype = field.type
        length = field.length
        try:
            if ftype in {"C", "V"}:
                return encode_text("" if value is None else str(value), self.encoding, length)
            if ftype in {"N", "F"}:
                return self._encode_number(field, value)
            if ftype == "D":
                if isinstance(value, datetime.datetime):
                    value = value.date()
                if isinstance(value, datetime.date):
                    return value.strftime("%Y%m%d").encode("ascii").ljust(length, b" ")
                text = str(value or "").strip().replace("-", "").replace("/", "")
                return text.encode("ascii", "replace")[:8].ljust(length, b" ")
            if ftype == "L":
                if value is True:
                    mark = b"T"
                elif value is False:
                    mark = b"F"
                elif value is None or value == "":
                    mark = b"?"
                else:
                    mark = b"T" if bool(value) else b"F"
                return mark.ljust(length, b" ")
            if ftype in {"I", "+"}:
                return struct.pack("<i", int(value or 0))[:length].ljust(length, b"\x00")
            if ftype in {"B", "O"}:
                return struct.pack("<d", float(value or 0))[:length]
            if ftype == "Y":
                raw = int(round(float(value or 0) * 10000))
                return struct.pack("<q", raw)[:length]
            if ftype in {"M", "G"}:
                block = 0
                if self.memo is not None and value:
                    if value not in ("", b""):
                        block = self.memo.write(
                            value, general=(ftype == "G" and not isinstance(value, str))
                        )
                if self.version in FOXPRO_VERSIONS and length >= 4:
                    # VFP 备注指针为 4 字节整数，其余字节补零占位
                    return struct.pack("<i", block)[:4].ljust(length, b"\x00")
                return str(block).rjust(10)[:10].encode("ascii").ljust(length, b" ")
            if ftype == "T":
                if isinstance(value, datetime.datetime):
                    julian = _date_to_julian(value.date())
                    millis = (
                        value.hour * 3600000 + value.minute * 60000
                        + value.second * 1000 + value.microsecond // 1000
                    )
                    return struct.pack("<ii", julian, millis)
                return b"\x00" * length
            if ftype == "0":
                if isinstance(value, (bytes, bytearray)):
                    return bytes(value)[:length].ljust(length, b"\x00")
                return b"\x00" * length
        except (ValueError, TypeError, struct.error):
            pass
        # 兜底：文本填充
        return encode_text("" if value is None else str(value), self.encoding, length)

    def _fit_field_bytes(self, field: DbfField, value) -> bytes:
        """
        编码字段值并严格保证长度为字段定义长度，防止记录长度错位。

        @param field 字段定义
        @param value 字段值
        @return 长度恰为 field.length 的字节串
        @author user-lwl
        @Date 2026-12-14 11:37
        """
        data = self._encode_value(field, value)
        if len(data) < field.length:
            data = data.ljust(field.length, b" ")
        return data[:field.length]

    def _encode_number(self, field: DbfField, value) -> bytes:
        """
        数值字段编码：右对齐、按小数位格式化，超长时退回占位星号。

        @param field 字段定义
        @param value 数值或字符串
        @return 定长字节
        @author user-lwl
        @Date 2026-12-14 11:28
        """
        length = field.length
        if value is None or value == "":
            return b" " * length
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return b" " * length
            return text.encode("latin-1", "replace")[-length:].rjust(length, b" ")
        if isinstance(value, decimal.Decimal):
            value = float(value)
        try:
            if field.decimals > 0:
                text = f"{float(value):.{field.decimals}f}"
            elif isinstance(value, float) and not value.is_integer():
                text = f"{value:.{max(0, length - 8)}f}".rstrip("0").rstrip(".")
            else:
                text = str(int(value))
        except (ValueError, OverflowError):
            text = str(value)
        if len(text) > length:
            return b"*" * length
        return text.encode("latin-1", "replace").rjust(length, b" ")

    # -------------------------------------------------- 记录写入
    def _write_header(self) -> None:
        """
        回写文件头（记录数、更新时间、语言驱动）。

        @author user-lwl
        @Date 2026-12-14 11:30
        """
        self._fh.seek(0, os.SEEK_END)
        end = self._fh.tell()
        self._fh.seek(0)
        head = bytearray(self._fh.read(32))
        today = datetime.date.today()
        head[0] = self.version
        head[1] = today.year % 100
        head[2] = today.month
        head[3] = today.day
        head[4:8] = struct.pack("<I", self.record_count)
        head[8:10] = struct.pack("<H", self.header_length)
        head[10:12] = struct.pack("<H", self.record_length)
        head[29] = langid_from_encoding(self.encoding)
        self._fh.seek(0)
        self._fh.write(bytes(head))
        # 保证文件末尾有 0x1A 结束标记
        self._fh.seek(0, os.SEEK_END)
        if self._fh.tell() == end and end > 0:
            self._fh.seek(end - 1)
            if self._fh.read(1) != b"\x1a":
                self._fh.seek(0, os.SEEK_END)
                self._fh.write(b"\x1a")
        elif self._fh.tell() == end:
            self._fh.write(b"\x1a")
        self._fh.flush()
        self._modified = False

    def update_record(self, index: int, values: list) -> None:
        """
        按记录号整体更新一条记录。

        @param index 记录序号
        @param values 与字段顺序一致的值列表
        @author user-lwl
        @Date 2026-12-14 11:32
        """
        if not self.writable:
            raise DbfError("表以只读方式打开，无法修改")
        if index < 0 or index >= self.record_count:
            raise DbfError(f"记录号 {index} 越界")
        if len(values) != len(self.fields):
            raise DbfError("值数量与字段数量不一致")
        self._fh.seek(self._record_offset(index))
        old = self._fh.read(1)
        flag = b"*" if old == b"*" else b" "
        payload = bytearray(self.record_length)
        payload[0:1] = flag
        for idx, field in enumerate(self.fields):
            # 空值位图字段在下方按值统一生成，这里跳过
            if field.type == "0":
                continue
            start = self.field_offsets[idx]
            data = self._fit_field_bytes(field, values[idx])
            payload[start:start + field.length] = data
        self._write_null_flags_into(payload, values)
        self._fh.seek(self._record_offset(index))
        self._fh.write(bytes(payload))
        self._fh.flush()
        self._modified = True

    def update_cell(self, index: int, field_index: int, value) -> None:
        """
        更新单个单元格，避免整行重写带来的额外开销。

        @param index 记录序号
        @param field_index 字段序号
        @param value 新值
        @author user-lwl
        @Date 2026-12-14 11:34
        """
        if not self.writable:
            raise DbfError("表以只读方式打开，无法修改")
        field = self.fields[field_index]
        data = self._fit_field_bytes(field, value)
        self._fh.seek(self._record_offset(index) + self.field_offsets[field_index])
        self._fh.write(data)
        # 同步空值位图，避免可空字段清空后仍被读成空串/0
        self._write_null_flags(index, field_index, value)
        self._fh.flush()

    def append_record(self, values: list | None = None) -> int:
        """
        追加一条记录（含默认空值）。

        @param values 值列表，None 表示全部留空
        @return 新记录序号
        @author user-lwl
        @Date 2026-12-14 11:36
        """
        if not self.writable:
            raise DbfError("表以只读方式打开，无法追加")
        if values is None:
            values = [None] * len(self.fields)
        payload = bytearray(b" " * self.record_length)
        for idx, field in enumerate(self.fields):
            # 空值位图字段在下方按值统一生成，这里跳过
            if field.type == "0":
                continue
            start = self.field_offsets[idx]
            data = self._fit_field_bytes(field, values[idx] if idx < len(values) else None)
            payload[start:start + field.length] = data
        self._write_null_flags_into(payload, values)
        self._fh.seek(0, os.SEEK_END)
        # 去掉文件末尾的 0x1A 结束标记后再追加
        size = self._fh.tell()
        if size > self.header_length + self.record_count * self.record_length:
            self._fh.truncate(self.header_length + self.record_count * self.record_length)
        self._fh.seek(self.header_length + self.record_count * self.record_length)
        self._fh.write(bytes(payload))
        self._fh.write(b"\x1a")
        self.record_count += 1
        self._modified = True
        if self._deleted_flags is not None:
            if isinstance(self._deleted_flags, bytes):
                self._deleted_flags = bytearray(self._deleted_flags)
            self._deleted_flags.append(ord(" "))
        self._write_header()
        return self.record_count - 1

    def delete_record(self, index: int, deleted: bool = True) -> None:
        """
        设置记录的删除标记（逻辑删除）。

        @param index 记录序号
        @param deleted True 表示删除，False 表示恢复
        @author user-lwl
        @Date 2026-12-14 11:38
        """
        if not self.writable:
            raise DbfError("表以只读方式打开，无法修改")
        self._fh.seek(self._record_offset(index))
        self._fh.write(b"*" if deleted else b" ")
        self._fh.flush()
        if self._deleted_flags is not None and index < len(self._deleted_flags):
            if isinstance(self._deleted_flags, bytes):
                self._deleted_flags = bytearray(self._deleted_flags)
            self._deleted_flags[index] = ord("*") if deleted else ord(" ")

    def deleted_count(self) -> int:
        """
        统计已逻辑删除的记录数（使用缓存的删除标记，速度与记录数线性但无随机读）。

        @return 删除记录数
        @author user-lwl
        @Date 2026-12-14 11:40
        """
        if self._deleted_flags is None or len(self._deleted_flags) != self.record_count:
            self._load_deleted_flags()
        return int(self._deleted_flags.count(b"*"))

    # -------------------------------------------------- 结构维护
    def pack(self) -> int:
        """
        物理删除（打包）所有带删除标记的记录。

        @return 被清理的记录数
        @author user-lwl
        @Date 2026-12-14 11:42
        """
        if not self.writable:
            raise DbfError("表以只读方式打开，无法打包")
        removed = self.rebuild(self.fields, drop_deleted=True)
        return removed

    def rebuild(self, new_fields: list[DbfField], drop_deleted: bool = False,
                new_version: int | None = None) -> int:
        """
        按新的字段结构重建表文件，用于"表设计"与"打包"。

        重建过程先写临时文件，成功后备份原文件为 .bak 并替换，避免中途失败损坏数据。

        @param new_fields 新字段列表
        @param drop_deleted 是否丢弃已删除记录（打包）
        @param new_version 新的版本字节，None 表示保持原版本
        @return 丢弃的记录数
        @author user-lwl
        @Date 2026-12-14 11:44
        """
        if not self.writable:
            raise DbfError("表以只读方式打开，无法修改结构")
        if not new_fields:
            raise DbfError("结构变更后至少需要保留一个字段")
        # 统一整理字段列表，自动维护 _NULLFLAGS 空值位图字段
        new_fields = _prepare_fields(new_fields)
        target_version = new_version if new_version is not None else self.version
        # 只要新结构含备注字段，则版本必须支持备注文件
        need_memo = any(f.type in {"M", "G"} for f in new_fields)
        if need_memo and target_version not in MEMO_VERSIONS:
            target_version = 0x30
        temp_path = self.path + ".tmp"
        temp_memo_ext = ".fpt" if target_version in FOXPRO_VERSIONS else ".dbt"

        old_fields = [f.clone() for f in self.fields]
        # 字段映射：按名称对应（大小写不敏感）
        mapping: list[int | None] = []
        for field in new_fields:
            matched = None
            for idx, old in enumerate(old_fields):
                if old.name.lower() == field.name.lower():
                    matched = idx
                    break
            mapping.append(matched)

        removed = 0
        temp_table = DbfTable.create(
            temp_path,
            new_fields,
            encoding=self.encoding,
            version=target_version,
            memo=need_memo,
        )
        try:
            for index in range(self.record_count):
                deleted = self.is_deleted(index)
                if deleted and drop_deleted:
                    removed += 1
                    continue
                row = self.read_record(index)
                values = []
                for pos, old_idx in enumerate(mapping):
                    if old_idx is None:
                        values.append(None)
                    else:
                        values.append(row[old_idx])
                new_index = temp_table.append_record(values)
                if deleted:
                    temp_table.delete_record(new_index, True)
            temp_table.close()
        except Exception:
            temp_table.close()
            try:
                os.remove(temp_path)
            except OSError:
                pass
            raise

        # 数据复制完成后再关闭原备注句柄，保证替换文件时不被占用
        if self.memo:
            self.memo.close()
            self.memo = None

        # 备份原文件与备注文件
        backup = self.path + ".bak"
        try:
            shutil.copy2(self.path, backup)
            old_memo_path = None
            base, _ = os.path.splitext(self.path)
            for ext in (".dbt", ".DBT", ".fpt", ".FPT"):
                if os.path.exists(base + ext):
                    old_memo_path = base + ext
                    shutil.copy2(old_memo_path, old_memo_path + ".bak")
                    break
        except OSError:
            pass

        self._fh.close()
        os.replace(temp_path, self.path)

        # 替换备注文件
        temp_memo_path = os.path.splitext(temp_path)[0] + temp_memo_ext
        base, _ = os.path.splitext(self.path)
        target_memo_path = base + temp_memo_ext
        for ext in (".dbt", ".DBT", ".fpt", ".FPT"):
            stale = base + ext
            if os.path.exists(stale) and stale != target_memo_path:
                try:
                    os.remove(stale)
                except OSError:
                    pass
        if os.path.exists(temp_memo_path):
            if os.path.exists(target_memo_path):
                try:
                    os.remove(target_memo_path)
                except OSError:
                    pass
            os.replace(temp_memo_path, target_memo_path)
        elif os.path.exists(target_memo_path) and not need_memo:
            try:
                os.remove(target_memo_path)
            except OSError:
                pass

        # 重新打开
        self._fh = open(self.path, "r+b")
        self._read_header()
        self.encoding = self.encoding_override or self.encoding
        return removed

    # -------------------------------------------------- 新建表
    @classmethod
    def create(cls, path: str, fields: list[DbfField], encoding: str = "gbk",
               version: int = 0x30, memo: bool | None = None) -> "DbfTable":
        """
        新建一个 DBF 表并返回可写对象。

        @param path 目标文件路径
        @param fields 字段定义列表
        @param encoding 文本编码
        @param version 版本字节，默认 Visual FoxPro
        @param memo 是否创建备注文件，None 表示根据字段自动判断
        @return 新建的表对象
        @author user-lwl
        @Date 2026-12-14 11:46
        """
        if not fields:
            raise DbfError("至少需要一个字段")
        # 统一整理字段列表：自动补充/剔除 _NULLFLAGS 空值位图字段
        fields = _prepare_fields(fields)
        if memo is None:
            memo = any(f.type in {"M", "G"} for f in fields)
        if memo and version not in MEMO_VERSIONS:
            version = 0x30
        header_length = 32 + 32 * len(fields) + 1
        record_length = 1 + sum(max(1, f.length) for f in fields)
        head = bytearray(32)
        today = datetime.date.today()
        head[0] = version
        head[1] = today.year % 100
        head[2] = today.month
        head[3] = today.day
        head[4:8] = struct.pack("<I", 0)
        head[8:10] = struct.pack("<H", header_length)
        head[10:12] = struct.pack("<H", record_length)
        head[29] = langid_from_encoding(encoding)

        buffer = bytearray()
        buffer += head
        for field in fields:
            block = bytearray(32)
            # DBF 字段名区为 ASCII，非 ASCII 名称会被写成乱码，这里直接拒绝
            try:
                name_bytes = field.name.encode("ascii")
            except UnicodeEncodeError as exc:
                raise DbfError(f"字段名「{field.name}」包含非 ASCII 字符，请使用英文或拼音") from exc
            if len(name_bytes) > 10:
                raise DbfError(f"字段名「{field.name}」超过 10 个字符")
            block[0:len(name_bytes)] = name_bytes
            block[11] = ord(field.type)
            block[16] = max(1, field.length) & 0xFF
            block[17] = field.decimals & 0xFF
            # 第 18 字节写入字段标志（0x02=允许 NULL），保证可空属性可被 VFP 识别
            block[18] = field.flags & 0xFF
            buffer += block
        buffer += b"\x0d"
        # 表头末尾补 0 对齐（部分工具要求）
        if len(buffer) < header_length:
            buffer += b"\x00" * (header_length - len(buffer))

        with open(path, "wb") as fh:
            fh.write(bytes(buffer))
            fh.write(b"\x1a")

        if memo:
            ext = ".fpt" if version in FOXPRO_VERSIONS else ".dbt"
            memo_path = os.path.splitext(path)[0] + ext
            with open(memo_path, "wb") as fh:
                if ext == ".fpt":
                    # FPT 头部：下一空闲块(4) + 保留(2) + 块大小(2)，大端
                    fh.write(struct.pack(">IHH", 1, 0, 512))
                    fh.write(b"\x00" * (512 - 8))
                else:
                    fh.write(b"\x00" * 512)

        table = cls(path, encoding=encoding, writable=True)
        table.version = version
        table.encoding = encoding
        if table.memo:
            table.memo.encoding = encoding
        return table


def create_table(path: str, fields: list[DbfField], encoding: str = "gbk",
                 version: int = 0x30) -> DbfTable:
    """
    便捷函数：新建 DBF 表。

    @param path 文件路径
    @param fields 字段列表
    @param encoding 编码
    @param version 版本字节
    @return 表对象
    @author user-lwl
    @Date 2026-12-14 11:48
    """
    return DbfTable.create(path, fields, encoding=encoding, version=version)


def describe_version(version: int) -> str:
    """
    获取版本字节的中文描述。

    @param version 版本字节
    @return 中文描述
    @author user-lwl
    @Date 2026-12-14 11:49
    """
    return VERSION_NAMES.get(version, f"未知版本(0x{version:02X})")
