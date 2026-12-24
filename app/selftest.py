# -*- coding: utf-8 -*-
"""
无界面自检模块（打包后验证用）。

运行方式：DbfEditor.exe --selftest
自检内容：DBF 建库/读写/备注、SQL 查询与回写、多种格式导出、结构重建、
复合索引（.cdx）的建立与删除。
全部通过时返回 0，任意一项失败返回 1，便于自动化验证 exe 是否可用。

@author user-lwl
@Date 2026-12-14 18:50
"""

from __future__ import annotations

import datetime
import os
import shutil
import tempfile

# 自检输出收集（无控制台的 exe 也能通过日志文件查看结果）
_LOG: list[str] = []


def _emit(text: str) -> None:
    """
    输出一行自检信息。

    打包为无控制台的 exe 时 stdout 被重定向到日志文件，若该文件不可写
    （例如用户目录权限受限），print 会抛 OSError 并让自检误判为崩溃，
    因此这里统一吞掉输出异常。

    @param text 输出内容
    @author user-lwl
    @Date 2026-12-14 21:10
    """
    try:
        print(text)
    except OSError:
        pass


def _check(condition: bool, message: str, failures: list[str]) -> None:
    """
    记录一项检查结果。

    @param condition 是否通过
    @param message 检查描述
    @param failures 失败信息收集列表
    @author user-lwl
    @Date 2026-12-14 18:52
    """
    line = ("[通过] " if condition else "[失败] ") + message
    _emit(line)
    _LOG.append(line)
    if not condition:
        failures.append(message)


def _write_log(lines: list[str]) -> str:
    """
    把自检输出写入临时日志文件，便于无控制台的 exe 验证。

    @param lines 输出行
    @return 日志文件路径
    @author user-lwl
    @Date 2026-12-14 18:53
    """
    path = os.path.join(tempfile.gettempdir(), "DbfEditor_selftest.log")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError:
        pass
    return path


def run_selftest() -> int:
    """
    执行自检流程。

    @return 0 表示全部通过，1 表示存在失败项
    @author user-lwl
    @Date 2026-12-14 18:54
    """
    from .cdx_engine import (
        CdxIndexSpec,
        build_cdx,
        delete_cdx,
        find_cdx,
        read_tags,
    )
    from .dbf_engine import DbfField, DbfTable, create_table
    from .exporter import export_data
    from .sql_bridge import SqlBridge

    failures: list[str] = []
    temp = tempfile.mkdtemp(prefix="dfbeditor_selftest_")
    try:
        path = os.path.join(temp, "selftest.dbf")
        fields = [
            DbfField("CODE", "C", 10, 0),
            DbfField("NAME", "C", 24, 0),
            DbfField("AMT", "N", 12, 2),
            DbfField("BIRTH", "D", 8, 0),
            DbfField("NOTE", "M", 10, 0),
        ]
        table = create_table(path, fields, encoding="gbk")
        table.append_record(["A001", "测试记录一", 100.25,
                             datetime.date(2020, 1, 2), "备注内容"])
        table.append_record(["A002", "测试记录二", 200.5, None, ""])
        table.close()

        with DbfTable(path) as table:
            row = table.read_record(0)
            _check(row[1] == "测试记录一", "中文读取正常", failures)
            _check(abs(float(row[2]) - 100.25) < 0.001, "数值读取正常", failures)
            _check(row[3] == datetime.date(2020, 1, 2), "日期读取正常", failures)
            _check(row[4] == "备注内容", "备注字段读取正常", failures)
            _check(table.record_count == 2, "记录数正确", failures)

        bridge = SqlBridge()
        with DbfTable(path) as table:
            bridge.load_table(table)
            result = bridge.execute('SELECT NAME, AMT FROM "selftest" ORDER BY AMT')
            _check(result.kind == "query" and len(result.rows) == 2, "SQL 查询可用", failures)
            bridge.execute('UPDATE "selftest" SET AMT = 999.99 WHERE CODE = \'A002\'')
            bridge.execute('INSERT INTO "selftest" (CODE, NAME, AMT) VALUES (\'A003\', \'新增记录\', 5)')
            bridge.execute('DELETE FROM "selftest" WHERE CODE = \'A001\'')
            bridge.close()
        with DbfTable(path) as table:
            _check(table.record_count == 3, "SQL 插入已写回 DBF", failures)
            values = {table.read_record(i)[0]: table.read_record(i) for i in range(table.record_count)}
            _check(abs(float(values["A002"][2]) - 999.99) < 0.001, "SQL 更新已写回 DBF", failures)
            _check(table.is_deleted(0), "SQL 删除已写回 DBF", failures)

        with DbfTable(path) as table:
            rows = table.read_records(0, table.record_count)
            columns = [field.name for field in table.fields]
            for fmt, suffix in (("csv", ".csv"), ("xlsx", ".xlsx"),
                                ("sql", ".sql"), ("dbf", ".dbf")):
                target = os.path.join(temp, "out" + suffix)
                count = export_data(fmt, columns, rows, target)
                ok = os.path.exists(target) and os.path.getsize(target) > 0 and count == len(rows)
                if ok and fmt == "dbf":
                    # DBF 导出后必须能被引擎重新打开且记录数一致
                    with DbfTable(target) as check:
                        ok = check.record_count == len(rows)
                _check(ok, f"{fmt.upper()} 导出正常", failures)

            # dBASE II（FoxBASE+）与 dBASE III 版本导出同样要求可重新打开
            for version, name in ((0x02, "dBASE II/FoxBASE+"), (0x03, "dBASE III")):
                legacy = os.path.join(temp, f"out_{version:02x}.dbf")
                export_data("dbf", columns, rows, legacy, dbf_version=version)
                with DbfTable(legacy) as check:
                    _check(check.version == version and check.record_count == len(rows),
                           f"{name} 导出正常", failures)

            table.rebuild([DbfField("CODE", "C", 10, 0), DbfField("NAME", "C", 30, 0)])
            _check(len(table.fields) == 2 and table.record_count == 3,
                   "表结构重建正常", failures)

            # 复合索引：建立后可回读标签，删除后 DBF 头标志位与文件同步清除
            cdx = build_cdx(path, [
                CdxIndexSpec("BYNAME", "NAME"),
                CdxIndexSpec("BYCODE", "CODE", unique=True),
            ])
            tags = read_tags(cdx)
            _check(len(tags) == 2 and all(tag.entry_count == 3 for tag in tags),
                   "复合索引生成与读取正常", failures)
            with open(path, "rb") as handle:
                handle.seek(28)
                flag = handle.read(1)[0]
            _check(flag & 0x01 == 0x01, "DBF 头结构索引标志已置位", failures)
            _check(delete_cdx(path) and find_cdx(path) is None,
                   "索引删除正常", failures)
            with open(path, "rb") as handle:
                handle.seek(28)
                flag = handle.read(1)[0]
            _check(flag & 0x01 == 0x00, "删除索引后 DBF 头标志已清除", failures)
    except Exception as exc:  # 自检过程中任何异常都视为失败
        line = f"[异常] {exc}"
        _emit(line)
        _LOG.append(line)
        failures.append(str(exc))
    finally:
        shutil.rmtree(temp, ignore_errors=True)

    summary = f"自检失败：{len(failures)} 项" if failures else "自检全部通过"
    _emit(summary)
    _LOG.append(summary)
    log_path = _write_log(_LOG)
    _emit(f"自检日志：{log_path}")
    return 1 if failures else 0
