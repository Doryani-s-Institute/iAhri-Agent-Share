# iAhri-Agent-Share

给本地 Agent 的 PoE 资料、构筑、工艺、文档和视频工作区。适用于 Windows x64，建议使用短路径，安装于普通用户可写的固定目录。需要 PowerShell、系统 curl 和 tar。天赋、卡片及动效渲染共用浏览器。首次安装自动检测 Edge 或 Chrome，未找到时下载经过 SHA-256 校验的 Chrome Headless Shell 到项目目录。下载及展开两个构筑引擎和开发工具需要数 GB 空间，视频环境另需大容量磁盘。请先核对上游许可及本机策略。

需要指定已有浏览器时，把环境变量 POE_BROWSER_PATH 设为可信浏览器的绝对路径。若希望只用项目内的无头浏览器，在当前 PowerShell 会话执行 $env:POE_BROWSER='portable' 后安装。离线部署时请备好对应缓存。浏览器只用于可信的本地渲染内容。

## 让 Agent 部署

> 阅读 AGENTS.md 和 README.md，在当前目录执行默认部署。使用公开 Agent，无需装备桌面版。核验两代 PoB 和天赋出图。给出 MCP 合并片段的位置，按我使用的客户端和授权处理。按终端输出和 .local/knowledge-status.json 说明基础资料实际数量与缺项，告知后续详情自动存入本机的条件，询问我是否需要图标、词缀与批量详情、其他 Wiki 主题或 Foundry 扩展，再按我的选择执行。运行全局自检并单独列出待补的资产。

在解压后的项目根目录直接执行下列命令。也可从命令行运行 `powershell.exe -NoProfile -File .\install.ps1`。下载过慢或中断时会提示失败。请检查到上游站点的网络或 HTTPS 代理后重跑，已通过校验的下载缓存可复用。若系统禁止运行脚本，请先按本机策略检查来源与权限。

```powershell
./install.ps1
./workflows/self-check.ps1 -Scope All -ReportPath ./.local/check-01.json
```

安装器按 [下载锁](deploy/pins.json) 校验、提取独立 Python 3.12、Node、Go、FFmpeg，建立 Python 环境，按 npm 锁安装渲染依赖。下载 PoB1、PoB2，自动初始化基础资料与本机门户。默认安装 [装备 Agent v0.60.0](https://github.com/iahriZ/craft-planner/releases/tag/v0.60.0) 的程序和配套 Skill，使用标准输入输出，关闭后台更新和网页状态舱。桌面版只通过 -EquipmentDesktop 下载，存入 .local/desktop，不自动打开。天赋规划器从 [完整公开源码](https://github.com/Doryani-s-Institute/poe2-skilltree-solver/tree/v23.0.0) 展开到 .local/passive-source，构建 CLI，安装离线 HTML 和树数据，提供浏览器渲染、[在线网页版](https://doryani-s-institute.github.io/poe2-skilltree-solver/) 及 -PassiveDesktop 桌面下载。

默认 `./install.ps1` 会自动下载 PoE2 七类三语基础索引，以及两代 Wiki 各 `Damage`、`Armour`、`Skill gem` 和 `Chaos Orb`、`Essence` 主题。不会自动获取图标、词缀、完整详情、全部已登记的 Wiki 和扩展数据。结束时，实际数量与缺项见终端输出及 `.local/knowledge-status.json`。用户可直接先用基础包。Agent 需先说明缺项并询问是否补充，再按选择执行 `-Icons`、`-Knowledge`、`-Wiki` 或 `-Foundry 路径`。默认基础资料下载失败时，可直接重新运行 `./install.ps1`。

只把 .local/mcp.json 中两项配置合并到用户选择的客户端。不得覆盖其余服务。重启后检查工具发现，客户端未重载前可直接走 CLI。项目的六个 Skill 在 .agents/skills，安装后由发行包补齐第七个。检查用户目录有无同名注册。个人偏好类技能按需使用可信上游单独获取。

| 可选参数 | 行为 |
|---|---|
| -Icons | 同步游戏图标 |
| -Knowledge | 同步词缀、三语底座、技能与辅助详情、珠宝池和关联。大批量联网前核对版本和访问条款 |
| -Wiki | 同步两代机制与工艺两类全部已登记的 Wiki 主题 |
| -Foundry 路径 | 导入用户自行准备的扩展数据 |
| -SkipStarter | 跳过默认基础资料的网络初始化，保留已有资料，首次安装只建空库 |
| -Video | 安装独立转写环境与锁定的 PyTorch。首次调用 tools/video-tools/whisper.ps1 时才取模型 |
| -GitHubCLI、-MyGo | 安装本地 gh 或 MyGo，不登录、不修改全局 PATH |
| -PassiveOnly | 仅准备天赋所需运行环境、完整源码、CLI、网页与树，支持同时指定 -PassiveDesktop |
| -Cache 路径、-Offline | 复用已校验下载与 npm 缓存。`-Offline` 安装时不联网并跳过基础资料同步。离线新建环境还需 -Wheelhouse，启用视频时另传 -VideoWheelhouse，目录需含对应锁的完整 wheel |
| -PrepareOnly | 只准备 Python。无系统 Python 也可以部署 |

重复执行会验证现有环境。若解压或依赖安装中断，保留日志，核对损坏组件和路径，备份后移走该组件再重试。版本升级请另建干净目录，逐项复核下载锁、Skill、数据与接口后再切换。不要移动建好的虚拟环境。

## 数据和素材

见 [恢复资料](poe-knowledge/RESTORE.md)、[仓库搜索与批量压缩](tools/STASH.md)、[资料库](poe-knowledge/README.md)、[工具](tools/README.md) 与 [工作流](workflows/README.md)。仓库只含源码、配置、样式、同步主题和回归夹具。默认部署初始化基础包，使用 `-SkipStarter` 或 `-Offline` 时保留已有资料，新装空库查询会提示 NEEDS_SYNC。搜索与列表查询均在本机执行。工作台搜索可能自动打开首条结果。Agent 查到明确命中条目后再调用 `detail`，打开本地已收录但缺少详情的条目时会联网校验三语，校验成功才自动保存到本机，失败保留本机内容并告知用户实际状态，未收录条目不会自动从任意网站抓取。传 `detail --offline` 或设置环境变量 `POE_KB_OFFLINE=1` 可禁止详情联网。数据健康检查与真实素材验收需在补齐后进行。个人素材、本机来源、图片、模型、音乐、账号、成品均不上网、不进 Git，也不影响基础部署。项目自检核对程序和基础/空库结构，不能代替全量数据校验。

用项目 Python 运行 deploy/art.py 按需下载示例图。上游不允许访问时，传入本机可用图片路径导入，不要绕过限制。按[素材准备说明](deploy/ASSETS.md)查看缺少的路径、导入授权文件和验证模板。47 个路径包括 12 个现行源文件、27 个预览、2 个备用片头尾和 6 份历史参考。另列出 12 张纹理。所有图片和视频均由接收方自行准备。

源文件采取逐路径允许清单。维护者改动后先审阅路径、内容与暂存差异，再更新 .gitignore，执行项目 Python -I -B workflows/check.py。禁止强行添加下载目录、密钥、个人资料、聊天记录、本地环境或整份工作区历史。
