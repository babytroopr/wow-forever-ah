-- Wowah Loot: records what you loot.
-- Gathering only: everything goes into the saved variable WowahLootDB, which the game writes to
-- WTF\Account\<account>\SavedVariables\WowahLoot.lua on logout or /reload.
--
-- WowahLootDB = {
--   version = 1,
--   chars = { ["Name-Realm"] = {
--     loot = { { t, mapID, x, y, zone, subzone, fishing, spell, money,
--                sources = { { kind, id, name, level, items = { { id, n, q } } } } } },
--     received = { { t, id, n, how, window } },
--     used = { { t, id, n, how, zone } },
--   } },
-- }
-- loot: one entry per loot window. kind is the source's GUID type ("Creature", "GameObject" for herbs,
--   ore and chests, "Item" for containers you open). spell is your last cast within a few seconds
--   (Skinning, Herb Gathering, Mining, Fishing, Opening...; the spell ID if its name can't be read).
--   money is the coin that arrived from it.
-- received: every item that lands in your bags with a chat message: how = "loot", "pushed" (quest
--   rewards, mail, trades) or "created" (crafting); window = the loot or interaction window open then.
-- used: consumables you use from your bags (food, drink, potions, scrolls...; how = "used") and
--   items you destroy (how = "destroyed"). Uses while a vendor, bank, mail, trade or auction window
--   is open are left out: there, using an item sells, stores or attaches it.

local SPELL_SECONDS = 5   -- a cast this recent counts as how the loot window was opened
local MONEY_SECONDS = 3   -- coin arriving this soon after a loot window belongs to it

local char
local current               -- entry for the open loot window
local lastLoot, lastLootAt  -- for coin that arrives after the window closes
local lastSpell, lastSpellAt
local openWindow            -- "loot", "merchant", "mail", ... for received items

local function now() return GetServerTime() end

local function charKey()
    local name = UnitName("player")
    local realm = GetNormalizedRealmName and GetNormalizedRealmName()
    if not realm or realm == "" then realm = (GetRealmName() or ""):gsub("%s", "") end
    return (name or "?") .. "-" .. (realm ~= "" and realm or "?")
end

local function itemIdFromLink(link)
    return link and tonumber(link:match("item:(%d+)")) or nil
end

local function guidInfo(guid)
    if not guid then return nil, nil end
    local kind, _, _, _, _, id = strsplit("-", guid)
    if kind == "Item" then return kind, nil end
    return kind, tonumber(id)
end

local function position()
    local mapID = C_Map.GetBestMapForUnit("player")
    local x, y
    if mapID then
        local pos = C_Map.GetPlayerMapPosition(mapID, "player")
        if pos then
            x, y = pos:GetXY()
            x, y = math.floor(x * 10000 + 0.5) / 10000, math.floor(y * 10000 + 0.5) / 10000
        end
    end
    return mapID, x, y
end

-- name and level are only known when the source is your target or mouseover
local function describe(guid)
    for _, unit in ipairs({ "target", "mouseover" }) do
        if UnitGUID(unit) == guid then return UnitName(unit), UnitLevel(unit) end
    end
    return nil, nil
end

local function readLootWindow()
    local entry = { t = now(), sources = {} }
    entry.mapID, entry.x, entry.y = position()
    entry.zone, entry.subzone = GetZoneText(), GetSubZoneText()
    entry.fishing = IsFishingLoot and IsFishingLoot() or nil
    if lastSpell and GetTime() - lastSpellAt <= SPELL_SECONDS then entry.spell = lastSpell end

    local byGuid = {}
    local function source(guid)
        local key = guid or "?"
        if not byGuid[key] then
            local kind, id = guidInfo(guid)
            local name, level = describe(guid)
            byGuid[key] = { kind = kind, id = id, name = name, level = level, items = {} }
            table.insert(entry.sources, byGuid[key])
        end
        return byGuid[key]
    end

    for slot = 1, GetNumLootItems() do
        local slotType = GetLootSlotType(slot)
        if slotType == (Enum and Enum.LootSlotType and Enum.LootSlotType.Item or 1) then
            local _, _, quantity, _, quality = GetLootSlotInfo(slot)
            local id = itemIdFromLink(GetLootSlotLink(slot))
            -- one slot can be shared by several corpses (area loot); GetLootSourceInfo lists them
            local info = GetLootSourceInfo and { GetLootSourceInfo(slot) } or {}
            if #info >= 2 then
                for i = 1, #info, 2 do
                    table.insert(source(info[i]).items, { id = id, n = info[i + 1], q = quality })
                end
            else
                table.insert(source(UnitGUID("target")).items, { id = id, n = quantity, q = quality })
            end
        elseif slotType ~= nil and GetLootSourceInfo then
            -- coin or currency slot: register its source(s) even when it has no items
            local info = { GetLootSourceInfo(slot) }
            for i = 1, #info, 2 do source(info[i]) end
        end
    end
    if #entry.sources == 0 then source(UnitGUID("target")) end
    return entry
end

-- items received, from the localized chat messages
local RECEIVED = {}
local function addPattern(fmt, how, multiple)
    if type(fmt) ~= "string" then return end
    local p = fmt:gsub("([%%%(%)%.%+%-%*%?%[%]%^%$])", "%%%1")  -- escape pattern characters, including %
    p = p:gsub("%%%%s", "(.+)"):gsub("%%%%d", "(%%d+)")
    table.insert(RECEIVED, { pattern = "^" .. p .. "$", how = how, multiple = multiple })
end
-- multiple-count patterns first: the single ones would also match them
addPattern(LOOT_ITEM_SELF_MULTIPLE, "loot", true)
addPattern(LOOT_ITEM_PUSHED_SELF_MULTIPLE, "pushed", true)
addPattern(LOOT_ITEM_CREATED_SELF_MULTIPLE, "created", true)
addPattern(LOOT_ITEM_SELF, "loot")
addPattern(LOOT_ITEM_PUSHED_SELF, "pushed")
addPattern(LOOT_ITEM_CREATED_SELF, "created")

local function onLootMessage(msg)
    for _, r in ipairs(RECEIVED) do
        local link, n = msg:match(r.pattern)
        if link then
            table.insert(char.received, {
                t = now(), id = itemIdFromLink(link), n = tonumber(n) or 1, how = r.how, window = openWindow,
            })
            return
        end
    end
end

-- which window is open, for received items
local WINDOW_EVENTS = {
    MERCHANT_SHOW = "merchant", MERCHANT_CLOSED = false, MAIL_SHOW = "mail", TRADE_SHOW = "trade",
    TRADE_CLOSED = false, AUCTION_HOUSE_SHOW = "auction", AUCTION_HOUSE_CLOSED = false,
    QUEST_COMPLETE = "quest", QUEST_FINISHED = false, BANKFRAME_OPENED = "bank", BANKFRAME_CLOSED = false,
}

-- Forever never fires MAIL_CLOSED (and may skip other close events), so also follow the general
-- interaction-window events, which report both opening and closing.
local INTERACTION = {}
if Enum and Enum.PlayerInteractionType then
    local names = { Merchant = "merchant", MailInfo = "mail", Auctioneer = "auction", TradePartner = "trade",
                    Banker = "bank", Trainer = "trainer", QuestGiver = "quest", Gossip = "gossip" }
    for key, win in pairs(names) do
        local value = Enum.PlayerInteractionType[key]
        if value then INTERACTION[value] = win end
    end
end

-- spell name: GetSpellInfo is missing in Forever, C_Spell is the modern way
local function spellName(spellID)
    if C_Spell and C_Spell.GetSpellName then
        local name = C_Spell.GetSpellName(spellID)
        if name then return name end
    end
    if C_Spell and C_Spell.GetSpellInfo then
        local info = C_Spell.GetSpellInfo(spellID)
        if type(info) == "table" and info.name then return info.name end
    end
    if GetSpellInfo then
        local name = GetSpellInfo(spellID)
        if name then return name end
    end
    return spellID
end

-- ---------- items used or destroyed ----------

local NOT_A_USE = { merchant = true, bank = true, mail = true, trade = true, auction = true }
local CONSUMABLE = 0          -- item class "Consumable"
local picked                  -- { id, n } of the last item picked up from the bags

local function slotItem(bag, slot)
    if C_Container and C_Container.GetContainerItemInfo then
        local info = C_Container.GetContainerItemInfo(bag, slot)
        if info then return info.itemID, info.stackCount end
        return nil
    end
    local _, count, _, _, _, _, link, _, _, id = GetContainerItemInfo(bag, slot)
    return id or itemIdFromLink(link), count
end

local function recordUse(id, n, how)
    if not (char and id) then return end
    char.used = char.used or {}
    table.insert(char.used, { t = now(), id = id, n = n or 1, how = how, zone = GetRealZoneText() })
end

local function onUse(bag, slot)
    if NOT_A_USE[openWindow or ""] then return end
    local id = slotItem(bag, slot)
    if not id then return end
    local classID = select(6, GetItemInfoInstant(id))
    if classID == CONSUMABLE then recordUse(id, 1, "used") end
end

local function onPickup(bag, slot)
    local id, n = slotItem(bag, slot)
    picked = id and { id = id, n = n or 1 } or nil
end

local function onDelete()
    -- runs after the delete, when the cursor is already empty: the item is the one last picked up
    if picked then recordUse(picked.id, picked.n, "destroyed") end
    picked = nil
end

-- hooksecurefunc runs after the game's own function (and never taints it); the slot still holds the
-- item at that point for a use (the stack shrinks a moment later).
local function hookUse(tbl, name, fn)
    if tbl and tbl[name] then hooksecurefunc(tbl, name, fn) end
end
if C_Container and C_Container.UseContainerItem then
    hookUse(C_Container, "UseContainerItem", onUse)
    hookUse(C_Container, "PickupContainerItem", onPickup)
else
    hookUse(_G, "UseContainerItem", onUse)
    hookUse(_G, "PickupContainerItem", onPickup)
end
hookUse(_G, "DeleteCursorItem", onDelete)

local money = 0
local frame = CreateFrame("Frame")
for _, e in ipairs({ "PLAYER_LOGIN", "LOOT_READY", "LOOT_CLOSED", "PLAYER_MONEY", "CHAT_MSG_LOOT",
                     "UNIT_SPELLCAST_SUCCEEDED" }) do
    frame:RegisterEvent(e)
end
for e in pairs(WINDOW_EVENTS) do pcall(frame.RegisterEvent, frame, e) end
if next(INTERACTION) then
    frame:RegisterEvent("PLAYER_INTERACTION_MANAGER_FRAME_SHOW")
    frame:RegisterEvent("PLAYER_INTERACTION_MANAGER_FRAME_HIDE")
end

frame:SetScript("OnEvent", function(_, event, ...)
    if event == "PLAYER_LOGIN" then
        WowahLootDB = WowahLootDB or { version = 1, chars = {} }
        local key = charKey()
        WowahLootDB.chars[key] = WowahLootDB.chars[key] or { loot = {}, received = {} }
        char = WowahLootDB.chars[key]
        money = GetMoney()
    elseif not char then
        return
    elseif event == "LOOT_READY" then
        if not current then  -- LOOT_READY can fire more than once per window
            current = readLootWindow()
            table.insert(char.loot, current)
            openWindow = "loot"
        end
    elseif event == "LOOT_CLOSED" then
        if current then lastLoot, lastLootAt = current, GetTime() end
        current = nil
        if openWindow == "loot" then openWindow = nil end
    elseif event == "PLAYER_MONEY" then
        local m = GetMoney()
        local gain = m - money
        money = m
        local target = current or (lastLoot and GetTime() - lastLootAt <= MONEY_SECONDS and lastLoot)
        if gain > 0 and target then target.money = (target.money or 0) + gain end
    elseif event == "CHAT_MSG_LOOT" then
        onLootMessage(...)
    elseif event == "UNIT_SPELLCAST_SUCCEEDED" then
        local unit, _, spellID = ...
        if unit == "player" then
            lastSpell, lastSpellAt = spellName(spellID), GetTime()
        end
    elseif event == "PLAYER_INTERACTION_MANAGER_FRAME_SHOW" then
        local win = INTERACTION[(...)]
        if win then openWindow = win end
    elseif event == "PLAYER_INTERACTION_MANAGER_FRAME_HIDE" then
        local win = INTERACTION[(...)]
        if win and openWindow == win then openWindow = nil end
    elseif WINDOW_EVENTS[event] ~= nil then
        openWindow = WINDOW_EVENTS[event] or nil
    end
end)

SLASH_WOWAHLOOT1 = "/wloot"
SlashCmdList.WOWAHLOOT = function()
    if not char then print("|cff66bbffWowahLoot|r: not ready yet.") return end
    print(("|cff66bbffWowahLoot|r: %d loot windows, %d received and %d used items recorded. Saved on logout or /reload.")
        :format(#char.loot, #char.received, #(char.used or {})))
end
