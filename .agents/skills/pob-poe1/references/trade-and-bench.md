# PoE1 Trade Verification, Economy Lookup & Crafting Bench Rules

## 1. Economy & Static Modifier Grounding (`poe1-data` MCP + Local `poe-knowledge`)
- **Currency & Unique Pricing Snapshot**: Call `poe1-data` MCP `currency_overview` and `price_check` (cross-check with `poe.ninja`), then verify live buyout listings on the **normal Edge official PoE1 trade page** (never mix `/trade` PoE1 with `/trade2` PoE2). Always report query timestamp, league, exchange rate, and sample count.
- **Rare Affix & Bench Craft Rules**:
  - Inspect exact equipped item text from `pob_bridge.cmd --game poe1 --mode inspect` (`items` array) before judging open prefixes/suffixes or `{crafted}` lines.
  - Cross-check natural vs crafting bench (`ModMaster.lua` / `obtainable_crafting`) tiers in `poe1-data` `search_mods` and `./poe-knowledge/mods/poe1/<ItemClass>.json`.

## 2. High-Frequency PoE1 Trade & Bench Traps
- **Weighted Sum (`Sum` filter)**: Set minimum threshold on the **group total** (e.g., Fire + Cold + Lightning Res `>= 100`), not per individual line.
- **Harvest Single-Element Resistance Swap**: Applies **only** to identified magic/rare explicit single-element resistance modifiers; preserves tier rank while rerolling numeric value within that tier. Does **not** convert hybrid or all-elemental resistance lines.
- **Simulate Upgrade in Headless PoB Before Recommending**: Paste candidate rare item text into a scratch XML copy or test equivalent stat deltas with `pob_bridge.cmd --game poe1 --mode whatif --xml <build.xml> --add-mod ...` to verify real DPS, Resistance cap, Attribute requirements, and TotalEHP changes.
