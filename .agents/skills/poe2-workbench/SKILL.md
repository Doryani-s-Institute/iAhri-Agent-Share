---
name: poe2-workbench
description: "Unified Path of Exile 2 (PoE2 1.0.0+) workbench routing across four self-owned local engines: poe-knowledge/kb trilingual SQLite+FTS5 atlas & two-layer archival (with 3-pane workbench UI), Route A pob-bridge (community PoB2/PoB1 source + minimal LuaJIT ctypes bridge for inspect/calc/whatif/anoint-rank), passive-solver (1.0 Steiner tree & S01-S60 socket CLI), and craft-planner-agent MCP (exact MDP crafting solver with live poe.ninja pricing and optional local State Cabin)."
---

# PoE2 Unified Workbench (Self-Owned Stack)

Route each PoE2 task to the single strongest self-owned local engine (active patch grounded to `poe-knowledge/versions.json`).

## 1. Strict Routing Table

| Task | Tool & Command | Notes |
| --- | --- | --- |
| **Active-patch trilingual mechanics, uniques (incl. 48 Cultivated & 6 Unique Jewel pools), skills, supports, passives & on-demand web archival** | `./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/kb/query_engine.py <audit\|search\|list\|classes\|any-set-triggers\|detail\|status>` (or Web UI `http://127.0.0.1:8765/poe-knowledge/workbench.html`) | Trilingual (`tw` / `cn` / `en`) SQLite+FTS5 grounded to `poe-knowledge/versions.json`. **Anti-early-stop rule**: use `audit <term>` to simultaneously check all 7 entity types, `local_mods`, PoB skill restrictions (`same_weapon_set`, `weaponTypes`), and `class_availability` (`classes`) instead of stopping at the first match. |
| **Exact headless PoB2 / PoB1 build inspect, calculation, legality audit, What-If delta & Anoint Pareto ranking** | `./tools/poe-kit/pob-bridge/pob_bridge.cmd --game poe2 --mode <inspect\|calc\|audit\|whatif\|anoint-rank> <--xml\|--code\|--code-file\|--url\|--pobb> [--save-xml <path>]` | Route A: official MIT PoB2/PoB1 Lua source + self-owned LuaJIT `ctypes` bridge (`headless_host.lua`). **Every delivered/edited PoB XML MUST pass `--mode audit` (exit 0)** verifying `Str/Dex/Int >= Req`, `SpiritUnreserved >= 0`, `ascEdges` connectivity (<=8 pts), custom-mod disclosure, and support/self-hit conflicts. |
| **PoE public guide draft linter (pre-delivery gate)** | `./tools/poe-kit/servers/Scripts/python.exe tools/poe-kit/audit_guide.py <guide.md> [--strict]` | Blocks internal tool jargon, conversation residue, PoB-sim vs live-test conflation, mixed Traditional Chinese terminology drift, exaggerated absolute claims, and `DOC-02` / footer violations before showing or uploading guides. |
| **PoE2 1.0 passive tree Steiner route solving, socket-seeking (`S01–S60`), `POE2J2`/`POE2P2` codes & headless HD PNG rendering** | `./tools/poe-kit/passive-solver/passive_solver.cmd <info\|sockets\|search\|solve\|path\|encode\|decode\|render\|self-test\|sync>` | Single-source Go CLI reusing `.local/passive-source/src/internal/solver` + auto-discovered latest `poe2-passive-solver_vN.html` via Playwright. Always report jewel sockets by planner code (`S01–S60`). |
| **Exact PoE2 crafting optimization** (MDP optimal expected cost, screenshot/Ctrl+C grounding, live `poe.ninja` prices, double-crafted/desecrate/omen loops, optional local Web State Cabin) | `craft-planner-agent` MCP + `craft-planner-agent` skill (`./tools/poe-kit/craft-planner-agent/craft-planner-agent.exe --mcp`) | **Default PoE2 crafting solver.** Follow `craft-planner-agent` skill strictly (`resolve_visual_item`/`parse_item_text` -> `refresh_prices` -> `search_mods` -> `validate_plan` -> `solve_plan`). |
| **Live Trade2 final verification** | Normal Edge official trade page | Ground truth for live listings. |
| **Stash filter regex** | `tools/stash_search.py` | See tools/STASH.md. Verify batch matches against copied item text. |

## 2. Hard Rule for `poe.ninja` & Build Share Links (Headless PoB First, No Web Browsing)

- **Share links (`poe.ninja/(poe1|poe2)/pob/<id>`, `pobb.in`, `maxroll`, `poe2db/poedb/pob`, `pob.codes`)**: **NEVER open in `browser` subagent.** Run `pob_bridge.cmd --game poe2 --mode inspect --url <url> --save-xml <path>` directly.
- **`poe.ninja` character showcase pages (`/profile/.../character/...` or `/builds/.../character/...`)**: **NEVER instruct `browser` subagent to hover/browse gear, skills, gems, or passive trees on the web page.** Because `poe.ninja` character pages have no public raw PoB API (direct script fetch returns HTTP 403), if a browser subagent is needed, its prompt MUST be strictly scoped to a **single-step extraction**: navigate to the URL -> click **"Copy PoB code"** (or grab the PoB export code / `/pob/` link) -> **return the raw PoB code immediately and stop (<= 3 steps)**. Save the code to a file and run `pob_bridge.cmd --game poe2 --mode inspect --code-file <file> --save-xml <xml>` (plus `passive_solver.cmd` for tree analysis) locally.

## 2.5 Mandatory PoE2 Build Optimization Protocol (Preference-Aware & Full-Tree Audited)

Before solving or recommending any PoE2 passive tree / build optimization, execute ALL 7 steps in order:

1. **Extract Builder Preferences from Original PoB First**: Audit the original XML's point investments, gear choices, and active skills to separate (a) explicit user goals, (b) high-confidence implicit preferences (e.g., heavy investment in Sprint/Movement Speed, AoE, or moving-attack clusters), and (c) historical leveling leftovers. Never delete high-investment playstyle nodes solely to match `poe.ninja` frequency lists.
2. **Global Full-Tree Candidate Scan (No Radius / Cohort Tunnel Vision)**: Scan ALL allocatable non-oracle notables & keystones in `tree_1_0.json` across multi-objective axes (Damage, AoE, Movement/Sprint Speed & Armour MS Penalty removal, CDR breakpoints, Max Rage/Retention, Defense/Recovery, and conditional/indirect mechanics such as `while moving`, `while Surrounded`, `Shade` recoup/limit, `Armour Break`, `Stun`). Never rely solely on `poe.ninja` popularity or a narrow local radius.
3. **Full-Path Cost & Shared-Corridor Evaluation**: Always evaluate each candidate notable by its **total path cost (including lead-in small nodes)** and **shared-path synergies** with neighboring clusters—never by the notable text alone. Record explicit exclusion reasons for high-value candidates left out.
4. **Verify Upstream PoB2 Modeling Gaps Before Discarding `+0%` Candidates**: Whenever a theoretically strong mechanic or notable shows `+0.00%` in `pob_bridge`, check official PoB2 Lua source (`Modules/CalcPerform.lua`, `CalcActiveSkill.lua`, `Data/Skills/*.lua`) before declaring it useless (known `0.26.0` gaps: `Fellflight` sprint Rage not setting `Condition:CanGainRage`; `ExplodeShadowIllusionPlayer` empty `baseFlags = {}` dropping `ModFlag.Area` damage mods). Never fabricate PoB2 outputs; report PoB2 numbers and unmodeled in-game mechanics separately.
5. **Decoupled Post-Solver Node-by-Node Audit**: Inspect EVERY allocated node (notables AND small travel nodes) returned by `passive_solver` against the **current build's own active mechanics** (e.g., check shield/block nodes against whether a shield is equipped; check accuracy nodes via PoB2 marginal HitChance drop; check warcry/exert nodes against skill trigger frequency; check `when Hit` nodes against whether the build intentionally takes hits). Reroute any 0-value shortcut bridges (`passive_solver` currently lacks `-excluded`, so anchor clean bridges until 0 dead nodes remain).
6. **Multi-Objective Comparison Under Fixed Configs**: Compare at least 3 distinct directions under identical fixed PoB2 configs (Original Baseline vs (A) Preference-Preserving Plan, (B) Balanced Plan, (C) Endgame/Ceiling Reference), respecting SSF/Trade resource constraints.
7. **Versioned Delivery & Reproducibility**: Never overwrite original or prior versions; verify every exported `.code.txt` via `pob_bridge.cmd --mode audit --code-file` (exit 0) and every public guide draft via `tools/poe-kit/audit_guide.py` before presenting or uploading.

## 2.6 Enforced Guardrail Table (Rule -> Automated Check)

| Recurring Mistake Class | Enforced By | Level |
| --- | --- | --- |
| Attribute deficit (`Str/Dex/Int < Req`), negative `SpiritUnreserved`, disconnected or >8-pt ascendancy (`POE-21/22`) | `pob_bridge.cmd --game poe2 --mode audit` (`headless_host.lua` exports `ReqStr/Dex/Int`; `pob_bridge.py` checks `tree_1_0.json` `ascEdges`, exits `1` on ERROR) | Architecture + Script + `self-check.ps1 -Scope Tools` |
| Unverified `customMods` masquerading as equipped gear, `Elemental Focus` vs `Cold Exposure`/`Herald of Ice` conflict, `Queen's Procession` 1.0.1 self-hit risk | `pob_bridge.cmd --game poe2 --mode audit` / `--mode inspect` (`audit.warnings`) | Script + `self-check.ps1 -Scope Tools` |
| Internal tool jargon, conversation residue, PoB-sim written as "实测面板", mixed Traditional Chinese terminology drift, absolute overclaims, `DOC-02` / footer drift (`POE-20/22`) | `python tools/poe-kit/audit_guide.py <guide.md> [--strict]` | Lint Script + `self-check.ps1 -Scope Tools` |
| Reading only partial skill tooltips (missing `Swarm's Advance` stacks, `Mana Remnants` 2s cooldown, `Cold Exposure` 1.0 Freeze req) or unfair cross-tier debuff baselines | Judgment call: read full `poe2db.tw/us/<Skill>` card & align curse/exposure/gem-level configs across compared tiers | Protocol (§2.5 #6) + `ISSUES.md` (`POE-21/22`) |

## Starter data and on-demand storage

Check .local/knowledge-status.json after deployment. Report actual coverage and missing sources before offering optional downloads. Local CLI search uses the index. The workbench may automatically open the first match. For a confirmed entity call detail and explain that missing trilingual details can be fetched and stored locally even when bulk downloads are declined. Report the actual cache status. Use detail --offline or POE_KB_OFFLINE=1 for local-only details. Missing categories and Wiki articles need separate sync.

## 3. Maintenance (Patch Upgrades)

- **Trilingual KB (`poe-knowledge/kb`)**: Update `poe-knowledge/versions.json`, then run:
  - `./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/kb/sync_base.py`
  - `./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/kb/sync_base.py --skill-details`
  - `./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/kb/sync_base.py --support-details`
- **Route A PoB Engines & Local Excerpts**: Update official MIT `PathOfBuilding-PoE2` / `PathOfBuilding` source under `tools/poe-kit/pob-bridge/engines/`, then run `./tools/poe-kit/servers/Scripts/python.exe poe-knowledge/sync_pob_excerpts.py`.
- **Headless Passive Solver**: run ./tools/poe-kit/passive-solver/sync.ps1 after reviewing the pinned public release. Verify CLI and PNG output.
- **craft-planner-agent**: use the matching public release and SKILL.md installed by install.ps1. Confirm tools/list and run validate_plan before solving.
