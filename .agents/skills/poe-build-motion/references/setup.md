# 安装与试跑

## 安装清单

| 用途 | 需要准备 |
| --- | --- |
| 从口播理解上下文、找实体及查证 | Codex 和本 Skill。查新资料时需要能访问同代编年史，已有同版本证据与素材时可离线继续制作 |
| 播放动效和检查时间点 | Chrome 或 Edge。打开包内的 `assets/preview.html` |
| 导入 SRT、下载已知原图、检查计划 | Node.js 22 或更新的 LTS |
| 导出透明动画 | Node.js、`playwright-core`、项目浏览器或本机 Chrome、FFmpeg。最终作品需要导入支持透明素材的剪辑软件，或使用 FFmpeg 合成 |
| 从录屏转写 | 可选。已有 SRT 时跳过。可用剪辑软件字幕识别，或用 Python、`faster-whisper` 和本地模型 |

本项目使用仓库根目录下的 .agents/skills/poe-build-motion，避免在用户目录同时注册同名技能。重新打开 Codex 聊天后输入 `$poe-build-motion`。安装整个文件夹可保留脚本、预览器和模板。也可在聊天中直接引用本包的 `SKILL.md`。本包直接使用 Codex 的语义理解和检索能力，无需额外配置 API 密钥或安装 MCP 插件。

[Codex Skill 安装位置](https://learn.chatgpt.com/docs/build-skills#where-codex-loads-local-skills)

完整项目运行根目录的安装脚本即可。单独复制技能时可用 PowerShell 安装导出依赖。在 Skill 文件夹中运行 `npm install --no-save --no-package-lock playwright-core`。将带 `prores_ks` 编码器的 FFmpeg 加入 PATH，使用 `ffmpeg -hide_banner -encoders | Select-String prores_ks` 检查。Chrome 和依赖位于其他目录时，用 `--chrome`、`--playwright`、`--ffmpeg` 传绝对路径。Windows 含空格的路径用引号。

以下工具路径相对于仓库根目录。当前工作区可复用 `./tools/video-tools/node_modules/playwright-core` 和 `./tools/video-tools/ffmpeg/bin/ffmpeg.exe` 以及共用渲染浏览器。使用 install.ps1 -Video 增加本地转写环境。

## 跑通示例

以下命令以 Skill 文件夹为当前目录。先打开 `assets/preview.html`，选择 `assets/demo/plan.json`，再选择 `assets/demo` 为素材目录。可另选本地视频检查遮挡。示例使用合成时间轴，无需图片。

```powershell
../../../tools/runtime/node/node.exe scripts/prepare.mjs srt assets/demo/voice.srt assets/demo/transcript.json
../../../tools/runtime/node/node.exe scripts/prepare.mjs check assets/demo/plan.json
../../../tools/runtime/node/node.exe scripts/render.mjs --plan assets/demo/plan.json --out assets/demo/overlay.mov --width 960 --height 540 --fps 15
```

示例只用于看动效和素材溯源。`transcript.json` 写入时会保护已有文件，重复导入时换输出名。正式导出默认 1920×1080、30 fps。用 `--start`、`--end` 局部导出时，把 MOV 的第一帧放到成片上的 `--start` 时间。整期覆盖层放在成片 0 秒。MOV 是透明动效层，本身没有口播和字幕。

## 制作自己的第一期

1. 在聊天中提供 SRT、实机视频或可识别装备的画面。Skill 会先从视频内容判断游戏代数，仍无法判断时才询问。已知补丁、赛季和客户端语言可一并提供。只有录屏时先用 `./tools/poe-kit/servers/Scripts/python.exe ./tools/video-tools/roughcut-prep.py --source "录屏.mkv" --out-dir "_prep" --run-whisper`（或 `./tools/video-tools/whisper.ps1`）完成本地转写。
2. 将 `assets/episode-template` 复制到本期目录。填项目资料和证据表，保留每个镜头 ID 与词条来源。语义理解和实体查证交给 Codex，在可疑指代处先回看片段。
3. 将已核对的原图按原扩展名放到计划目录内的 `images/`。缺少本地图标时，可调用下方单图下载命令。先确定页面正文与图像 URL 确属同一代同一条目。
4. 校验计划，在预览器内看片并拖到触发词检查。导出透明 MOV 放回定剪工程，从同一时间轴导出字幕文件、干净版和烧录版。

```powershell
../../../tools/runtime/node/node.exe scripts/prepare.mjs image poe2 "<已查证的条目页URL>" "<条目原图URL>" "本期/images/item.webp"
../../../tools/runtime/node/node.exe scripts/prepare.mjs check "本期/plan.json"
../../../tools/runtime/node/node.exe scripts/render.mjs --plan "本期/plan.json" --out "本期/overlay.mov"
```

启动提示词可以用这段。

> 用 $poe-build-motion 处理我给的 SRT 和实机视频。按同代编年史查装备、技能及玩法，记录适用版本、原图出处和每条效果的来源。把结果与口播时间码对应，只给需要强调的地方加卡片。交付证据表、可预览计划和透明 MOV。口播指代不明的地方，先从前后文和实机找对象。
