---
name: poe-item-card
description: 用代码渲染做流放之路的装备、词缀、暗金讲解卡镜头：HTML 写卡片，Playwright 逐帧截图，FFmpeg 编码成 1080p。能在说到某条词缀的精确时刻只点亮那一条。用户要讲某件装备或某几条词缀、要装备卡片视频、要「按上次那个卡片风格」出镜头时使用。走代码渲染。
---

# 装备词缀卡（代码渲染）

做的是「字幕 + 装备卡 + 词缀逐条点亮」这类信息镜头。风格已定稿，不要重新设计。

> **前置模板检索（项目根目录）**：开工前先运行 `./tools/resolve-template.ps1 -Category card-gear [-Query '<名称>'] -Json` 确认应选用本 10 秒简版镜头、PoE2 亵渎动效卡（`irongrasp-demo.mjs`）还是静态攻略卡（`tools/card-renderer`）；存在多个候选且用户未指明时先询问，不擅自新造样式。

## 一条命令

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "<本 skill>\scripts\build.ps1" -WorkDir <项目目录> -Data <item.json>
```

首次运行会在项目里铺开 `cards\item-card.html`、`data\item.json`、`assets\`，之后这些文件归项目所有，改它们而不是改 skill。
`-Duration` 默认 10 秒，`-Fps` 默认 30，`-Out` 默认 `out\card.mp4`，`-StillAt 5.3` 额外导一张该时刻的静帧。显式传入的 `-Data` 必须存在。换文件名可保留已有成片，确认覆盖时用 `-ForceOutput`。

完整项目自动配置 Playwright、FFmpeg 和渲染浏览器。单独复制技能时仍需自备 Chrome。工作区有 `tools/video-tools` 时复用其 Playwright 和 FFmpeg。有其他安装时可传 `-Playwright <包目录>`、`-FFmpeg <程序路径>`。缺少依赖时可在项目安装 `pnpm add playwright-core @ffmpeg-installer/win32-x64`。

## 三条不能破的

1. **卡片宽度按最长文字算，不许目测。**
   `宽度 = 最长一行文本宽 + 左右内边距 80 + 右侧余量 40~60`。
   600px 那版就是因为拍了个宽度，右侧空出一大块，一眼就看出来了。量法：在页面上用 `Range` 取文本宽，别量容器。
2. **高亮必须晚于字幕。** 说到哪条才亮哪条。现有节奏是字幕 4.2 秒进、4.9 秒亮。
3. **深色底必须留颗粒层。** 大片近黑在平台二次编码后出色带，`#grain` 那层是防它的，删了画质会塌。

## 数据（data\item.json）

| 字段 | 说明 |
|---|---|
| `rarity` / `name` / `base` | 稀有度、物品名、基底 |
| `meta` | `[{label,value}]`，能量护盾、需求之类 |
| `mods` | 词缀数组，一条一行 |
| `highlightIndex` | 点亮第几条（从 0 开始） |
| `highlightAt` | 第几秒点亮，**必须大于字幕进入时间** |
| `caption` | 字幕，一句话，15 字左右最稳 |
| `flavour` | 风味文字，可空 |
| `icon` | 装备图，相对 `cards\`（模板内部会加 `../`），没有就留空 |

数值必须来自编年史或 wiki 实查，不凭记忆编。

## 改风格

改 `cards\item-card.html`。颜色、字号、间距、时间轴、禁止项都在 `references\style.md`，冲突时以 HTML 为准，改完回去把文档改对。

## 验收（交付前必做）

1. 导一张高亮时刻的静帧看：字有没有被截、卡片右侧有没有空一大块、词缀有没有在说到时才亮。
2. **静帧每次用新文件名**（带时间戳）。同一个路径反复覆写，对话里会一直显示旧图，很容易自以为改好了——踩过。
3. 成片用 ffprobe 确认时长、帧率、像素格式是 `yuv420p`。

## 资源

- `references\style.md` — 完整视觉规范与时间轴
- `assets\item-card.html` — 卡片模板（scaffold 源）
- `assets\item.json` — 样例数据
- `scripts\render.mjs` — 逐帧渲染器，`window.seek(t)` 驱动
- `scripts\build.ps1` — 一条命令的编排，纯 ASCII（Windows PowerShell 5.1 按 ANSI 读脚本，中文会炸）
