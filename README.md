# DBF Editor（DBF 编辑器）

面向 Windows 的 DBF 文件浏览与编辑工具，基于 Python 3 + PyQt5 开发。内置原生 DBF 读写引擎，
不依赖 VFPODBC 等驱动即可打开、编辑、查询与导出 dBASE / FoxPro / Visual FoxPro 表。

## 功能特性

- 原生 DBF 读写：dBASE III/IV、FoxPro 2.x、Visual FoxPro（含 .dbt/.fpt 备注文件）
- 数据浏览与编辑：单元格就地编辑、添加记录、标记删除、恢复、物理打包，备注字段可独立编辑
- 表结构维护：增删字段，调整类型、长度、小数位，配置可空（NULLFLAGS）；保存时重建文件并自动备份
- SQL 查询：内置 SQLite 内存库，支持多表 JOIN；语法高亮与关键字、表名、字段名自动补全；
  UPDATE / INSERT / DELETE 自动回写 DBF
- 编码识别：按文件头语言驱动结合内容探测识别 GBK、UTF-8、Big5 等编码，可手动切换
- 索引管理：新增「索引」页，可视化查看与编辑 Visual FoxPro 复合索引（.cdx），
  用「字段 + 忽略大小写 + 唯一 + 忽略空值」代替 INDEX ON / TAG / FOR 语句，
  重建前自动备份原索引，数据比索引新时给出过期提示
- 导出：CSV（UTF-8 / GBK）、Excel、SQL 插入脚本，以及
  dBASE II/FoxBASE+、dBASE III、dBASE IV、FoxPro 2.x、Visual FoxPro 3.0 多版本 DBF
- 界面自适应：按屏幕分辨率与缩放比例调整布局，高 DPI 下字体、图标与箭头保持清晰
- 系统集成：工具栏右侧「工具」按钮可设置 .dbf 默认打开方式，以及安装/卸载本机程序；
  安装会把程序登记到「打开方式」列表，卸载不会改动默认打开方式

## 环境要求

- Windows 10 / 11
- Python 3.10 及以上（开发环境为 3.14）
- PyQt5 5.15

## 运行

```bash
pip install PyQt5
python main.py
python main.py 文件路径.dbf
```

## 打包

```bash
python -m PyInstaller --noconfirm DbfEditor.spec
```

产物为 `dist/DbfEditor.exe`，单文件运行，无需安装 Python。

## 测试

```bash
python -m unittest tests.test_engine tests.test_cdx tests.test_gui tests.test_style
python main.py --selftest
dist/DbfEditor.exe --selftest
```

## 使用说明

- 左侧选择目录后可按文件名筛选并打开 DBF 文件，最近打开记录显示在左下角；
  目录内容变化时可点击「刷新」重新扫描，已删除或移动的文件会自动从列表移除
- 数据页双击单元格即可编辑；备注字段双击打开独立编辑窗口；Delete / Shift+Delete 标记删除或恢复
- 可空字段的 NULL 显示为灰色斜体 `NULL`，与空白字符串明确区分
- 数据页的「刷新」重新读取当前文件；「关闭」在按钮行最右侧，关闭文件但不退出程序
- 双击表格左上角（行列标题交界处）可按内容自动规整所有列宽，与 VFP 行为一致
- SQL 页按 F5 执行全部语句、F6 只执行选中片段（Ctrl+Enter 同样执行）
- SQL 页会自动把当前目录下所有 .dbf 载入内存库，可直接写 JOIN 做跨表查询
- 表结构页可直接修改字段定义，勾选「可空」后由隐藏字段 `_NULLFLAGS` 维护空值位图
- 索引页列出当前 .cdx 中的全部索引标签；双击修改，或新建 / 删除 / 重建；
  保存时整体重建索引文件，原文件备份为 `.cdx.bak`，并同步 DBF 头的结构索引标志；
  复合表达式、多字段键与降序索引只做展示（编辑器暂不支持修改）
- 结构变更、打包等写操作都会先把原文件备份为 `.bak`；数据改动后索引会标记为可能过期，
  可在索引页点「重建索引」刷新
- 导出支持 CSV、Excel、SQL 插入脚本，以及 dBASE II/FoxBASE+、dBASE III、
  dBASE IV、FoxPro 2.x、Visual FoxPro 3.0 多版本 DBF（含 FoxPro/VFP 备注版本），
  导出对话框默认选择 dBASE III，DBF 版本置于格式列表最前
- 「工具」「关于」文字按钮位于工具栏最右侧；「工具」管理默认打开方式与本机安装，
  关于页可查看版本、作者与主页链接

## 目录结构

```
app/
  dbf_engine.py     原生 DBF 读写引擎
  cdx_engine.py     复合索引（.cdx）读写引擎
  codepages.py      编码识别与转换
  sql_bridge.py     DBF 与 SQLite 查询桥
  exporter.py       导出（CSV / XLSX / SQL / DBF）
  registry_assoc.py 文件关联与安装
  selftest.py       无界面自检
  ui/               界面（主窗口、数据模型、对话框、SQL 编辑器、样式）
tests/              单元测试
resources/          图标与版本资源（app.ico、version_info.txt）
main.py             程序入口
DbfEditor.spec      PyInstaller 打包配置
LICENSE             GPLv3 许可证
```

## 说明

- 作者：user-lwl
- 个人主页（user-lwl 的代码小窝）：https://www.user-lwl.cn/
- GitHub：https://github.com/user-lwl

## 许可证

本项目基于 [GNU 通用公共许可证第三版（GPLv3）](LICENSE) 开源：可自由使用、修改与分发，分发衍生作品时需同样以 GPLv3 授权并提供对应源码。

本许可证仅授予著作权层面的使用许可，不授予任何商标使用权。

项目依赖的 PyQt5 同样以 GPLv3 发布，与本项目的授权保持一致。

Copyright © 2026 user-lwl

## 版本与更新日志

当前版本：**V2.2.0**

### V2.2.0

- 新增「索引」页：可视化查看与编辑 Visual FoxPro 复合索引（.cdx），
  支持新建、编辑、删除与重建索引，界面交互按普通用户习惯简化，
  无需书写 INDEX ON / TAG / FOR 语句
- 索引用「字段 + 忽略大小写 + 唯一 + 忽略空值」描述，自动生成键表达式与筛选条件，
  覆盖字符、数值、浮点、整型、日期、逻辑、日期时间字段
- 索引文件按 VFP 磁盘格式整体重建（B+ 树、前缀压缩、机器排序规则），
  写入前自动备份为 `.cdx.bak`，并同步 DBF 头第 28 字节的结构索引标志
- 数据比索引新时，索引页提示「可能已过期」，可一键重建；复合表达式、多字段键与
  降序索引只做展示，重建前会明确提示将被移除
- 新建、编辑、删除、重建索引成功后都会弹出结果提示（索引数量、条目数、耗时），
  不再只有状态栏文字，避免用户不清楚是否成功
- 自检与单元测试补充索引相关内容（生成、回读、删除、标志位、定义还原、界面反馈）

### V2.1.2

- 项目许可证由 MIT 变更为 GNU GPL v3，与依赖的 PyQt5（GPLv3）保持一致
- README 补充商标使用说明：许可证仅授予著作权层面的许可，不授予商标使用权
- 版本信息、关于页版本号同步更新为 2.1.2

### V2.1.1

- SQL 查询失败时，结果区整块显示红色报错，并清空表格（不再残留上一次的表头）
- 按 F6 未选中任何语句时，结果区给出红色提示，说明需先选中再执行
- 写操作（UPDATE / INSERT / DELETE）执行后，结果区显示执行结果，避免残留旧查询数据
- 程序更名为「DBF 编辑器」（DBF Editor）：窗口标题、关于页、快捷方式、exe 属性同步；
  打包产物改为 `DbfEditor.exe`（配置 `DbfEditor.spec`），内部命名一并由 DbfReader 改为 DbfEditor；
  安装/卸载时自动清理旧名版本的注册表项、安装目录与快捷方式

### V2.1.0

- 打开文件时显示“正在打开…”加载提示，并阻止重复点击，避免用户误以为程序无响应
- 优化大文件打开速度：删除标记改为按块顺序读取并用步长切片提取，不再逐条扫描整个文件
- 导出格式调整：移除 JSON，移除 dBASE III/IV 的备注版本
- 导出对话框把 DBF 各版本放到列表最前，默认选择 dBASE III
- SQL 页按钮直接标注快捷键：「执行SQL（F5）」「执行选中SQL（F6）」

### V2.0.0

- 界面重构：移除顶部菜单栏与重复入口，「工具」「关于」改为工具栏右侧文字按钮
- 工具页整合默认打开方式与本机安装，按钮随状态在「设为/取消」「安装/卸载」间切换
- 修复设置默认打开方式后仍由 Visual FoxPro 打开的问题（清理 FileExts 中的旧关联）
- 修复卸载后按钮不恢复、程序文件未删除的问题；卸载与默认打开方式彻底解耦
- 安装时自动登记到系统「打开方式」列表，卸载时同步移除登记
- 表结构页移除无实际意义的「说明」列；修复「可空」复选框在禁用状态下不可见
- 数据浏览页新增「关闭」按钮；刷新、导出归位到对应页签，工具栏进一步精简
- 左侧文件列表新增「刷新」，已删除或移动的文件会被移出列表
- 关于页补充作者、主页与 GitHub 链接并加宽；exe 版本信息补全版权与作者备注
- DBF 导出支持 dBASE II/FoxBASE+、dBASE III/IV、FoxPro 2.x、Visual FoxPro
- SQL 页新增「执行选中 SQL」（F5 执行全部、F6 执行选中），自动加载当前目录全部表，
  支持跨表 JOIN
- NULL 值以灰色斜体 `NULL` 显示，与空白字符串明确区分

### V1.3.0

- SQL 编辑器加入语法高亮，以及关键字、表名、字段名自动补全
- 表结构页支持就地修改字段定义，保存时重建文件并维护 NULLFLAGS 位图
- 修复高 DPI 下复选框对勾与数值框上下箭头显示残缺的问题
- 双击表格左上角可按内容自适应全部列宽
- 统一配色与控件样式，侧栏、下拉框、按钮观感优化

### V1.2.0

- 移除数据浏览页的全表过滤框，筛选统一走 SQL 查询，避免大表扫描卡顿
- 数据页新增添加记录、标记删除、恢复、打包等操作按钮
- 精简菜单与工具栏，去除重复入口

### V1.1.0

- 新增 SQL 查询页：SQLite 内存库、结果展示与导出，UPDATE/INSERT/DELETE 回写 DBF
- 新增 CSV、Excel、JSON、SQL 插入脚本导出与文本编码选择
- 增加编码自动识别与手动切换

### V1.0.0

- 首个版本：原生 DBF 读写引擎，数据浏览与编辑、表结构查看、备注字段编辑
- 支持文件关联、本机安装/卸载与单文件打包
