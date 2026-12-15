# -*- coding: utf-8 -*-
"""
DBF 引擎单元测试。

覆盖：新建、读写、中文编码、备注字段、逻辑删除、打包、结构变更，
并与第三方 dbf 库交叉校验（双向），确保二进制格式兼容 VFP/dBASE。

@author user-lwl
@Date 2026-12-14 12:00
"""

from __future__ import annotations

import datetime
import os
import shutil
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.dbf_engine import (  # noqa: E402
    FIELD_FLAG_NULLABLE,
    DbfError,
    DbfField,
    DbfTable,
    create_table,
    describe_version,
)
from app.exporter import export_dbf  # noqa: E402


def fields_basic() -> list[DbfField]:
    """
    构造测试用字段集合（覆盖常用类型）。

    @return 字段列表
    @author user-lwl
    @Date 2026-12-14 12:02
    """
    return [
        DbfField("NAME", "C", 20, 0),
        DbfField("AGE", "N", 5, 0),
        DbfField("SALARY", "N", 12, 2),
        DbfField("BIRTH", "D", 8, 0),
        DbfField("ACTIVE", "L", 1, 0),
        DbfField("MEMO", "M", 10, 0),
        DbfField("QTY", "I", 4, 0),
        DbfField("RATE", "B", 8, 0),
        DbfField("MONEY", "Y", 8, 4),
        DbfField("CREATED", "T", 8, 0),
    ]


class EngineTest(unittest.TestCase):
    """
    DBF 引擎核心功能测试。

    @author user-lwl
    @Date 2026-12-14 12:04
    """

    def setUp(self) -> None:
        """
        为每个用例创建独立临时目录。

        @author user-lwl
        @Date 2026-12-14 12:04
        """
        self.tmp = tempfile.mkdtemp(prefix="dbf_read_test_")
        self.path = os.path.join(self.tmp, "demo.dbf")

    def tearDown(self) -> None:
        """
        清理临时目录。

        @author user-lwl
        @Date 2026-12-14 12:05
        """
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_create_and_roundtrip(self) -> None:
        """
        新建表并写入多类型数据后能原样读回。

        @author user-lwl
        @Date 2026-12-14 12:06
        """
        table = create_table(self.path, fields_basic(), encoding="gbk", version=0x30)
        try:
            born = datetime.date(1990, 5, 20)
            created = datetime.datetime(2026, 12, 14, 9, 30, 15, 123000)
            table.append_record([
                "张三", 30, 1234.56, born, True, "这是备注内容", 7, 3.25, 99.9999, created,
            ])
            table.append_record(["李四", 25, 0.0, None, False, "", 0, 0.0, 0.0, None])
        finally:
            table.close()

        with DbfTable(self.path) as table:
            self.assertEqual(table.record_count, 2)
            self.assertEqual(table.encoding, "gbk")
            self.assertEqual(describe_version(table.version), "Visual FoxPro")
            row = table.read_record(0)
            self.assertEqual(row[0], "张三")
            self.assertEqual(row[1], 30)
            self.assertAlmostEqual(row[2], 1234.56, places=2)
            self.assertEqual(row[3], born)
            self.assertIs(row[4], True)
            self.assertEqual(row[5], "这是备注内容")
            self.assertEqual(row[6], 7)
            self.assertAlmostEqual(row[7], 3.25, places=6)
            self.assertAlmostEqual(row[8], 99.9999, places=4)
            self.assertEqual(row[9], created)

            second = table.read_record(1)
            self.assertEqual(second[0], "李四")
            self.assertIsNone(second[3])
            self.assertIs(second[4], False)
            self.assertEqual(second[5], "")

    def test_update_and_cell_write(self) -> None:
        """
        整行更新与单元格更新均能生效。

        @author user-lwl
        @Date 2026-12-14 12:08
        """
        table = create_table(self.path, fields_basic()[:3], encoding="gbk")
        index = table.append_record(["王五", 40, 100.5])
        table.update_cell(index, 0, "王五五")
        table.update_record(index, ["赵六", 41, 200.25])
        table.close()

        with DbfTable(self.path) as table:
            row = table.read_record(0)
            self.assertEqual(row[0], "赵六")
            self.assertEqual(row[1], 41)
            self.assertAlmostEqual(row[2], 200.25, places=2)

    def test_delete_undelete_and_pack(self) -> None:
        """
        逻辑删除、恢复与物理打包行为正确。

        @author user-lwl
        @Date 2026-12-14 12:10
        """
        table = create_table(self.path, fields_basic()[:2], encoding="gbk")
        for i in range(5):
            table.append_record([f"记录{i}", i])
        table.delete_record(1)
        self.assertTrue(table.is_deleted(1))
        self.assertEqual(table.deleted_count(), 1)
        table.undelete_record = getattr(table, "undelete_record", None)
        table.delete_record(1, False)
        self.assertFalse(table.is_deleted(1))
        table.delete_record(3)
        removed = table.pack()
        self.assertEqual(removed, 1)
        self.assertEqual(table.record_count, 4)
        names = [table.read_record(i)[0] for i in range(table.record_count)]
        self.assertEqual(names, ["记录0", "记录1", "记录2", "记录4"])
        table.close()

    def test_rebuild_structure(self) -> None:
        """
        加字段、删字段后数据按字段名保留。

        @author user-lwl
        @Date 2026-12-14 12:12
        """
        table = create_table(self.path, fields_basic()[:5], encoding="gbk")
        table.append_record(["张三", 30, 100.0, datetime.date(1990, 1, 1), True, ""])
        table.append_record(["李四", 20, 200.0, None, False, ""])
        new_fields = [
            DbfField("AGE", "N", 5, 0),
            DbfField("NAME", "C", 30, 0),
            DbfField("REMARK", "C", 10, 0),
        ]
        table.rebuild(new_fields)
        self.assertEqual([f.name for f in table.fields], ["AGE", "NAME", "REMARK"])
        row0 = table.read_record(0)
        self.assertEqual(row0[0], 30)
        self.assertEqual(row0[1], "张三")
        self.assertEqual(row0[2], "")
        self.assertEqual(table.record_count, 2)
        table.close()

        with DbfTable(self.path) as reopened:
            self.assertEqual(len(reopened.fields), 3)
            self.assertEqual(reopened.read_record(1)[1], "李四")

    def test_nullable_field_and_nullflags(self) -> None:
        """
        可空字段通过 _NULLFLAGS 位图记录空值，读写与结构重建均保持一致。

        @author user-lwl
        @Date 2026-12-14 22:12
        """
        fields = [
            DbfField("NAME", "C", 10, 0),
            DbfField("AGE", "N", 4, 0, flags=FIELD_FLAG_NULLABLE),
            DbfField("MEMO", "C", 12, 0, flags=FIELD_FLAG_NULLABLE),
        ]
        table = create_table(self.path, fields, encoding="gbk")
        try:
            names = [f.name for f in table.fields]
            self.assertEqual(names, ["NAME", "AGE", "MEMO", "_NULLFLAGS"])
            bitmap = table.fields[-1]
            self.assertEqual(bitmap.type, "0")
            self.assertEqual(bitmap.length, 1)
            self.assertTrue(table.fields[1].nullable)
            self.assertFalse(table.fields[0].nullable)
            # 数据浏览只展示 3 个业务字段
            self.assertEqual(len(table.data_field_indexes), 3)

            table.append_record(["张三", None, None])
            table.append_record(["李四", 28, "备注"])
            rows = table.read_records(0, 2)
            self.assertIsNone(rows[0][1])
            self.assertIsNone(rows[0][2])
            self.assertEqual(rows[1][1], 28)
            self.assertEqual(rows[1][2], "备注")

            # 单格更新：写值与清空都要同步位图
            table.update_cell(0, 1, 30)
            self.assertEqual(table.read_record(0)[1], 30)
            table.update_cell(1, 1, None)
            self.assertIsNone(table.read_record(1)[1])
            # 整行更新同样维护位图（最后一个值为位图字段占位，写入时忽略）
            table.update_record(1, ["李四", None, "备注2", ""])
            self.assertIsNone(table.read_record(1)[1])
        finally:
            table.close()

        with DbfTable(self.path) as reopened:
            self.assertIsNone(reopened.read_record(0)[2])
            self.assertEqual(reopened.read_record(0)[1], 30)
            self.assertEqual(len(reopened.data_field_indexes), 3)

        # 关闭可空后重建：位图字段自动移除，普通数据保留
        with DbfTable(self.path) as reopened:
            reopened.rebuild([
                DbfField("NAME", "C", 10, 0),
                DbfField("AGE", "N", 4, 0),
                DbfField("MEMO", "C", 12, 0),
            ])
            self.assertEqual([f.name for f in reopened.fields],
                             ["NAME", "AGE", "MEMO"])
            self.assertEqual(reopened.read_record(0)[0], "张三")

    def test_memo_dbase3(self) -> None:
        """
        dBASE III 备注（.dbt）读写正常。

        @author user-lwl
        @Date 2026-12-14 12:14
        """
        path = os.path.join(self.tmp, "d3.dbf")
        fields = [DbfField("NO", "C", 8, 0), DbfField("TEXT", "M", 10, 0)]
        table = create_table(path, fields, encoding="gbk", version=0x83)
        table.append_record(["A1", "第一段备注"])
        table.append_record(["A2", "第二段备注内容更长一些"])
        table.close()
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "d3.dbt")))

        with DbfTable(path) as table:
            self.assertEqual(table.read_record(0)[1], "第一段备注")
            self.assertEqual(table.read_record(1)[1], "第二段备注内容更长一些")

    def test_encoding_detection_gbk(self) -> None:
        """
        文件头写 0x03 但内容为 GBK 时也能正确识别中文。

        @author user-lwl
        @Date 2026-12-14 12:16
        """
        table = create_table(self.path, [DbfField("NAME", "C", 20, 0)], encoding="gbk")
        table.append_record(["测试中文编码"])
        table.close()
        # 篡改语言驱动为 0x03（西欧），模拟国产软件生成的文件
        with open(self.path, "r+b") as fh:
            fh.seek(29)
            fh.write(b"\x03")
        with DbfTable(self.path) as table:
            self.assertEqual(table.encoding, "gbk")
            self.assertEqual(table.read_record(0)[0], "测试中文编码")

    def test_cross_check_with_dbf_library(self) -> None:
        """
        与第三方 dbf 库交叉校验写入结果与读取能力。

        @author user-lwl
        @Date 2026-12-14 12:18
        """
        try:
            import dbf  # type: ignore
        except ImportError:
            self.skipTest("未安装 dbf 库，跳过交叉校验")

        table = create_table(self.path, fields_basic()[:3], encoding="gbk")
        table.append_record(["交叉校验", 18, 66.66])
        table.close()

        other = dbf.Table(self.path, codepage="cp936")
        other.open()
        try:
            self.assertEqual(len(other), 1)
            record = other[0]
            self.assertEqual(record[0].strip(), "交叉校验")
            self.assertEqual(int(record[1]), 18)
        finally:
            other.close()

        # 反向：dbf 库写入 -> 本引擎读取
        path2 = os.path.join(self.tmp, "from_lib.dbf")
        lib_table = dbf.Table(
            path2,
            "CODE C(10); TITLE C(30); AMT N(10,2)",
            codepage="cp936",
            dbf_type="vfp",
        )
        lib_table.open(mode=dbf.READ_WRITE)
        try:
            lib_table.append(("X001", "库生成的中文标题", 12.34))
        finally:
            lib_table.close()
        with DbfTable(path2) as table:
            row = table.read_record(0)
            self.assertEqual(row[0], "X001")
            self.assertEqual(row[1], "库生成的中文标题")
            self.assertAlmostEqual(row[2], 12.34, places=2)

    def test_memo_preserved_after_rebuild(self) -> None:
        """
        结构重建（打包）后备注内容仍然可读。

        @author user-lwl
        @Date 2026-12-14 12:24
        """
        table = create_table(self.path, [DbfField("NO", "C", 8, 0),
                                         DbfField("TEXT", "M", 10, 0)], encoding="gbk")
        table.append_record(["B1", "重建前的备注内容"])
        table.append_record(["B2", "第二条备注"])
        table.delete_record(1)
        table.rebuild([DbfField("NO", "C", 8, 0), DbfField("TEXT", "M", 10, 0)],
                      drop_deleted=True)
        self.assertEqual(table.record_count, 1)
        self.assertEqual(table.read_record(0)[1], "重建前的备注内容")
        table.close()

    def test_dbase3_memo_cross_check(self) -> None:
        """
        与第三方 dbf 库交叉校验 dBASE III 备注文件（.dbt）。

        @author user-lwl
        @Date 2026-12-14 12:26
        """
        try:
            import dbf  # type: ignore
        except ImportError:
            self.skipTest("未安装 dbf 库，跳过交叉校验")
        path = os.path.join(self.tmp, "lib_memo.dbf")
        lib_table = dbf.Table(path, "NO C(8); MEMO M", dbf_type="db3", codepage="cp936")
        lib_table.open(mode=dbf.READ_WRITE)
        try:
            lib_table.append(("A1", "库写入的中文备注"))
        finally:
            lib_table.close()

        with DbfTable(path) as table:
            self.assertEqual(table.read_record(0)[1], "库写入的中文备注")
            table.append_record(["A2", "引擎写入的备注"])

        verify = dbf.Table(path, codepage="cp936")
        verify.open()
        try:
            values = [str(row[1]).strip() for row in verify]
        finally:
            verify.close()
        self.assertEqual(values, ["库写入的中文备注", "引擎写入的备注"])

    def test_reject_non_ascii_field_name(self) -> None:
        """
        新建表时拒绝中文等非 ASCII 字段名，避免文件内出现乱码。

        @author user-lwl
        @Date 2026-12-14 12:28
        """
        with self.assertRaises(DbfError):
            create_table(self.path, [DbfField("客户", "C", 10, 0)])

    def test_append_after_reopen_keeps_records(self) -> None:
        """
        重新打开后追加记录不会破坏已有数据与文件头。

        @author user-lwl
        @Date 2026-12-14 12:20
        """
        table = create_table(self.path, fields_basic()[:2], encoding="gbk")
        table.append_record(["甲", 1])
        table.close()
        with DbfTable(self.path) as table:
            table.append_record(["乙", 2])
        with DbfTable(self.path) as table:
            self.assertEqual(table.record_count, 2)
            self.assertEqual(table.read_record(0)[0], "甲")
            self.assertEqual(table.read_record(1)[0], "乙")
            self.assertEqual(table.read_record(1)[1], 2)

    def test_number_format_preserved(self) -> None:
        """
        数值写入格式符合字段长度与小数位。

        @author user-lwl
        @Date 2026-12-14 12:22
        """
        table = create_table(self.path, [DbfField("AMT", "N", 8, 2)], encoding="gbk")
        table.append_record([1.5])
        table.close()
        with open(self.path, "rb") as fh:
            head_len = struct.unpack("<H", fh.read(10)[8:10])[0]
            fh.seek(head_len)
            raw = fh.read(9)
        self.assertEqual(raw[0:1], b" ")
        self.assertEqual(raw[1:9].decode("latin-1"), "    1.50")


    def test_export_dbf_versions(self) -> None:
        """
        导出 DBF 支持 dBASE III/IV、FoxPro 2.x 与 Visual FoxPro，
        重新打开后版本字节、字段与数据保持一致。

        @author user-lwl
        @Date 2026-12-15 00:30
        """
        columns = ["编号", "名称", "金额", "日期", "长文本"]
        rows = [
            ["A01", "中文名称", 12.5, datetime.date(2024, 5, 1), "短文本"],
            ["A02", "另一条", 100, datetime.date(2024, 6, 2), "X" * 300],
        ]
        memo_versions = {0xF5, 0x30}
        for version, suffix in ((0x02, "ii"), (0x03, "iii"),
                                (0x04, "iv"), (0xF5, "fp2x"), (0x30, "vfp")):
            path = os.path.join(self.tmp, f"export_{suffix}.dbf")
            count = export_dbf(columns, rows, path, version=version, encoding="gbk")
            self.assertEqual(count, 2)
            with DbfTable(path) as table:
                self.assertEqual(table.version, version)
                self.assertEqual(table.record_count, 2)
                # 非 ASCII 列名会被转换为 FIELD1..FIELD5，保证 DBF 头部合法
                self.assertTrue(all(field.name.isascii() for field in table.fields))
                first = table.read_record(0)
                self.assertEqual(first[1], "中文名称")
                self.assertAlmostEqual(float(first[2]), 12.5, places=2)
                self.assertEqual(first[3], datetime.date(2024, 5, 1))
                if version in memo_versions:
                    # 支持备注的版本完整保留 300 字符长文本
                    self.assertEqual(len(table.read_record(1)[4]), 300)
                else:
                    # 不支持备注的版本按 254 字节截断
                    self.assertEqual(len(table.read_record(1)[4]), 254)


if __name__ == "__main__":
    unittest.main(verbosity=2)
