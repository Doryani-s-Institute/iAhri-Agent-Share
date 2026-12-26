# What-If Simulation, Build Comparison & Anoint Ranking (`pob_bridge.cmd --game poe1`)

All calculations run locally in headless LuaJIT against the official MIT Path of Building (`PoE1` `v2.69.1`, `3.30`) engine via `./tools/poe-kit/pob-bridge/pob_bridge.cmd`.

## 1. Export & Inspect Baseline Build
```powershell
./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe1 --mode inspect --url <pobbin_or_poeninja_pob_url> --save-xml <baseline.xml>
```

## 2. Custom Modifier What-If Delta (`--mode whatif`)
Inject one or more custom modifiers without mutating `<baseline.xml>` on disk; returns `before`, `after`, and exact percentage `delta`:
```powershell
./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe1 --mode whatif --xml <baseline.xml> --add-mod "+50 to maximum Life" --add-mod "25% increased Spell Damage"
```

## 3. Amulet Anoint Pareto Ranking (`--mode anoint-rank`)
Rank all unallocated notables on the 3.30 passive tree by exact PoB `dps` or `ehp` gain:
```powershell
./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe1 --mode anoint-rank --xml <baseline.xml> --sort-by dps --top 15
./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe1 --mode anoint-rank --xml <baseline.xml> --sort-by ehp --top 15
```

## 4. Dual-Build or Multi-Variant Structural Comparison
For complex gem swaps, item replacements, or passive respecs:
1. Save modified XML copies to temporary/scratch paths (`variant_a.xml`, `variant_b.xml`) with **identical enemy/boss/charge/flask `Config`** (per `AGENTS.md` fixed-config comparison rule).
2. Run `pob_bridge.cmd --game poe1 --mode calc --xml <variant.xml>` on each variant and report before/after DPS, Max Hit, and TotalEHP side-by-side.
