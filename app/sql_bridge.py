# -*- coding: utf-8 -*-
"""
DBF 与 SQLite 之间的桥接层，为 SQL 查询窗口提供支持。

设计思路：
  * 把当前表（或同目录全部表）加载到内存 SQLite，直接复用成熟的 SQL 引擎；
  * 每条记录额外保存 __recno（记录号），执行 UPDATE/INSERT/DELETE 后按记录号回写 DBF；
  * 回写采用"只改变化行"的策略，未变化的记录不动，保证 VFP 中的自增/索引相对安全。

@author user-lwl
@Date 2026-12-14 13:10
"""

from __future__ import annotations

import datetime
import os
import re
import sqlite3
from dataclasses import dataclass, field as dataclass_field

from .dbf_engine import DbfError, DbfField, DbfTable

# 记录号列名（SQL 中可直接使用）
RECNO_COLUMN = "__recno"


@dataclass
class SqlResult:
    """
    SQL 执行结果。

    @author user-lwl
    @Date 2026-12-14 13:12
    """

    kind: str = "query"                      # query / dml / error
    columns: list[str] = dataclass_field(default_factory=list)
    rows: list[list] = dataclass_field(default_factory=list)
    message: str = ""
    elapsed_ms: int = 0


def sanitize_identifier(name: str) -> str:
    """
    把 DBF 文件名/字段名转换为可用的 SQL 标识符片段。

    @param name 原始名称
    @return 仅保留中英文、数字与下划线的名称
    @author user-lwl
    @Date 2026-12-14 13:14
    """
    cleaned = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff]", "_", name or "")
    if not cleaned:
        cleaned = "t"
    if cleaned[0].isdigit():
        cleaned = "t_" + cleaned
    return cleaned


def _sqlite_type(field: DbfField) -> str:
    """
    根据 DBF 字段类型推断 SQLite 列类型。

    @param field 字段定义
    @return SQLite 类型名
    @author user-lwl
    @Date 2026-12-14 13:16
    """
    if field.type in {"I", "+", "L"}:
        return "INTEGER"
    if field.type in {"N", "F", "B", "Y", "O"}:
        return "INTEGER" if field.decimals == 0 and field.type == "N" else "REAL"
    if field.type in {"G", "Q"}:
        return "BLOB"
    return "TEXT"


def _to_sqlite_value(field: DbfField, value):
    """
    把 DBF 值转换为 SQLite 可存储的值。

    @param field 字段定义
    @param value DBF 值
    @return SQLite 值
    @author user-lwl
    @Date 2026-12-14 13:18
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat(sep=" ") if isinstance(value, datetime.datetime) \
            else value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if field.type in {"N", "F", "I", "B", "Y", "O", "+"}:
        return value
    return str(value)


def _from_sqlite_value(field: DbfField, value):
    """
    把 SQLite 值转换回 DBF 字段可接受的值（含日期解析）。

    @param field 字段定义
    @param value SQLite 值
    @return DBF 值
    @author user-lwl
    @Date 2026-12-14 13:20
    """
    if value is None:
        return None
    if field.type in {"D"}:
        if isinstance(value, datetime.date):
            return value
        text = str(value).strip().replace("-", "").replace("/", "")[:8]
        try:
            return datetime.date(int(text[0:4]), int(text[4:6]), int(text[6:8]))
        except (ValueError, IndexError):
            return None
    if field.type in {"T", "@"}:
        if isinstance(value, datetime.datetime):
            return value
        text = str(value).strip()
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
                    "%Y-%m-%d"):
            try:
                return datetime.datetime.strptime(text, fmt)
            except ValueError:
                continue
        return None
    if field.type == "L":
        if isinstance(value, str):
            return value.strip().upper() in {"T", "Y", "1", "TRUE"}
        return bool(value)
    if field.type in {"N", "F", "I", "B", "Y", "O", "+"}:
        try:
            if field.type == "I" or field.type == "+":
                return int(value)
            return float(value) if field.decimals > 0 else int(value)
        except (TypeError, ValueError):
            return None
    if field.type in {"G", "Q"}:
        return value if isinstance(value, (bytes, bytearray)) else str(value).encode("utf-8")
    return str(value)


class SqlBridge:
    """
    DBF 表的内存 SQL 引擎。

    @author user-lwl
    @Date 2026-12-14 13:22
    """

    def __init__(self) -> None:
        """
        初始化内存数据库。

        @author user-lwl
        @Date 2026-12-14 13:22
        """
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = None
        # 别名 -> (表对象, 字段列表, 记录号 -> 原始值快照)
        self._tables: dict[str, tuple[DbfTable, list[DbfField], dict[int, list]]] = {}
        self._column_map: dict[str, list[str]] = {}

    # -------------------------------------------------- 装载
    def load_table(self, table: DbfTable, alias: str | None = None) -> str:
        """
        把一张 DBF 表装入内存数据库。

        @param table 已打开的 DBF 表
        @param alias SQL 中使用的表名，None 表示用文件名
        @return 实际使用的表名
        @author user-lwl
        @Date 2026-12-14 13:24
        """
        name = sanitize_identifier(alias or os.path.splitext(os.path.basename(table.path))[0])
        base_name = name
        suffix = 2
        while name in self._tables:
            name = f"{base_name}_{suffix}"
            suffix += 1

        columns = [RECNO_COLUMN] + [sanitize_identifier(f.name) for f in table.fields]
        # 字段名去重（极少见，但避免 SQLite 报错）
        seen: set[str] = set()
        unique_columns = []
        for idx, col in enumerate(columns):
            cname = col
            n = 2
            while cname in seen:
                cname = f"{col}_{n}"
                n += 1
            seen.add(cname)
            unique_columns.append(cname)
        if len(unique_columns) != len(columns):
            columns = unique_columns

        defs = ", ".join(
            # __recno 允许为空：INSERT 未指定记录号时保持 NULL，便于识别"新增行"
            [f'"{RECNO_COLUMN}" INTEGER']
            + [f'"{columns[i + 1]}" {_sqlite_type(table.fields[i])}'
               for i in range(len(table.fields))]
        )
        self.conn.execute(f'DROP TABLE IF EXISTS "{name}"')
        self.conn.execute(f'CREATE TABLE "{name}" ({defs})')

        placeholders = ",".join(["?"] * len(columns))
        insert_sql = f'INSERT INTO "{name}" VALUES ({placeholders})'
        snapshot: dict[int, list] = {}
        batch = []
        all_rows = table.read_records(0, table.record_count)
        for recno, row in enumerate(all_rows):
            values = [recno] + [_to_sqlite_value(f, row[i]) for i, f in enumerate(table.fields)]
            batch.append(values)
            snapshot[recno] = [_to_sqlite_value(f, row[i]) for i, f in enumerate(table.fields)]
            if len(batch) >= 500:
                self.conn.executemany(insert_sql, batch)
                batch.clear()
        if batch:
            self.conn.executemany(insert_sql, batch)
        self.conn.commit()

        self._tables[name] = (table, [f.clone() for f in table.fields], snapshot)
        self._column_map[name] = columns
        return name

    def load_folder(self, folder: str, encoding: str | None = None) -> dict[str, str]:
        """
        装载目录下全部 DBF 文件，便于多表关联查询。

        @param folder 目录路径
        @param encoding 编码，None 表示自动
        @return 文件名 -> 表名 的映射
        @author user-lwl
        @Date 2026-12-14 13:26
        """
        result: dict[str, str] = {}
        for entry in sorted(os.listdir(folder)):
            if not entry.lower().endswith(".dbf"):
                continue
            path = os.path.join(folder, entry)
            try:
                table = DbfTable(path, encoding=encoding, writable=True)
            except DbfError:
                continue
            result[entry] = self.load_table(table)
        return result

    def loaded_tables(self) -> dict[str, int]:
        """
        返回已装载的表及记录数。

        @return 表名 -> 记录数
        @author user-lwl
        @Date 2026-12-14 13:28
        """
        return {name: len(t[2]) for name, t in self._tables.items()}

    def columns_of(self, table_name: str) -> list[str]:
        """
        获取某表在 SQL 中的列名列表。

        @param table_name 表名
        @return 列名列表
        @author user-lwl
        @Date 2026-12-14 13:30
        """
        return list(self._column_map.get(table_name, []))

    # -------------------------------------------------- 执行
    def execute(self, sql: str) -> SqlResult:
        """
        执行一条（或一组）SQL，并在写入语句后回写 DBF。

        @param sql SQL 文本
        @return 执行结果
        @author user-lwl
        @Date 2026-12-14 13:32
        """
        import time

        started = time.time()
        text = (sql or "").strip()
        if not text:
            return SqlResult(kind="error", message="SQL 不能为空")
        statements = self._split_statements(text)
        result = SqlResult()
        changed_before = self.conn.total_changes
        try:
            for statement in statements:
                cursor = self.conn.execute(statement)
                if cursor.description:
                    result.kind = "query"
                    result.columns = [d[0] for d in cursor.description]
                    result.rows = [list(r) for r in cursor.fetchall()]
                else:
                    result.kind = "dml"
        except sqlite3.Error as exc:
            self.conn.rollback()
            return SqlResult(kind="error", message=f"{exc}")
        changed = self.conn.total_changes - changed_before
        try:
            self.conn.commit()
        except sqlite3.Error:
            pass
        if result.kind != "query" and changed:
            applied = self.sync_all()
            result.message = f"语句执行成功，影响 {changed} 行；已回写 {applied} 处修改到 DBF 文件。"
        elif result.kind == "query":
            result.message = f"查询返回 {len(result.rows)} 行"
        else:
            result.message = "语句执行成功"
        result.elapsed_ms = int((time.time() - started) * 1000)
        return result

    def _split_statements(self, text: str) -> list[str]:
        """
        按分号切分多条 SQL（跳过引号内的分号）。

        @param text SQL 文本
        @return 语句列表
        @author user-lwl
        @Date 2026-12-14 13:34
        """
        statements: list[str] = []
        buffer = ""
        quote: str | None = None
        for ch in text:
            if quote:
                buffer += ch
                if ch == quote:
                    quote = None
                continue
            if ch in ("'", '"'):
                quote = ch
                buffer += ch
                continue
            if ch == ";":
                if buffer.strip():
                    statements.append(buffer.strip())
                buffer = ""
                continue
            buffer += ch
        if buffer.strip():
            statements.append(buffer.strip())
        # 兼容末尾带分号但语句为空的场景
        return [s for s in statements if s.strip()]

    # -------------------------------------------------- 回写
    def sync_all(self) -> int:
        """
        把所有已装载表的变化回写到对应 DBF 文件。

        @return 写入的字段/记录修改次数
        @author user-lwl
        @Date 2026-12-14 13:36
        """
        applied = 0
        for name, (table, fields, snapshot) in list(self._tables.items()):
            try:
                applied += self._sync_table(name, table, fields, snapshot)
            except (DbfError, sqlite3.Error):
                continue
        return applied

    def _sync_table(self, name: str, table: DbfTable, fields: list[DbfField],
                    snapshot: dict[int, list]) -> int:
        """
        同步单张表：更新变化行、追加新行、删除被删行。

        @param name SQL 表名
        @param table DBF 表对象
        @param fields 字段定义
        @param snapshot 装载时的数据快照
        @return 修改次数
        @author user-lwl
        @Date 2026-12-14 13:38
        """
        applied = 0
        cursor = self.conn.execute(
            f'SELECT rowid, {RECNO_COLUMN}, '
            + ", ".join([f'"{c}"' for c in self._column_map[name][1:]])
            + f' FROM "{name}" ORDER BY rowid'
        )
        current: dict[int, list] = {}
        new_rows: list[tuple[int, list]] = []
        for row in cursor.fetchall():
            rowid = row[0]
            recno = row[1]
            values = list(row[2:])
            if recno is None:
                new_rows.append((rowid, values))
            else:
                current[int(recno)] = values

        # 1) 更新已存在的记录
        for recno, values in current.items():
            old = snapshot.get(recno)
            if old is None:
                continue
            if old != values:
                converted = [_from_sqlite_value(f, v) for f, v in zip(fields, values)]
                table.update_record(recno, converted)
                snapshot[recno] = values
                applied += 1

        # 2) 追加新记录，并按 rowid 回填记录号，避免重复插入
        for rowid, values in new_rows:
            converted = [_from_sqlite_value(f, v) for f, v in zip(fields, values)]
            recno = table.append_record(converted)
            snapshot[recno] = values
            current[recno] = values
            self.conn.execute(
                f'UPDATE "{name}" SET {RECNO_COLUMN} = ? WHERE rowid = ?', (recno, rowid)
            )
            applied += 1
        self.conn.commit()

        # 3) SQL 中已删除的记录做逻辑删除
        for recno in list(snapshot.keys()):
            if recno not in current:
                try:
                    if not table.is_deleted(recno):
                        table.delete_record(recno, True)
                        applied += 1
                except DbfError:
                    pass
                snapshot.pop(recno, None)
        return applied

    def close(self, keep: DbfTable | None = None) -> None:
        """
        释放 SQLite 连接与 DBF 表句柄。

        @param keep 不关闭的表（通常是主窗口正在使用的当前表，句柄需继续复用）
        @author user-lwl
        @Date 2026-12-14 13:40
        """
        for table, _fields, _snapshot in self._tables.values():
            if table is keep:
                continue
            try:
                table.close()
            except DbfError:
                pass
        self._tables.clear()
        self._column_map.clear()
        try:
            self.conn.close()
        except sqlite3.Error:
            pass
