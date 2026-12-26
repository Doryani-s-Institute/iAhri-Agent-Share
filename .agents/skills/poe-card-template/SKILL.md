---
name: poe-card-template
description: 用本地固定 HTML/CSS 模板 + Playwright 无头截图一键生成 PoE1/PoE2 静态攻略卡片图（装备词缀卡 gear、技能连法卡 skill、要点总览卡 summary、方案对比卡 compare）。以后需要生成静态卡片/攻略配图时直接调用本工具，只写极简文字 JSON 即可出图，不再重写 HTML/CSS 代码以大幅节省 token。
---

# PoE 静态模板出图（只填文字，不写样式代码）

通过本地工具 `./tools/card-renderer/render-card.cmd`（HTML/CSS 固定模板 + Playwright 无头截图）直接将极简 JSON 渲染为高清 PNG。

## 调用方式

```powershell
./tools/card-renderer/render-card.cmd --data <input.json> --out <output.png或输出目录>
```

常用参数：
- `-t, --template <gear-small|gear-large|skill-large|skill-small|skill-links|summary|compare>`：指定模板（也可直接写在 JSON 的 `"template"` 字段中；同一份装备 JSON 可分别传 `gear-small` 和 `gear-large` 输出小图版与大图版）
- `-d, --data <file>`：输入 JSON（单个对象输出单图；对象数组则批量输出到 `--out` 目录）
- `-o, --out <path>`：单图路径（`.png`）或批量输出目录
- `--scale <1-4>`：清晰度倍率，默认 `2`
- `--transparent`：透明背景（适合叠加到文档或视频）
- `--game <poe2|poe1>`：本地图标索引优先匹配的游戏版本，默认 `poe2`

## 硬性约定

0. **先查模板索引，严禁绕开模板自行设计**：制作装备卡、技能卡、总览卡或对比卡前，先运行 `./tools/resolve-template.ps1 -Category <card-gear|card-gear-large|card-gear-small|card-skill|card-summary|card-compare> [-Query '<关键词>'] -Json` 检索 `./templates/registry.json`；命中 `EXACT_MATCH`/`UNIQUE_MATCH` 直接复用并在交付中注明模板 ID 与来源路径，命中 `AMBIGUOUS` 时列出候选预览请用户选择，命中 `NOT_FOUND` 时先说明搜索范围再征得授权。
1. **禁止重写 HTML/CSS**：日常出静态卡时只生成 JSON 数据文件并调用本工具；只有在用户明确要求“修改模板样式”时，才编辑 `./tools/card-renderer/templates/index.mjs`。
2. **禁止臆造装备词缀**：所有装备词缀、前后缀、T 级、工艺与亵渎归属必须先核对 `poe-knowledge/mods/`、PoB、编年史或游戏内 `Ctrl+C` 文本；同一件装备的小图版与大图版必须共用同一份 JSON。
3. **装备卡视觉硬规则（已定稿）**：
   - 大小图默认一律使用 **T 级**（`T1`/`T2`/`T3`…）置于每条词缀**左侧**，前缀采用珊瑚红（`#ec7676`）、后缀采用天蓝（`#7aaff1`），所有行左侧 T 级框像素级垂直对齐；
   - 相同镶嵌物数量为 2 时**连续展示两次**，禁用 `×2`/`x2`；无符文时不渲染空栏目；小图隐藏空词缀且不带镶嵌图标；
   - 大图 `物品等級` 单独置顶第一排，`需求:` 后内容为亮白色，`賦予技能` 位于镶嵌与词缀之间；
   - 普通词缀 `#8888ff`、赋予技能 `#9aa7ff`；工艺（`kind: "crafted"`）用淡冰蓝边缘光晕框，亵渎（`kind: "desecrated"`）用深渊绿边缘光晕框；大小图统一深暖黑黑场、无白色点阵雾层。
4. **图标自动解析**：`icon` 字段可直接填物品/技能的中英文名或相对 `poe-knowledge/` 的路径（自动内嵌为 base64）。
5. **视觉卡片无署名**：本工具生成的卡片不添加右下角文档署名。
6. **输出位置与版本留存**：任务产图写入 `./Project output/image/YYYY-MM-DD_<名称>/`，迭代时用 `_v1`、`_v2` 新文件留存并用 `read_file` 看图验收。

## 7 套模板极简 JSON Schema

### 1. `gear-small` / `gear-large`（装备词缀卡：同一份 JSON 共用）
```json
{
  "game": "poe2",
  "patch": "1.0.1",
  "rarity": "rare",
  "slotLabel": "雙手長杖",
  "name": "稀有長杖",
  "base": "鳴響長杖",
  "baseEn": "Chiming Staff",
  "icon": "icons/poe2/base/weapons/Staff06.webp",
  "itemLevel": "81+",
  "requirement": "需求：等級 25、46 智慧",
  "grantedSkill": "咒符之力",
  "runes": [
    { "name": "符文名", "icon": "icons/poe2/currency/items/xxx.webp", "effect": "符文效果" }
  ],
  "prefixes": [
    { "tier": "T1", "kind": "normal", "text": "普通前綴" },
    { "tier": "T1", "kind": "desecrated", "text": "褻瀆前綴" },
    { "kind": "placeholder", "text": "空前綴" }
  ],
  "suffixes": [
    { "tier": "T1", "kind": "normal", "text": "普通後綴" },
    { "tier": "T1", "kind": "crafted", "lines": ["複合工藝第一行", "複合工藝第二行"] }
  ]
}
```

### 2. `skill-links`（别名 `skill`，技能连法卡） / `skill-large`（单技能详情卡） / `skill-small`（单技能省略卡）
```json
{
  "template": "skill-links",
  "game": "poe2",
  "title": "核心技能连法",
  "subtitle": "异界中期 · 6 孔成型版",
  "tag": "PoE2 1.0",
  "groups": [
    {
      "skill": "主技能名",
      "color": "int",
      "role": "清图 + 单体主力",
      "supports": [
        { "name": "辅助宝石 A", "color": "int", "note": "核心增伤" },
        { "name": "辅助宝石 B", "color": "dex" },
        { "name": "辅助宝石 C", "color": "str" }
      ],
      "note": "刷图可把 **辅助 C** 换成范围辅助。"
    }
  ]
}
```
`color` 可选：`str`/`red`、`dex`/`green`、`int`/`blue`、`spirit`/`gold`、`meta`/`purple`。

### 3. `summary`（要点总览卡）
```json
{
  "template": "summary",
  "title": "升华与阶段要点",
  "subtitle": "开荒到异界速查",
  "tag": "速查卡",
  "columns": 2,
  "sections": [
    { "title": "升华顺序", "points": ["第 1 升华：**核心节点 A**", "第 2 升华：补足生存"] },
    { "title": "成型门槛", "points": ["抗性满 `75%`", "精魂至少 `100`"] }
  ],
  "note": "**提示**：未达门槛前优先保生存。"
}
```

### 4. `compare`（方案对比卡）
```json
{
  "template": "compare",
  "title": "武器方案对比",
  "tag": "性价比分析",
  "items": [
    {
      "title": "方案 A · 过渡装",
      "subtitle": "造价约 1-2 D",
      "points": [
        { "type": "pro", "text": "市集现成好买，开荒丝滑" },
        { "type": "con", "text": "终局天花板偏低" }
      ]
    },
    {
      "title": "方案 B · 毕业装",
      "badge": "推荐",
      "recommended": true,
      "subtitle": "造价约 15 D",
      "points": [
        { "type": "pro", "text": "综合 DPS 提升约 `42%`" },
        { "type": "neutral", "text": "需要 82 级以上底材自制" }
      ]
    }
  ],
  "verdict": "**结论**：先用方案 A 刷通 T15，攒够通货再一步到位做方案 B。"
}
```
