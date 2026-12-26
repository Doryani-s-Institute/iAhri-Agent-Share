# PoE1 Historic / Timeless Jewels vs PoE2 Radius Jewels

## 1. Strict Cross-Game Disambiguation
- **PoE1 3.30 Historic Timeless Jewels** (5 Legion factions):
  - `Lethal Pride` (`致命的骄傲` — Karui: Kaom / Rakiata / Akoya, adds Strength & bonus stats to notables)
  - `Brutal Restraint` (`残酷的约束` — Maraketh: Asenath / Balbala / Nasima, adds Dexterity & bonus stats)
  - `Glorious Vanity` (`光彩夺目` — Vaal: Doryani / Xibaqua / Ahuana, replaces all passives in radius; `Corrupted Soul` / `Divine Flesh`)
  - `Militant Faith` (`军团的信仰` — Templar: Avarius / Dominus / Maxarius, Devotion scaling & `Inner Conviction`)
  - `Elegant Hubris` (`优雅的狂妄` — Eternal Empire: Cadiro / Victario / Chitus, zeroes travel nodes & replaces notables with 80% notables)
  - Limit: **`1 Historic`** jewel equipped per character.
- **NEVER confuse with PoE2 Unique Radius/Timeless Jewels**: `Undying Hate` (`不朽恨意`), `Heroic Tragedy` (`英雄悲劇`), `Against the Darkness` (`力抗黑暗`), `Controlled Metamorphosis`, `Prism of Belief`, `From Nothing` belong to **PoE2** (indexed in `poe-knowledge/kb/poe2_trilingual.db` `detail_json.jewel_pools`).

## 2. Verification Workflow in PoE1
1. Inspect the character's allocated jewel socket `nodeId` and equipped Timeless Jewel line (`Commissioned <seed> coins...` / `Commanded leadership over <seed> warriors...`) via `pob_bridge.cmd --game poe1 --mode inspect --xml <build.xml>`.
2. Official PoB1 (`tools/poe-kit/pob-bridge/engines/PoE1/Data/TimelessJewelData/`) models conquered notables and keystones directly during `pob_bridge.cmd --game poe1 --mode calc`; verify candidate seed XML variants via `pob_bridge.cmd` and check live availability on the official PoE1 trade page.
