# 模板素材准备

安装后在工作区根目录执行。素材包根目录下应有 templates 和 poe-knowledge 两个子目录。只导入自己有权使用的文件。没有素材包时先不传目录，按 JSON 中的路径准备所需文件。

```powershell
$py = './tools/poe-kit/servers/Scripts/python.exe'
& $py -I -B -X utf8 deploy/import_assets.py --json
& $py -I -B -X utf8 deploy/local_import.py
```

## 哪些素材会影响使用

| 类别 | 数量 | 用途 |
|---|---:|---|
| 现行源文件 | 12 | 10 张字幕挡板和标准片头、片尾。使用哪款挡板就准备哪张。只剪正片用 -BodyOnly |
| 预览 | 27 | 选型、配色及对照。技能连法使用 v8，含单列和双列 |
| 备用片头、片尾 | 2 | 只影响 personal-bumper 的拼接。用自己的头像与名称生成 |
| 只读历史参考 | 6 | 4 张图和 2 份固定摘要的静态 HTML。缺失不影响现行模板 |
| 额外纹理 | 12 | 见 textures.json。卡片渲染器引用 10 张，另有 2 张供挡板复原。普通图标同步不保证能补齐 |

`import_assets.py` 统计中的 preview 包含两段备用片头尾，合计 29。无原件时可使用自己的同规格素材，勿把替代品标成原版。挡板尺寸、摆放参数见 templates/card/poe2-subtitle-plates/plates-spec.json。两个脚本均不覆盖已有文件。

```powershell
$source = 'D:\MediaPack'
& $py -I -B -X utf8 deploy/import_assets.py $source --require-assets --json
& $py -I -B -X utf8 deploy/local_import.py $source --require-all
./tools/resolve-template.ps1 -ValidateRegistry -RequireAssets -Json
```

第一条导入已登记的 45 个图片或视频，严格检查 12 份现行源文件。第二条只接受 archives.json 中指定摘要的两份 HTML 和清单内的纹理，禁止替换成未知网页。最后一条检查全部 47 个登记路径是否存在。日常查模板不必加严格参数，查看具体条目的 asset_ready 和 missing_assets。视频解码检查依赖随项目安装的 ffprobe。

## 生成个人片头尾

在空目录生成。默认渲染位置为备用模板目录。指定新目录后，拼接时将其传给 assemble-cuts.ps1 的 -BumperDir。

```powershell
./templates/video/personal-bumper/render.ps1 -AvatarPath .\avatar.png -DisplayName Studio -OutputDirectory .\.local\bumper-v1
```

生成后检查字形、转场和声音。选择自有字体时可用 -TitleFontPath 和 -SymbolFontPath。仅准备这两段视频时无需导入其余预览或归档。
