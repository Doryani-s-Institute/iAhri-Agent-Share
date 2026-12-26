# 在新工作区恢复资料

默认部署创建可启动的空库。看到 NEEDS_SYNC 时，先核对 versions.json。没有同步的数据不能用于判断某个词条是否存在。

## 核心资料

确认上游条款和下载量后执行。首次从零构建可以直接运行 `./install.ps1 -Icons -Knowledge`。这会联网下载图标、词缀、三语条目和详情。重建底座前备份本机数据库和手工记录。

```powershell
$py = './tools/poe-kit/servers/Scripts/python.exe'
& $py -B -E -X utf8 poe-knowledge/kb/query_engine.py status
& $py -B -E -X utf8 poe-knowledge/sync_icons.py --verify-local
& $py -B -E -X utf8 poe-knowledge/sync_mods.py --verify-local
& $py -B -E -X utf8 poe-knowledge/sync_pob_excerpts.py --verify
```

每一步都要查看退出码。单独补图标或词缀后，再跑 `kb/sync_base.py --refresh-local-only` 更新 SQLite。英文、繁中和简中内容不能靠其他语言有值来认定完整。查询结果还要核对条目版本和原始页面。

## Wiki 与扩展数据

两类 Wiki 要单独同步。外部扩展需要自行准备兼容的 Foundry 仓库，根目录下应有 output 文件夹，具体清单见 kb/sync_extended.py 的 REQUIRED_FOUNDRY_FILES。先用非空的当前版本底座预检，核对归档变化并备份 DB 后再写入。缺少输入时可先用核心库，涂油、腐化附魔、底材、技能等级排名和终局等扩展查询会报告待同步。

```powershell
& $py -B -E -X utf8 poe-knowledge/sync_mechanics_wiki.py --section mechanics
& $py -B -E -X utf8 poe-knowledge/sync_mechanics_wiki.py --section crafting
& $py -B -E -X utf8 poe-knowledge/kb/sync_extended.py --from-foundry D:\Foundry --dry-run
# 确认预检和备份后再执行下一行
& $py -B -E -X utf8 poe-knowledge/kb/sync_extended.py --from-foundry D:\Foundry
& $py -B -E -X utf8 poe-knowledge/kb/data_health.py --json
```

重建全量底座后重新导入扩展。核心可查询、扩展已同步和完整健康检查是三个不同的验收结果。

## 媒体与门户

只导入有权使用的本地文件。图像工具支持 `import_official_media.py --source D:\Artwork --dry-run`。核对后去掉 --dry-run。音视频工具读取 .local/imports 下的 audio_src、video_src、artstation_video_src。按整包更新对应类别的登记，先备份已有索引。模板媒体见[准备说明](../deploy/ASSETS.md)。

```powershell
& $py -B -E -X utf8 poe-knowledge/build_portal.py
& $py -B -E -X utf8 poe-knowledge/portal_server.py --open --workbench
```

检查检索、详情、关联和空结果，复核版本、图片及来源。资料总览可以离线打开，联动查询需要本机服务。
