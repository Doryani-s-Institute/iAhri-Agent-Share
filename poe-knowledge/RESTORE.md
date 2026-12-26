# 在新工作区恢复资料

默认 `./install.ps1` 自动初始化基础包：PoE2 七类三语基础索引，以及两代 Wiki 各 `Damage`、`Armour`、`Skill gem` 与 `Chaos Orb`、`Essence` 主题。不自动获取图标、词缀、完整详情、全部已登记的 Wiki 和扩展数据。结束时在终端输出和 `.local/knowledge-status.json` 查看实际数量与缺项。默认下载失败可直接重新运行 `./install.ps1`。使用 `-SkipStarter` 跳过基础网络初始化，使用 `-Offline` 安装时不联网，首次离线安装只建空库，查询提示 NEEDS_SYNC。看到 NEEDS_SYNC 或缺项时先核对 versions.json。未同步的数据不能用来判断某个词条是否存在。

## 先用基础包与单条按需补详情

用户可以直接先用基础包。Agent 应先对照终端输出和 `.local/knowledge-status.json` 说明缺项，再询问是否补充，按用户选择执行 `-Icons`、`-Knowledge`、`-Wiki` 或 `-Foundry 路径`（均非默认）。

`query_engine.py` 的 `search` 与 `list` 仅在本机执行。工作台搜索可能自动打开首条结果。Agent 查到明确命中后再调用 `detail`。打开本地已收录但缺少详情的条目时，会按需联网校验三语，校验成功才自动保存到本机。失败则保留本机内容，并告知用户实际状态。未收录条目不会自动从任意网站抓取。需要禁止详情联网时，使用 `detail --offline` 或设置环境变量 `POE_KB_OFFLINE=1`。

## 核心资料

确认上游条款和下载量后，按需补齐。`./install.ps1 -Icons` 同步图标，`./install.ps1 -Knowledge` 同步词缀、三语底座、技能与辅助详情、珠宝池和关联，也可一次执行 `./install.ps1 -Icons -Knowledge`。重建底座前备份本机数据库和手工记录。

```powershell
$py = './tools/poe-kit/servers/Scripts/python.exe'
& $py -B -E -X utf8 poe-knowledge/kb/query_engine.py status
& $py -B -E -X utf8 poe-knowledge/sync_icons.py --verify-local
& $py -B -E -X utf8 poe-knowledge/sync_mods.py --verify-local
& $py -B -E -X utf8 poe-knowledge/sync_pob_excerpts.py --verify
```

每一步都要查看退出码。单独补图标或词缀后，再跑 `kb/sync_base.py --refresh-local-only` 更新 SQLite。英文、繁中和简中内容不能靠其他语言有值来认定完整。查询结果还要核对条目版本和原始页面。

## Wiki 与扩展数据

基础包只含两代各 `Damage`、`Armour`、`Skill gem` 及 `Chaos Orb`、`Essence` 主题。补齐机制与工艺两类全部已登记的 Wiki 可执行 `./install.ps1 -Wiki`（非默认）或分别运行下方脚本。外部扩展需要自行准备兼容的 Foundry 仓库，根目录下应有 output 文件夹，具体清单见 kb/sync_extended.py 的 REQUIRED_FOUNDRY_FILES，可通过 `./install.ps1 -Foundry D:\Foundry`（非默认）或下方命令导入。先用非空的当前版本底座预检，核对归档变化并备份 DB 后再写入。缺少输入时可先用基础包或核心库，涂油、腐化附魔、底材、技能等级排名和终局等扩展查询会报告待同步。

```powershell
& $py -B -E -X utf8 poe-knowledge/sync_mechanics_wiki.py --section mechanics
& $py -B -E -X utf8 poe-knowledge/sync_mechanics_wiki.py --section crafting
& $py -B -E -X utf8 poe-knowledge/kb/sync_extended.py --from-foundry D:\Foundry --dry-run
# 确认预检和备份后再执行下一行
& $py -B -E -X utf8 poe-knowledge/kb/sync_extended.py --from-foundry D:\Foundry
& $py -B -E -X utf8 poe-knowledge/kb/data_health.py --json
```

重建全量底座后重新导入扩展。基础包可用、核心全量可查询、扩展已同步和完整健康检查是不同的验收结果。

## 媒体与门户

个人素材不上网，也不影响基础部署。只导入有权使用的本地文件。图像工具支持 `import_official_media.py --source D:\Artwork --dry-run`。核对后去掉 --dry-run。音视频工具读取 .local/imports 下的 audio_src、video_src、artstation_video_src。按整包更新对应类别的登记，先备份已有索引。模板媒体见[准备说明](../deploy/ASSETS.md)。

```powershell
& $py -B -E -X utf8 poe-knowledge/build_portal.py
& $py -B -E -X utf8 poe-knowledge/portal_server.py --open --workbench
```

检查检索、详情、关联和空结果，复核版本、图片及来源。资料总览可以离线打开，联动查询需要本机服务。
