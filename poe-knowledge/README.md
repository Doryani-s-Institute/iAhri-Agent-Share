# 资料库只交付框架

使用 ./tools/poe-kit/servers/Scripts/python.exe 运行以下相对仓库根目录的入口。初始化后用 poe-knowledge/kb/query_engine.py status 核对版本及分表计数。空表不能证明没有某项机制。先查 versions.json 和当前补丁，再决定按条目还是整库同步。

1. 手工记录使用 poe-knowledge/catalog.py add 和 find，格式见 workflows/collect.md。轻量记录与三语实体库分开。机制条目按游戏、补丁和稳定 ID 挂载简中、繁中、英文以及原文证据。
2. 全量同步先跑 poe-knowledge/sync_mods.py，再跑 poe-knowledge/kb/sync_base.py，依次单独加 --skill-details、--support-details、--jewel-pools、--link-granted。每条命令都要检查退出码。扩展数据使用 poe-knowledge/kb/sync_extended.py --from-foundry 指向使用者自行准备的含 output 的兼容仓库根目录。运行 poe-knowledge/kb/data_health.py 检查覆盖，不完整的库不能标注为已验证。
3. poe-knowledge/sync_icons.py 管理图标，新增来源登记在 icon-overrides.json，按游戏建目录。poe-knowledge/sync_mechanics_wiki.py 按两个 wiki-topics.json 的主题刷新；引用前核对来源。媒体导入工具默认读取 .local/imports 下与脚本常量对应的小写目录，只导入有使用权的资料。
4. 大版本变更前按游戏和补丁归档旧数据，记录 archive/manifest.json，复核版本、三语、树、PoB、规划器与 Skill。刷新 poe-knowledge/sync_pob_excerpts.py 后用 --verify 验证。用 poe-knowledge/build_portal.py 重建本机门户，启动工作台后查询列表、详情、关联与空结果，检查来源和版本。门户索引可包含本机成品路径，不得发布。
5. [物品提示文本与批量搜索](../tools/STASH.md)支持按客户端原文输入，也可读取已有的词缀表。


门户只列出 Project output/deliveries.json 中登记的成品。文件为数组，例如 [{"path":"doc/2026-01-01_demo","title":"本地示例","files":["final.html"]}]。只登记需要在本机门户查看的相对路径，不收录未确认草稿、凭据或符号链接。清单仅保存在接收方本机。
