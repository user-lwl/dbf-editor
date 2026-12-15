# -*- coding: utf-8 -*-
"""
查询结果导出模块。

支持 CSV、Excel（.xlsx）、SQL 插入脚本，以及 dBASE III / dBASE IV /
FoxPro 2.x / Visual FoxPro 多版本 DBF 文件。
文本类格式按调用方给定的列名与行数据导出，与 DBF 字段类型解耦；
DBF 导出会根据数据内容自动推断字段类型与长度。

@author user-lwl
@Date 2026-12-14 14:00
"""

from __future__ import annotations

import csv
import datetime
import decimal
import os

from .dbf_engine import DbfField, DbfTable


def _plain(value):
    """
    把单元格值转换为可序列化的普通值。

    @param value 原始值
    @return 普通 Python 值
    @author user-lwl
    @Date 2026-12-14 14:02
    """
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat(sep=" ") if isinstance(value, datetime.datetime) \
            else value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    return value


def _cell_text(value) -> str:
    """
    把值转换为导出用的文本。

    @param value 原始值
    @return 文本
    @author user-lwl
    @Date 2026-12-14 14:04
    """
    if value is None:
        return ""
    value = _plain(value)
    if isinstance(value, float):
        # 去掉无意义的浮点尾零
        text = f"{value:.10f}".rstrip("0").rstrip(".")
        return text if text else "0"
    return str(value)


def export_csv(columns: list[str], rows: list[list], path: str,
               encoding: str = "utf-8-sig") -> int:
    """
    导出为 CSV 文件。

    @param columns 列名
    @param rows 数据行
    @param path 目标路径
    @param encoding 文本编码，默认带 BOM 的 UTF-8（Excel 直接打开不乱码）
    @return 导出的数据行数
    @author user-lwl
    @Date 2026-12-14 14:06
    """
    with open(path, "w", encoding=encoding, newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(columns)
        for row in rows:
            writer.writerow([_cell_text(v) for v in row])
    return len(rows)


def export_xlsx(columns: list[str], rows: list[list], path: str,
                sheet_name: str = "数据") -> int:
    """
    导出为 Excel 工作簿（表头加粗、冻结首行、自适应列宽）。

    @param columns 列名
    @param rows 数据行
    @param path 目标路径
    @param sheet_name 工作表名称
    @return 导出的数据行数
    @author user-lwl
    @Date 2026-12-14 14:08
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = (sheet_name or "数据")[:31]
    sheet.append(list(columns))
    head_fill = PatternFill("solid", fgColor="E8F0FE")
    for col_index in range(1, len(columns) + 1):
        cell = sheet.cell(row=1, column=col_index)
        cell.font = Font(bold=True, color="1F2D3D")
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")

    widths = [min(40, max(8, len(str(c)) * 2 + 4)) for c in columns]
    for row in rows:
        sheet.append([_plain(v) for v in row])
        for idx, value in enumerate(row):
            if idx < len(widths):
                text = _cell_text(value)
                # 中文字符按 2 个宽度估算
                width = sum(2 if ord(ch) > 127 else 1 for ch in text) + 3
                widths[idx] = min(40, max(widths[idx], width))
    for idx, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(idx)].width = width
    sheet.freeze_panes = "A2"
    workbook.save(path)
    return len(rows)


def export_sql(columns: list[str], rows: list[list], path: str, table_name: str,
               encoding: str = "utf-8") -> int:
    """
    导出为 SQL 插入脚本。

    @param columns 列名
    @param rows 数据行
    @param path 目标路径
    @param table_name 目标表名
    @param encoding 文本编码
    @return 导出的数据行数
    @author user-lwl
    @Date 2026-12-14 14:12
    """
    table = table_name or "data_table"
    column_sql = ", ".join(f'"{c}"' for c in columns)
    with open(path, "w", encoding=encoding, newline="") as fh:
        fh.write(f"-- 由 DBF 编辑器导出，共 {len(rows)} 行\n")
        for row in rows:
            values = []
            for value in row:
                if value is None:
                    values.append("NULL")
                elif isinstance(value, bool):
                    values.append("1" if value else "0")
                elif isinstance(value, (int, float, decimal.Decimal)):
                    values.append(str(_plain(value)))
                else:
                    text = _cell_text(value).replace("'", "''")
                    values.append(f"'{text}'")
            fh.write(f'INSERT INTO "{table}" ({column_sql}) VALUES ('
                     f'{", ".join(values)});\n')
    return len(rows)


# 导出格式：显示名称 -> (扩展名, 过滤器)
EXPORT_FORMATS: list[tuple[str, str, str]] = [
    ("CSV 文件", ".csv", "CSV 文件 (*.csv)"),
    ("Excel 工作簿", ".xlsx", "Excel 工作簿 (*.xlsx)"),
    ("SQL 插入脚本", ".sql", "SQL 脚本 (*.sql)"),
]

# DBF 导出可选的版本：显示名称 -> 文件头版本字节
# 常用版本在前，dBASE III 作为默认；dBASE II/FoxBASE+ 作为兼容旧系统的兜底
# 说明：0x02 采用 dBASE III 及以上的 32 字节字段描述结构（FoxBASE+/dBASE II 兼容写法），
# 不写入备注文件。
DBF_EXPORT_VERSIONS: list[tuple[str, int]] = [
    ("dBASE III", 0x03),
    ("dBASE IV", 0x04),
    ("FoxPro 2.x + 备注", 0xF5),
    ("Visual FoxPro 3.0", 0x30),
    ("dBASE II / FoxBASE+", 0x02),
]

# 支持备注文件的导出格式
DBF_MEMO_VERSIONS = {0xF5, 0x30}


def _dbf_field_name(name: str, index: int, used: set[str]) -> str:
    """
    把任意列名转换为合法且不重复的 DBF 字段名。

    DBF 字段名最长 10 个字符且只允许 ASCII，因此非 ASCII 字符会被替换为下划线，
    转换后重名时追加序号。

    @param name 原始列名
    @param index 列序号（从 0 开始）
    @param used 已占用的字段名集合（会被就地更新）
    @return 合法字段名
    @author user-lwl
    @Date 2026-12-14 23:52
    """
    text = "".join(
        ch if (ch.isascii() and (ch.isalnum() or ch == "_")) else "_"
        for ch in str(name or "")
    ).strip("_").upper()
    if not text:
        text = f"FIELD{index + 1}"
    text = text[:10]
    base = text
    suffix = 1
    while text in used:
        tail = str(suffix)
        text = base[:10 - len(tail)] + tail
        suffix += 1
    used.add(text)
    return text


def _encoded_len(text: str, encoding: str) -> int:
    """
    计算文本按目标编码写入 DBF 时占用的字节数。

    @param text 文本
    @param encoding 编码
    @return 字节长度
    @author user-lwl
    @Date 2026-12-14 23:53
    """
    return len(str(text).encode(encoding, "replace"))


def _decimal_places(value) -> int:
    """
    估算数值的小数位数。

    @param value 数值
    @return 小数位数（最多 10 位）
    @author user-lwl
    @Date 2026-12-14 23:54
    """
    if isinstance(value, decimal.Decimal):
        return max(0, min(10, -value.as_tuple().exponent))
    text = repr(float(value))
    if "e" in text or "E" in text:
        return 6
    return min(10, len(text.split(".")[1])) if "." in text else 0


def _infer_dbf_field(values: list, allow_memo: bool, encoding: str) -> tuple[str, int, int]:
    """
    根据一列数据的实际内容推断 DBF 字段类型、长度与小数位。

    @param values 该列的非空值列表
    @param allow_memo 当前版本是否支持备注字段
    @param encoding 文本编码
    @return (类型, 长度, 小数位)
    @author user-lwl
    @Date 2026-12-14 23:55
    """
    if not values:
        return "C", 20, 0

    numbers = [v for v in values if isinstance(v, (int, float, decimal.Decimal))
               and not isinstance(v, bool)]
    if len(numbers) == len(values):
        # 整数列：按最大位数决定长度，超过 17 位时退回字符型避免溢出
        if all(isinstance(v, int) for v in numbers):
            digits = max(len(str(abs(int(v)))) for v in numbers) or 1
            if digits <= 17:
                return "N", min(18, max(6, digits + 1)), 0
            return "C", min(254, digits), 0
        decimals = max(_decimal_places(v) for v in numbers)
        whole = max(len(str(abs(int(v)))) for v in numbers) or 1
        if whole + decimals <= 16:
            return "N", min(18, max(6, whole + decimals + 2)), decimals
        return "C", 20, 0

    if all(isinstance(v, bool) for v in values):
        return "L", 1, 0
    if all(isinstance(v, datetime.datetime) for v in values):
        return "C", 19, 0
    if all(isinstance(v, datetime.date) for v in values):
        return "D", 8, 0

    # 其余情况统一按文本处理（含 bytes 转十六进制、混合类型 str()）
    texts = []
    for value in values:
        if isinstance(value, (bytes, bytearray)):
            texts.append(bytes(value).hex())
        else:
            texts.append(str(value))
    width = max(_encoded_len(text, encoding) for text in texts) or 1
    if width > 254:
        if allow_memo:
            return "M", 10, 0
        return "C", 254, 0
    return "C", width, 0


def _plan_dbf_fields(columns: list[str], rows: list[list],
                     allow_memo: bool, encoding: str) -> list[DbfField]:
    """
    为一组二维数据规划 DBF 字段定义。

    @param columns 列名
    @param rows 数据行
    @param allow_memo 当前版本是否支持备注字段
    @param encoding 文本编码
    @return 字段定义列表
    @author user-lwl
    @Date 2026-12-14 23:56
    """
    used: set[str] = set()
    fields: list[DbfField] = []
    for index, column in enumerate(columns):
        values = [row[index] for row in rows
                  if index < len(row) and row[index] is not None and row[index] != ""]
        ftype, length, decimals = _infer_dbf_field(values, allow_memo, encoding)
        fields.append(DbfField(_dbf_field_name(column, index, used),
                               ftype, length, decimals))
    return fields


def export_dbf(columns: list[str], rows: list[list], path: str,
               version: int = 0x30, encoding: str = "gbk") -> int:
    """
    导出为指定版本的 DBF 表。

    字段名与类型由列名和数据自动推断：整数/小数转为 N，日期转为 D，逻辑值转为 L，
    文本转为 C；文本超过 254 字节且版本支持备注时转为 M。

    @param columns 列名
    @param rows 数据行
    @param path 目标路径
    @param version DBF 版本字节，见 DBF_EXPORT_VERSIONS
    @param encoding 文本编码（中文建议 GBK）
    @return 导出的数据行数
    @author user-lwl
    @Date 2026-12-14 23:58
    """
    allow_memo = version in DBF_MEMO_VERSIONS
    fields = _plan_dbf_fields(columns, rows, allow_memo, encoding)
    table = DbfTable.create(path, fields, encoding=encoding, version=version)
    try:
        for row in rows:
            values = []
            for index in range(len(fields)):
                value = row[index] if index < len(row) else None
                if isinstance(value, (bytes, bytearray)):
                    value = bytes(value).hex()
                elif isinstance(value, decimal.Decimal):
                    value = float(value)
                values.append(value)
            table.append_record(values)
    finally:
        table.close()
    return len(rows)


def export_data(fmt: str, columns: list[str], rows: list[list], path: str,
                table_name: str = "data_table", csv_encoding: str = "utf-8-sig",
                dbf_version: int = 0x30, dbf_encoding: str = "gbk") -> int:
    """
    按格式导出数据（界面统一调用入口）。

    @param fmt 格式：csv / xlsx / sql / dbf
    @param columns 列名
    @param rows 数据行
    @param path 目标路径
    @param table_name SQL 脚本使用的表名
    @param csv_encoding CSV 编码
    @param dbf_version DBF 版本字节
    @param dbf_encoding DBF 文本编码
    @return 导出的数据行数
    @author user-lwl
    @Date 2026-12-14 14:14
    """
    fmt = (fmt or "csv").lower()
    directory = os.path.dirname(os.path.abspath(path))
    if directory and not os.path.exists(directory):
        os.makedirs(directory, exist_ok=True)
    if fmt == "csv":
        return export_csv(columns, rows, path, csv_encoding)
    if fmt == "xlsx":
        return export_xlsx(columns, rows, path)
    if fmt == "sql":
        return export_sql(columns, rows, path, table_name)
    if fmt == "dbf":
        encoding = "utf-8" if str(dbf_encoding).lower().startswith("utf-8") else dbf_encoding
        return export_dbf(columns, rows, path, version=dbf_version, encoding=encoding)
    raise ValueError(f"不支持的导出格式：{fmt}")
