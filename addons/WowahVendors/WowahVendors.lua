-- Wowah Vendors: records what vendors sell, where they stand, and their limited stock.
-- Gathering only: everything goes into the saved variable WowahVendorsDB, which the game writes to
-- WTF\Account\<account>\SavedVariables\WowahVendors.lua on logout or /reload.
--
-- WowahVendorsDB = {
--   version  = 1,
--   sessions = { { t, build, faction, reps = { [factionID] = standingID } } }, 
--   vendors  = { [npcID] = { name, mapID, x, y, zone, subzone, firstSeen, lastSeen, visits } },
--   visits   = { { t, npc, s = session index, mapID, x, y,
--                  items = { { id, price, stack, avail, cost = { { id | currency, n } } } } } },
-- }
-- price in copper, as shown (includes any reputation discount); avail = -1 means unlimited.
-- Positions are the player's position while talking to the vendor (map coordinates 0-1).
-- No character or account names are stored.

local ADDON = ...
local DEDUP_SECONDS = 300  -- a repeat visit with identical stock within this time is not stored again

local db
local sessionIndex      -- index into db.sessions for the current reputation state
local repsDirty = true
local lastByNpc = {}    -- npcID -> { t, signature } of the last stored visit

local function round(v, places)
    local m = 10 ^ places
    return math.floor(v * m + 0.5) / m
end

local function npcIdFromGuid(guid)
    if not guid then return nil end
    local kind, _, _, _, _, id = strsplit("-", guid)
    if kind == "Creature" or kind == "Vehicle" then return tonumber(id) end
    return nil
end

local function itemIdFromLink(link)
    return link and tonumber(link:match("item:(%d+)")) or nil
end

local function currencyIdFromLink(link)
    return link and tonumber(link:match("currency:(%d+)")) or nil
end

-- Reputation standings: they change the prices vendors show.
local function readReps()
    local reps = {}
    if C_Reputation and C_Reputation.GetNumFactions and C_Reputation.GetFactionDataByIndex then
        for i = 1, C_Reputation.GetNumFactions() do
            local f = C_Reputation.GetFactionDataByIndex(i)
            if f and not f.isHeader and f.factionID then reps[f.factionID] = f.reaction end
        end
    elseif GetNumFactions then
        for i = 1, GetNumFactions() do
            local _, _, standingID, _, _, _, _, _, isHeader, _, _, _, _, factionID = GetFactionInfo(i)
            if not isHeader and factionID then reps[factionID] = standingID end
        end
    end
    return reps
end

local function currentSession()
    if repsDirty or not sessionIndex then
        local _, build = GetBuildInfo()
        table.insert(db.sessions, {
            t = GetServerTime(), build = build, faction = UnitFactionGroup("player"), reps = readReps(),
        })
        sessionIndex = #db.sessions
        repsDirty = false
    end
    return sessionIndex
end

local function readItem(i)
    local price, stack, avail
    if C_MerchantFrame and C_MerchantFrame.GetItemInfo then
        local info = C_MerchantFrame.GetItemInfo(i)
        if not info then return nil end
        price, stack, avail = info.price, info.stackCount, info.numAvailable
    else
        local _, _, p, q, n = GetMerchantItemInfo(i)
        price, stack, avail = p, q, n
    end
    local id = (GetMerchantItemID and GetMerchantItemID(i)) or itemIdFromLink(GetMerchantItemLink(i))
    if not id then return nil end
    local item = { id = id, price = price or 0, stack = stack or 1, avail = avail or -1 }
    -- extended cost: tokens, items or currencies instead of (or besides) gold
    local nCosts = GetMerchantItemCostInfo and GetMerchantItemCostInfo(i) or 0
    if nCosts and nCosts > 0 then
        item.cost = {}
        for c = 1, nCosts do
            local _, value, link, currencyName = GetMerchantItemCostItem(i, c)
            local entry = { n = value }
            entry.id = itemIdFromLink(link)
            if not entry.id then entry.currency = currencyIdFromLink(link) or currencyName end
            table.insert(item.cost, entry)
        end
    end
    return item
end

local function signature(items)
    local parts = {}
    for _, it in ipairs(items) do parts[#parts + 1] = it.id .. ":" .. it.price .. ":" .. it.avail end
    return table.concat(parts, ",")
end

local function scan(isRetry)
    if not db then return end
    local npc = npcIdFromGuid(UnitGUID("npc"))
    if not npc then return end
    local n = GetMerchantNumItems() or 0
    local items, missing = {}, 0
    for i = 1, n do
        local it = readItem(i)
        if it then items[#items + 1] = it else missing = missing + 1 end
    end
    if missing > 0 and not isRetry then  -- item data not loaded yet; try once more shortly
        C_Timer.After(1, function() scan(true) end)
        return
    end
    if #items == 0 then return end

    local now = GetServerTime()
    local sig = signature(items)
    local last = lastByNpc[npc]
    if last and now - last.t < DEDUP_SECONDS and last.sig == sig then return end
    lastByNpc[npc] = { t = now, sig = sig }

    local mapID = C_Map.GetBestMapForUnit("player")
    local x, y
    if mapID then
        local pos = C_Map.GetPlayerMapPosition(mapID, "player")
        if pos then
            x, y = pos:GetXY()
            x, y = round(x, 4), round(y, 4)
        end
    end

    table.insert(db.visits, {
        t = now, npc = npc, s = currentSession(), mapID = mapID, x = x, y = y, items = items,
    })

    local v = db.vendors[npc]
    local isNew = not v
    if isNew then
        v = { firstSeen = now, visits = 0 }
        db.vendors[npc] = v
    end
    v.name, v.mapID, v.x, v.y = UnitName("npc"), mapID, x, y
    v.zone, v.subzone = GetZoneText(), GetSubZoneText()
    v.lastSeen, v.visits = now, v.visits + 1

    if isNew then
        print(("|cff66bbffWowahVendors|r: recorded %s, %d items"):format(v.name or "?", #items))
    end
    if missing > 0 then
        print(("|cff66bbffWowahVendors|r: %d item(s) at %s couldn't be read"):format(missing, v.name or "?"))
    end
end

local frame = CreateFrame("Frame")
frame:RegisterEvent("ADDON_LOADED")
frame:RegisterEvent("MERCHANT_SHOW")
frame:RegisterEvent("UPDATE_FACTION")
frame:SetScript("OnEvent", function(_, event, arg1)
    if event == "ADDON_LOADED" and arg1 == ADDON then
        WowahVendorsDB = WowahVendorsDB or {}
        db = WowahVendorsDB
        db.version = 1
        db.sessions = db.sessions or {}
        db.vendors = db.vendors or {}
        db.visits = db.visits or {}
    elseif event == "MERCHANT_SHOW" then
        C_Timer.After(0.3, function() scan(false) end)
    elseif event == "UPDATE_FACTION" then
        repsDirty = true
    end
end)

SLASH_WOWAHVENDORS1 = "/wv"
SlashCmdList.WOWAHVENDORS = function()
    if not db then return end
    local vendors = 0
    for _ in pairs(db.vendors) do vendors = vendors + 1 end
    print(("|cff66bbffWowahVendors|r: %d vendors, %d visits recorded. Saved on logout or /reload.")
        :format(vendors, #db.visits))
end
