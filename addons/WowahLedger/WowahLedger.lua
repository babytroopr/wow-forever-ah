-- Wowah Ledger: records money movements, auction house activity and holdings.
-- Gathering only: everything goes into the saved variable WowahLedgerDB, which the game writes to
-- WTF\Account\<account>\SavedVariables\WowahLedger.lua on logout or /reload.
--
-- WowahLedgerDB = { version = 1, chars = { ["Name-Realm"] = {
--   faction, money,                                  -- last known balance (copper)
--   ledger    = { { t, d, m, ctx, k, item, n, info } },-- every gold change: d = change, m = balance after,
--                                                    -- ctx = open window (vendor, mail, auction, trade,
--                                                    -- trainer, taxi, loot, quest, bank, gossip, other,
--                                                    -- offline), k = specific action if known
--   ahMail    = { { t, kind, subject, item, itemId, n, player, bid, buyout, deposit, cut, money } },
--   ahActions = { { t, action, item, itemName, n, bid, buyout, unit, duration, auction } },
--   snapshots = { { t, where = "bags" | "bank" | "mail", items = { [itemID] = count }, money } },
--   inboxKnown = { { key, arrival, idx } },          -- internal: mails already recorded (idx into ahMail)
-- } } }
-- Times are server time (Unix seconds). Mail arrival times are estimated from days left.

local ADDON = ...
local PENDING_SECONDS = 5   -- how long a recorded action waits for its gold change
local GRACE_SECONDS = 3     -- a window that just closed still explains a gold change
local AH_MAIL_DAYS = 30     -- auction house mail expires after 30 days
local ARRIVAL_TOLERANCE = 90

local db, char
local money
local open, closedAt = {}, {}
local pending = {}          -- queue of { kind, item, n, info, expires }

local function now() return GetServerTime() end

local function charKey()
    local name = UnitName("player")
    local realm = GetNormalizedRealmName and GetNormalizedRealmName() or GetRealmName()
    return (name or "?") .. "-" .. (realm or "?")
end

local function itemIdFromLink(link)
    return link and tonumber(link:match("item:(%d+)")) or nil
end

-- expect: the gold this action should move (copper, unsigned), when it can be worked out. Clicking fast
-- makes the game report several purchases or sales as one gold change; expect lets them be merged.
local function push(kind, item, n, info, expect)
    table.insert(pending, { kind = kind, item = item, n = n, info = info, expect = expect,
                            expires = GetTime() + PENDING_SECONDS })
end

local function popPending()
    local t = GetTime()
    while pending[1] do
        local p = table.remove(pending, 1)
        if p.expires >= t then return p end
    end
end

local CTX_ORDER = { "auction", "mail", "vendor", "trade", "trainer", "taxi", "bank", "quest", "loot", "gossip" }

local function currentCtx()
    for _, c in ipairs(CTX_ORDER) do if open[c] then return c end end
    local best, bestT = nil, 0
    for c, t in pairs(closedAt) do
        if GetTime() - t <= GRACE_SECONDS and t > bestT then best, bestT = c, t end
    end
    return best or "other"
end

-- ---------- gold changes ----------

-- actions that may be merged into one gold change even when they're for different items
local MERGE_ANY_ITEM = { mail_money = true, mail_cod = true }

local function recordMoney(ctx)
    local m = GetMoney()
    if not money then money = m return end
    local d = m - money
    money = m
    char.money = m
    if d == 0 then return end
    local e = { t = now(), d = d, m = m, ctx = ctx or currentCtx() }
    local p = popPending()
    if p then
        e.k, e.item, e.n, e.info = p.kind, p.item, p.n, p.info
        -- one gold change covering several actions (clicking fast, or emptying the mailbox): take
        -- each next action of the same kind while the change still holds its expected amount.
        -- Vendor actions must be for the same item; mails may differ (each keeps its own info).
        if p.expect and p.expect > 0 then
            local total, n, infos = p.expect, p.n or 1, { p.info }
            while pending[1] and pending[1].kind == p.kind and pending[1].expect
                and (MERGE_ANY_ITEM[p.kind] or pending[1].item == p.item)
                and math.abs(d) >= total + pending[1].expect / 2 do
                local q = popPending()
                if not q then break end
                total, n = total + q.expect, n + (q.n or 1)
                infos[#infos + 1] = q.info
            end
            e.n = n
            if #infos > 1 and MERGE_ANY_ITEM[p.kind] then
                -- several mails: the first one's details on top (kind "mixed" if they differ), all in mails
                local first = infos[1] or {}
                local kind = first.kind
                for _, i in ipairs(infos) do if (i and i.kind) ~= kind then kind = "mixed" end end
                e.info = { kind = kind, sender = first.sender, subject = first.subject, player = first.player,
                           mails = infos }
                e.item, e.n = nil, #infos
            end
        end
    end
    table.insert(char.ledger, e)
end

-- ---------- holdings ----------

local function containerSlots(bag)
    if C_Container and C_Container.GetContainerNumSlots then return C_Container.GetContainerNumSlots(bag) or 0 end
    return GetContainerNumSlots(bag) or 0
end

local function containerItem(bag, slot)
    if C_Container and C_Container.GetContainerItemInfo then
        local info = C_Container.GetContainerItemInfo(bag, slot)
        if info then return info.itemID, info.stackCount end
        return nil
    end
    local _, count, _, _, _, _, link, _, _, itemID = GetContainerItemInfo(bag, slot)
    return itemID or itemIdFromLink(link), count
end

local function countBags(bags)
    local items, any = {}, false
    for _, bag in ipairs(bags) do
        for slot = 1, containerSlots(bag) do
            local id, count = containerItem(bag, slot)
            if id then items[id] = (items[id] or 0) + (count or 1); any = true end
        end
    end
    return items, any
end

local function sameItems(a, b)
    if not a or not b then return false end
    for k, v in pairs(a) do if b[k] ~= v then return false end end
    for k in pairs(b) do if a[k] == nil then return false end end
    return true
end

local function snapshot(where, items, m)
    local last
    for i = #char.snapshots, 1, -1 do
        if char.snapshots[i].where == where then last = char.snapshots[i] break end
    end
    if last and sameItems(last.items, items) and last.money == m then return end
    table.insert(char.snapshots, { t = now(), where = where, items = items, money = m })
end

local NUM_BAGS = NUM_BAG_SLOTS or 4
local NUM_BANK_BAGS = NUM_BANKBAGSLOTS or 6

local function bagList()
    local bags = {}
    for b = 0, NUM_BAGS do bags[#bags + 1] = b end
    if KEYRING_CONTAINER then bags[#bags + 1] = KEYRING_CONTAINER end
    return bags
end

local function bankList()
    local bags = { BANK_CONTAINER or -1 }
    for b = NUM_BAGS + 1, NUM_BAGS + NUM_BANK_BAGS do bags[#bags + 1] = b end
    return bags
end

local function snapshotBags()
    -- while bags are still loading (login, loading screens) they read as empty: not a real snapshot
    local items, any = countBags(bagList())
    if any then snapshot("bags", items, GetMoney()) end
end
local function snapshotBank() snapshot("bank", (countBags(bankList())), nil) end

-- ---------- mail ----------

local AH_SUBJECTS = {}  -- localized "Auction successful: %s" etc. -> kind
local function addSubject(fmt, kind)
    if type(fmt) == "string" then
        -- escape Lua pattern characters (including %), then turn the escaped "%s" into a capture
        local escaped = fmt:gsub("([%%%(%)%.%+%-%*%?%[%]%^%$])", "%%%1")
        local pattern = "^" .. escaped:gsub("%%%%s", "(.+)") .. "$"
        AH_SUBJECTS[#AH_SUBJECTS + 1] = { pattern = pattern, kind = kind }
    end
end
addSubject(AUCTION_SOLD_MAIL_SUBJECT, "sold")
addSubject(AUCTION_WON_MAIL_SUBJECT, "won")
addSubject(AUCTION_EXPIRED_MAIL_SUBJECT, "expired")
addSubject(AUCTION_REMOVED_MAIL_SUBJECT, "cancelled")
addSubject(AUCTION_OUTBID_MAIL_SUBJECT, "outbid")

local function ahKind(subject)
    if not subject then return nil end
    for _, s in ipairs(AH_SUBJECTS) do
        local item = subject:match(s.pattern)
        if item then return s.kind, item end
    end
end

local function readMail(i)
    local _, _, sender, subject, m, cod, daysLeft, itemCount = GetInboxHeaderInfo(i)
    local invoiceType, itemName, player, bid, buyout, deposit, cut, _, _, _, count = GetInboxInvoiceInfo(i)
    local kind, subjectItem = ahKind(subject)
    local link = itemCount and itemCount > 0 and GetInboxItemLink and GetInboxItemLink(i, 1) or nil
    local attachedCount = 0
    if itemCount and itemCount > 0 then
        for a = 1, ATTACHMENTS_MAX_RECEIVE or 16 do
            local _, _, _, c = GetInboxItem(i, a)
            if c then attachedCount = attachedCount + c end
        end
    end
    return {
        sender = sender, subject = subject, money = m, cod = cod, daysLeft = daysLeft,
        kind = kind or invoiceType, item = itemName or subjectItem, itemId = itemIdFromLink(link),
        n = count or (attachedCount > 0 and attachedCount or nil), player = player,
        bid = bid, buyout = buyout, deposit = deposit, cut = cut, isAH = kind ~= nil or invoiceType ~= nil,
    }
end

local function mailKey(subject, bid, buyout, deposit, cut)
    return table.concat({ tostring(subject), tostring(bid), tostring(buyout), tostring(deposit), tostring(cut) }, "|")
end

-- inboxKnown keys from version 1 also held money and count: rebuild them so mails still in the
-- inbox are recognised instead of recorded again
local function migrateInboxKnown()
    for _, known in ipairs(char.inboxKnown) do
        local p = { strsplit("|", known.key) }
        if #p == 7 then known.key = mailKey(p[1], p[3], p[4], p[5], p[6]) end
    end
end

local function scanInbox()
    local n = GetInboxNumItems() or 0
    local t = now()
    local used = {}
    local mailItems, mailMoney = {}, 0
    for i = 1, n do
        local mail = readMail(i)
        mailMoney = mailMoney + (mail.money or 0)
        local itemCount = select(8, GetInboxHeaderInfo(i))
        if itemCount and itemCount > 0 then
            for a = 1, ATTACHMENTS_MAX_RECEIVE or 16 do
                local id = itemIdFromLink(GetInboxItemLink and GetInboxItemLink(i, a))
                local _, _, _, c = GetInboxItem(i, a)
                if id then mailItems[id] = (mailItems[id] or 0) + (c or 1) end
            end
        end
        if mail.isAH and mail.daysLeft then
            local arrival = t - math.floor((AH_MAIL_DAYS - mail.daysLeft) * 86400)
            -- only values that never change: money and attachments disappear once you take them
            local key = mailKey(mail.subject, mail.bid, mail.buyout, mail.deposit, mail.cut)
            local found = false
            for idx, known in ipairs(char.inboxKnown) do
                if not used[idx] and known.key == key and math.abs(known.arrival - arrival) <= ARRIVAL_TOLERANCE then
                    used[idx] = true; found = true
                    -- fill in what wasn't loaded the first time (the other player's name arrives late)
                    local rec = known.idx and char.ahMail[known.idx]
                    if rec then
                        if (not rec.player or rec.player == "") and mail.player and mail.player ~= "" then
                            rec.player = mail.player
                        end
                        if (not rec.money or rec.money == 0) and mail.money and mail.money > 0 then rec.money = mail.money end
                    end
                    break
                end
            end
            if not found then
                table.insert(char.inboxKnown, { key = key, arrival = arrival, idx = #char.ahMail + 1 })
                used[#char.inboxKnown] = true
                table.insert(char.ahMail, {
                    t = arrival, kind = mail.kind, subject = mail.subject, item = mail.item, itemId = mail.itemId,
                    n = mail.n, player = mail.player, bid = mail.bid, buyout = mail.buyout,
                    deposit = mail.deposit, cut = mail.cut, money = mail.money,
                })
            end
        end
    end
    -- forget mails older than their expiry
    for idx = #char.inboxKnown, 1, -1 do
        if t - char.inboxKnown[idx].arrival > (AH_MAIL_DAYS + 1) * 86400 then table.remove(char.inboxKnown, idx) end
    end
    snapshot("mail", mailItems, mailMoney)
end

local function mailInfoFor(i)
    local mail = readMail(i)
    return { sender = mail.sender, subject = mail.subject, kind = mail.kind, player = mail.player }, mail
end

-- ---------- hooks: say what a coming gold change is for ----------

local function hook(tbl, name, fn)
    if tbl and type(tbl[name]) == "function" then hooksecurefunc(tbl, name, fn) end
end

-- vendor
local function merchantPrice(index)
    if C_MerchantFrame and C_MerchantFrame.GetItemInfo then
        local info = C_MerchantFrame.GetItemInfo(index)
        if info then return info.price, info.stackCount end
    end
    local _, _, price, stack = GetMerchantItemInfo(index)
    return price, stack
end

hook(_G, "BuyMerchantItem", function(index, qty)
    local id = GetMerchantItemID and GetMerchantItemID(index) or itemIdFromLink(GetMerchantItemLink(index))
    local price, stack = merchantPrice(index)
    stack = (stack and stack > 0) and stack or 1
    local n = qty or stack
    push("vendor_buy", id, n, nil, price and math.floor(price / stack * n + 0.5) or nil)
end)
hook(_G, "BuybackItem", function(index)
    push("vendor_buyback", itemIdFromLink(GetBuybackItemLink and GetBuybackItemLink(index)))
end)
hook(_G, "RepairAllItems", function() push("repair") end)
local function onUseContainerItem(bag, slot)
    if open.vendor then
        local id, count = containerItem(bag, slot)
        if id then
            local sellPrice = select(11, GetItemInfo(id))
            push("vendor_sell", id, count, nil, sellPrice and sellPrice * (count or 1) or nil)
        end
    end
end
if C_Container and C_Container.UseContainerItem then  -- the old global may just call this one
    hook(C_Container, "UseContainerItem", onUseContainerItem)
else
    hook(_G, "UseContainerItem", onUseContainerItem)
end

-- mail: taking money or paying COD
local function onTakeMail(kind)
    return function(i)
        local info, mail = mailInfoFor(i)
        if kind ~= "mail_money" and (mail.cod or 0) > 0 then push("mail_cod", mail.itemId, mail.n, info, mail.cod)
        elseif kind ~= "mail_item" and (mail.money or 0) > 0 then
            info.money = mail.money
            push("mail_money", mail.itemId, mail.n, info, mail.money)
        end
    end
end
hook(_G, "TakeInboxMoney", onTakeMail("mail_money"))
hook(_G, "AutoLootMailItem", onTakeMail("mail_all"))
hook(_G, "TakeInboxItem", onTakeMail("mail_item"))

-- flights, training
hook(_G, "TakeTaxiNode", function() push("taxi") end)
hook(_G, "BuyTrainerService", function(index) push("trainer", nil, nil, { service = GetTrainerServiceInfo and GetTrainerServiceInfo(index) }) end)

-- auction house (modern API)
local function locItem(location)
    if location and C_Item and C_Item.DoesItemExist and C_Item.DoesItemExist(location) then
        return C_Item.GetItemID(location), C_Item.GetStackCount and C_Item.GetStackCount(location)
    end
end
local function ahAction(a)
    a.t = now()
    table.insert(char.ahActions, a)
end
if C_AuctionHouse then
    hook(C_AuctionHouse, "PostItem", function(location, duration, quantity, bid, buyout)
        local id = locItem(location)
        ahAction({ action = "post", item = id, n = quantity, bid = bid, buyout = buyout, duration = duration })
        push("ah_deposit", id, quantity)
    end)
    hook(C_AuctionHouse, "PostCommodity", function(location, duration, quantity, unitPrice)
        local id = locItem(location)
        ahAction({ action = "post", item = id, n = quantity, unit = unitPrice, duration = duration })
        push("ah_deposit", id, quantity)
    end)
    hook(C_AuctionHouse, "PlaceBid", function(auctionID, bidAmount)
        ahAction({ action = "bid_or_buyout", auction = auctionID, bid = bidAmount })
        push("ah_buy", nil, nil, { auction = auctionID })
    end)
    hook(C_AuctionHouse, "ConfirmCommoditiesPurchase", function(itemID, quantity)
        ahAction({ action = "buy_commodity", item = itemID, n = quantity })
        push("ah_buy", itemID, quantity)
    end)
    hook(C_AuctionHouse, "CancelAuction", function(auctionID)
        ahAction({ action = "cancel", auction = auctionID })
        push("ah_cancel")
    end)
end

-- auction house (classic API)
hook(_G, "PostAuction", function(minBid, buyout, runTime, stackSize, numStacks)
    local name = GetAuctionSellItemInfo and GetAuctionSellItemInfo()
    ahAction({ action = "post", itemName = name, n = stackSize, bid = minBid, buyout = buyout,
               duration = runTime, info = { stacks = numStacks } })
    push("ah_deposit", nil, stackSize, { itemName = name })
end)
hook(_G, "PlaceAuctionBid", function(listType, index, bid)
    local name, _, count, _, _, _, _, _, _, buyout = GetAuctionItemInfo(listType, index)
    local id = itemIdFromLink(GetAuctionItemLink(listType, index))
    ahAction({ action = (buyout and bid >= buyout) and "buyout" or "bid", item = id, itemName = name,
               n = count, bid = bid, buyout = buyout })
    push("ah_buy", id, count)
end)
if not (C_AuctionHouse and C_AuctionHouse.CancelAuction) then
    hook(_G, "CancelAuction", function(index)
        local name, _, count = GetAuctionItemInfo("owner", index)
        local id = itemIdFromLink(GetAuctionItemLink("owner", index))
        ahAction({ action = "cancel", item = id, itemName = name, n = count })
        push("ah_cancel", id, count)
    end)
end

-- ---------- events ----------

local WINDOWS = {
    MERCHANT_SHOW = { "vendor", true }, MERCHANT_CLOSED = { "vendor", false },
    MAIL_SHOW = { "mail", true }, MAIL_CLOSED = { "mail", false },
    AUCTION_HOUSE_SHOW = { "auction", true }, AUCTION_HOUSE_CLOSED = { "auction", false },
    TRADE_SHOW = { "trade", true }, TRADE_CLOSED = { "trade", false },
    TRAINER_SHOW = { "trainer", true }, TRAINER_CLOSED = { "trainer", false },
    TAXIMAP_OPENED = { "taxi", true }, TAXIMAP_CLOSED = { "taxi", false },
    BANKFRAME_OPENED = { "bank", true }, BANKFRAME_CLOSED = { "bank", false },
    LOOT_OPENED = { "loot", true }, LOOT_CLOSED = { "loot", false },
    QUEST_COMPLETE = { "quest", true }, QUEST_FINISHED = { "quest", false },
    GOSSIP_SHOW = { "gossip", true }, GOSSIP_CLOSED = { "gossip", false },
}

-- The newer, general open/close events. Some windows (e.g. the mailbox) don't send their own
-- "closed" event on this client, so these are the reliable source where they exist.
local INTERACTION = {}
if Enum and Enum.PlayerInteractionType then
    local names = { Merchant = "vendor", MailInfo = "mail", Auctioneer = "auction", TradePartner = "trade",
                    Trainer = "trainer", TaxiNode = "taxi", Banker = "bank", Gossip = "gossip" }
    for name, win in pairs(names) do
        local value = Enum.PlayerInteractionType[name]
        if value then INTERACTION[value] = win end
    end
end

local tradePartner

-- Only one NPC window can be open at a time: opening one closes any other in our bookkeeping,
-- so a missed "closed" event can't leave a stale window behind.
local function setWindow(win, isOpen)
    if isOpen then
        if open[win] then return false end
        for other in pairs(open) do closedAt[other] = GetTime() end
        wipe(open)
        open[win] = true
        if win == "trade" then tradePartner = UnitName("NPC") end
        if win == "bank" then snapshotBank(); snapshotBags() end
        if win == "mail" then scanInbox() end
        return true
    elseif open[win] then
        open[win] = nil
        closedAt[win] = GetTime()
    end
    return false
end

local refreshSummary  -- set by the summary window below

local frame = CreateFrame("Frame")
for event in pairs(WINDOWS) do frame:RegisterEvent(event) end
if next(INTERACTION) then
    frame:RegisterEvent("PLAYER_INTERACTION_MANAGER_FRAME_SHOW")
    frame:RegisterEvent("PLAYER_INTERACTION_MANAGER_FRAME_HIDE")
end
for _, e in ipairs({ "ADDON_LOADED", "PLAYER_ENTERING_WORLD", "PLAYER_MONEY", "PLAYER_LOGOUT",
                     "MAIL_INBOX_UPDATE", "BAG_UPDATE_DELAYED", "CHAT_MSG_MONEY" }) do frame:RegisterEvent(e) end

frame:SetScript("OnEvent", function(_, event, arg1)
    if event == "ADDON_LOADED" then
        if arg1 ~= ADDON then return end
        WowahLedgerDB = WowahLedgerDB or {}
        db = WowahLedgerDB
        db.version = 1
        db.chars = db.chars or {}
        return
    end
    if not db then return end
    if event == "PLAYER_ENTERING_WORLD" then
        if not char then
            local key = charKey()
            db.chars[key] = db.chars[key] or {}
            char = db.chars[key]
            for _, f in ipairs({ "ledger", "ahMail", "ahActions", "snapshots", "inboxKnown" }) do
                char[f] = char[f] or {}
            end
            if (char.mailKeyVersion or 1) < 2 then migrateInboxKnown(); char.mailKeyVersion = 2 end
            char.faction = UnitFactionGroup("player")
            -- gold that changed while the addon wasn't running (e.g. addon disabled)
            local m = GetMoney()
            if char.money and char.money ~= m then
                table.insert(char.ledger, { t = now(), d = m - char.money, m = m, ctx = "offline" })
            end
            money, char.money = m, m
        end
        snapshotBags()
        return
    end
    if not char then return end

    local w = WINDOWS[event]
    if w then
        setWindow(w[1], w[2])
        return
    end
    if event == "PLAYER_INTERACTION_MANAGER_FRAME_SHOW" or event == "PLAYER_INTERACTION_MANAGER_FRAME_HIDE" then
        local win = INTERACTION[arg1]
        if win then setWindow(win, event == "PLAYER_INTERACTION_MANAGER_FRAME_SHOW") end
        return
    end

    if event == "PLAYER_MONEY" then
        local ctx = currentCtx()
        if ctx == "trade" and tradePartner then push("trade", nil, nil, { player = tradePartner }) end
        recordMoney(ctx)
        if refreshSummary then refreshSummary() end
    elseif event == "CHAT_MSG_MONEY" then
        -- "You loot 6 Copper" (also shared party loot). With auto-loot the loot window closes before
        -- the gold arrives, so label by this message: the gold change may come just before or after it.
        local last = char.ledger[#char.ledger]
        if last and last.d > 0 and not last.k and now() - last.t <= 1 then
            last.k, last.ctx = "loot", "loot"
        else
            push("loot")
        end
    elseif event == "MAIL_INBOX_UPDATE" then
        if open.mail then scanInbox() end
    elseif event == "BAG_UPDATE_DELAYED" then
        if open.bank then snapshotBank() end
    elseif event == "PLAYER_LOGOUT" then
        snapshotBags()
    end
end)

-- "12g 3s 4c", without relying on the game's coin-format functions (they moved between versions)
local function coins(copper)
    local g, sv, c = math.floor(copper / 10000), math.floor(copper / 100) % 100, copper % 100
    if g > 0 then return ("%dg %ds %dc"):format(g, sv, c) end
    if sv > 0 then return ("%ds %dc"):format(sv, c) end
    return ("%dc"):format(c)
end

-- ---------- summary window (/wl) ----------
-- Totals only: the individual transactions stay in the saved data.

local CATEGORY_BY_ACTION = {
    ah_deposit = "Auction house", ah_buy = "Auction house", ah_cancel = "Auction house",
    vendor_buy = "Vendor", vendor_sell = "Vendor", vendor_buyback = "Vendor",
    repair = "Repairs", taxi = "Flights", trainer = "Training", trade = "Trades", loot = "Loot",
}
local CATEGORY_BY_CTX = {
    auction = "Auction house", vendor = "Vendor", quest = "Quests", loot = "Loot", mail = "Mail",
    trade = "Trades", trainer = "Training", taxi = "Flights", offline = "While addon was off",
}
local CATEGORIES = { "Auction house", "Vendor", "Quests", "Loot", "Mail", "Trades", "Repairs",
                     "Flights", "Training", "Other", "While addon was off" }
local AH_MAIL_KINDS = { sold = true, won = true, expired = true, cancelled = true, outbid = true,
                        seller = true, buyer = true, seller_temp_invoice = true }

local function category(e)
    if (e.k == "mail_money" or e.k == "mail_cod") and e.info and AH_MAIL_KINDS[e.info.kind] then
        return "Auction house"
    end
    return CATEGORY_BY_ACTION[e.k] or CATEGORY_BY_CTX[e.ctx] or "Other"
end

local function startOfToday()
    local d = date("*t")
    return time() - (d.hour * 3600 + d.min * 60 + d.sec)
end

local function signed(copper)
    if copper == 0 then return "|cff8888880|r" end
    local color = copper > 0 and "|cff55dd55+" or "|cffff5555-"
    return color .. coins(math.abs(copper)) .. "|r"
end

local summary
local COLS = { { label = "Today" }, { label = "7 days", days = 7 }, { label = "30 days", days = 30 } }
local ROW_H, LABEL_W, COL_W = 16, 130, 92

local function buildSummary()
    local f = CreateFrame("Frame", "WowahLedgerSummary", UIParent, "BasicFrameTemplateWithInset")
    f:SetSize(LABEL_W + COL_W * #COLS + 30, 120 + ROW_H * (#CATEGORIES + 4))
    f:SetFrameStrata("DIALOG")
    f:SetMovable(true); f:EnableMouse(true); f:RegisterForDrag("LeftButton")
    f:SetClampedToScreen(true)
    f:SetScript("OnDragStart", f.StartMoving)
    f:SetScript("OnDragStop", function(self)
        self:StopMovingOrSizing()
        local point, _, _, x, y = self:GetPoint()
        db.ui = { point = point, x = x, y = y }
    end)
    local ui = db.ui
    if ui then f:SetPoint(ui.point, UIParent, ui.point, ui.x, ui.y) else f:SetPoint("CENTER") end
    tinsert(UISpecialFrames, "WowahLedgerSummary")  -- Escape closes it

    f.title = f:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
    f.title:SetPoint("TOP", 0, -5)
    f.title:SetText("Wowah Ledger")

    local function text(x, y, justify, font)
        local fs = f:CreateFontString(nil, "OVERLAY", font or "GameFontHighlightSmall")
        fs:SetPoint("TOPLEFT", x, y)
        fs:SetWidth(justify == "LEFT" and LABEL_W or COL_W)
        fs:SetJustifyH(justify)
        return fs
    end

    local top = -34
    f.gold = text(14, top, "LEFT", "GameFontNormal")
    f.gold:SetWidth(LABEL_W + COL_W * #COLS)
    top = top - 24
    for c, col in ipairs(COLS) do text(14 + LABEL_W + (c - 1) * COL_W, top, "RIGHT", "GameFontNormalSmall"):SetText(col.label) end
    top = top - ROW_H - 2

    f.cells = {}
    local function row(label, font)
        local cells = { label = text(14, top, "LEFT", font) }
        cells.label:SetText(label)
        for c = 1, #COLS do cells[c] = text(14 + LABEL_W + (c - 1) * COL_W, top, "RIGHT", font) end
        top = top - ROW_H
        return cells
    end
    for _, cat in ipairs(CATEGORIES) do f.cells[cat] = row(cat) end
    top = top - 4
    f.cells.__in = row("Total in", "GameFontNormalSmall")
    f.cells.__out = row("Total out", "GameFontNormalSmall")
    f.cells.__net = row("Net", "GameFontNormal")

    f.footer = f:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
    f.footer:SetPoint("BOTTOMLEFT", 14, 10)
    f:SetScript("OnShow", function() refreshSummary() end)
    f:Hide()
    return f
end

refreshSummary = function()
    if not summary or not summary:IsShown() or not char then return end
    local t, today = now(), startOfToday()
    local since = {}
    for c, col in ipairs(COLS) do since[c] = col.days and (t - col.days * 86400) or today end

    local net, gin, gout = {}, {}, {}
    for c = 1, #COLS do net[c] = {}; gin[c] = 0; gout[c] = 0 end
    for _, e in ipairs(char.ledger) do
        local cat = category(e)
        for c = 1, #COLS do
            if e.t >= since[c] then
                net[c][cat] = (net[c][cat] or 0) + e.d
                if e.d > 0 then gin[c] = gin[c] + e.d else gout[c] = gout[c] - e.d end
            end
        end
    end
    for _, cat in ipairs(CATEGORIES) do
        local cells = summary.cells[cat]
        local any = false
        for c = 1, #COLS do
            cells[c]:SetText(signed(net[c][cat] or 0))
            any = any or (net[c][cat] or 0) ~= 0
        end
        cells.label:SetTextColor(any and 1 or 0.5, any and 1 or 0.5, any and 1 or 0.5)
    end
    for c = 1, #COLS do
        summary.cells.__in[c]:SetText(signed(gin[c]))
        summary.cells.__out[c]:SetText(signed(-gout[c]))
        summary.cells.__net[c]:SetText(signed(gin[c] - gout[c]))
    end
    summary.gold:SetText(("%s   |cffffffff%s|r"):format(charKey(), coins(GetMoney())))
    summary.footer:SetText(("%d gold changes logged. Saved on logout or /reload."):format(#char.ledger))
end

SLASH_WOWAHLEDGER1 = "/wl"
SLASH_WOWAHLEDGER2 = "/wowahledger"
SlashCmdList.WOWAHLEDGER = function()
    if not char then
        print("|cff66bbffWowahLedger|r: not ready yet (no character loaded).")
        return
    end
    summary = summary or buildSummary()
    summary:SetShown(not summary:IsShown())
end
