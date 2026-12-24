# -*- coding: utf-8 -*-
"""
CDX 索引引擎单元测试。

覆盖：索引文件生成与回读、条目数与排序、唯一索引、忽略空值筛选、
空表、删除索引与 DBF 头标志、备份文件、索引定义还原与校验。

运行：
    python -m unittest tests.test_cdx

@author user-lwl
@Date 2026-12-24 12:20
"""

from __future__ import annotations

import datetime
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import cdx_engine  # noqa: E402
from app.cdx_engine import (  # noqa: E402
    CdxError,
    CdxIndexSpec,
    CdxTag,
    build_cdx,
    delete_cdx,
    find_cdx,
    read_tags,
    spec_from_tag,
    specs_from_tags,
    validate_tag_name,
)
from app.dbf_engine import DbfField, create_table  # noqa: E402


def sample_fields() -> list[DbfField]:
    """
    构造测试用字段集合（覆盖可建索引的常用类型）。

    @return 字段列表
    @author user-lwl
    @Date 2026-12-24 12:22
    """
    return [
        DbfField("CODE", "C", 10, 0),
        DbfField("NAME", "C", 24, 0),
        DbfField("AMT", "N", 12, 2),
        DbfField("BIRTH", "D", 8, 0),
        DbfField("ACTIVE", "L", 1, 0),
        DbfField("QTY", "I", 4, 0),
        DbfField("NOTE", "M", 10, 0),
    ]


class CdxEngineTest(unittest.TestCase):
    """
    .cdx 读写测试。

    @author user-lwl
    @Date 2026-12-24 12:24
    """

    def setUp(self) -> None:
        """
        为每个用例创建临时目录与样例表。

        @author user-lwl
        @Date 2026-12-24 12:24
        """
        self.tmp = tempfile.mkdtemp(prefix="dfbeditor_cdx_")
        self.path = os.path.join(self.tmp, "demo.dbf")
        table = create_table(self.path, sample_fields(), encoding="gbk", version=0x30)
        for index in range(12):
            table.append_record([
                f"CODE{index % 6:02d}",
                f"客户{index:02d}",
                0 if index % 4 == 0 else round(index * 2.5, 2),
                None if index % 6 == 0 else datetime.date(2021, 3, 1 + index),
                index % 2 == 0,
                index - 5,
                f"备注{index}",
            ])
        table.close()

    def tearDown(self) -> None:
        """
        清理临时目录。

        @author user-lwl
        @Date 2026-12-24 12:26
        """
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_build_and_read_tags(self) -> None:
        """
        生成的索引文件能被回读，标签数量、表达式与条目数正确。

        @author user-lwl
        @Date 2026-12-24 12:28
        """
        target = build_cdx(self.path, [
            CdxIndexSpec("BYNAME", "NAME"),
            CdxIndexSpec("BYCODE", "CODE", unique=True),
            CdxIndexSpec("UPCODE", "CODE", upper=True),
        ])
        self.assertTrue(os.path.exists(target))
        tags = read_tags(target)
        self.assertEqual([tag.name for tag in tags], ["BYCODE", "BYNAME", "UPCODE"])
        by_name = {tag.name: tag for tag in tags}
        # 12 条记录全部进入普通索引
        self.assertEqual(by_name["BYNAME"].entry_count, 12)
        self.assertEqual(by_name["BYNAME"].key_expr, "NAME")
        # CODE 只有 6 个不同的值，唯一索引去重后为 6 条
        self.assertEqual(by_name["BYCODE"].entry_count, 6)
        self.assertTrue(by_name["BYCODE"].unique)
        self.assertEqual(by_name["UPCODE"].key_expr, "UPPER(CODE)")
        self.assertFalse(by_name["UPCODE"].descending)

    def test_entries_sorted(self) -> None:
        """
        叶子页中的键按升序排列，记录号随数据顺序递增。

        @author user-lwl
        @Date 2026-12-24 12:30
        """
        target = build_cdx(self.path, [CdxIndexSpec("BYNAME", "NAME")])
        with open(target, "rb") as handle:
            entries = cdx_engine._walk_entries(handle, 1024, 24)
        keys = [key for key, _recno in entries]
        self.assertEqual(len(entries), 12)
        self.assertEqual(keys, sorted(keys))
        # 记录号从 1 开始且与插入顺序一致（NAME 为递增的中文序号）
        self.assertEqual([recno for _key, recno in entries], list(range(1, 13)))

    def test_skip_empty_filter(self) -> None:
        """
        「忽略空值」会跳过数值 0、空日期等空值记录。

        @author user-lwl
        @Date 2026-12-24 12:32
        """
        target = build_cdx(self.path, [
            CdxIndexSpec("BYAMT", "AMT", skip_empty=True),
            CdxIndexSpec("BYBIRTH", "BIRTH", skip_empty=True),
        ])
        tags = {tag.name: tag for tag in read_tags(target)}
        # AMT 中 index % 4 == 0 的 3 条记录为 0，被排除
        self.assertEqual(tags["BYAMT"].entry_count, 9)
        self.assertEqual(tags["BYAMT"].filter_expr, "NOT EMPTY(AMT)")
        # BIRTH 中 index % 6 == 0 的 2 条为空日期，被排除
        self.assertEqual(tags["BYBIRTH"].entry_count, 10)

    def test_all_types_indexable(self) -> None:
        """
        字符、数值、日期、逻辑、整型字段都能建立索引。

        @author user-lwl
        @Date 2026-12-24 12:34
        """
        target = build_cdx(self.path, [
            CdxIndexSpec("C1", "CODE"),
            CdxIndexSpec("N1", "AMT"),
            CdxIndexSpec("D1", "BIRTH"),
            CdxIndexSpec("L1", "ACTIVE"),
            CdxIndexSpec("I1", "QTY"),
        ])
        tags = read_tags(target)
        self.assertEqual(len(tags), 5)
        self.assertTrue(all(tag.entry_count == 12 for tag in tags))

    def test_empty_table(self) -> None:
        """
        空表也能生成索引文件，条目数为 0。

        @author user-lwl
        @Date 2026-12-24 12:36
        """
        empty_path = os.path.join(self.tmp, "empty.dbf")
        table = create_table(empty_path, sample_fields(), encoding="gbk")
        table.close()
        target = build_cdx(empty_path, [CdxIndexSpec("BYCODE", "CODE")])
        tags = read_tags(target)
        self.assertEqual(len(tags), 1)
        self.assertEqual(tags[0].entry_count, 0)

    def test_backup_on_rebuild(self) -> None:
        """
        重建索引时旧文件被备份为 .cdx.bak。

        @author user-lwl
        @Date 2026-12-24 12:38
        """
        target = build_cdx(self.path, [CdxIndexSpec("BYCODE", "CODE")])
        old_size = os.path.getsize(target)
        build_cdx(self.path, [CdxIndexSpec("BYNAME", "NAME")])
        backup = target + ".bak"
        self.assertTrue(os.path.exists(backup))
        self.assertEqual(os.path.getsize(backup), old_size)
        self.assertEqual([tag.name for tag in read_tags(target)], ["BYNAME"])

    def test_delete_cdx(self) -> None:
        """
        删除索引会移除 .cdx、生成备份并清除 DBF 头的索引标志。

        @author user-lwl
        @Date 2026-12-24 12:40
        """
        target = build_cdx(self.path, [CdxIndexSpec("BYCODE", "CODE")])
        self.assertEqual(self._header_flag(), 0x01)
        self.assertTrue(delete_cdx(self.path))
        self.assertFalse(os.path.exists(target))
        self.assertTrue(os.path.exists(target + ".bak"))
        self.assertEqual(self._header_flag(), 0x00)
        self.assertIsNone(find_cdx(self.path))
        # 再次删除应返回 False（幂等）
        self.assertFalse(delete_cdx(self.path))

    def _header_flag(self) -> int:
        """
        读取 DBF 头第 28 字节（结构复合索引标志）。

        @return 标志字节
        @author user-lwl
        @Date 2026-12-24 12:42
        """
        with open(self.path, "rb") as handle:
            handle.seek(28)
            return handle.read(1)[0]

    def test_invalid_definitions(self) -> None:
        """
        非法定义（重复名、备注字段、不存在的字段）给出明确错误。

        @author user-lwl
        @Date 2026-12-24 12:44
        """
        with self.assertRaises(CdxError):
            build_cdx(self.path, [])
        with self.assertRaises(CdxError):
            build_cdx(self.path, [CdxIndexSpec("DUP", "CODE"),
                                  CdxIndexSpec("DUP", "NAME")])
        with self.assertRaises(CdxError):
            build_cdx(self.path, [CdxIndexSpec("MEMO", "NOTE")])
        with self.assertRaises(CdxError):
            build_cdx(self.path, [CdxIndexSpec("NOPE", "MISSING")])

    def test_validate_tag_name(self) -> None:
        """
        索引名校验：长度、字符集、首字符与重名。

        @author user-lwl
        @Date 2026-12-24 12:46
        """
        self.assertEqual(validate_tag_name(" byname "), "BYNAME")
        self.assertEqual(validate_tag_name("A_1"), "A_1")
        for bad in ("", " ", "1A", "索引", "ABCDEFGHIJK", "A B"):
            with self.assertRaises(CdxError):
                validate_tag_name(bad)
        with self.assertRaises(CdxError):
            validate_tag_name("BYNAME", ["byname"])


class CdxSpecTest(unittest.TestCase):
    """
    索引定义还原测试（把既有标签转换为可编辑定义）。

    @author user-lwl
    @Date 2026-12-24 12:48
    """

    def _tag(self, key_expr: str, filter_expr: str = "", unique: bool = False,
             descending: bool = False) -> CdxTag:
        """
        构造测试用标签对象。

        @param key_expr 键表达式
        @param filter_expr 筛选表达式
        @param unique 是否唯一
        @param descending 是否降序
        @return 标签对象
        @author user-lwl
        @Date 2026-12-24 12:50
        """
        return CdxTag(name="T1", key_expr=key_expr, filter_expr=filter_expr,
                      unique=unique, descending=descending, key_length=10,
                      entry_count=0)

    def test_simple_field(self) -> None:
        """
        单字段索引可还原为简化定义。

        @author user-lwl
        @Date 2026-12-24 12:52
        """
        spec = spec_from_tag(self._tag("NAME"))
        self.assertIsNotNone(spec)
        self.assertEqual(spec.field, "NAME")
        self.assertFalse(spec.upper)
        self.assertEqual(spec.key_expr, "NAME")

    def test_upper_and_unique(self) -> None:
        """
        UPPER(字段) + 唯一索引可还原。

        @author user-lwl
        @Date 2026-12-24 12:54
        """
        spec = spec_from_tag(self._tag("UPPER(NAME)", unique=True))
        self.assertIsNotNone(spec)
        self.assertTrue(spec.upper)
        self.assertTrue(spec.unique)
        self.assertEqual(spec.key_expr, "UPPER(NAME)")

    def test_filter_forms(self) -> None:
        """
        几种等价的「忽略空值」筛选表达式都能识别。

        @author user-lwl
        @Date 2026-12-24 12:56
        """
        for text in ("NOT EMPTY(AMT)", ".NOT. EMPTY(AMT)", "EMPTY(AMT)=.F."):
            spec = spec_from_tag(self._tag("AMT", filter_expr=text))
            self.assertIsNotNone(spec, text)
            self.assertTrue(spec.skip_empty, text)
            self.assertEqual(spec.filter_expr, "NOT EMPTY(AMT)")

    def test_unsupported(self) -> None:
        """
        复合表达式、多字段筛选与降序索引不可还原。

        @author user-lwl
        @Date 2026-12-24 12:58
        """
        self.assertIsNone(spec_from_tag(self._tag("UPPER(NAME)+CODE")))
        self.assertIsNone(spec_from_tag(self._tag("NAME", filter_expr="AMT>0")))
        self.assertIsNone(spec_from_tag(self._tag("NAME", descending=True)))
        self.assertIsNone(spec_from_tag(self._tag("NAME", filter_expr="NOT EMPTY(CODE)")))

    def test_specs_from_tags_split(self) -> None:
        """
        批量还原时把不可编辑的标签单独返回，供界面提示。

        @author user-lwl
        @Date 2026-12-24 13:00
        """
        tags = [self._tag("NAME"), self._tag("UPPER(CODE)+NAME")]
        specs, unsupported = specs_from_tags(tags)
        self.assertEqual(len(specs), 1)
        self.assertEqual(len(unsupported), 1)
        self.assertEqual(unsupported[0].key_expr, "UPPER(CODE)+NAME")


if __name__ == "__main__":
    unittest.main()
