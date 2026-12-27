-- Wowah Items: asks the game for the name, category and vendor price of a list of item IDs.
-- Gathering only: everything goes into the saved variable WowahItemsDB, which the game writes to
-- WTF\Account\<account>\SavedVariables\WowahItems.lua on logout or /reload.
--
-- The IDs come from ItemIDs.lua next to this file, which isn't in the repository. Make your own:
--   local _, ns = ...
--   ns.ids = { 4470, 4400 }
--
-- WowahItemsDB = {
--   version = 1,
--   items   = { [itemID] = { t, build, locale, name, quality, class, subclass, classID, subclassID, sell } },
--   unknown = { [itemID] = build },   -- the game didn't answer; asked again after a game update or /witems retry
-- }
-- sell = what a vendor pays for one, in copper (0 = vendors don't buy it).

local ADDON, ns = ...
local START_DELAY = 10   -- seconds after logging in
local BATCH = 5          -- items asked per tick
local TICK = 0.5         -- seconds between ticks
local ROUNDS = 3         -- times an item is asked before it counts as unknown
local LAST_WAIT = 5      -- seconds to wait for answers after each round

local db, build
local running = false

local function say(text, ...)
    print("|cff66bbffWowahItems|r: " .. text:format(...))
end

local function getInfo(id)
    local get = (C_Item and C_Item.GetItemInfo) or GetItemInfo
    return get(id)
end

local function request(id)
    if C_Item and C_Item.RequestLoadItemDataByID then
        C_Item.RequestLoadItemDataByID(id)
    end
end

-- Stores the item if the game has its data now. The first look also makes the game load it.
local function record(id)
    local name, _, quality, _, _, class, subclass, _, _, _, sell, classID, subclassID = getInfo(id)
    if not name or name == "" then return false end
    db.items[id] = {
        t = GetServerTime(), build = build, locale = GetLocale(), name = name, quality = quality,
        class = class, subclass = subclass, classID = classID, subclassID = subclassID, sell = sell,
    }
    db.unknown[id] = nil
    return true
end

local function todo()
    local ids = {}
    for _, id in ipairs(ns.ids or {}) do
        if not db.items[id] and db.unknown[id] ~= build then ids[#ids + 1] = id end
    end
    return ids
end

local function count(t)
    local n = 0
    for _ in pairs(t) do n = n + 1 end
    return n
end

local function finish(asked, left)
    for _, id in ipairs(left) do db.unknown[id] = build end
    running = false
    say("%d of %d items recorded, %d unknown to the game. Type /reload to save them.", asked - #left, asked, #left)
end

local function runRound(ids, round, asked)
    local i = 0
    local ticker
    ticker = C_Timer.NewTicker(TICK, function()
        for _ = 1, BATCH do
            i = i + 1
            local id = ids[i]
            if not id then break end
            if not record(id) then request(id) end
        end
        if i < #ids then return end
        ticker:Cancel()
        C_Timer.After(LAST_WAIT, function()
            local left = {}
            for _, id in ipairs(ids) do
                if not db.items[id] and not record(id) then left[#left + 1] = id end
            end
            if #left > 0 and round < ROUNDS then
                runRound(left, round + 1, asked)
            else
                finish(asked, left)
            end
        end)
    end)
end

local function start()
    if running or not db then return end
    local ids = todo()
    if #ids == 0 then return end
    running = true
    say("asking the game about %d items, about %d seconds.", #ids, math.ceil(#ids / BATCH * TICK) + LAST_WAIT)
    runRound(ids, 1, #ids)
end

local frame = CreateFrame("Frame")
frame:RegisterEvent("ADDON_LOADED")
frame:RegisterEvent("PLAYER_LOGIN")
frame:SetScript("OnEvent", function(_, event, arg1)
    if event == "ADDON_LOADED" and arg1 == ADDON then
        WowahItemsDB = WowahItemsDB or {}
        db = WowahItemsDB
        db.version = 1
        db.items = db.items or {}
        db.unknown = db.unknown or {}
        build = select(2, GetBuildInfo())
    elseif event == "PLAYER_LOGIN" then
        C_Timer.After(START_DELAY, start)
    end
end)

SLASH_WOWAHITEMS1 = "/witems"
SlashCmdList.WOWAHITEMS = function(msg)
    if not db then return end
    if running then
        say("still asking: %d recorded so far.", count(db.items))
        return
    end
    if msg and msg:lower():match("^%s*retry%s*$") then db.unknown = {} end
    say("%d items recorded, %d unknown to the game, %d to ask. Saved on logout or /reload.",
        count(db.items), count(db.unknown), #todo())
    start()
end
