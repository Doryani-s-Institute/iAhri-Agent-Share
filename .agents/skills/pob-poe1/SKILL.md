---
name: pob-poe1
description: Path of Exile 1 (PoE1 3.30, 流放之路1) build diagnosis, headless PoB calculation, DPS/EHP audit, passive tree/gem/item what-if optimization, and 3.30 mechanics/item/gem lookup via Route A `pob_bridge.cmd --game poe1` and `poe1-data` MCP. Trigger on PoE1, PoB, pobb.in, poe.ninja, 配装, 天赋, 宝石, 技能连法, 伤害计算, 跑PoB, 市集, 工艺台, 永恒珠宝, 暴击时施放, 吟唱时施放.
---

# PoE1 3.30 Headless PoB & Static Data Skill (`pob-bridge` + `poe1-data` MCP)

**Golden Rules (NEVER VIOLATE)**
1. **PoE1 3.30 ONLY** — never apply PoE2 rules (`Spirit`/`精魂`, `Charm 1..3`, `Waystone`, `Soul Core`/`{rune}`, `Distilled`/`涂灌`, 1-support limit, final-type-only conversion, PoE2 `EB`).
2. **Zero Hallucination & No-Memory Enumeration** — NEVER estimate DPS/EHP from raw XML or trust memory for post-3.23 gem/unique/ascendancy/CDR stats. Verify calculations with Route A `pob_bridge.cmd --game poe1` and static 3.30 entities with `poe1-data` MCP (`search_gem`, `get_gem_detail`, `search_item`, `get_item_detail`, `search_passive`, `get_passive_detail`, `search_mods`, `fetch_wiki_page`). When answering open-ended enumeration questions ("which reservation skills / Aspects / Heralds / Warcries / uniques can I use?"), NEVER query only a hand-written list of legacy names from memory — ALWAYS run broad family/prefix queries first (e.g. `poe1-data` `search_gem` for `"Aspect of"`, `"Herald of"`, `"Cry"`, or scan `./tools/poe-kit/pob-bridge/engines/PoE1/Data/Gems.lua`) and filter by exact tags/mechanics.
3. **`poe.ninja` / Build URL Headless-First Rule (`TOOL-08`)** — For `poe.ninja/(poe1)/pob/<id>`, `pobb.in`, `maxroll`, `poedb/pob`, or `pob.codes` links, **NEVER open a browser**; run `pob_bridge.cmd --game poe1 --mode inspect --url <url> [--save-xml <out.xml>]` directly. For `poe.ninja` character showcase pages (`/builds/.../character/...` or `/profile/.../character/...`), **NEVER browse gear, skills, or passive trees in the browser** — if a browser is needed, ONLY click **"Copy PoB code"** to grab the import code and exit immediately (`<= 3` steps), then run all inspection and calculation locally via `pob_bridge.cmd --game poe1 --mode inspect --code-file <path> --save-xml <out.xml>`.
4. **Rare Gear Inspection Rule** — NEVER critique rare item affixes, tiers, open prefixes/suffixes, or `{crafted}` bench slots without first reading the `items` payload from `pob_bridge.cmd --game poe1 --mode inspect` (or `poe1-data` `parse_pob`) and cross-checking `./poe-knowledge/mods/poe1/<ItemClass>.json` / `poe1-data` `search_mods`.

## 1. Canonical Tool Routing

- **A. Full Build Inspection + Official PoB1 Calculation (1 command)**:
  ```powershell
  ./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe1 --mode inspect --url <share_url> --save-xml <out.xml>
  ./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe1 --mode inspect --code-file <code.txt> --save-xml <out.xml>
  ./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe1 --mode inspect --xml <build.xml>
  ```
  Returns `pob_version` (`2.69.1`), `tree_version` (`3_30`), `offense` (DPS/Speed/Crit/HitChance), `defense` (Life/ES/Mana/Resists/MaxHit/TotalEHP), `items` (full affix lines), `skills` (socket groups & gem levels/qualities), `tree` (allocated nodes & jewel sockets), and `config`.
- **B. Custom Mod What-If Delta & Anoint Pareto Ranking**:
  ```powershell
  ./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe1 --mode whatif --xml <build.xml> --add-mod "20% increased Cast Speed" --add-mod "+50 to maximum Life"
  ./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe1 --mode anoint-rank --xml <build.xml> --sort-by dps --top 12
  ```
- **C. Static PoE1 3.30 Database, Tree Paths & Pricing (`poe1-data` MCP)**:
  - Gems: `search_gem` -> `get_gem_detail`
  - Uniques / Base items: `search_item` -> `get_item_detail`
  - Passives / Keystones / Ascendancies / Shortest path: `search_passive`, `get_passive_detail`, `passive_tree_path`
  - Item modifiers & crafting tiers: `search_mods` + `./poe-knowledge/mods/poe1/*.json`
  - Economy & Wiki: `currency_overview`, `price_check`, `fetch_wiki_page` (final live trade listings verified via normal Edge official PoE1 trade page).

## 2. High-Risk PoE1 3.23–3.30 Traps & Rules
- **3.28 Removed/Replaced**: Regular **Awakened Support Gems** (e.g. `Awakened Elemental Focus`, `Awakened Spell Echo`, `Awakened CwC`) were **REMOVED / drop-disabled in 3.28 (Mirage)** and replaced by **Exceptional Support Gems** (max natural **Lv3**, corrupted **Lv4** — e.g. `Greater Spell Echo`, `Cooldown Recovery`, `Eldritch Blasphemy`, `Hexpass`, `Congregation`). ONLY `Awakened Empower`, `Awakened Enhance`, `Awakened Enlighten` remain as Exceptional gems (max natural **Lv4**, corrupted **Lv5**). NEVER suggest leveling an Exceptional gem to Lv20!
- **3.25 Removed**: `Divine Blessing` (`神圣祝福`), `Ancestral Protector` (`先祖卫士`), `Ancestral Warchief` (`先祖战士长`).
- **3.25–3.30 Reworked**: `Hatred` (`憎恨`) = NO `% more Cold` (Phys-as-Cold only); `Endurance Charge` (`耐力球`) = **4% Phys & Ele DR** (NO `+4% Ele Res`); `Taste of Hate` (`恨意`) = Fire/Light-as-Cold (NO Phys-as-Cold); Hierophant `Sanctuary of Thought` (`意识圣殿`/`思维圣殿`) = NO 50% less Mana Cost; `Cloak of Defiance` = NO extra +10% MoM; Trickster `Polymath` (`博学者`/`聚魂`) = **2% more** per Mastery; Ranger `Warden` (`守望者`) replaced Raider.
- **3.23–3.24 Removed/Changed**: Lab Enchants, Alt-Quality (`Anomalous`/`Divergent`/`Phantasmal`), Sextants, Left-Click instant Guard/Warcry (use `Automation`/`Autoexertion`); `Vortex` = `0.6s` cast.
- **Triggers & Ticks**: PoE1 tick = **`0.033s` (`33ms`, NOT `33.33ms`)** (`effective_cd = ceil(base_cd / (1 + cdr) / 0.033) * 0.033`); CoC overspeed (`APS > cap`) **HALVES** triggers; **`Cast while Channelling` (`CwC`) is a FIXED interval (`320ms` Lv20), NOT a Cooldown — CDR has ZERO effect!**
- **Build Bricks & Scope**: `Esh's Visage` (`艾许之面`) **breaks on Low Life (`<=50%` unres Life)** -> Chaos bypasses ES (use `Shavronne's Wrappings`/`Solaris Lorica`/`The Ivory Tower`/`Coruscating Elixir`); `+% to Quality of all Skill Gems` applies ONLY to **Active Skill Gems** (NOT Supports); **Tinctures != Flasks**; `Elemental Focus` breaks `Hypothermia`/`Immolate` if no other ailment source; `EB + CI` = instant death.
- **Build Bricks & Archetype Rules**: `The Agnostic + Valyrium + Bloodnotch/CWS` requires **`ES = 0`** (>0 ES adds 50% Stun Avoidance & raises Valyrium stun threshold — NEVER unspec `The Agnostic` even with Blood Magic, and NEVER replace `Defiance of Destiny` with a damage amulet on CWS!); Chieftain `Ramako, Sun's Light` locks stationary enemy Fire Res vs DoT to **fixed `-20%`** (so `Flammability`/Exposure/Scorch do 0 for Fire DoT while stationary — use `Punishment`), and `Frost Bomb` is `-75%` enemy regen (NOT a curse); `Inspiration` gives 0 charges at 0 Mana and resets ALL charges at **800 Mana spent** Lv20 (`922` Lv21 — high-cost Archmage skills reset every 1–2 casts); `Sadism` (**70% LESS Ailment Duration**) inflates PoB DPS while gutting per-ignite damage & uptime; `Doryani's Prototype` `-200%` Lightning Res is intentional (`6m` range; Armour mitigates hits, NOT Lightning DoT); `Uul-Netol's Vow` adds a **7th link** from Amulet; `Returning Projectiles` requires `Pierce`.
- **3.30 Pantheon Aspects & Sublime Vision (`崇高愿景`)**: Querying `"Aspect of"` via `poe1-data` `search_gem` returns **8** Aspects in 3.30 — the 4 classic Bestiary Aspects (`Spider`, `Cat`, `Crab`, `Avian`) PLUS 4 Pantheon Aspects: **`Aspect of Lunaris`** (`月影之势`, up to 8 stacks = 16% less Phys & 16% less Ele dmg taken), **`Aspect of Solaris`** (`日耀之势`, Fire Exposure + up to 75% inc Exposure effect), **`Aspect of Arakaali`** (`阿拉卡力之势`, Wither on hit reflected to self + inc life recovery rate per Wither), and **`Aspect of the Brine King`** (`海王之势`, Chill + 10% Cold Pen). All 8 Aspects lack the `Aura` tag (work with `Sublime Vision`, 1 Aspect active max). Under `Sublime Vision`, **`Summon Skitterbots`**, **`Flesh and Stone`**, **`Blasphemy` curses**, and **`Banners`** all carry the `Aura` tag and are **DISABLED**; `Tempest Shield` requires a shield.

## 3. Deep Reference Guides (Load Only When Needed)
- Triggers, `0.033s` CoC/CDR ticks, CwC, Low-Life & build bricks: `references/triggers-and-mechanics.md`
- What-if simulation & anoint ranking with Route A `pob_bridge.cmd`: `references/whatif-and-batch.md`
- PoE1 trade rules, Weighted Sum, Harvest swap & crafting bench verification: `references/trade-and-bench.md`
- PoE1 Historic / Timeless jewel rules & PoE2 disambiguation: `references/timeless.md`
- Complete PoE1 3.30 anti-hallucination & patch-drift table: `references/poe1-330-anti-hallucination.md`
