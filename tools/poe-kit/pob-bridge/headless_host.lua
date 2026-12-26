-- Route A: Minimal Self-Owned Headless LuaJIT Bridge for Official PoB2 / PoB1
-- Supports: calc (full snapshot), whatif (custom mod / node delta), anoint-rank (Notable DPS/EHP Pareto)

local ffi = require("ffi")

arg = arg or {}
package.preload["lcurl.safe"] = function() return {} end
package.preload["lcurl"] = function() return {} end

-- 1. Native zlib1.dll binding via LuaJIT FFI
ffi.cdef[[
  unsigned long compressBound(unsigned long sourceLen);
  int compress(unsigned char *dest, unsigned long *destLen, const unsigned char *source, unsigned long sourceLen);
  int uncompress(unsigned char *dest, unsigned long *destLen, const unsigned char *source, unsigned long sourceLen);
]]

local ok_z, zlib = pcall(ffi.load, "zlib1")
if not ok_z then
  ok_z, zlib = pcall(ffi.load, "./zlib1.dll")
end

function Deflate(data)
  if not ok_z or not data then return "" end
  local srcLen = #data
  local destLen = ffi.new("unsigned long[1]", zlib.compressBound(srcLen))
  local dest = ffi.new("unsigned char[?]", tonumber(destLen[0]))
  local res = zlib.compress(dest, destLen, data, srcLen)
  if res ~= 0 then return nil, "zlib compress error: " .. tostring(res) end
  return ffi.string(dest, tonumber(destLen[0]))
end

function Inflate(data)
  if not ok_z or not data then return "" end
  local cap = math.max(#data * 8, 65536)
  for _ = 1, 8 do
    local destLen = ffi.new("unsigned long[1]", cap)
    local dest = ffi.new("unsigned char[?]", cap)
    local res = zlib.uncompress(dest, destLen, data, #data)
    if res == 0 then
      return ffi.string(dest, tonumber(destLen[0]))
    elseif res == -5 then
      cap = cap * 4
    else
      return nil, "zlib uncompress error: " .. tostring(res)
    end
  end
  return nil, "zlib uncompress buffer exceeded"
end

-- 2. Minimal Headless Host Stubs required by official Path of Building (PoE1 & PoE2)
local mainObject
local _startClock = os.clock()
local _logs = {}

function SetMainObject(obj) mainObject = obj end
function GetMainObject() return mainObject end
function SetWindowTitle(_) end
function SetWindowIcon(_) end
function GetCursorPos() return 0, 0 end
function SetCursorPos(_, _) end
function ShowCursor(_) end
function IsKeyDown(_) return false end
function Copy(_) end
function Paste() return "" end
function GetTime() return math.floor((os.clock() - _startClock) * 1000) end
function GetScriptPath() return _G.POB_BRIDGE_SCRIPT_PATH or "." end
function GetRuntimePath() return _G.POB_BRIDGE_SCRIPT_PATH or "." end
function GetUserPath() return _G.POB_BRIDGE_USER_PATH or (_G.POB_BRIDGE_SCRIPT_PATH or ".") end
function MakeDir(_) return true end
function RemoveDir(_) return true end
function SetWorkDir(_) end
function GetWorkDir() return _G.POB_BRIDGE_SCRIPT_PATH or "." end
function LaunchSubScript(...) return 0 end
function AbortSubScript(_) end
function IsSubScriptRunning(_) return false end
function GetCloudProvider(_) return nil, nil, nil end
function IsDebuggerPresent() return false end

function LoadModule(fileName, ...)
  if not fileName:match("%.lua$") then fileName = fileName .. ".lua" end
  local func, err = loadfile(fileName)
  if func then return func(...) end
  error("LoadModule() error loading '" .. fileName .. "': " .. tostring(err))
end

function PLoadModule(fileName, ...)
  if not fileName:match("%.lua$") then fileName = fileName .. ".lua" end
  local func, err = loadfile(fileName)
  if func then return PCall(func, ...) end
  return "PLoadModule() error loading '" .. fileName .. "': " .. tostring(err)
end

function PCall(func, ...)
  local ret = { pcall(func, ...) }
  if ret[1] then
    table.remove(ret, 1)
    return nil, unpack(ret)
  else
    return ret[2]
  end
end

function ConPrintf(fmt, ...)
  if fmt then
    local ok, msg = pcall(string.format, fmt, ...)
    table.insert(_logs, ok and msg or tostring(fmt))
  end
end
function ConPrintTable(_) end
function ConExecute(_) end
function ConClear() end
function SpawnProcess(_, _) end
function OpenURL(_) end
function SetProfiling(_) end
function Restart() end
function Exit() end
function TakeScreenshot() end
function GetScreenSize() return 1920, 1080 end
function GetVirtualScreenSize() return 1920, 1080 end
function GetScreenScale() return 1 end
function GetDPIScaleOverridePercent() return 100 end
function SetDPIScaleOverridePercent(_) end
function SetClearColor(_, _, _, _) end
function SetDrawLayer(_, _) end
function SetViewport(_, _, _, _) end
function SetDrawColor(_, _, _, _) end
function DrawImage(_, _, _, _, _, _, _, _, _) end
function DrawImageQuad(...) end
function DrawString(_, _, _, _, _, _) end
function DrawStringWidth(height, _, text) return #(text or "") * (height or 12) * 0.5 end
function DrawStringCursorIndex(_, _, _, _, _) return 1 end
function StripEscapes(text) return (text or ""):gsub("%^%d", ""):gsub("%^x%x%x%x%x%x%x", "") end
function GetAsyncCount() return 0 end
function RenderInit(_) end
function NewImageHandle()
  return {
    Load = function() end,
    Unload = function() end,
    IsValid = function() return false end,
    IsLoading = function() return false end,
    SetLoadingPriority = function() end,
    ImageSize = function() return 0, 0 end,
  }
end
function NewFileSearch(_, _) return nil end

-- 3. Minimal JSON encoder
local function json_escape(s)
  return tostring(s)
    :gsub("\\", "\\\\")
    :gsub('"', '\\"')
    :gsub("\n", "\\n")
    :gsub("\r", "\\r")
    :gsub("\t", "\\t")
end

local function to_json(val)
  local t = type(val)
  if val == nil then return "null" end
  if t == "boolean" then return val and "true" or "false" end
  if t == "number" then
    if val ~= val or val == math.huge or val == -math.huge then return "null" end
    return tostring(val)
  end
  if t == "string" then return '"' .. json_escape(val) .. '"' end
  if t == "table" then
    local is_arr = true
    local max_i = 0
    for k, _ in pairs(val) do
      if type(k) ~= "number" or k < 1 or math.floor(k) ~= k then
        is_arr = false
        break
      end
      if k > max_i then max_i = k end
    end
    if is_arr and max_i > 0 then
      local parts = {}
      for i = 1, max_i do parts[i] = to_json(val[i]) end
      return "[" .. table.concat(parts, ",") .. "]"
    else
      local parts = {}
      for k, v in pairs(val) do
        if type(k) == "string" or type(k) == "number" then
          table.insert(parts, '"' .. json_escape(k) .. '":' .. to_json(v))
        end
      end
      return "{" .. table.concat(parts, ",") .. "}"
    end
  end
  return "null"
end

-- 4. Helpers to extract clean metrics from build.calcsTab.mainOutput
local function pick_dps(out)
  if not out then return 0 end
  if out.FullDPS and out.FullDPS > 0 then return out.FullDPS end
  if out.CombinedDPS and out.CombinedDPS > 0 then return out.CombinedDPS end
  if out.TotalDPS and out.TotalDPS > 0 then return out.TotalDPS end
  return out.TotalDotDPS or 0
end

local function extract_metrics(build, out)
  local env = build.calcsTab and build.calcsTab.mainEnv
  local activeSkillName = ""
  if env and env.player and env.player.mainSkill and env.player.mainSkill.activeEffect and env.player.mainSkill.activeEffect.grantedEffect then
    activeSkillName = env.player.mainSkill.activeEffect.grantedEffect.name or ""
  end
  return {
    active_skill = activeSkillName,
    offense = {
      EffectiveDPS = pick_dps(out),
      FullDPS = out.FullDPS or 0,
      CombinedDPS = out.CombinedDPS or 0,
      TotalDPS = out.TotalDPS or 0,
      TotalDotDPS = out.TotalDotDPS or 0,
      AverageDamage = out.AverageDamage or 0,
      Speed = out.Speed or 0,
      CritChance = out.CritChance or 0,
      CritMultiplier = out.CritMultiplier or 0,
      HitChance = out.HitChance or 0,
    },
    defense = {
      Life = out.Life or 0,
      LifeRegenRecovery = out.LifeRegenRecovery or 0,
      EnergyShield = out.EnergyShield or 0,
      Mana = out.Mana or 0,
      ManaRegenRecovery = out.ManaRegenRecovery or 0,
      Spirit = out.Spirit or 0,
      SpiritUnreserved = out.SpiritUnreserved or 0,
      Armour = out.Armour or 0,
      Evasion = out.Evasion or 0,
      BlockChance = out.BlockChance or 0,
      FireResist = out.FireResist or 0,
      ColdResist = out.ColdResist or 0,
      LightningResist = out.LightningResist or 0,
      ChaosResist = out.ChaosResist or 0,
      TotalEHP = out.TotalEHP or 0,
      PhysicalMaximumHitTaken = out.PhysicalMaximumHitTaken or 0,
      FireMaximumHitTaken = out.FireMaximumHitTaken or 0,
      ColdMaximumHitTaken = out.ColdMaximumHitTaken or 0,
      LightningMaximumHitTaken = out.LightningMaximumHitTaken or 0,
      ChaosMaximumHitTaken = out.ChaosMaximumHitTaken or 0,
    },
    attributes = {
      Str = out.Str or 0,
      ReqStr = out.ReqStr or 0,
      Dex = out.Dex or 0,
      ReqDex = out.ReqDex or 0,
      Int = out.Int or 0,
      ReqInt = out.ReqInt or 0,
    },
  }
end

local function bootstrap_build(xmlText)
  dofile("Launch.lua")
  if not mainObject then
    return nil, "Launch.lua did not register mainObject"
  end
  mainObject.continuousIntegrationMode = true
  mainObject:OnInit()
  mainObject:OnFrame()
  if not mainObject.main or not mainObject.main.modes or not mainObject.main.modes["BUILD"] then
    return nil, "PoB Main BUILD mode unavailable: " .. tostring(mainObject.promptMsg)
  end
  mainObject.main:SetMode("BUILD", false, "RouteA_Calc", xmlText)
  for _ = 1, 6 do
    mainObject:OnFrame()
  end
  local build = mainObject.main.modes["BUILD"]
  if not build or not build.calcsTab or not build.calcsTab.mainOutput then
    return nil, "Build calculation output missing: " .. tostring(mainObject.promptMsg)
  end
  return build, nil
end

local function pct_delta(after_v, before_v)
  if not before_v or before_v == 0 then return 0 end
  return math.floor(((after_v - before_v) / before_v) * 10000 + 0.5) / 100
end

-- Mode 1: Full Build Snapshot (calc)
function POB_BRIDGE_RUN_XML(xmlText)
  local build, err = bootstrap_build(xmlText)
  if not build then return to_json({ ok = false, error = err, logs = _logs }) end

  local m = extract_metrics(build, build.calcsTab.mainOutput)
  local items = {}
  if build.itemsTab and build.itemsTab.slots then
    for slotName, slot in pairs(build.itemsTab.slots) do
      if slot.selItemId and slot.selItemId > 0 and build.itemsTab.items[slot.selItemId] then
        local it = build.itemsTab.items[slot.selItemId]
        items[slotName] = { name = it.name or it.title or "", rarity = it.rarity or "" }
      end
    end
  end

  return to_json({
    ok = true,
    mode = "calc",
    engine = "RouteA-OfficialPoB-LuaJIT",
    pob_version = launch and launch.versionNumber or "?",
    tree_version = build.spec and build.spec.treeVersion or "?",
    class_name = build.spec and build.spec.curClassName or "",
    ascendancy_name = build.spec and build.spec.curAscendClassName or "",
    character_level = build.characterLevel or 1,
    active_skill = m.active_skill,
    offense = m.offense,
    defense = m.defense,
    attributes = m.attributes,
    equipped_items = items,
  })
end

-- Mode 2: What-If Delta Calculation (custom mod lines injected into configTab.input.customMods)
function POB_BRIDGE_WHATIF(xmlText, extraModsText)
  local build, err = bootstrap_build(xmlText)
  if not build then return to_json({ ok = false, error = err, logs = _logs }) end

  local before_m = extract_metrics(build, build.calcsTab.mainOutput)
  local prev_custom = (build.configTab and build.configTab.input and build.configTab.input.customMods) or ""
  if build.configTab and build.configTab.input then
    build.configTab.input.customMods = (prev_custom ~= "" and (prev_custom .. "\n") or "") .. (extraModsText or "")
    if build.configTab.BuildModList then build.configTab:BuildModList() end
  end
  build.buildFlag = true
  for _ = 1, 3 do mainObject:OnFrame() end

  local after_m = extract_metrics(build, build.calcsTab.mainOutput)
  local b_dps, a_dps = before_m.offense.EffectiveDPS, after_m.offense.EffectiveDPS
  local b_ehp, a_ehp = before_m.defense.TotalEHP, after_m.defense.TotalEHP

  return to_json({
    ok = true,
    mode = "whatif",
    engine = "RouteA-OfficialPoB-LuaJIT",
    pob_version = launch and launch.versionNumber or "?",
    tree_version = build.spec and build.spec.treeVersion or "?",
    injected_mods = extraModsText or "",
    before = before_m,
    after = after_m,
    delta = {
      dps_abs = a_dps - b_dps,
      dps_pct = pct_delta(a_dps, b_dps),
      ehp_abs = a_ehp - b_ehp,
      ehp_pct = pct_delta(a_ehp, b_ehp),
      life_abs = after_m.defense.Life - before_m.defense.Life,
      es_abs = after_m.defense.EnergyShield - before_m.defense.EnergyShield,
      mana_abs = after_m.defense.Mana - before_m.defense.Mana,
    },
  })
end

-- Mode 3: Anoint / Notable Pareto Ranking (uses official PoB GetNodeCalculator)
function POB_BRIDGE_ANOINT_RANK(xmlText, sortBy, topN)
  local build, err = bootstrap_build(xmlText)
  if not build then return to_json({ ok = false, error = err, logs = _logs }) end

  local base_out = build.calcsTab.mainOutput
  local base_dps = pick_dps(base_out)
  local base_ehp = base_out.TotalEHP or 0

  local calcFunc, _ = build.calcsTab:GetMiscCalculator()
  if not calcFunc then
    return to_json({ ok = false, error = "GetMiscCalculator unavailable on this PoB build" })
  end

  local ranked = {}
  local spec = build.spec
  local scanned = 0
  if spec and spec.nodes then
    for _, node in pairs(spec.nodes) do
      if node.type == "Notable" and not node.alloc and not node.ascendancyName and node.dn and node.dn ~= "" then
        scanned = scanned + 1
        local ok_c, out = pcall(calcFunc, { addNodes = { [node] = true } })
        if ok_c and out then
          local n_dps = pick_dps(out)
          local n_ehp = out.TotalEHP or 0
          local d_pct = pct_delta(n_dps, base_dps)
          local e_pct = pct_delta(n_ehp, base_ehp)
          if d_pct > 0.01 or e_pct > 0.01 then
            local sd_str = ""
            if node.sd and type(node.sd) == "table" then
              sd_str = table.concat(node.sd, "; ")
            end
            table.insert(ranked, {
              name = node.dn,
              dps_pct = d_pct,
              ehp_pct = e_pct,
              dps_after = n_dps,
              ehp_after = n_ehp,
              stats = sd_str,
            })
          end
        end
      end
    end
  end

  local by_ehp = (sortBy == "ehp")
  table.sort(ranked, function(a, b)
    if by_ehp then
      if a.ehp_pct ~= b.ehp_pct then return a.ehp_pct > b.ehp_pct end
      return a.dps_pct > b.dps_pct
    else
      if a.dps_pct ~= b.dps_pct then return a.dps_pct > b.dps_pct end
      return a.ehp_pct > b.ehp_pct
    end
  end)

  local limit = tonumber(topN) or 15
  local top_list = {}
  for i = 1, math.min(limit, #ranked) do
    top_list[i] = ranked[i]
  end

  return to_json({
    ok = true,
    mode = "anoint-rank",
    engine = "RouteA-OfficialPoB-LuaJIT",
    pob_version = launch and launch.versionNumber or "?",
    tree_version = build.spec and build.spec.treeVersion or "?",
    sort_by = by_ehp and "ehp" or "dps",
    scanned_notables = scanned,
    base_dps = base_dps,
    base_ehp = base_ehp,
    top = top_list,
  })
end
