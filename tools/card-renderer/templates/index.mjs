import { resolveIcon } from "../lib/icons.mjs";

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

/**
 * Lightweight inline markup:
 * - **text** -> highlighted gold text
 * - `text` -> highlighted cyan/blue value
 */
function rich(str) {
  return esc(str)
    .replace(/\*\*([^*]+)\*\*/g, '<span class="hl-gold">$1</span>')
    .replace(/`([^`]+)`/g, '<span class="hl-num">$1</span>')
    .replace(/\n/g, "<br>");
}

/**
 * Skill inline markup:
 * - `text`   -> attribute accent number (.sk-num)
 * - **text** -> attribute accent highlight (.sk-hl)
 * - ==text== -> emerald green highlight (.sk-hl-g)
 * - ~~text~~ -> sky blue highlight (.sk-hl-b)
 */
function skillRich(str) {
  return esc(str)
    .replace(/`([^`]+)`/g, '<span class="sk-num">$1</span>')
    .replace(/\*\*([^*]+)\*\*/g, '<span class="sk-hl">$1</span>')
    .replace(/==([^=]+)==/g, '<span class="sk-hl-g">$1</span>')
    .replace(/~~([^~]+)~~/g, '<span class="sk-hl-b">$1</span>')
    .replace(/\n/g, "<br>");
}

const SKILL_THEMES = {
  str: {
    cardBg: "linear-gradient(180deg, #211417 0%, #160f12 45%, #120d10 100%)",
    border: "rgba(206, 92, 84, 0.42)",
    topBar: "linear-gradient(90deg, #c94e47 0%, #e07a68 50%, #a43b36 100%)",
    headBg: "linear-gradient(180deg, rgba(185, 65, 58, 0.15) 0%, rgba(185, 65, 58, 0.02) 100%)",
    headSmallBg: "linear-gradient(90deg, rgba(201, 78, 71, 0.16) 0%, rgba(164, 59, 54, 0.05) 60%, transparent 100%)",
    iconBorder: "rgba(224, 122, 104, 0.52)",
    iconGlow: "rgba(224, 122, 104, 0.18)",
    titleColor: "#f6b8a6",
    subColor: "#d59d93",
    tagsColor: "#b89d9a",
    enColor: "#9c7a72",
    descBorder: "linear-gradient(180deg, #c94e47, #e07a68)",
    numColor: "#f5a496",
  },
  dex: {
    cardBg: "linear-gradient(180deg, #102119 0%, #0c1612 50%, #09110e 100%)",
    border: "rgba(74, 222, 128, 0.36)",
    topBar: "linear-gradient(90deg, #22c55e 0%, #4ade80 50%, #15803d 100%)",
    headBg: "linear-gradient(180deg, rgba(34, 197, 94, 0.14) 0%, rgba(34, 197, 94, 0.02) 100%)",
    headSmallBg: "linear-gradient(90deg, rgba(52, 211, 153, 0.15) 0%, rgba(34, 197, 94, 0.05) 60%, transparent 100%)",
    iconBorder: "rgba(74, 222, 128, 0.52)",
    iconGlow: "rgba(74, 222, 128, 0.18)",
    titleColor: "#a7f3d0",
    subColor: "#6ee7b7",
    tagsColor: "#93b8a6",
    enColor: "#759c8a",
    descBorder: "linear-gradient(180deg, #22c55e, #4ade80)",
    numColor: "#6ee7b7",
  },
  int: {
    cardBg: "linear-gradient(180deg, #111b29 0%, #0d141f 50%, #0a0f18 100%)",
    border: "rgba(96, 165, 250, 0.38)",
    topBar: "linear-gradient(90deg, #3b82f6 0%, #60a5fa 50%, #2563eb 100%)",
    headBg: "linear-gradient(180deg, rgba(59, 130, 246, 0.15) 0%, rgba(59, 130, 246, 0.02) 100%)",
    headSmallBg: "linear-gradient(90deg, rgba(59, 130, 246, 0.16) 0%, rgba(56, 189, 248, 0.06) 60%, transparent 100%)",
    iconBorder: "rgba(96, 165, 250, 0.55)",
    iconGlow: "rgba(96, 165, 250, 0.2)",
    titleColor: "#bae6fd",
    subColor: "#7dd3fc",
    tagsColor: "#94abc4",
    enColor: "#7793b0",
    descBorder: "linear-gradient(180deg, #3b82f6, #38bdf8)",
    numColor: "#7dd3fc",
  },
  "dex-int": {
    cardBg: "linear-gradient(180deg, #102026 0%, #0c151c 55%, #0a1117 100%)",
    border: "rgba(56, 189, 248, 0.36)",
    topBar: "linear-gradient(90deg, #34d399 0%, #2dd4bf 48%, #38bdf8 100%)",
    headBg: "linear-gradient(180deg, rgba(45, 212, 191, 0.14) 0%, rgba(56, 189, 248, 0.02) 100%)",
    headSmallBg: "linear-gradient(90deg, rgba(52, 211, 153, 0.13) 0%, rgba(56, 189, 248, 0.09) 60%, transparent 100%)",
    iconBorder: "rgba(45, 212, 191, 0.55)",
    iconGlow: "rgba(45, 212, 191, 0.18)",
    titleColor: "#99f6e4",
    titleGradient: "linear-gradient(90deg, #a7f3d0 0%, #99f6e4 52%, #bae6fd 100%)",
    subColor: "#67d4c0",
    tagsColor: "#8ab7c4",
    enColor: "#8ab7c4",
    descBorder: "linear-gradient(180deg, #34d399, #38bdf8)",
    numColor: "#7dd3fc",
  },
  "str-int": {
    cardBg: "linear-gradient(180deg, #1d1524 0%, #14101a 50%, #0f0d15 100%)",
    border: "rgba(176, 118, 224, 0.4)",
    topBar: "linear-gradient(90deg, #d95d56 0%, #a875e8 52%, #4f94f0 100%)",
    headBg: "linear-gradient(180deg, rgba(168, 117, 232, 0.14) 0%, rgba(79, 148, 240, 0.02) 100%)",
    headSmallBg: "linear-gradient(90deg, rgba(217, 93, 86, 0.13) 0%, rgba(79, 148, 240, 0.09) 60%, transparent 100%)",
    iconBorder: "rgba(176, 118, 224, 0.52)",
    iconGlow: "rgba(176, 118, 224, 0.18)",
    titleColor: "#e6c8f5",
    titleGradient: "linear-gradient(90deg, #f6b8a6 0%, #dfc0fa 52%, #bae6fd 100%)",
    subColor: "#cfa8e8",
    tagsColor: "#a898b8",
    enColor: "#9282a6",
    descBorder: "linear-gradient(180deg, #d95d56, #60a5fa)",
    numColor: "#d8b4fe",
  },
  "str-dex": {
    cardBg: "linear-gradient(180deg, #1e1a14 0%, #14130f 50%, #100f0c 100%)",
    border: "rgba(186, 168, 92, 0.4)",
    topBar: "linear-gradient(90deg, #d95d56 0%, #d4a84f 50%, #4ade80 100%)",
    headBg: "linear-gradient(180deg, rgba(212, 168, 79, 0.14) 0%, rgba(74, 222, 128, 0.02) 100%)",
    headSmallBg: "linear-gradient(90deg, rgba(217, 93, 86, 0.13) 0%, rgba(74, 222, 128, 0.08) 60%, transparent 100%)",
    iconBorder: "rgba(212, 168, 79, 0.52)",
    iconGlow: "rgba(212, 168, 79, 0.18)",
    titleColor: "#f0d89c",
    titleGradient: "linear-gradient(90deg, #f6b8a6 0%, #f0d89c 50%, #a7f3d0 100%)",
    subColor: "#d4c082",
    tagsColor: "#b3a88e",
    enColor: "#998f78",
    descBorder: "linear-gradient(180deg, #d95d56, #4ade80)",
    numColor: "#f0c97a",
  },
  spirit: {
    cardBg: "linear-gradient(180deg, #211b11 0%, #15120d 50%, #100e0a 100%)",
    border: "rgba(214, 178, 108, 0.42)",
    topBar: "linear-gradient(90deg, #c9973e 0%, #f2cc7b 50%, #9e7328 100%)",
    headBg: "linear-gradient(180deg, rgba(214, 178, 108, 0.14) 0%, rgba(214, 178, 108, 0.02) 100%)",
    headSmallBg: "linear-gradient(90deg, rgba(214, 178, 108, 0.15) 0%, rgba(214, 178, 108, 0.04) 60%, transparent 100%)",
    iconBorder: "rgba(240, 201, 122, 0.52)",
    iconGlow: "rgba(240, 201, 122, 0.18)",
    titleColor: "#f6dfa0",
    subColor: "#d9bd7c",
    tagsColor: "#b5a688",
    enColor: "#998a6d",
    descBorder: "linear-gradient(180deg, #d4a24c, #f2cc7b)",
    numColor: "#f0c97a",
  },
  meta: {
    cardBg: "linear-gradient(180deg, #1d1426 0%, #140f1b 50%, #0f0c14 100%)",
    border: "rgba(182, 124, 245, 0.4)",
    topBar: "linear-gradient(90deg, #9333ea 0%, #c084fc 50%, #7e22ce 100%)",
    headBg: "linear-gradient(180deg, rgba(168, 85, 247, 0.15) 0%, rgba(168, 85, 247, 0.02) 100%)",
    headSmallBg: "linear-gradient(90deg, rgba(168, 85, 247, 0.15) 0%, rgba(192, 132, 252, 0.05) 60%, transparent 100%)",
    iconBorder: "rgba(192, 132, 252, 0.55)",
    iconGlow: "rgba(192, 132, 252, 0.2)",
    titleColor: "#e4c6ff",
    subColor: "#c89cf5",
    tagsColor: "#ab94bf",
    enColor: "#9079a6",
    descBorder: "linear-gradient(180deg, #a855f7, #c084fc)",
    numColor: "#d8b4fe",
  },
};

function resolveSkillTheme(attr) {
  const raw = String(attr || "str").trim().toLowerCase().replace(/[\s/_+]+/g, "-");
  const aliases = {
    red: "str",
    green: "dex",
    blue: "int",
    gold: "spirit",
    purple: "meta",
    "int-dex": "dex-int",
    "int-str": "str-int",
    "dex-str": "str-dex",
    "green-blue": "dex-int",
    "red-blue": "str-int",
    "red-green": "str-dex",
  };
  const key = aliases[raw] || raw;
  return SKILL_THEMES[key] || SKILL_THEMES.str;
}

function skillThemeStyle(theme, width) {
  const vars = [
    `--sk-card-bg:${theme.cardBg}`,
    `--sk-border:${theme.border}`,
    `--sk-top-bar:${theme.topBar}`,
    `--sk-head-bg:${theme.headBg}`,
    `--sk-head-small-bg:${theme.headSmallBg}`,
    `--sk-icon-border:${theme.iconBorder}`,
    `--sk-icon-glow:${theme.iconGlow}`,
    `--sk-title-color:${theme.titleColor}`,
    `--sk-sub-color:${theme.subColor}`,
    `--sk-tags-color:${theme.tagsColor}`,
    `--sk-en-color:${theme.enColor}`,
    `--sk-desc-border:${theme.descBorder}`,
    `--sk-num-color:${theme.numColor}`,
  ];
  if (width) vars.push(`--card-width:${Number(width)}px`);
  return `style="${vars.join(";")}"`;
}

const ABYSS_DECORATOR_REL = "icons/poe2/affix/mod-decorator-abyss.webp";
const MAIN_SOCKET_REL = "icons/poe2/ui/sockets/ggg_item_popup2_socket.png";
const SUPPORT_RING_REL = "icons/poe1/ui/rings/db1_AtlasScreen_PassiveSkillScreenPassiveFrameNormal.webp";
const SKILL_BAR_BG_REL = "icons/poe2/ui/backgrounds/ggg_official_slate_bar_tile.png";
const LOWER_STONE_BG_REL = "icons/poe2/ui/backgrounds/ggg_official_stone_panel_tile.png";
const GOTHIC_RAIL_BG_REL = "icons/poe2/ui/backgrounds/ggg_official_gothic_rail_tile.png";
const WSET1_ON_REL = "icons/poe2/ui/armoury/ggg_armoury_inventory_weapon-swap-1-active.png";
const WSET1_OFF_REL = "icons/poe2/ui/armoury/ggg_armoury_inventory_weapon-swap-1.png";
const WSET2_ON_REL = "icons/poe2/ui/armoury/ggg_armoury_inventory_weapon-swap-2-active.png";
const WSET2_OFF_REL = "icons/poe2/ui/armoury/ggg_armoury_inventory_weapon-swap-2.png";

// High-contrast seamless weathered dark slate/wood bar texture (matching PoE2 in-game skill row header)
const SLATE_BAR_TEXTURE_URI =
  "data:image/svg+xml," +
  encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="600" height="58" viewBox="0 0 600 58">
      <defs>
        <filter id="grain" x="0" y="0" width="100%" height="100%">
          <feTurbulence type="fractalNoise" baseFrequency="0.58 0.08" numOctaves="4" seed="11" result="n"/>
          <feColorMatrix type="saturate" values="0" in="n" result="g"/>
          <feComponentTransfer in="g">
            <feFuncR type="linear" slope="1.45" intercept="-0.2"/>
            <feFuncG type="linear" slope="1.4" intercept="-0.2"/>
            <feFuncB type="linear" slope="1.32" intercept="-0.2"/>
          </feComponentTransfer>
        </filter>
        <radialGradient id="w1" cx="18%" cy="45%" r="32%">
          <stop offset="0%" stop-color="#141210" stop-opacity="0.34"/>
          <stop offset="100%" stop-color="#141210" stop-opacity="0"/>
        </radialGradient>
        <radialGradient id="w2" cx="56%" cy="52%" r="36%">
          <stop offset="0%" stop-color="#5a5248" stop-opacity="0.22"/>
          <stop offset="100%" stop-color="#5a5248" stop-opacity="0"/>
        </radialGradient>
        <radialGradient id="w3" cx="86%" cy="42%" r="30%">
          <stop offset="0%" stop-color="#100e0c" stop-opacity="0.36"/>
          <stop offset="100%" stop-color="#100e0c" stop-opacity="0"/>
        </radialGradient>
      </defs>
      <rect width="600" height="58" fill="#37322d"/>
      <rect width="600" height="58" filter="url(#grain)" opacity="0.44"/>
      <rect width="600" height="58" fill="url(#w1)"/>
      <rect width="600" height="58" fill="url(#w2)"/>
      <rect width="600" height="58" fill="url(#w3)"/>
      <!-- Crisp vertical carved cracks & board seams -->
      <g stroke="#0c0a08" stroke-opacity="0.68" stroke-width="1.15" fill="none">
        <path d="M24 0 L23 15 L24 20"/>
        <path d="M74 39 L75 58"/>
        <path d="M132 0 L131 18 L133 25"/>
        <path d="M196 36 L195 58"/>
        <path d="M262 0 L263 14"/>
        <path d="M324 38 L323 58"/>
        <path d="M388 0 L387 20 L389 27"/>
        <path d="M452 34 L451 58"/>
        <path d="M518 0 L517 16"/>
        <path d="M566 37 L565 58"/>
      </g>
      <g stroke="#8c8172" stroke-opacity="0.24" stroke-width="0.85" fill="none">
        <path d="M25.2 0 L24.2 15"/>
        <path d="M133.2 0 L132.2 18"/>
        <path d="M197.2 36 L196.2 58"/>
        <path d="M389.2 0 L388.2 20"/>
        <path d="M519.2 0 L518.2 16"/>
      </g>
      <!-- Subtle chipped edge notches -->
      <path d="M52 0 L55 3.5 L58 0 M218 0 L221 3 L224 0 M416 0 L420 4 L423 0 M548 0 L551 3 L554 0" fill="#0d0b09" opacity="0.72"/>
      <path d="M108 58 L111 54 L115 58 M296 58 L300 54.5 L303 58 M486 58 L489 53.5 L493 58" fill="#0d0b09" opacity="0.72"/>
    </svg>`
  );

// Rough dark stone backing texture for lower rail corners
const LOWER_STONE_TEXTURE_URI =
  "data:image/svg+xml," +
  encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="180" height="90" viewBox="0 0 180 90">
      <filter id="st">
        <feTurbulence type="fractalNoise" baseFrequency="0.18 0.24" numOctaves="4" seed="23"/>
        <feColorMatrix type="saturate" values="0"/>
      </filter>
      <rect width="180" height="90" fill="#1b1916"/>
      <rect width="180" height="90" filter="url(#st)" opacity="0.32"/>
    </svg>`
  );

// Crisp continuous gothic interlacing arch ironwork track (matching PoE2 in-game socket rail)
const GOTHIC_TRACK_SVG_URI =
  "data:image/svg+xml," +
  encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" width="84" height="64" viewBox="0 0 84 64">
      <defs>
        <linearGradient id="rib" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#655c4e"/>
          <stop offset="32%" stop-color="#3c352c"/>
          <stop offset="52%" stop-color="#27221c"/>
          <stop offset="76%" stop-color="#484035"/>
          <stop offset="100%" stop-color="#5d5345"/>
        </linearGradient>
      </defs>
      <!-- Subtle diamond lattice shadow inside rail -->
      <path d="M0 32 L42 0 L84 32 L42 64 Z" fill="#171410" opacity="0.55"/>
      <!-- Deep dark outer cast shadow of sculpted ribs -->
      <path d="M-21 64 Q21 2 63 64" fill="none" stroke="#050403" stroke-width="11"/>
      <path d="M21 64 Q63 2 105 64" fill="none" stroke="#050403" stroke-width="11"/>
      <path d="M-21 0 Q21 62 63 0" fill="none" stroke="#050403" stroke-width="11"/>
      <path d="M21 0 Q63 62 105 0" fill="none" stroke="#050403" stroke-width="11"/>
      <!-- Sculpted ironwork arch ribs -->
      <path d="M-21 64 Q21 2 63 64" fill="none" stroke="url(#rib)" stroke-width="5.2"/>
      <path d="M21 64 Q63 2 105 64" fill="none" stroke="url(#rib)" stroke-width="5.2"/>
      <path d="M-21 0 Q21 62 63 0" fill="none" stroke="url(#rib)" stroke-width="5.2"/>
      <path d="M21 0 Q63 62 105 0" fill="none" stroke="url(#rib)" stroke-width="5.2"/>
      <!-- Crisp metallic bevel highlight along arch center -->
      <path d="M-21 64 Q21 2 63 64" fill="none" stroke="#8a7e6b" stroke-opacity="0.46" stroke-width="1.2"/>
      <path d="M21 64 Q63 2 105 64" fill="none" stroke="#8a7e6b" stroke-opacity="0.46" stroke-width="1.2"/>
      <path d="M-21 0 Q21 62 63 0" fill="none" stroke="#8a7e6b" stroke-opacity="0.46" stroke-width="1.2"/>
      <path d="M21 0 Q63 62 105 0" fill="none" stroke="#8a7e6b" stroke-opacity="0.46" stroke-width="1.2"/>
    </svg>`
  );

// 1:1 PoE2 Main Skill Socket Ring: wide beveled silver/gold outer ring + signature 4-corner gold astroid frame
function buildMainRingSvg(isSpirit = false) {
  const id = isSpirit ? "ms" : "mn";
  const c0 = isSpirit ? "#f4dc9e" : "#ebe6dc";
  const c1 = isSpirit ? "#ba9450" : "#9c968d";
  const c2 = isSpirit ? "#58421f" : "#44403b";
  const c3 = isSpirit ? "#cfab64" : "#b8b2a8";
  return `<svg class="skk-main-ring-svg" viewBox="0 0 80 80" aria-hidden="true">
    <defs>
      <linearGradient id="${id}Outer" x1="0.2" y1="0" x2="0.8" y2="1">
        <stop offset="0%" stop-color="${c0}"/>
        <stop offset="32%" stop-color="${c1}"/>
        <stop offset="68%" stop-color="${c2}"/>
        <stop offset="100%" stop-color="${c3}"/>
      </linearGradient>
      <radialGradient id="${id}Rim" cx="50%" cy="30%" r="65%">
        <stop offset="72%" stop-color="#ffffff" stop-opacity="0.26"/>
        <stop offset="88%" stop-color="#000000" stop-opacity="0.32"/>
        <stop offset="100%" stop-color="#000000" stop-opacity="0.72"/>
      </radialGradient>
      <linearGradient id="${id}Gold" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0%" stop-color="#fae6a4"/>
        <stop offset="28%" stop-color="#c9a24c"/>
        <stop offset="56%" stop-color="#7c5e24"/>
        <stop offset="82%" stop-color="#ecd184"/>
        <stop offset="100%" stop-color="#9e7a34"/>
      </linearGradient>
    </defs>
    <!-- Outer recessed dark bevel -->
    <circle cx="40" cy="40" r="38" fill="none" stroke="#080706" stroke-width="3.2"/>
    <!-- Wide sculpted outer metallic dome ring -->
    <circle cx="40" cy="40" r="33.2" fill="none" stroke="url(#${id}Outer)" stroke-width="7.2"/>
    <circle cx="40" cy="40" r="33.2" fill="none" stroke="url(#${id}Rim)" stroke-width="7.2"/>
    <!-- Inner dark groove separating outer ring & 4-corner gold frame -->
    <circle cx="40" cy="40" r="29.4" fill="none" stroke="#12100d" stroke-width="1.8"/>
    <!-- Signature 4-corner pointed gold frame (45-deg corners pointing NW, NE, SE, SW) -->
    <path d="M16.5 16.5 Q40 8.8 63.5 16.5 Q71.2 40 63.5 63.5 Q40 71.2 16.5 63.5 Q8.8 40 16.5 16.5 Z"
          fill="none" stroke="#181209" stroke-width="4.8" stroke-linejoin="miter"/>
    <path d="M16.5 16.5 Q40 8.8 63.5 16.5 Q71.2 40 63.5 63.5 Q40 71.2 16.5 63.5 Q8.8 40 16.5 16.5 Z"
          fill="none" stroke="url(#${id}Gold)" stroke-width="2.7" stroke-linejoin="miter"/>
    <path d="M16.5 16.5 Q40 8.8 63.5 16.5 Q71.2 40 63.5 63.5 Q40 71.2 16.5 63.5 Q8.8 40 16.5 16.5 Z"
          fill="none" stroke="#fff2c2" stroke-opacity="0.45" stroke-width="0.7" stroke-linejoin="miter"/>
  </svg>`;
}

// 1:1 PoE2 Support Gem Socket Ring: smooth wide beveled silver dome ring + crisp thin inner gold bezel
const SUPPORT_RING_SVG = `<svg class="skk-sup-ring-svg" viewBox="0 0 64 64" aria-hidden="true">
  <defs>
    <linearGradient id="supSilver" x1="0.25" y1="0" x2="0.75" y2="1">
      <stop offset="0%" stop-color="#f2ede4"/>
      <stop offset="28%" stop-color="#bbb5aa"/>
      <stop offset="62%" stop-color="#5d5850"/>
      <stop offset="88%" stop-color="#9c968c"/>
      <stop offset="100%" stop-color="#4a453f"/>
    </linearGradient>
    <radialGradient id="supDome" cx="50%" cy="28%" r="68%">
      <stop offset="64%" stop-color="#ffffff" stop-opacity="0.24"/>
      <stop offset="86%" stop-color="#000000" stop-opacity="0.34"/>
      <stop offset="100%" stop-color="#000000" stop-opacity="0.75"/>
    </radialGradient>
    <linearGradient id="supGoldBezel" x1="0.15" y1="0" x2="0.85" y2="1">
      <stop offset="0%" stop-color="#fce9a8"/>
      <stop offset="35%" stop-color="#c9a24c"/>
      <stop offset="70%" stop-color="#7c5e25"/>
      <stop offset="100%" stop-color="#e5c879"/>
    </linearGradient>
  </defs>
  <!-- Dark outer recessed pit rim -->
  <circle cx="32" cy="32" r="30.2" fill="none" stroke="#070605" stroke-width="2.8"/>
  <!-- Wide smooth beveled silver metallic ring (matching close-up #2) -->
  <circle cx="32" cy="32" r="25.6" fill="none" stroke="url(#supSilver)" stroke-width="6.4"/>
  <circle cx="32" cy="32" r="25.6" fill="none" stroke="url(#supDome)" stroke-width="6.4"/>
  <!-- Fine dark shadow groove -->
  <circle cx="32" cy="32" r="22.4" fill="none" stroke="#14110d" stroke-width="1.3"/>
  <!-- Crisp thin inner gold bezel hugging the support gem -->
  <circle cx="32" cy="32" r="21.0" fill="none" stroke="url(#supGoldBezel)" stroke-width="2.0"/>
  <circle cx="32" cy="32" r="19.8" fill="none" stroke="#070605" stroke-width="1.0"/>
</svg>`;

function getAbyssCss(ctx) {
  const uri = resolveIcon(ABYSS_DECORATOR_REL, { game: "poe2", baseDir: ctx.baseDir });
  if (!uri) {
    return `
      .affix-row.is-desecrated::after {
        border: 1px solid rgba(131, 155, 72, 0.75);
        background: linear-gradient(90deg, rgba(64, 96, 36, 0.32), rgba(32, 48, 20, 0.16) 55%, rgba(64, 96, 36, 0.28));
      }
      .affix-row.is-crafted::after {
        border: 1px solid rgba(110, 168, 220, 0.75);
        background: linear-gradient(90deg, rgba(46, 98, 152, 0.32), rgba(22, 46, 74, 0.16) 55%, rgba(46, 98, 152, 0.28));
      }`;
  }
  return `
    .affix-row.is-desecrated::after,
    .affix-row.is-crafted::after {
      border: 1px solid transparent;
      border-image-source: url("${uri}");
      border-image-slice: 10 140 10 140 fill;
      border-image-width: auto 140px;
    }
    .affix-row.is-crafted::after {
      filter: hue-rotate(138deg) saturate(1.45) brightness(1.18);
    }`;
}

const COMMON_CSS = `
  :root {
    --bg-stage: #0b0c10;
    --bg-card: #14151b;
    --bg-panel: #1b1e28;
    --border-subtle: #2e3345;
    --text-main: #efeae0;
    --text-muted: #9aa0b0;
    --gold: #f0c97a;
    --mod-blue: #8888ff;
    --granted-color: #9aa7ff;
    --mod-crafted: #eaf4ff;
    --mod-desecrated: #d8e4a8;
    --mod-implicit: #9aa7ff;
    --str: #e06c65;
    --dex: #6bc97d;
    --int: #69a7f5;
    --spirit: #f0c97a;
    --meta: #c58af9;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    background: transparent;
    color: var(--text-main);
    font-family: "Microsoft JhengHei UI", "Microsoft YaHei UI", "Microsoft YaHei", "PingFang TC", "Noto Sans TC", sans-serif;
    -webkit-font-smoothing: antialiased;
    text-rendering: geometricPrecision;
  }
  body { display: inline-block; padding: 0; }
  #card-root {
    position: relative;
    display: inline-block;
    background: var(--bg-stage);
    padding: 14px;
    border-radius: 10px;
    overflow: hidden;
  }
  body.is-transparent #card-root {
    background: transparent;
    padding: 6px;
  }
  #card-root::after {
    content: "";
    position: absolute;
    inset: 0;
    pointer-events: none;
    opacity: 0.03;
    background-image: radial-gradient(#ffffff 0.7px, transparent 0.7px);
    background-size: 6px 6px;
  }
  body.is-transparent #card-root::after { display: none; }
  .hl-gold { color: var(--gold); font-weight: 700; }
  .hl-num { color: #8fd3ff; font-weight: 700; }

  /* ---------- SHARED AFFIX ROW STYLES (Normal vs Crafted vs Desecrated) ---------- */
  .affix-row {
    position: relative;
    isolation: isolate;
    display: flex;
    align-items: flex-start;
    gap: 8px;
    padding: 4px 8px;
    border-radius: 3px;
    font-size: 14px;
    line-height: 1.38;
    color: var(--mod-blue);
    font-variant-numeric: tabular-nums;
  }
  .affix-row.is-placeholder {
    color: #7d7a73;
    font-size: 13px;
  }
  .affix-row .tier-slot {
    width: 32px;
    flex: 0 0 32px;
    display: flex;
    align-items: center;
    justify-content: center;
    margin-top: 1px;
  }
  .tier-badge {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 28px;
    height: 18px;
    padding: 0 4px;
    border-radius: 3px;
    font-size: 10.5px;
    font-weight: 800;
    letter-spacing: 0.2px;
    line-height: 1;
    border: 1px solid rgba(214, 178, 108, 0.56);
    color: #f0ce86;
    background: rgba(214, 178, 108, 0.1);
  }
  .tier-badge.is-prefix {
    color: #ec7676;
    border-color: rgba(236, 118, 118, 0.58);
    background: rgba(236, 118, 118, 0.12);
  }
  .tier-badge.is-suffix {
    color: #7aaff1;
    border-color: rgba(122, 175, 241, 0.58);
    background: rgba(122, 175, 241, 0.12);
  }
  .affix-row .affix-text {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }
  .affix-row .affix-line {
    display: block;
    word-break: keep-all;
  }
  .affix-kind-pill {
    flex: 0 0 auto;
    font-size: 10px;
    font-weight: 800;
    line-height: 1;
    padding: 3px 5px;
    border-radius: 3px;
    margin-top: 1px;
    letter-spacing: 0.5px;
  }

  /* CRAFTED: ice-blue counterpart to desecrated (same border-image frame, hue-shifted to soft ice blue, zero layout shift) */
  .affix-row.is-crafted {
    color: #c8e5ff;
    border-radius: 2px;
  }
  .affix-row.is-crafted::after {
    content: "";
    position: absolute;
    inset: 0;
    z-index: -1;
    pointer-events: none;
  }
  .affix-row.is-crafted .tier-badge.is-prefix {
    border-color: rgba(236, 118, 118, 0.72);
    color: #f28888;
    background: rgba(42, 22, 28, 0.82);
  }
  .affix-row.is-crafted .tier-badge.is-suffix {
    border-color: rgba(122, 175, 241, 0.78);
    color: #8cc0ff;
    background: rgba(18, 34, 54, 0.85);
  }
  .affix-kind-pill.pill-crafted {
    color: #d2ecff;
    background: rgba(28, 56, 86, 0.76);
    border: 1px solid #6ea8dc;
  }

  /* DESECRATED: official PoE2 abyssal border-image frame in ::after (zero layout shift) */
  .affix-row.is-desecrated {
    color: var(--mod-desecrated);
    border-radius: 2px;
  }
  .affix-row.is-desecrated::after {
    content: "";
    position: absolute;
    inset: 0;
    z-index: -1;
    pointer-events: none;
  }
  .affix-row.is-desecrated .tier-badge.is-prefix {
    border-color: rgba(236, 118, 118, 0.72);
    color: #f28888;
    background: rgba(42, 22, 24, 0.82);
  }
  .affix-row.is-desecrated .tier-badge.is-suffix {
    border-color: rgba(122, 175, 241, 0.74);
    color: #8cc0ff;
    background: rgba(20, 34, 48, 0.82);
  }
  .affix-kind-pill.pill-desecrated {
    color: #d4ec96;
    background: rgba(52, 74, 28, 0.72);
    border: 1px solid #839b48;
  }

  /* ---------- GEAR-SMALL TEMPLATE (Ultra-Compact Reference Style) ---------- */
  #card-root:has(.gs-card) {
    padding: 0;
    border-radius: 4px;
    background: transparent;
  }
  #card-root:has(.gs-card)::after { display: none; }
  .gs-card {
    width: var(--card-width, 460px);
    background: #100f0d;
    border: 1px solid var(--rarity-border, rgba(176, 144, 82, 0.48));
    border-radius: 4px;
    overflow: hidden;
  }
  .gs-card.rarity-unique { --rarity-border: rgba(196, 114, 52, 0.58); --rarity-title: #f29d52; --rarity-head: linear-gradient(90deg, #271810, #16120e); }
  .gs-card.rarity-rare   { --rarity-border: rgba(176, 144, 82, 0.48); --rarity-title: #f3c86a; --rarity-head: linear-gradient(90deg, #221c11, #17140e); }
  .gs-card.rarity-magic  { --rarity-border: rgba(100, 134, 212, 0.55); --rarity-title: #9ec0ff; --rarity-head: linear-gradient(90deg, #182036, #12151f); }
  .gs-card.rarity-normal { --rarity-border: rgba(145, 150, 165, 0.45); --rarity-title: #f0f0f5; --rarity-head: linear-gradient(90deg, #212227, #141519); }

  .gs-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    padding: 4px 8px;
    background: var(--rarity-head);
    border-bottom: 1px solid rgba(176, 144, 82, 0.24);
  }
  .gs-top-left {
    display: flex;
    align-items: center;
    gap: 5px;
    min-width: 0;
  }
  .gs-slot-tag {
    font-size: 9.5px;
    font-weight: 700;
    padding: 0 4px;
    line-height: 15px;
    border-radius: 2px;
    border: 1px solid rgba(255, 255, 255, 0.2);
    background: rgba(0, 0, 0, 0.4);
    color: #d6d0c4;
    white-space: nowrap;
  }
  .gs-title {
    font-size: 12.5px;
    font-weight: 800;
    color: var(--rarity-title);
    letter-spacing: 0.2px;
    white-space: nowrap;
  }
  .gs-ilvl-pill {
    font-size: 9.5px;
    color: #a9a295;
    padding: 0 5px;
    line-height: 15px;
    border-radius: 2px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: rgba(0, 0, 0, 0.36);
    white-space: nowrap;
    font-variant-numeric: tabular-nums;
  }
  .gs-ilvl-pill strong {
    color: #efeae0;
    font-weight: 700;
    margin-left: 3px;
  }
  .gs-body {
    display: grid;
    grid-template-columns: 74px 1fr;
  }
  .gs-art {
    background: radial-gradient(circle at 50% 48%, #211c14 0%, #0d0c0a 80%);
    border-right: 1px solid rgba(255, 255, 255, 0.08);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 4px;
    padding: 5px 4px;
  }
  .gs-art img {
    max-width: 60px;
    max-height: 108px;
    object-fit: contain;
    filter: drop-shadow(0 5px 8px rgba(0, 0, 0, 0.85));
  }
  .gs-flag-badge {
    font-size: 9.5px;
    font-weight: 700;
    padding: 0 5px;
    line-height: 15px;
    border-radius: 2px;
    border: 1px solid rgba(214, 178, 108, 0.52);
    color: #ebd08c;
    background: rgba(214, 178, 108, 0.1);
  }
  .gs-flag-badge.is-corrupted {
    border-color: rgba(214, 84, 84, 0.6);
    color: #f08a8a;
    background: rgba(168, 42, 42, 0.18);
  }
  .gs-info {
    padding: 4px 7px 5px;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .gs-meta-line {
    display: flex;
    flex-wrap: wrap;
    gap: 1px 8px;
    font-size: 10px;
    color: #9e998e;
    line-height: 1.3;
    font-variant-numeric: tabular-nums;
  }
  .gs-meta-line strong { color: #e8e2d5; font-weight: 700; margin-left: 2px; }
  .gs-runes {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 1px 0;
  }
  .gs-rune-item { display: flex; flex-direction: column; gap: 0; }
  .gs-rune-head {
    display: flex;
    align-items: center;
    gap: 4px;
    font-size: 10.5px;
    font-weight: 700;
    color: #e6e0d4;
    line-height: 1.32;
  }
  .gs-rune-badge {
    font-size: 8.5px;
    font-weight: 700;
    padding: 0 3px;
    line-height: 13px;
    border-radius: 2px;
    border: 1px solid rgba(145, 168, 210, 0.45);
    color: #bdd2f8;
    background: rgba(100, 130, 190, 0.14);
  }
  .gs-rune-icon {
    width: 14px;
    height: 14px;
    object-fit: contain;
    flex: 0 0 14px;
  }
  .gs-rune-effect {
    margin-left: 7px;
    padding-left: 6px;
    border-left: 1px solid rgba(160, 175, 200, 0.36);
    font-size: 10px;
    color: #aeb8cc;
    line-height: 1.28;
  }
  .gs-rune-effect::before {
    content: "· ";
    color: #8c96ab;
  }
  .gs-granted {
    font-size: 10.5px;
    color: var(--granted-color);
    line-height: 1.32;
    padding: 1px 0;
  }
  .gs-affix-wrap {
    display: flex;
    flex-direction: column;
    gap: 1px;
    padding-top: 2px;
    border-top: 1px solid rgba(176, 144, 82, 0.22);
  }
  .gs-group {
    display: flex;
    flex-direction: column;
    gap: 1px;
  }
  .gs-split {
    height: 1px;
    margin: 2px 1px;
    background: linear-gradient(90deg, rgba(214, 178, 108, 0.16), rgba(214, 178, 108, 0.56), rgba(214, 178, 108, 0.16));
  }
  .gs-card .affix-row {
    font-size: 10.5px;
    line-height: 1.32;
    padding: 1.5px 4px;
    gap: 5px;
  }
  .gs-card .affix-row .tier-slot {
    width: 22px;
    flex: 0 0 22px;
    margin-top: 0;
  }
  .gs-card .tier-badge {
    min-width: 20px;
    height: 13px;
    font-size: 8.5px;
    padding: 0 2px;
    border-radius: 2px;
  }
  .gs-card .affix-kind-pill {
    font-size: 8.5px;
    padding: 1px 4px;
    margin-top: 0;
    border-radius: 2px;
  }

  /* ---------- GEAR-LARGE TEMPLATE (Crisp Deep-Warm Black + Left Tier + Compact Rune Block) ---------- */
  #card-root:has(.gl-card) {
    padding: 8px;
    border-radius: 6px;
    background: #0a0908;
  }
  #card-root:has(.gl-card)::after { display: none; }
  .gl-card {
    width: var(--card-width, 636px);
    display: grid;
    grid-template-columns: 154px 1fr;
    border: 1px solid var(--rarity-border, rgba(176, 144, 82, 0.52));
    background: #100f0d;
    overflow: hidden;
    box-shadow: 0 12px 30px rgba(0, 0, 0, 0.8);
  }
  .gl-card.rarity-unique {
    --rarity-border: rgba(196, 114, 52, 0.62);
    --rarity-title: #f29d52;
    --rarity-sub: #d7aa86;
    --rarity-head: linear-gradient(180deg, #2b1a10 0%, #16110d 100%);
    --rarity-art-bg: radial-gradient(circle at 50% 48%, #2a1c12 0%, #0d0c0a 80%);
  }
  .gl-card.rarity-rare {
    --rarity-border: rgba(176, 144, 82, 0.52);
    --rarity-title: #f3c86a;
    --rarity-sub: #c9b994;
    --rarity-head: linear-gradient(180deg, #251e12 0%, #15120d 100%);
    --rarity-art-bg: radial-gradient(circle at 50% 48%, #211c14 0%, #0d0c0a 80%);
  }
  .gl-card.rarity-magic {
    --rarity-border: rgba(108, 142, 224, 0.55);
    --rarity-title: #a8c4ff;
    --rarity-sub: #b7c8ea;
    --rarity-head: linear-gradient(180deg, #192238 0%, #111520 100%);
    --rarity-art-bg: radial-gradient(circle at 50% 48%, #1a2135 0%, #0d0c0a 80%);
  }
  .gl-card.rarity-normal {
    --rarity-border: rgba(155, 160, 174, 0.46);
    --rarity-title: #f2f2f6;
    --rarity-sub: #c6c8d2;
    --rarity-head: linear-gradient(180deg, #232429 0%, #141519 100%);
    --rarity-art-bg: radial-gradient(circle at 50% 48%, #222328 0%, #0d0c0a 80%);
  }
  .gl-art {
    background: var(--rarity-art-bg);
    border-right: 1px solid rgba(176, 144, 82, 0.24);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 8px;
    padding: 12px 10px;
  }
  .gl-art img {
    max-width: 124px;
    max-height: 204px;
    object-fit: contain;
    filter: drop-shadow(0 10px 18px rgba(0, 0, 0, 0.85));
  }
  .gl-info { display: flex; flex-direction: column; }
  .gl-header {
    padding: 8px 13px 7px;
    background: var(--rarity-head);
    border-bottom: 1px solid rgba(176, 144, 82, 0.34);
  }
  .gl-title {
    font-size: 19.5px;
    font-weight: 800;
    color: var(--rarity-title);
    letter-spacing: 0.5px;
    line-height: 1.15;
  }
  .gl-sub {
    font-size: 12px;
    color: var(--rarity-sub);
    margin-top: 2px;
  }
  .gl-meta {
    padding: 6px 13px;
    display: flex;
    flex-direction: column;
    gap: 2px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    font-size: 12.5px;
    color: #9e998e;
    font-variant-numeric: tabular-nums;
  }
  .gl-meta-row { display: flex; flex-wrap: wrap; gap: 2px 12px; }
  .gl-meta strong { color: #f3efe6; font-weight: 700; margin-left: 4px; }
  .gl-granted { color: var(--granted-color); font-weight: 600; }

  .gl-runes {
    padding: 5px 12px;
    border-bottom: 1px solid rgba(176, 144, 82, 0.22);
    background: transparent;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .gl-granted-row {
    padding: 5px 13px;
    border-bottom: 1px solid rgba(214, 178, 108, 0.24);
    font-size: 13px;
    color: var(--granted-color);
    font-weight: 600;
  }

  .gl-implicit {
    padding: 6px 13px;
    border-bottom: 1px solid rgba(214, 178, 108, 0.24);
    display: flex;
    flex-direction: column;
    gap: 2px;
    font-size: 13.5px;
    color: var(--mod-implicit);
  }
  .gl-implicit-line {
    display: flex;
    align-items: center;
    gap: 7px;
  }
  .gl-implicit-dot {
    width: 5px;
    height: 5px;
    transform: rotate(45deg);
    background: var(--granted-color);
    flex: 0 0 5px;
  }

  .gl-affix-group {
    padding: 5px 9px;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }
  .gl-affix-group + .gl-affix-group {
    border-top: 1px solid rgba(214, 178, 108, 0.36);
  }
  .gl-card .affix-row {
    padding: 2.5px 7px;
    font-size: 13.5px;
    line-height: 1.32;
    gap: 7px;
  }
  .gl-card .affix-row.no-tier {
    padding-left: 2px;
    gap: 0;
  }
  .gs-card .affix-row.no-tier {
    padding-left: 2px;
    gap: 0;
  }

  /* ---------- LEGACY GEAR TEMPLATE ---------- */
  .gear-card {
    width: var(--card-width, 560px);
    border-radius: 10px;
    border: 1.5px solid var(--rarity-border, #7d673d);
    background: linear-gradient(175deg, #1d1a17 0%, #141418 55%, #101116 100%);
    box-shadow: 0 20px 50px rgba(0, 0, 0, 0.65);
    overflow: hidden;
  }
  .gear-card.rarity-unique { --rarity-border: #af6025; --rarity-title: #f29d52; --rarity-head: linear-gradient(100deg, #321d11, #542d14 55%, #2b180e); }
  .gear-card.rarity-rare   { --rarity-border: #8a733e; --rarity-title: #f5df8c; --rarity-head: linear-gradient(100deg, #2b2517, #4a3d1e 55%, #262014); }
  .gear-card.rarity-magic  { --rarity-border: #4d64a6; --rarity-title: #9cb6ff; --rarity-head: linear-gradient(100deg, #1b2238, #28355c 55%, #192036); }
  .gear-card.rarity-normal { --rarity-border: #666a75; --rarity-title: #f0f0f5; --rarity-head: linear-gradient(100deg, #25272e, #373942 55%, #23252b); }
  .gear-header { display: flex; align-items: center; gap: 16px; padding: 16px 20px; background: var(--rarity-head); border-bottom: 1.5px solid var(--rarity-border); }
  .gear-icon-wrap { width: 68px; height: 68px; flex: 0 0 68px; border-radius: 8px; border: 1px solid rgba(255,255,255,0.16); background: radial-gradient(circle, rgba(255,215,140,0.14), rgba(10,11,16,0.88)); display: flex; align-items: center; justify-content: center; padding: 6px; }
  .gear-icon-wrap img { max-width: 100%; max-height: 100%; object-fit: contain; }
  .gear-title-block { flex: 1; min-width: 0; }
  .gear-badge { display: inline-block; font-size: 12px; font-weight: 700; padding: 2px 8px; border-radius: 4px; background: rgba(0,0,0,0.42); border: 1px solid rgba(255,255,255,0.16); color: var(--rarity-title); margin-bottom: 6px; }
  .gear-name { font-size: 24px; font-weight: 800; line-height: 1.22; color: var(--rarity-title); }
  .gear-base { margin-top: 3px; font-size: 14px; color: #cfc9bc; }
  .gear-body { padding: 14px 20px 18px; }
  .gear-meta { display: flex; flex-wrap: wrap; gap: 8px 18px; padding-bottom: 12px; margin-bottom: 12px; border-bottom: 1px solid rgba(255,255,255,0.09); font-size: 14px; color: #b7bcc9; }
  .gear-meta strong { color: #f3f1ec; font-weight: 700; margin-left: 4px; }
  .mod-section { margin-top: 10px; }
  .mod-section:first-child { margin-top: 0; }
  .mod-section-label { font-size: 12px; font-weight: 700; color: #8f96a8; letter-spacing: 0.8px; margin-bottom: 6px; }
  .mod-list { list-style: none; display: flex; flex-direction: column; gap: 5px; }
  .mod-divider { height: 1px; background: linear-gradient(90deg, transparent, rgba(196,165,108,0.45), transparent); margin: 12px 0; }
  .gear-note { margin-top: 14px; padding: 10px 12px; border-radius: 6px; background: rgba(240,201,122,0.08); border: 1px solid rgba(240,201,122,0.24); font-size: 14px; line-height: 1.5; color: #e9dec4; }

  /* ---------- SKILL-LARGE TEMPLATE (Ref: Shield Wall v3) ---------- */
  #card-root:has(.skl-card),
  #card-root:has(.sks-card),
  #card-root:has(.skk-wrap) {
    padding: 8px;
    border-radius: 10px;
    background: transparent;
  }
  #card-root:has(.skl-card)::after,
  #card-root:has(.sks-card)::after,
  #card-root:has(.skk-wrap)::after { display: none; }

  .sk-num, .sk-hl { color: var(--sk-num-color, #f5a496); font-weight: 700; }
  .sk-hl-g { color: #6ee7b7; font-weight: 700; }
  .sk-hl-b { color: #7dd3fc; font-weight: 700; }

  .skl-card {
    width: var(--card-width, 564px);
    border-radius: 9px;
    overflow: hidden;
    background: var(--sk-card-bg);
    border: 1px solid var(--sk-border);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.68);
    color: #f3ede9;
  }
  .skl-top-bar { height: 4px; background: var(--sk-top-bar); }
  .skl-head {
    padding: 12px 16px 10px;
    background: var(--sk-head-bg);
  }
  .skl-title-row { display: flex; align-items: center; gap: 10px; margin-bottom: 6px; }
  .skl-icon-gem {
    width: 42px; height: 42px; object-fit: contain;
    filter: drop-shadow(0 2px 6px rgba(0, 0, 0, 0.6));
  }
  .skl-icon-skill {
    width: 42px; height: 42px; border-radius: 6px; object-fit: cover;
    border: 1px solid var(--sk-icon-border);
    box-shadow: 0 0 10px var(--sk-icon-glow);
  }
  .skl-title-text h1 {
    font-size: 24px; font-weight: 800; color: var(--sk-title-color); line-height: 1.1;
  }
  .skl-title-text h1.is-grad {
    background: var(--sk-title-grad);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
  }
  .skl-title-text .skl-sub {
    font-size: 12px; color: var(--sk-sub-color); font-weight: 600; margin-top: 2px;
  }
  .skl-tags { font-size: 12px; color: var(--sk-tags-color); margin-bottom: 8px; }
  .skl-meta-grid {
    display: grid; grid-template-columns: 1fr 1fr; column-gap: 16px;
    font-size: 12.5px; font-variant-numeric: tabular-nums;
  }
  .skl-meta-row {
    display: flex; gap: 4px; padding: 4px 0;
    border-bottom: 1px solid rgba(255, 255, 255, 0.07);
    color: #b7a4a2;
  }
  .skl-meta-row strong { color: #f6f0ed; font-weight: 700; }
  .skl-divider { height: 1px; background: rgba(255, 255, 255, 0.11); }
  .skl-body { padding: 10px 16px 11px; }
  .skl-desc {
    padding-left: 10px;
    border-left: 3px solid transparent;
    border-image: var(--sk-desc-border) 1;
    font-size: 12.5px; line-height: 1.5; color: #ebe3e0; margin-bottom: 10px;
  }
  .skl-desc:last-child { margin-bottom: 0; }
  .skl-effects {
    border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 6px;
    overflow: hidden; background: rgba(255, 255, 255, 0.02);
  }
  .skl-eff-row {
    padding: 5.5px 10px; text-align: center; font-size: 12.5px; color: #eee6e3;
    border-bottom: 1px solid rgba(255, 255, 255, 0.06);
    font-variant-numeric: tabular-nums;
  }
  .skl-eff-row:last-child { border-bottom: none; }
  .skl-footer {
    padding: 9px 16px 10px;
    border-top: 1px solid rgba(255, 255, 255, 0.09);
    background: rgba(0, 0, 0, 0.24);
    text-align: center;
  }
  .skl-qual-grid {
    display: inline-grid; grid-template-columns: auto auto;
    column-gap: 10px; row-gap: 4px;
    font-size: 11.5px; line-height: 1.45; margin-bottom: 6px;
    text-align: left; font-variant-numeric: tabular-nums;
  }
  .skl-qual-grid:last-child { margin-bottom: 0; }
  .skl-q-lbl { text-align: right; font-weight: 700; color: #c4b0ad; }
  .skl-q-val { color: #ede5e1; font-weight: 600; }
  .skl-q-lbl.eld { color: #c4a4ff; }
  .skl-q-val.eld { color: #dcd0f8; }
  .skl-q-val.eld .sk-num, .skl-q-val.eld .sk-hl { color: #d5b8ff; }
  .skl-en-name { font-size: 10px; color: var(--sk-en-color); letter-spacing: 0.4px; }

  /* ---------- SKILL-SMALL TEMPLATE (Ref: Ghost Dance Compact Card) ---------- */
  .sks-card {
    width: var(--card-width, 480px);
    border-radius: 9px;
    overflow: hidden;
    position: relative;
    background: var(--sk-card-bg);
    border: 1px solid var(--sk-border);
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.65);
    color: #ebf7f9;
  }
  .sks-top-bar { height: 3.5px; background: var(--sk-top-bar); }
  .sks-head {
    padding: 11px 14px;
    display: flex; align-items: center; gap: 11px;
    background: var(--sk-head-small-bg);
    border-bottom: 1px solid rgba(255, 255, 255, 0.11);
  }
  .sks-icon {
    width: 42px; height: 42px; border-radius: 6px; object-fit: cover; flex: 0 0 42px;
    border: 1px solid var(--sk-icon-border);
    box-shadow: 0 0 10px var(--sk-icon-glow);
  }
  .sks-title-line { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
  .sks-title-line h1 {
    font-size: 21px; font-weight: 800; line-height: 1.1; color: var(--sk-title-color);
  }
  .sks-title-line h1.is-grad {
    background: var(--sk-title-grad);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
  }
  .sks-en { font-size: 13px; color: var(--sk-en-color); font-weight: 500; }
  .sks-sub { font-size: 11.5px; color: var(--sk-sub-color); margin-top: 2px; font-weight: 600; }
  .sks-sub span { color: var(--sk-tags-color); font-weight: 400; margin-left: 6px; }
  .sks-body { padding: 11px 14px 13px; }
  .sks-desc {
    padding-left: 10px;
    border-left: 2.5px solid transparent;
    border-image: var(--sk-desc-border) 1;
    font-size: 13.5px; line-height: 1.6; color: #e8f1f4;
  }
  .sks-desc p + p { margin-top: 3px; }

  /* ---------- SKILL-LINKS TEMPLATE (PoE2 In-Game Slate + Gothic Rail + Official Rings) ---------- */
  .skk-wrap {
    width: var(--card-width, auto);
    background: radial-gradient(ellipse at 50% 0%, #14120f 0%, #090807 78%);
    border: 1px solid rgba(132, 110, 74, 0.42);
    border-radius: 6px;
    padding: 12px;
    box-shadow: inset 0 1px 0 rgba(236, 214, 170, 0.08), 0 16px 40px rgba(0, 0, 0, 0.86);
    color: #efeae0;
  }
  .skk-wrap.is-bare {
    padding: 0;
    background: transparent;
    border: none;
    box-shadow: none;
  }
  .skk-header {
    display: flex; align-items: baseline; justify-content: space-between; gap: 12px;
    padding: 0 2px 10px;
    margin-bottom: 10px;
    border-bottom: 1px solid rgba(164, 136, 86, 0.28);
  }
  .skk-header-title {
    font-size: 17px; font-weight: 800; color: #edd08c; letter-spacing: 0.4px;
  }
  .skk-header-sub {
    font-size: 12px; color: #9c9488; margin-left: 8px; font-weight: 500;
  }
  .skk-header-tag {
    font-size: 11px; font-weight: 700; padding: 2px 8px; border-radius: 3px;
    border: 1px solid rgba(204, 170, 108, 0.42);
    background: rgba(186, 150, 86, 0.12);
    color: #ebd08c; white-space: nowrap;
  }
  .skk-grid {
    display: grid;
    grid-template-columns: repeat(var(--skk-cols, 1), minmax(0, 1fr));
    gap: 11px;
  }
  .skk-group {
    width: var(--skk-group-width, 576px);
    background: #0b0a09;
    border: 1.5px solid #473e32;
    border-radius: 3px;
    overflow: hidden;
    box-shadow:
      inset 0 0 0 1px rgba(8, 7, 6, 0.94),
      inset 0 1px 0 rgba(212, 190, 152, 0.12),
      0 8px 24px rgba(0, 0, 0, 0.8);
  }
  .skk-grid.is-multi .skk-group { width: 100%; }

  /* Upper official PoE2 weathered stone masonry bar (100% full-width seamless GGG texture) */
  .skk-bar {
    position: relative;
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    padding: 7px 12px;
    background-color: #25221e;
    background-image:
      linear-gradient(180deg, rgba(255, 245, 228, 0.06) 0%, rgba(0, 0, 0, 0.12) 55%, rgba(0, 0, 0, 0.42) 100%),
      var(--skk-bar-tex, none);
    background-size: 100% 100%, 100% 100%;
    background-position: center, center;
    background-repeat: no-repeat, no-repeat;
    border-bottom: 1.5px solid #494035;
    box-shadow:
      inset 0 1px 0 rgba(235, 220, 195, 0.16),
      inset 0 -2px 5px rgba(0, 0, 0, 0.76);
  }
  .skk-bar-left {
    display: flex; align-items: center; gap: 10px; min-width: 0;
  }
  .skk-skill-sq {
    position: relative;
    width: 36px; height: 36px; border-radius: 2px; flex: 0 0 36px;
    overflow: hidden;
    background: #080706;
    border: 1.5px solid #4b4235;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.88), inset 0 0 0 1px rgba(0, 0, 0, 0.65);
    display: flex; align-items: center; justify-content: center;
  }
  .skk-skill-sq.is-spirit {
    border: 1.5px solid #9e8350;
    box-shadow:
      0 2px 8px rgba(0, 0, 0, 0.9),
      0 0 0 1px #1d1811,
      inset 0 0 0 1px rgba(232, 204, 146, 0.28);
  }
  .skk-skill-sq img { width: 100%; height: 100%; object-fit: cover; }
  .skk-name-col { min-width: 0; display: flex; flex-direction: column; gap: 1.5px; }
  .skk-name-line { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .skk-skill-name {
    font-size: 15.5px; font-weight: 800; color: #e4ddd0; line-height: 1.15; letter-spacing: 0.3px;
    text-shadow: 0 1px 3px rgba(0, 0, 0, 0.94);
  }
  .skk-role-badge {
    font-size: 10px; font-weight: 700; padding: 1px 6px; border-radius: 2px; line-height: 1.35;
    border: 1px solid rgba(164, 140, 98, 0.42);
    background: rgba(14, 12, 10, 0.78);
    color: #d6c298;
    white-space: nowrap;
  }
  .skk-role-badge.is-blue {
    border-color: rgba(128, 146, 176, 0.44);
    background: rgba(16, 20, 28, 0.78);
    color: #b7c8e0;
  }
  .skk-source-sub {
    font-size: 10.5px; color: #9c9487; line-height: 1.2;
    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.85);
  }

  .skk-bar-right {
    display: flex; align-items: center; gap: 9px; flex: 0 0 auto;
    font-variant-numeric: tabular-nums;
  }
  .skk-stat {
    font-size: 12px; color: #b5a996; display: inline-flex; align-items: baseline; gap: 3px;
    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.88);
  }
  .skk-stat strong {
    font-size: 13.5px; font-weight: 800; color: #7e9bff;
  }
  .skk-stat.is-qual strong { color: #e5decb; font-size: 12.5px; }
  .skk-wsets {
    display: inline-flex; align-items: center; gap: 3px;
    padding: 2px 4px; border-radius: 2px;
    background: linear-gradient(180deg, #090807 0%, #14120e 100%);
    border: 1px solid #4d4233;
    box-shadow: inset 0 1px 4px rgba(0, 0, 0, 0.92);
  }
  .skk-wset-img {
    width: 21px; height: 21px; object-fit: contain; display: block;
  }
  .skk-wset {
    width: 20px; height: 19px;
    display: inline-flex; align-items: center; justify-content: center;
    font-size: 11px; font-weight: 800; font-family: Georgia, "Times New Roman", serif;
    border-radius: 1.5px;
    color: #544d43;
    background: transparent;
  }
  .skk-wset.is-on {
    color: #e6cfa0;
    background: linear-gradient(180deg, rgba(164, 130, 72, 0.34), rgba(88, 66, 32, 0.3));
    box-shadow: inset 0 0 0 1px rgba(212, 178, 114, 0.48);
  }

  /* Lower socket panel with 100% official GGG stone slab + full-width official gothic ironwork rail */
  .skk-rail-wrap {
    padding: 9px 10px 9px;
    background-color: #141210;
    background-image:
      linear-gradient(180deg, rgba(0, 0, 0, 0.34) 0%, rgba(0, 0, 0, 0.12) 50%, rgba(0, 0, 0, 0.44) 100%),
      var(--skk-stone-tex, none);
    background-size: 100% 100%, cover;
    background-position: center, center;
    background-repeat: no-repeat, no-repeat;
    box-shadow: inset 0 2px 8px rgba(0, 0, 0, 0.88);
  }
  .skk-rail {
    position: relative;
    display: grid;
    grid-template-columns: 86px repeat(var(--skk-sup-count, 5), minmax(0, 1fr));
    align-items: start;
    gap: 6px;
    padding: 1px 4px 0;
  }
  /* Full-width official GGG gothic arch ironwork rail anchored cleanly behind main socket center */
  .skk-rail::before {
    content: "";
    position: absolute;
    left: 44px;
    right: 4px;
    top: 6px;
    height: 62px;
    border-radius: 0 31px 31px 0;
    background-color: #100e0c;
    background-image:
      linear-gradient(180deg, rgba(0, 0, 0, 0.36) 0%, rgba(0, 0, 0, 0.04) 48%, rgba(0, 0, 0, 0.44) 100%),
      var(--skk-rail-tex, none);
    background-repeat: no-repeat, repeat-x;
    background-size: 100% 100%, auto 100%;
    background-position: center, left center;
    border: 2px solid #4d4336;
    border-left: none;
    box-shadow:
      inset 0 3px 10px rgba(0, 0, 0, 0.88),
      inset 0 -3px 10px rgba(0, 0, 0, 0.88),
      0 0 0 1.5px #070605,
      0 1px 0 rgba(196, 176, 142, 0.2);
    z-index: 0;
  }

  .skk-slot {
    position: relative;
    z-index: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 6px;
    min-width: 0;
  }
  /* Unified 74px vertical socket stage: guarantees exact vertical centering on y=37px & places ALL labels cleanly below the rail */
  .skk-orb-stage {
    height: 74px;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  /* Main skill large socket (74px matching in-game ~1.42x ratio vs support sockets) */
  .skk-main-orb {
    position: relative;
    width: 74px; height: 74px;
    display: flex; align-items: center; justify-content: center;
  }
  .skk-main-socket-bg {
    position: absolute;
    inset: 0;
    width: 74px; height: 74px;
    object-fit: contain;
    pointer-events: none;
    filter: drop-shadow(0 3px 7px rgba(0, 0, 0, 0.94));
  }
  .skk-main-orb-well {
    position: relative;
    z-index: 1;
    width: 48px; height: 48px;
    border-radius: 50%;
    overflow: hidden;
    background: radial-gradient(circle at 45% 40%, #1a1713 0%, #050404 85%);
    box-shadow: inset 0 0 5px rgba(0, 0, 0, 0.88), 0 0 3px rgba(0, 0, 0, 0.9);
    display: flex; align-items: center; justify-content: center;
  }
  .skk-main-orb-well img {
    width: 100%; height: 100%; object-fit: cover;
  }
  .skk-main-orb-well.is-gem-art {
    width: 51px; height: 51px;
    background: transparent;
    box-shadow: none;
  }
  .skk-main-orb-well.is-gem-art img {
    width: 51px; height: 51px; object-fit: contain;
    filter: drop-shadow(0 2px 4px rgba(0, 0, 0, 0.9));
  }

  /* Support gem socket (52px vertically centered inside 74px stage & 62px rail) */
  .skk-sup-orb {
    position: relative;
    width: 52px; height: 52px;
    display: flex; align-items: center; justify-content: center;
  }
  .skk-sup-orb-well {
    width: 36px; height: 36px;
    border-radius: 50%;
    overflow: hidden;
    background: radial-gradient(circle at 45% 40%, #171512 0%, #050404 85%);
    box-shadow: inset 0 0 6px rgba(0, 0, 0, 0.92);
    display: flex; align-items: center; justify-content: center;
  }
  .skk-sup-orb-well img {
    width: 100%; height: 100%; object-fit: cover;
  }
  .skk-sup-ring-img {
    position: absolute;
    inset: -1px;
    width: 54px; height: 54px;
    object-fit: contain;
    pointer-events: none;
    filter: drop-shadow(0 2px 5px rgba(0, 0, 0, 0.94)) contrast(1.06) brightness(1.08);
  }

  /* Empty support socket (50px vertically centered inside 74px stage & 62px rail) */
  .skk-empty-orb {
    width: 50px; height: 50px;
    border-radius: 50%;
    background: radial-gradient(circle at 50% 52%, #050403 0%, #0a0908 62%, #1d1914 100%);
    border: 2px solid #342d24;
    box-shadow:
      inset 0 4px 12px rgba(0, 0, 0, 0.98),
      inset 0 0 0 2px rgba(0, 0, 0, 0.88),
      0 1px 0 rgba(196, 174, 136, 0.18);
  }

  .skk-gem-label {
    font-size: 11px;
    line-height: 1.25;
    text-align: center;
    color: #d8d1c4;
    font-weight: 600;
    word-break: keep-all;
    max-width: 100%;
    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.88);
  }
  .skk-slot.is-main .skk-gem-label {
    color: #f0dfb8;
    font-weight: 800;
  }
  .skk-slot.is-empty .skk-gem-label {
    color: #4f483e;
    font-weight: 500;
  }
  .skk-gem-sub {
    font-size: 9.5px;
    color: #8f887d;
    line-height: 1.15;
    text-align: center;
  }

  .skk-note {
    padding: 6px 12px 7px;
    border-top: 1px dashed rgba(164, 136, 86, 0.24);
    background: rgba(0, 0, 0, 0.34);
    font-size: 11.5px;
    line-height: 1.45;
    color: #bfb7a8;
  }

  /* ---------- SUMMARY / COMPARE TEMPLATES ---------- */
  .summary-card, .compare-card {
    border-radius: 12px; border: 1.5px solid #3c435a;
    background: linear-gradient(175deg, #191c26 0%, #11131b 100%);
    box-shadow: 0 20px 50px rgba(0, 0, 0, 0.65); overflow: hidden;
  }
  .summary-card { width: var(--card-width, 820px); }
  .compare-card { width: var(--card-width, 860px); }
  .card-banner { padding: 16px 22px; background: linear-gradient(95deg, #212636, #191d2b); border-bottom: 1px solid #343b50; display: flex; align-items: center; justify-content: space-between; gap: 14px; }
  .card-banner-title { font-size: 22px; font-weight: 800; color: #f6e7c4; }
  .card-banner-sub { font-size: 13px; color: var(--text-muted); margin-top: 3px; }
  .pill { font-size: 12px; font-weight: 700; padding: 4px 10px; border-radius: 999px; background: rgba(240,201,122,0.14); border: 1px solid rgba(240,201,122,0.35); color: var(--gold); white-space: nowrap; }
  .gem-dot { width: 14px; height: 14px; border-radius: 50%; background: var(--gem-color, #69a7f5); box-shadow: 0 0 10px var(--gem-color, #69a7f5); }
  .summary-grid { padding: 18px 20px 20px; display: grid; grid-template-columns: repeat(var(--cols, 2), minmax(0, 1fr)); gap: 14px; }
  .summary-box { border-radius: 10px; border: 1px solid #2e3448; background: rgba(255,255,255,0.028); padding: 14px 16px; }
  .summary-box-head { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
  .summary-box-head img { width: 28px; height: 28px; object-fit: contain; }
  .summary-box-title { font-size: 17px; font-weight: 800; color: var(--gold); }
  .summary-points { list-style: none; display: flex; flex-direction: column; gap: 7px; }
  .summary-points li { position: relative; padding-left: 14px; font-size: 14.5px; line-height: 1.5; color: #e4e7f0; }
  .summary-points li::before { content: ""; position: absolute; left: 0; top: 9px; width: 6px; height: 6px; border-radius: 50%; background: var(--gold); }
  .compare-cols { padding: 18px 20px; display: grid; grid-template-columns: repeat(var(--cols, 2), minmax(0, 1fr)); gap: 16px; }
  .compare-col { border-radius: 10px; border: 1px solid #32384c; background: rgba(255,255,255,0.026); padding: 16px; display: flex; flex-direction: column; gap: 10px; }
  .compare-col.is-recommended { border-color: rgba(240,201,122,0.7); background: linear-gradient(180deg, rgba(240,201,122,0.1), rgba(255,255,255,0.02)); }
  .compare-col-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
  .compare-col-title { font-size: 18px; font-weight: 800; color: #f4f1ea; }
  .compare-col.is-recommended .compare-col-title { color: var(--gold); }
  .compare-col-sub { font-size: 13px; color: var(--text-muted); }
  .compare-rows { list-style: none; display: flex; flex-direction: column; gap: 7px; }
  .compare-rows li { font-size: 14.5px; line-height: 1.5; padding: 6px 10px; border-radius: 6px; background: rgba(0,0,0,0.25); }
  .compare-rows li.pro { border-left: 3px solid #6bc97d; }
  .compare-rows li.con { border-left: 3px solid #e06c65; }
  .compare-rows li.neutral { border-left: 3px solid #69a7f5; }
  .compare-verdict { margin: 0 20px 18px; padding: 11px 14px; border-radius: 8px; background: rgba(240,201,122,0.1); border: 1px solid rgba(240,201,122,0.3); font-size: 14.5px; line-height: 1.5; color: #f4e6c4; }
`;

const GEM_COLOR_MAP = {
  str: "#e06c65", red: "#e06c65",
  dex: "#6bc97d", green: "#6bc97d",
  int: "#69a7f5", blue: "#69a7f5",
  spirit: "#f0c97a", gold: "#f0c97a",
  meta: "#c58af9", purple: "#c58af9",
};

function gemColor(c) {
  return GEM_COLOR_MAP[String(c || "").toLowerCase()] || "#69a7f5";
}

function normalizeAffix(m) {
  if (typeof m === "string") return { lines: [m], kind: "normal" };
  const lines = Array.isArray(m.lines) && m.lines.length
    ? m.lines
    : String(m.text || "").split(/\r?\n/).filter(Boolean);
  let kind = m.kind || "normal";
  if (m.crafted) kind = "crafted";
  if (m.desecrated) kind = "desecrated";
  if (m.placeholder) kind = "placeholder";
  return {
    lines,
    tier: m.tier || m.tag || "",
    kind,
  };
}

function formatTierLabel(rawTier, slotType, tierStyle = "tier") {
  const s = String(rawTier || "").trim();
  if (!s) return "";
  const m = s.match(/(\d+)/);
  if (!m) return s;
  const num = m[1];
  if (tierStyle === "ps") return `${slotType === "suffix" ? "S" : "P"}${num}`;
  if (tierStyle === "cn") return `${slotType === "suffix" ? "後" : "前"}${num}`;
  return `T${num}`;
}

function formatRequirementHtml(req) {
  const s = String(req || "").trim();
  if (!s) return "";
  const m = s.match(/^(需求[:：]\s*)(.+)$/);
  if (m) {
    return `${esc(m[1])}<strong>${esc(m[2])}</strong>`;
  }
  return `<strong>${esc(s)}</strong>`;
}

function renderAffixRow(m, { slotType = "prefix", tierStyle = "tier", showTierSlot = true } = {}) {
  const a = normalizeAffix(m);
  const cls = ["affix-row"];
  if (!showTierSlot) cls.push("no-tier");
  if (a.kind === "crafted") cls.push("is-crafted");
  else if (a.kind === "desecrated") cls.push("is-desecrated");
  else if (a.kind === "placeholder") cls.push("is-placeholder");

  const slotCls = slotType === "suffix" ? "is-suffix" : "is-prefix";
  const tierLabel = formatTierLabel(a.tier, slotType, tierStyle);
  const tierHtml = !showTierSlot
    ? ""
    : tierLabel && a.kind !== "placeholder"
      ? `<span class="tier-slot"><span class="tier-badge ${slotCls}">${esc(tierLabel)}</span></span>`
      : `<span class="tier-slot"></span>`;

  const kindPill = a.kind === "crafted"
    ? `<span class="affix-kind-pill pill-crafted">工藝</span>`
    : a.kind === "desecrated"
      ? `<span class="affix-kind-pill pill-desecrated">褻瀆</span>`
      : "";

  const textHtml = a.lines.map((l) => `<span class="affix-line">${rich(l)}</span>`).join("");

  return `<div class="${cls.join(" ")}">${tierHtml}<div class="affix-text">${textHtml}</div>${kindPill}</div>`;
}

/**
 * Expand runes array WITHOUT collapsing duplicates (if count === 2, render twice).
 */
function expandRunes(runes) {
  if (!Array.isArray(runes)) return [];
  const out = [];
  for (const r of runes) {
    if (!r) continue;
    const count = Math.max(1, Number(r.count) || 1);
    for (let i = 0; i < count; i++) out.push(r);
  }
  return out;
}

function renderGearSmall(data, ctx) {
  const rarity = ["unique", "rare", "magic", "normal"].includes(data.rarity) ? data.rarity : "rare";
  const iconUri = resolveIcon(data.icon || data.baseEn || data.base || data.name, ctx);
  const runes = expandRunes(data.runes);
  // Small card omits empty/placeholder slots
  const isReal = (m) => normalizeAffix(m).kind !== "placeholder";
  const prefixes = (Array.isArray(data.prefixes) ? data.prefixes : []).filter(isReal);
  const suffixes = (Array.isArray(data.suffixes) ? data.suffixes : []).filter(isReal);
  const widthStyle = data.width ? `style="--card-width:${Number(data.width)}px"` : "";

  const tierStyle = ctx.tierStyle || data.tierStyle || "tier";
  const showTierSlot = rarity !== "unique" || [...prefixes, ...suffixes].some((m) => Boolean(normalizeAffix(m).tier));
  const metaParts = [];
  if (Array.isArray(data.meta)) {
    for (const m of data.meta) metaParts.push(`<span>${esc(m.label)}<strong>${esc(m.value)}</strong></span>`);
  }
  if (data.requirement) metaParts.push(`<span>${formatRequirementHtml(data.requirement)}</span>`);

  // Small card: no rune icons
  const runesHtml = runes.length
    ? `<div class="gs-runes">${runes
        .map((r) => `
            <div class="gs-rune-item">
              <div class="gs-rune-head">
                <span class="gs-rune-badge">鑲嵌</span>
                <span>${esc(r.name)}</span>
              </div>
              ${r.effect ? `<div class="gs-rune-effect">${rich(r.effect)}</div>` : ""}
            </div>`)
        .join("")}</div>`
    : "";

  const grantedHtml = data.grantedSkill
    ? `<div class="gs-granted">賦予技能: ${esc(data.grantedSkill)}</div>`
    : "";

  const implicitsHtml = Array.isArray(data.implicits) && data.implicits.length
    ? data.implicits.map((im) => `<div class="gs-granted">${rich(typeof im === "string" ? im : im.text)}</div>`).join("")
    : "";

  const flagsHtml = Array.isArray(data.flags) && data.flags.length
    ? data.flags
        .map((f) => `<div class="gs-flag-badge ${/腐化|corrupt/i.test(f) ? "is-corrupted" : ""}">${esc(f)}</div>`)
        .join("")
    : "";

  return `
    <div class="gs-card rarity-${rarity}" ${widthStyle}>
      <div class="gs-top">
        <div class="gs-top-left">
          ${data.slotLabel ? `<span class="gs-slot-tag">${esc(data.slotLabel)}</span>` : ""}
          <span class="gs-title">${esc(data.base || data.name)}</span>
        </div>
        ${data.itemLevel ? `<span class="gs-ilvl-pill">物品等級<strong>${esc(data.itemLevel)}</strong></span>` : ""}
      </div>
      <div class="gs-body">
        <div class="gs-art">
          ${iconUri ? `<img src="${iconUri}" alt="">` : ""}
          ${flagsHtml}
        </div>
        <div class="gs-info">
          ${metaParts.length ? `<div class="gs-meta-line">${metaParts.join("")}</div>` : ""}
          ${runesHtml}
          ${grantedHtml}
          ${implicitsHtml}
          <div class="gs-affix-wrap">
            ${prefixes.length ? `<div class="gs-group">${prefixes.map((m) => renderAffixRow(m, { slotType: "prefix", tierStyle, showTierSlot })).join("")}</div>` : ""}
            ${prefixes.length && suffixes.length ? `<div class="gs-split"></div>` : ""}
            ${suffixes.length ? `<div class="gs-group">${suffixes.map((m) => renderAffixRow(m, { slotType: "suffix", tierStyle, showTierSlot })).join("")}</div>` : ""}
          </div>
        </div>
      </div>
    </div>`;
}

function renderGearLarge(data, ctx) {
  const rarity = ["unique", "rare", "magic", "normal"].includes(data.rarity) ? data.rarity : "rare";
  const iconUri = resolveIcon(data.icon || data.baseEn || data.base || data.name, ctx);
  const runes = expandRunes(data.runes);
  const prefixes = Array.isArray(data.prefixes) ? data.prefixes : [];
  const suffixes = Array.isArray(data.suffixes) ? data.suffixes : [];
  const widthStyle = data.width ? `style="--card-width:${Number(data.width)}px"` : "";

  const subParts = [data.base, data.baseEn].filter(Boolean);
  const subText = subParts.join(" · ");

  const tierStyle = ctx.tierStyle || data.tierStyle || "tier";
  const showTierSlot = rarity !== "unique" || [...prefixes, ...suffixes].some((m) => Boolean(normalizeAffix(m).tier));
  const metaRows = [];
  if (data.itemLevel) {
    metaRows.push(`<div class="gl-meta-row"><span>物品等級:<strong>${esc(data.itemLevel)}</strong></span></div>`);
  }
  if (Array.isArray(data.meta) && data.meta.length) {
    metaRows.push(
      `<div class="gl-meta-row">${data.meta
        .map((m) => `<span>${esc(m.label)}<strong>${esc(m.value)}</strong></span>`)
        .join("")}</div>`,
    );
  }
  if (data.requirement) {
    metaRows.push(`<div class="gl-meta-row"><span>${formatRequirementHtml(data.requirement)}</span></div>`);
  }

  // Large card uses compact small-card rune layout above granted skill & affixes; omitted if empty
  const runesHtml = runes.length
    ? `
      <div class="gl-runes">
        ${runes
          .map((r) => {
            const rIcon = resolveIcon(r.icon || r.nameEn || r.name, ctx);
            return `
              <div class="gs-rune-item">
                <div class="gs-rune-head">
                  <span class="gs-rune-badge">鑲嵌</span>
                  ${rIcon ? `<img class="gs-rune-icon" src="${rIcon}" alt="">` : ""}
                  <span>${esc(r.name)}</span>
                </div>
                ${r.effect ? `<div class="gs-rune-effect">${rich(r.effect)}</div>` : ""}
              </div>`;
          })
          .join("")}
      </div>`
    : "";

  // Granted skill placed between runes and affixes
  const grantedHtml = data.grantedSkill
    ? `<div class="gl-granted-row">賦予技能: ${esc(data.grantedSkill)}</div>`
    : "";

  const implicitsHtml = Array.isArray(data.implicits) && data.implicits.length
    ? `<div class="gl-implicit">${data.implicits
        .map((im) => `<div class="gl-implicit-line"><span class="gl-implicit-dot"></span><span>${rich(typeof im === "string" ? im : im.text)}</span></div>`)
        .join("")}</div>`
    : "";

  const flagsHtml = Array.isArray(data.flags) && data.flags.length
    ? data.flags
        .map((f) => `<div class="gs-flag-badge ${/腐化|corrupt/i.test(f) ? "is-corrupted" : ""}">${esc(f)}</div>`)
        .join("")
    : "";

  return `
    <div class="gl-card rarity-${rarity}" ${widthStyle}>
      <div class="gl-art">
        ${iconUri ? `<img src="${iconUri}" alt="">` : ""}
        ${flagsHtml}
      </div>
      <div class="gl-info">
        <div class="gl-header">
          <div class="gl-title">${esc(data.name || data.base)}</div>
          ${subText ? `<div class="gl-sub">${esc(subText)}</div>` : ""}
        </div>
        ${metaRows.length ? `<div class="gl-meta">${metaRows.join("")}</div>` : ""}
        ${runesHtml}
        ${grantedHtml}
        ${implicitsHtml}
        ${prefixes.length ? `<div class="gl-affix-group">${prefixes.map((m) => renderAffixRow(m, { slotType: "prefix", tierStyle, showTierSlot })).join("")}</div>` : ""}
        ${suffixes.length ? `<div class="gl-affix-group">${suffixes.map((m) => renderAffixRow(m, { slotType: "suffix", tierStyle, showTierSlot })).join("")}</div>` : ""}
      </div>
    </div>`;
}

function renderSkillLarge(data, ctx) {
  const theme = resolveSkillTheme(data.attr || data.color);
  const styleAttr = skillThemeStyle(theme, data.width);
  const gemIconUri = data.gemIcon ? resolveIcon(data.gemIcon, ctx) : null;
  const skillIconUri = resolveIcon(data.skillIcon || data.icon || data.nameEn || data.name, ctx);
  const titleGradStyle = theme.titleGradient ? `style="--sk-title-grad:${theme.titleGradient}"` : "";

  const tagsText = Array.isArray(data.tags) ? data.tags.join(", ") : String(data.tags || "");
  const metaHtml = Array.isArray(data.meta) && data.meta.length
    ? `<div class="skl-meta-grid">${data.meta
        .map((m) => `<div class="skl-meta-row"><span>${esc(m.label)}</span><strong>${esc(m.value)}</strong></div>`)
        .join("")}</div>`
    : "";

  const descLines = Array.isArray(data.desc) ? data.desc : data.desc ? [data.desc] : [];
  const descHtml = descLines.length
    ? `<div class="skl-desc">${descLines.map((l) => `<div>${skillRich(l)}</div>`).join("")}</div>`
    : "";

  const effects = Array.isArray(data.effects) ? data.effects : [];
  const effectsHtml = effects.length
    ? `<div class="skl-effects">${effects.map((e) => `<div class="skl-eff-row">${skillRich(e)}</div>`).join("")}</div>`
    : "";

  const qualRows = [];
  if (data.quality) {
    qualRows.push(`<div class="skl-q-lbl">品質</div><div class="skl-q-val">${skillRich(data.quality)}</div>`);
  }
  if (data.eldritchQuality) {
    qualRows.push(`<div class="skl-q-lbl eld">古靈品質</div><div class="skl-q-val eld">${skillRich(data.eldritchQuality)}</div>`);
  }
  if (Array.isArray(data.qualities)) {
    for (const q of data.qualities) {
      const eldCls = q.eldritch || /古靈|eldritch/i.test(q.label || "") ? " eld" : "";
      qualRows.push(`<div class="skl-q-lbl${eldCls}">${esc(q.label || "品質")}</div><div class="skl-q-val${eldCls}">${skillRich(q.text || q.value || "")}</div>`);
    }
  }
  const hasFooter = qualRows.length > 0 || Boolean(data.nameEn);
  const footerHtml = hasFooter
    ? `<div class="skl-footer">
        ${qualRows.length ? `<div class="skl-qual-grid">${qualRows.join("")}</div>` : ""}
        ${data.nameEn ? `<div class="skl-en-name">${esc(data.nameEn)}</div>` : ""}
      </div>`
    : "";

  return `
    <div class="skl-card" ${styleAttr}>
      <div class="skl-top-bar"></div>
      <div class="skl-head">
        <div class="skl-title-row">
          ${gemIconUri ? `<img class="skl-icon-gem" src="${gemIconUri}" alt="">` : ""}
          ${skillIconUri ? `<img class="skl-icon-skill" src="${skillIconUri}" alt="">` : ""}
          <div class="skl-title-text">
            <h1 class="${theme.titleGradient ? "is-grad" : ""}" ${titleGradStyle}>${esc(data.name || data.skill)}</h1>
            ${data.category || data.sub ? `<div class="skl-sub">${esc(data.category || data.sub)}</div>` : ""}
          </div>
        </div>
        ${tagsText ? `<div class="skl-tags">${esc(tagsText)}</div>` : ""}
        ${metaHtml}
      </div>
      <div class="skl-divider"></div>
      <div class="skl-body">
        ${descHtml}
        ${effectsHtml}
      </div>
      ${footerHtml}
    </div>`;
}

function renderSkillSmall(data, ctx) {
  const theme = resolveSkillTheme(data.attr || data.color);
  const styleAttr = skillThemeStyle(theme, data.width);
  const skillIconUri = resolveIcon(data.skillIcon || data.icon || data.nameEn || data.name, ctx);
  const titleGradStyle = theme.titleGradient ? `style="--sk-title-grad:${theme.titleGradient}"` : "";

  const subMain = data.category || data.sub || "";
  const subExtra = data.summaryMeta || data.subNote || (Array.isArray(data.tags) ? data.tags.join(" · ") : "");
  const rawDesc = data.summary ?? data.desc ?? [];
  const paragraphs = Array.isArray(rawDesc)
    ? rawDesc
    : String(rawDesc).split(/\r?\n/).filter(Boolean);

  return `
    <div class="sks-card" ${styleAttr}>
      <div class="sks-top-bar"></div>
      <div class="sks-head">
        ${skillIconUri ? `<img class="sks-icon" src="${skillIconUri}" alt="">` : ""}
        <div>
          <div class="sks-title-line">
            <h1 class="${theme.titleGradient ? "is-grad" : ""}" ${titleGradStyle}>${esc(data.name || data.skill)}</h1>
            ${data.nameEn ? `<span class="sks-en">${esc(data.nameEn)}</span>` : ""}
          </div>
          ${subMain || subExtra ? `<div class="sks-sub">${esc(subMain)}${subExtra ? `<span>${esc(subExtra)}</span>` : ""}</div>` : ""}
        </div>
      </div>
      <div class="sks-body">
        <div class="sks-desc">
          ${paragraphs.map((p) => `<p>${skillRich(p)}</p>`).join("")}
        </div>
      </div>
    </div>`;
}

function renderSkillLinks(data, ctx) {
  const groups = Array.isArray(data.groups) ? data.groups : [];
  const cols = Number(data.columns) || (groups.length >= 3 ? 2 : 1);
  const isMulti = cols > 1;
  const defaultWidth = isMulti ? 1120 : undefined;
  const wrapWidth = data.width ? Number(data.width) : defaultWidth;
  const wrapStyle = wrapWidth ? `style="--card-width:${wrapWidth}px"` : "";
  const hasHeader = Boolean(data.title || data.subtitle || data.tag);
  const isBare = Boolean(data.bare) || (!hasHeader && !data.note && cols === 1 && groups.length === 1);

  const mainSocketUri = resolveIcon(MAIN_SOCKET_REL, { game: "poe2", baseDir: ctx.baseDir });
  const supRingUri = resolveIcon(SUPPORT_RING_REL, { game: "poe1", baseDir: ctx.baseDir });
  const barTexUri = resolveIcon(SKILL_BAR_BG_REL, { game: "poe2", baseDir: ctx.baseDir });
  const stoneTexUri = resolveIcon(LOWER_STONE_BG_REL, { game: "poe2", baseDir: ctx.baseDir });
  const railTexUri = resolveIcon(GOTHIC_RAIL_BG_REL, { game: "poe2", baseDir: ctx.baseDir });
  const w1OnUri = resolveIcon(WSET1_ON_REL, { game: "poe2", baseDir: ctx.baseDir });
  const w1OffUri = resolveIcon(WSET1_OFF_REL, { game: "poe2", baseDir: ctx.baseDir });
  const w2OnUri = resolveIcon(WSET2_ON_REL, { game: "poe2", baseDir: ctx.baseDir });
  const w2OffUri = resolveIcon(WSET2_OFF_REL, { game: "poe2", baseDir: ctx.baseDir });

  const texStyleVars = [
    barTexUri ? `--skk-bar-tex:url('${barTexUri}')` : "",
    stoneTexUri ? `--skk-stone-tex:url('${stoneTexUri}')` : "",
    railTexUri ? `--skk-rail-tex:url('${railTexUri}')` : "",
  ].filter(Boolean).join(";");

  const groupsHtml = groups
    .map((g) => {
      const mainIcon = resolveIcon(g.icon || g.skillIcon || g.skillEn || g.skill, ctx);
      const hasGemArt = Boolean(g.gemIcon);
      const mainOrbIcon = resolveIcon(g.gemIcon || g.icon || g.skillIcon || g.skillEn || g.skill, ctx);
      const mainColor = gemColor(g.color || g.attr);
      const isSpirit = Boolean(g.isSpirit || g.type === "spirit" || /精魂|光環|spirit/i.test(`${g.badge || ""} ${g.role || ""} ${g.source || ""}`));

      const supports = Array.isArray(g.supports) ? g.supports : [];
      const showEmpty = g.showEmptySlots !== false && data.showEmptySlots !== false;
      const showEmptyLabel = Boolean(g.showEmptyLabel || data.showEmptyLabel);
      const maxSupports = Number(g.maxSupports ?? data.maxSupports ?? 5);
      const slotCount = showEmpty ? Math.max(supports.length, maxSupports) : Math.max(supports.length, 1);

      const weaponSets = Array.isArray(g.weaponSets) ? g.weaponSets.map(Number) : null;
      const wsetsHtml = weaponSets
        ? (w1OnUri && w1OffUri && w2OnUri && w2OffUri
            ? `<div class="skk-wsets">
                <img class="skk-wset-img" src="${weaponSets.includes(1) ? w1OnUri : w1OffUri}" alt="">
                <img class="skk-wset-img" src="${weaponSets.includes(2) ? w2OnUri : w2OffUri}" alt="">
              </div>`
            : `<div class="skk-wsets">
                <span class="skk-wset ${weaponSets.includes(1) ? "is-on" : ""}">I</span>
                <span class="skk-wset ${weaponSets.includes(2) ? "is-on" : ""}">II</span>
              </div>`)
        : "";

      const roleCls = /裝備|升華|副手|武器/.test(g.role || g.badge || "") ? " is-blue" : "";
      const badgeText = g.badge || g.role || "";

      const supSlotsHtml = [];
      for (let i = 0; i < slotCount; i++) {
        const s = supports[i];
        if (!s) {
          supSlotsHtml.push(`
            <div class="skk-slot is-empty">
              <div class="skk-orb-stage"><div class="skk-empty-orb"></div></div>
              ${showEmptyLabel ? `<div class="skk-gem-label">空槽</div>` : ""}
            </div>`);
          continue;
        }
        const obj = typeof s === "string" ? { name: s } : s;
        const sc = gemColor(obj.color || obj.attr);
        const si = resolveIcon(obj.icon || obj.nameEn || obj.name, ctx);
        supSlotsHtml.push(`
          <div class="skk-slot is-sup" style="--gem-color:${sc}">
            <div class="skk-orb-stage">
              <div class="skk-sup-orb">
                <div class="skk-sup-orb-well">
                  ${si ? `<img src="${si}" alt="">` : `<span class="gem-dot"></span>`}
                </div>
                ${supRingUri ? `<img class="skk-sup-ring-img" src="${supRingUri}" alt="">` : SUPPORT_RING_SVG}
              </div>
            </div>
            <div class="skk-gem-label">${esc(obj.name)}</div>
            ${obj.note ? `<div class="skk-gem-sub">${esc(obj.note)}</div>` : ""}
          </div>`);
      }

      return `
        <div class="skk-group" ${texStyleVars ? `style="${texStyleVars}"` : ""}>
          <div class="skk-bar">
            <div class="skk-bar-left">
              <div class="skk-skill-sq ${isSpirit ? "is-spirit" : ""}">
                ${mainIcon ? `<img src="${mainIcon}" alt="">` : `<span class="gem-dot" style="--gem-color:${mainColor}"></span>`}
              </div>
              <div class="skk-name-col">
                <div class="skk-name-line">
                  <span class="skk-skill-name">${esc(g.skill)}</span>
                  ${badgeText ? `<span class="skk-role-badge${roleCls}">${esc(badgeText)}</span>` : ""}
                </div>
                ${g.source ? `<div class="skk-source-sub">${esc(g.source)}</div>` : ""}
              </div>
            </div>
            <div class="skk-bar-right">
              ${g.level != null ? `<span class="skk-stat">等級：<strong>${esc(g.level)}</strong></span>` : ""}
              ${g.quality != null ? `<span class="skk-stat is-qual">品質：<strong>${esc(g.quality)}%</strong></span>` : ""}
              ${wsetsHtml}
            </div>
          </div>
          <div class="skk-rail-wrap">
            <div class="skk-rail" style="--skk-sup-count:${slotCount}">
              <div class="skk-slot is-main" style="--gem-color:${mainColor}">
                <div class="skk-orb-stage">
                  <div class="skk-main-orb">
                    ${mainSocketUri ? `<img class="skk-main-socket-bg" src="${mainSocketUri}" alt="">` : buildMainRingSvg(isSpirit)}
                    <div class="skk-main-orb-well ${hasGemArt ? "is-gem-art" : ""}">
                      ${mainOrbIcon ? `<img src="${mainOrbIcon}" alt="">` : `<span class="gem-dot"></span>`}
                    </div>
                  </div>
                </div>
                <div class="skk-gem-label">${esc(g.skill)}</div>
              </div>
              ${supSlotsHtml.join("")}
            </div>
          </div>
          ${g.note ? `<div class="skk-note">${rich(g.note)}</div>` : ""}
        </div>`;
    })
    .join("");

  return `
    <div class="skk-wrap ${isBare ? "is-bare" : ""}" ${wrapStyle}>
      ${hasHeader ? `
        <div class="skk-header">
          <div>
            <span class="skk-header-title">${esc(data.title || "技能連法")}</span>
            ${data.subtitle ? `<span class="skk-header-sub">${esc(data.subtitle)}</span>` : ""}
          </div>
          ${data.tag ? `<span class="skk-header-tag">${esc(data.tag)}</span>` : ""}
        </div>` : ""}
      <div class="skk-grid ${isMulti ? "is-multi" : ""}" style="--skk-cols:${cols}">
        ${groupsHtml}
      </div>
      ${data.note ? `<div class="skk-note" style="margin-top:8px;border:1px solid rgba(186,152,96,0.28);border-radius:3px;">${rich(data.note)}</div>` : ""}
    </div>`;
}

function renderSummary(data, ctx) {
  const cols = Number(data.columns) || (Array.isArray(data.sections) && data.sections.length === 1 ? 1 : 2);
  const widthStyle = `style="--cols:${cols}${data.width ? `;--card-width:${Number(data.width)}px` : ""}"`;
  const sectionsHtml = (data.sections || [])
    .map((sec) => {
      const iconUri = sec.icon ? resolveIcon(sec.icon, ctx) : null;
      const pts = (sec.points || []).map((p) => `<li>${rich(p)}</li>`).join("");
      return `
        <div class="summary-box">
          <div class="summary-box-head">
            ${iconUri ? `<img src="${iconUri}" alt="">` : ""}
            <div class="summary-box-title">${esc(sec.title)}</div>
          </div>
          <ul class="summary-points">${pts}</ul>
        </div>`;
    })
    .join("");

  return `
    <div class="summary-card" ${widthStyle}>
      <div class="card-banner">
        <div>
          <div class="card-banner-title">${esc(data.title || "构筑要点总览")}</div>
          ${data.subtitle ? `<div class="card-banner-sub">${rich(data.subtitle)}</div>` : ""}
        </div>
        ${data.tag ? `<div class="pill">${esc(data.tag)}</div>` : ""}
      </div>
      <div class="summary-grid">${sectionsHtml}</div>
      ${data.note ? `<div class="compare-verdict">${rich(data.note)}</div>` : ""}
    </div>`;
}

function renderCompare(data) {
  const items = Array.isArray(data.items) ? data.items : [];
  const cols = Number(data.columns) || Math.max(2, Math.min(items.length || 2, 3));
  const widthStyle = `style="--cols:${cols}${data.width ? `;--card-width:${Number(data.width)}px` : ""}"`;
  const colsHtml = items
    .map((item) => {
      const rowsHtml = (item.points || [])
        .map((p) => {
          const obj = typeof p === "string" ? { text: p, type: "neutral" } : p;
          const t = ["pro", "con", "neutral"].includes(obj.type) ? obj.type : "neutral";
          return `<li class="${t}">${rich(obj.text)}</li>`;
        })
        .join("");
      return `
        <div class="compare-col ${item.recommended ? "is-recommended" : ""}">
          <div class="compare-col-head">
            <div class="compare-col-title">${esc(item.title)}</div>
            ${item.badge ? `<span class="pill">${esc(item.badge)}</span>` : ""}
          </div>
          ${item.subtitle ? `<div class="compare-col-sub">${rich(item.subtitle)}</div>` : ""}
          <ul class="compare-rows">${rowsHtml}</ul>
        </div>`;
    })
    .join("");

  return `
    <div class="compare-card" ${widthStyle}>
      <div class="card-banner">
        <div>
          <div class="card-banner-title">${esc(data.title || "方案对比")}</div>
          ${data.subtitle ? `<div class="card-banner-sub">${rich(data.subtitle)}</div>` : ""}
        </div>
        ${data.tag ? `<div class="pill">${esc(data.tag)}</div>` : ""}
      </div>
      <div class="compare-cols">${colsHtml}</div>
      ${data.verdict ? `<div class="compare-verdict">${rich(data.verdict)}</div>` : ""}
    </div>`;
}

export const TEMPLATES = {
  "gear-small": renderGearSmall,
  "gear-large": renderGearLarge,
  gear: renderGearLarge,
  "skill-large": renderSkillLarge,
  "skill-small": renderSkillSmall,
  "skill-links": renderSkillLinks,
  skill: renderSkillLinks,
  summary: renderSummary,
  compare: renderCompare,
};

export function buildDocument(templateName, data, { transparent = false, game = "poe2", baseDir = process.cwd(), tierStyle } = {}) {
  const fn = TEMPLATES[templateName];
  if (!fn) {
    throw new Error(`Unknown template "${templateName}". Supported: ${Object.keys(TEMPLATES).join(", ")}`);
  }
  const ctx = { game: data.game || game, baseDir, tierStyle: tierStyle || data.tierStyle || "tier" };
  const bodyHtml = fn(data, ctx);
  const abyssCss = getAbyssCss(ctx);
  return `<!DOCTYPE html>
<html lang="zh-TW">
<head>
  <meta charset="UTF-8">
  <style>${COMMON_CSS}\n${abyssCss}</style>
</head>
<body class="${transparent ? "is-transparent" : ""}">
  <div id="card-root">${bodyHtml}</div>
</body>
</html>`;
}
