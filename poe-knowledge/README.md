# 资料库的初始化与更新

使用 ./tools/poe-kit/servers/Scripts/python.exe 运行以下相对仓库根目录的入口。仓库本身不含预打包数据。默认 `./install.ps1` 自动初始化基础包（PoE2 七类三语基础索引，以及两代 Wiki 各 `Damage`、`Armour`、`Skill gem` 与 `Chaos Orb`、`Essence` 主题），不自动获取图标、词缀、完整详情、全部已登记的 Wiki 和扩展数据。使用 `-SkipStarter` 跳过基础网络初始化，使用 `-Offline` 安装时不联网。初始化结束后查看终端输出、`.local/knowledge-status.json` 或运行 `poe-knowledge/kb/query_engine.py status` 核对版本、实际数量与缺项。空表或缺项不能证明没有某项机制。先查 versions.json 和当前补丁，用户可直接先用基础包，Agent 需说明缺项并询问后再按选择补齐（`-Icons`、`-Knowledge`、`-Wiki`、`-Foundry 路径` 均非默认。默认下载失败可重新运行 `./install.ps1`）。

`query_engine.py` 的 `search` 与 `list` 仅查本机。工作台搜索可能自动打开首条结果。Agent 查到明确命中后再调用 `detail`。打开本地已收录但缺少详情的条目时，会按需联网校验三语，校验成功才自动保存到本机。失败则保留本机内容并告知用户实际状态。未收录条目不会自动从任意网站抓取。传 `detail --offline` 或设置环境变量 `POE_KB_OFFLINE=1` 可禁止详情联网。

1. 手工记录使用 poe-knowledge/catalog.py add 和 find，格式见 workflows/collect.md。轻量记录与三语实体库分开。机制条目按游戏、补丁和稳定 ID 挂载简中、繁中、英文以及原文证据。
2. 补齐词缀与批量详情可执行 `./install.ps1 -Knowledge`（非默认），或依次手动运行 poe-knowledge/sync_mods.py 与 poe-knowledge/kb/sync_base.py，再分别单独加 --skill-details、--support-details、--jewel-pools、--link-granted。每条命令都要检查退出码。扩展数据可通过 `./install.ps1 -Foundry 路径`（非默认）或 poe-knowledge/kb/sync_extended.py --from-foundry 指向使用者自行准备的含 output 的兼容仓库根目录。运行 poe-knowledge/kb/data_health.py 检查覆盖，不完整的库不能标注为已验证。
3. 图标可通过 `./install.ps1 -Icons`（非默认）或 poe-knowledge/sync_icons.py 同步，新增来源登记在 icon-overrides.json，按游戏建目录。完整两类 Wiki 主题可通过 `./install.ps1 -Wiki`（非默认）或 poe-knowledge/sync_mechanics_wiki.py 按两个 wiki-topics.json 刷新。引用前核对来源。个人素材不上网且不影响基础部署。媒体导入工具默认读取 .local/imports 下与脚本常量对应的小写目录，只导入有使用权的资料。
4. 大版本变更前按游戏和补丁归档旧数据，记录 archive/manifest.json，复核版本、三语、树、PoB、规划器与 Skill。刷新 poe-knowledge/sync_pob_excerpts.py 后用 --verify 验证。用 poe-knowledge/build_portal.py 重建本机门户，启动工作台后查询列表、详情、关联与空结果，检查来源和版本。门户索引可包含本机成品路径，不得发布。
5. [物品提示文本与批量搜索](../tools/STASH.md)支持按客户端原文输入，也可读取已有的词缀表。


门户只列出 Project output/deliveries.json 中登记的成品。文件为数组，例如 [{"path":"doc/2026-01-01_demo","title":"本地示例","files":["final.html"]}]。只登记需要在本机门户查看的相对路径，不收录未确认草稿、凭据或符号链接。清单仅保存在接收方本机。
