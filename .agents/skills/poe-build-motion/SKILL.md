---
name: poe-build-motion
description: Turn timed Path of Exile 1 or 2 narration into sourced build-explainer motion graphics, including gear affix highlights, skill chains, mechanic callouts, and comparisons. Use for subtitle-driven PoE build videos, animated overlays, or sourced motion storyboards.
---

# 流放之路构筑讲解动效

读取 [执行流程](references/workflow.md)。在每期目录保存口播、查证记录和 `plan.json`，按 [安装与试跑](references/setup.md) 预览和导出。只交分镜时，仍交付查证记录和可预览计划。

1. 接收 SRT 或有口播的录屏。有视频时，先根据实机画面和口播自行判断是 PoE1 还是 PoE2。只有字幕时，先查字幕及已有构筑资料。仍无法可靠判断代数时，再问用户。确认代数后再选数据库。已有 SRT 可运行 `scripts/prepare.mjs srt` 生成稳定句子 ID。只有录屏时先转写并核听专名。补丁、赛季或语言信息缺失且会改变结论时，保留待确认条目。
2. 按前后句、画面、PoB 或用户提供的装备信息消解「这件」「它」「这个触发」。提取玩家需要看到的对象、条件、变化和结果。每个镜头绑定口播 ID，给实际说到的词缀或节点打点。纯过渡句可以保持实机。
3. 有项目知识库时，先查 `poe-knowledge/README.md`、`poe-knowledge/icon-index.json`、`poe-knowledge/mechanics/README.md`（PoE2 联查走 `poe-knowledge/kb/query_engine.py`，PoE1 查 `poe1-data` MCP）。按代查看 PoEDB 或 PoE2DB 条目正文和原图，核对版本、实际显示值与变体。跨技能的因果推论单独核查。属性归属不明时保留实机。把来源页、原图地址、游戏代数、适用版本及核对日期写进证据表。仅获取分镜需要的素材，优先复用同代本地原图。
4. 用装备卡、技能联动、玩法卡或对比卡写 `plan.json`。开工制作挡板、装备卡或静态叠层前，在项目根目录须先运行 `./tools/resolve-template.ps1` 检索 `templates/registry.json`，优先复用名称或用途匹配的现有模板（不得把 `Project output/` 历史成品或 `templates/archive/` 归档样板当作现行模板覆盖，多候选或未找到时按规则询问用户）。把原图放到计划同目录下的素材目录，路径使用相对路径。运行 `scripts/prepare.mjs check`；浏览器预览通过后，用 `scripts/render.mjs` 从定剪时间轴导出透明 MOV，与实机叠合。须沿用原装备卡风格时，可调用已安装的 `poe-item-card` 渲染独立镜头。
5. 核对卡片与口播的相对时序、遮挡和事实。锁定片头、删段及片尾后同步重映射字幕与卡片。复用已有 ASS、SRT 和终混链，交付同一时间轴的字幕、干净版和烧录版。

语义理解、实体查证和动效取舍由当前会话完成。命令行工具负责整理时间码、获取已核对的图像 URL、校验计划和渲染动画。
