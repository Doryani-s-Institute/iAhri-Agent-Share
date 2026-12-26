import { after, before, describe, it } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import {
  buildIconLookup,
  isAmbiguousIconSpec,
  lookupIconPath,
  resolveIcon,
  stripEquipmentGrantNote,
} from "./icons.mjs";

const PNG_A = Buffer.from("89504e470d0a1a0a0000000d4948445201", "hex");
const PNG_B = Buffer.from("89504e470d0a1a0a0000000d4948445202", "hex");
const PNG_C = Buffer.from("89504e470d0a1a0a0000000d4948445203", "hex");
const PNG_D = Buffer.from("89504e470d0a1a0a0000000d4948445204", "hex");

const DATA_A = `data:image/png;base64,${PNG_A.toString("base64")}`;
const DATA_B = `data:image/png;base64,${PNG_B.toString("base64")}`;
const DATA_C = `data:image/png;base64,${PNG_C.toString("base64")}`;
const DATA_D = `data:image/png;base64,${PNG_D.toString("base64")}`;

describe("card-renderer icon resolution", () => {
  let tmpDir;
  let lookup;

  before(() => {
    tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "icon-resolution-test-"));
    const write = (rel, buf) => {
      const full = path.join(tmpDir, rel);
      fs.mkdirSync(path.dirname(full), { recursive: true });
      fs.writeFileSync(full, buf);
      return full;
    };

    write("icons/poe2/shadow_illusion.png", PNG_A);
    write("icons/poe2/siren_scales.png", PNG_B);
    write("icons/poe1/poe1_only.png", PNG_C);
    write("icons/poe1/shared_name.png", PNG_C);
    write("icons/poe2/shared_name.png", PNG_D);
    write("direct/override.png", PNG_D);

    const sampleEntries = [
      {
        id: "shadow_illusion",
        game: "poe2",
        path: "icons/poe2/shadow_illusion.png",
        names: {
          zh_TW: "暗影幻象",
          zh_CN: "暗影幻象",
          en: "Shadow Illusion",
        },
        aliases: [
          {
            id: "shadow_illusion_lv14",
            names: {
              zh_TW: "暗影幻象 14 級",
              zh_CN: "暗影幻象 14 级",
              en: "Shadow Illusion Lv 14",
            },
          },
          {
            id: "shadow_illusion_lv18",
            names: {
              zh_TW: "暗影幻象 18 級",
              zh_CN: "暗影幻象 18 级",
              en: "Shadow Illusion Lv 18",
            },
          },
        ],
      },
      {
        id: "siren_scales",
        game: "poe2",
        path: "icons/poe2/siren_scales.png",
        names: {
          zh_TW: "海妖之鱗",
          zh_CN: "海妖之鳞",
          en: "Siren's Scales",
        },
        aliases: [
          {
            id: "siren_scales_lv10",
            names: {
              zh_TW: "海妖之鱗 10 級",
              zh_CN: "海妖之鳞 10 级",
              en: "Siren's Scales Lv 10",
            },
          },
          {
            id: "siren_scales_lv16",
            names: {
              zh_TW: "海妖之鱗 16 級",
              zh_CN: "海妖之鳞 16 级",
              en: "Siren's Scales Lv 16",
            },
          },
          {
            // Collides with primary name of shared_name in poe2; primary must win
            id: "shared_name_poe2",
            names: { zh_TW: "同名技能", zh_CN: "同名技能", en: "Shared Skill" },
          },
        ],
      },
      {
        id: "shared_name_poe2",
        game: "poe2",
        path: "icons/poe2/shared_name.png",
        names: { zh_TW: "同名技能", zh_CN: "同名技能", en: "Shared Skill" },
      },
      {
        id: "missing_file_skill",
        game: "poe2",
        path: "icons/poe2/does_not_exist.png",
        names: { zh_TW: "缺圖技能", zh_CN: "缺图技能", en: "Missing File Skill" },
      },
      {
        id: "poe1_only_skill",
        game: "poe1",
        path: "icons/poe1/poe1_only.png",
        names: { zh_TW: "一代專屬", zh_CN: "一代专属", en: "PoE1 Only" },
        aliases: [
          {
            id: "poe1_only_lv20",
            names: { zh_TW: "一代專屬 20 級", zh_CN: "一代专属 20 级", en: "PoE1 Only Lv 20" },
          },
        ],
      },
      {
        id: "shared_name_poe1",
        game: "poe1",
        path: "icons/poe1/shared_name.png",
        names: { zh_TW: "同名技能", zh_CN: "同名技能", en: "Shared Skill" },
      },
    ];

    lookup = buildIconLookup(sampleEntries, { knowledgeDir: tmpDir });
  });

  after(() => {
    if (tmpDir) fs.rmSync(tmpDir, { recursive: true, force: true });
  });

  it("preserves data URI, URL, and direct file path priority", () => {
    const dataUri = "data:image/png;base64,AAA+BBB/CCC=";
    const url = "https://example.com/icons/a+b/icon.png";

    assert.equal(resolveIcon(dataUri, { game: "poe2", lookup }), dataUri);
    assert.equal(resolveIcon(url, { game: "poe2", lookup }), url);
    assert.equal(
      resolveIcon("direct/override.png", { game: "poe2", baseDir: tmpDir, lookup }),
      DATA_D,
    );
    assert.equal(
      resolveIcon(path.join(tmpDir, "direct", "override.png"), { game: "poe2", lookup }),
      DATA_D,
    );
  });

  it("resolves primary and multi-level aliases across zh_TW, zh_CN, en, and id", () => {
    const expectedShadow = path.join(tmpDir, "icons/poe2/shadow_illusion.png");
    for (const q of [
      "shadow_illusion",
      "暗影幻象",
      "Shadow Illusion",
      "shadow_illusion_lv14",
      "暗影幻象 14 級",
      "暗影幻象 14 级",
      "Shadow Illusion Lv 14",
      "shadow_illusion_lv18",
      "暗影幻象 18 级",
    ]) {
      assert.equal(lookupIconPath(q, { game: "poe2", lookup }), expectedShadow, q);
      assert.equal(resolveIcon(q, { game: "poe2", lookup }), DATA_A, q);
    }

    const expectedSiren = path.join(tmpDir, "icons/poe2/siren_scales.png");
    for (const q of [
      "siren_scales",
      "海妖之鱗",
      "海妖之鳞",
      "Siren's Scales",
      "siren_scales_lv10",
      "海妖之鱗 10 級",
      "海妖之鳞 16 级",
      "Siren’s Scales Lv 16",
    ]) {
      assert.equal(lookupIconPath(q, { game: "poe2", lookup }), expectedSiren, q);
      assert.equal(resolveIcon(q, { game: "poe2", lookup }), DATA_B, q);
    }

    // Primary entry takes precedence over another entry's colliding alias
    assert.equal(resolveIcon("同名技能", { game: "poe2", lookup }), DATA_D);
  });

  it("strips controlled equipment-grant notes before lookup and ignores uncontrolled notes", () => {
    assert.equal(stripEquipmentGrantNote("暗影幻象（幽暗之衣赋予）"), "暗影幻象");
    assert.equal(stripEquipmentGrantNote("海妖之鱗（夜鱗賦予）"), "海妖之鱗");
    assert.equal(stripEquipmentGrantNote("Siren's Scales (granted by Nightscale)"), "Siren's Scales");
    assert.equal(stripEquipmentGrantNote("暗影幻象（未知备注）"), "暗影幻象（未知备注）");
    assert.equal(stripEquipmentGrantNote("Shadow Illusion (ungranted)"), "Shadow Illusion (ungranted)");

    assert.equal(resolveIcon("暗影幻象（幽暗之衣赋予）", { game: "poe2", lookup }), DATA_A);
    assert.equal(resolveIcon("暗影幻象 (幽暗之衣赋予)", { game: "poe2", lookup }), DATA_A);
    assert.equal(resolveIcon("海妖之鱗（夜鱗賦予）", { game: "poe2", lookup }), DATA_B);
    assert.equal(resolveIcon("海妖之鳞（夜鳞赋予）", { game: "poe2", lookup }), DATA_B);
    assert.equal(resolveIcon("Siren's Scales (granted by Nightscale)", { game: "poe2", lookup }), DATA_B);

    // Uncontrolled parentheticals must not be stripped
    assert.equal(resolveIcon("暗影幻象（未知备注）", { game: "poe2", lookup }), null);
    assert.equal(resolveIcon("海妖之鱗（待定）", { game: "poe2", lookup }), null);
  });

  it("rejects ambiguous compound names such as A + B and A / B", () => {
    const ambiguousCases = [
      "暗影幻象 + 海妖之鱗",
      "暗影幻象+海妖之鱗",
      "暗影幻象 ＋ 海妖之鱗",
      "暗影幻象 / 海妖之鱗",
      "暗影幻象/海妖之鱗",
      "暗影幻象 ／ 海妖之鱗",
      "暗影幻象 + 海妖之鱗（夜鱗賦予）",
      "暗影幻象 | 海妖之鱗",
      "暗影幻象、海妖之鱗",
      "暗影幻象 或 海妖之鱗",
      "Shadow Illusion or Siren's Scales",
    ];

    for (const q of ambiguousCases) {
      assert.equal(isAmbiguousIconSpec(q), true, q);
      assert.equal(lookupIconPath(q, { game: "poe2", lookup }), null, q);
      assert.equal(resolveIcon(q, { game: "poe2", lookup }), null, q);
    }
  });

  it("never falls back across games", () => {
    // poe1-only queried as poe2 -> null
    assert.equal(lookupIconPath("一代專屬", { game: "poe2", lookup }), null);
    assert.equal(resolveIcon("poe1_only_lv20", { game: "poe2", lookup }), null);

    // poe2-only queried as poe1 -> null (including with equipment grant note)
    assert.equal(lookupIconPath("暗影幻象", { game: "poe1", lookup }), null);
    assert.equal(resolveIcon("海妖之鱗（夜鱗賦予）", { game: "poe1", lookup }), null);

    // Same name in both games resolves strictly within requested game
    assert.equal(resolveIcon("同名技能", { game: "poe2", lookup }), DATA_D);
    assert.equal(resolveIcon("同名技能", { game: "poe1", lookup }), DATA_C);
    assert.equal(resolveIcon("一代专属 20 级", { game: "poe1", lookup }), DATA_C);
  });

  it("returns null for missing icons, missing files, and invalid inputs", () => {
    assert.equal(resolveIcon("不存在的技能", { game: "poe2", lookup }), null);
    assert.equal(resolveIcon("missing/file.png", { game: "poe2", baseDir: tmpDir, lookup }), null);
    assert.equal(
      lookupIconPath("缺图技能", { game: "poe2", lookup }),
      path.join(tmpDir, "icons/poe2/does_not_exist.png"),
    );
    assert.equal(resolveIcon("缺图技能", { game: "poe2", lookup }), null);
    assert.equal(resolveIcon("", { game: "poe2", lookup }), null);
    assert.equal(resolveIcon("   ", { game: "poe2", lookup }), null);
    assert.equal(resolveIcon(null, { game: "poe2", lookup }), null);
  });
});
