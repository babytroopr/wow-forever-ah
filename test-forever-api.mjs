#!/usr/bin/env node
// WoW: Forever API smoke test (Node 18+, no dependencies)
//
// Checks the behaviours reported in the Blizzard forum thread
// "WoW: Forever API: what works so far, plus a TS client".
//
// Usage:
//   BLIZZARD_CLIENT_ID=... BLIZZARD_CLIENT_SECRET=... node test-forever-api.mjs [options]
//
// Options:
//   --region=eu|us|kr|tw     Region to test (default: eu)
//   --character=name-surname Test character profile + sub-endpoints (e.g. --character=thrall-stormborn)
//   --guild=guild-slug       Test guild endpoints
//   --auctions               Download one auction house (can be ~9 MB) and sample item lookups
//   --items=20               How many auction item IDs to look up (default 20, needs --auctions)
//   --verbose                Print response snippets

const args = Object.fromEntries(
  process.argv.slice(2).map((a) => {
    const [k, v] = a.replace(/^--/, "").split("=");
    return [k, v ?? true];
  }),
);

const REGION = String(args.region ?? "eu").toLowerCase();
const LOCALE = { eu: "en_GB", us: "en_US", kr: "ko_KR", tw: "zh_TW" }[REGION] ?? "en_US";
const HOST = `https://${REGION}.api.blizzard.com`;
const NS = {
  static: `static-forever-${REGION}`,
  dynamic: `dynamic-forever-${REGION}`,
  profile: `profile-forever-${REGION}`,
};
const VERBOSE = Boolean(args.verbose);

const { BLIZZARD_CLIENT_ID: CLIENT_ID, BLIZZARD_CLIENT_SECRET: CLIENT_SECRET } = process.env;
if (!CLIENT_ID || !CLIENT_SECRET) {
  console.error("Set BLIZZARD_CLIENT_ID and BLIZZARD_CLIENT_SECRET (create them at https://develop.battle.net).");
  process.exit(2);
}

// ---------- helpers ----------

const results = [];
const C = { pass: "\x1b[32m", fail: "\x1b[31m", warn: "\x1b[33m", skip: "\x1b[90m", reset: "\x1b[0m" };

function record(status, name, detail = "") {
  results.push({ status, name, detail });
  console.log(`${C[status]}${status.toUpperCase().padEnd(4)}${C.reset}  ${name}${detail ? `  — ${detail}` : ""}`);
}

let token;
async function getToken() {
  const res = await fetch("https://oauth.battle.net/token", {
    method: "POST",
    headers: {
      Authorization: "Basic " + Buffer.from(`${CLIENT_ID}:${CLIENT_SECRET}`).toString("base64"),
      "Content-Type": "application/x-www-form-urlencoded",
    },
    body: "grant_type=client_credentials",
  });
  if (!res.ok) throw new Error(`Token request failed: ${res.status} ${await res.text()}`);
  return (await res.json()).access_token;
}

async function api(path, namespace) {
  const url = new URL(path.startsWith("http") ? path : HOST + path);
  url.searchParams.set("namespace", namespace);
  url.searchParams.set("locale", LOCALE);
  const started = Date.now();
  const res = await fetch(url, { headers: { Authorization: `Bearer ${token}` } });
  const text = await res.text();
  let json = null;
  try { json = JSON.parse(text); } catch { /* not JSON */ }
  const ms = Date.now() - started;
  if (VERBOSE) console.log(`      ${res.status} ${url.pathname} (${ms} ms, ${(text.length / 1024).toFixed(0)} KB) ${text.slice(0, 160)}`);
  return { status: res.status, json, bytes: text.length, ms };
}

// Expect a given status; returns the response.
async function check(name, path, namespace, expected = 200, onFail = "fail") {
  try {
    const r = await api(path, namespace);
    if (r.status === expected) record("pass", name, `${r.status}`);
    else record(onFail, name, `expected ${expected}, got ${r.status}`);
    return r;
  } catch (e) {
    record("fail", name, e.message);
    return { status: 0, json: null };
  }
}

// Collect every "href" in a JSON blob.
function hrefs(obj, out = []) {
  if (obj && typeof obj === "object") {
    for (const [k, v] of Object.entries(obj)) {
      if (k === "href" && typeof v === "string") out.push(v);
      else hrefs(v, out);
    }
  }
  return out;
}

// ---------- tests ----------

async function main() {
  console.log(`WoW: Forever API smoke test — region ${REGION.toUpperCase()}, locale ${LOCALE}\n`);

  try {
    token = await getToken();
    record("pass", "OAuth client credentials token");
  } catch (e) {
    record("fail", "OAuth client credentials token", e.message);
    return;
  }

  // Realms are gone
  await check("Realm index returns 404 (realms replaced by rulesets)", "/data/wow/realm/index", NS.dynamic, 404, "warn");

  // Rulesets — thread doesn't say which namespace, so try dynamic then static
  let rulesetNs = NS.dynamic;
  let idx = await api("/data/wow/ruleset/index", rulesetNs);
  if (idx.status !== 200) {
    rulesetNs = NS.static;
    idx = await api("/data/wow/ruleset/index", rulesetNs);
  }
  const rulesets = idx.json?.rulesets ?? [];
  if (idx.status === 200 && rulesets.length) {
    // Names may be a string, a per-locale object, or missing from the index; fall back to the detail endpoint
    const nameOf = (n) => (typeof n === "string" ? n : n && typeof n === "object" ? n[LOCALE] ?? Object.values(n)[0] : null);
    for (const r of rulesets) {
      if (!nameOf(r.name)) r.name = (await api(`/data/wow/ruleset/${r.id}`, rulesetNs)).json?.name;
    }
    const summary = rulesets.map((r) => `${r.id}:${nameOf(r.name) ?? "?"}`).join(", ");
    record("pass", `Ruleset index (${rulesetNs})`, `${rulesets.length} rulesets: ${summary}`);
    const expectedCount = ["eu", "us"].includes(REGION) ? 4 : 2;
    record(rulesets.length === expectedCount ? "pass" : "warn", `Ruleset count is ${expectedCount}`, `got ${rulesets.length}`);
  } else {
    record("fail", "Ruleset index", `status ${idx.status} in both dynamic and static namespaces`);
  }

  const rulesetId = rulesets[0]?.id;
  if (rulesetId != null) {
    const rs = await check(`Ruleset detail /ruleset/${rulesetId}`, `/data/wow/ruleset/${rulesetId}`, rulesetNs);
    if (rs.json) {
      const missing = ["id", "name", "auctions", "status"].filter((f) => !(f in rs.json));
      record(missing.length ? "warn" : "pass", "Ruleset has id, name, auctions, status", missing.length ? `missing: ${missing.join(", ")}` : "");
    }

    // Auctions
    await check("Auction index WITHOUT trailing slash returns 404", `/data/wow/ruleset/${rulesetId}/auctions`, NS.dynamic, 404, "warn");
    const ah = await check("Auction index WITH trailing slash", `/data/wow/ruleset/${rulesetId}/auctions/`, NS.dynamic);
    // Follow the house links the index returns, skipping self-links back to the index itself
    const houseLinks = [...new Set(hrefs(ah.json).filter((h) => /auction/i.test(h) && !/\/auctions\/?(\?|$)/.test(h)))];
    if (ah.status === 200) record(houseLinks.length ? "pass" : "warn", "Auction index links to houses", `${houseLinks.length} links found`);

    await check("Old /auctions/commodities still 404", "/data/wow/auctions/commodities", NS.dynamic, 404, "warn");

    if (args.auctions && houseLinks.length) {
      const link = houseLinks[0];
      const house = await api(link, NS.dynamic);
      const auctions = house.json?.auctions ?? [];
      record(house.status === 200 ? "pass" : "fail", "Download one auction house",
        `${house.status}, ${auctions.length} auctions, ${(house.bytes / 1e6).toFixed(1)} MB, ${house.ms} ms`);

      const ids = [...new Set(auctions.map((a) => a.item?.id).filter(Boolean))];
      const n = Math.min(Number(args.items ?? 20), ids.length);
      const sample = ids.sort(() => Math.random() - 0.5).slice(0, n);
      let missing = 0;
      for (const id of sample) {
        const r = await api(`/data/wow/item/${id}`, NS.static);
        if (r.status === 404) missing++;
      }
      if (n) record(missing ? "warn" : "pass", "Auction item IDs resolvable via item endpoint",
        `${missing}/${n} returned 404 (${((missing / n) * 100).toFixed(0)}%; thread reported ~43%)`);
    } else if (!args.auctions) {
      record("skip", "Auction house download + item lookups", "pass --auctions to run (large download)");
    }
  }

  // Characters
  if (args.character) {
    const slug = encodeURIComponent(String(args.character).toLowerCase());
    const base = `/profile/wow/character/${slug}`;
    const prof = await check(`Character profile ${slug}`, base, NS.profile);
    if (prof.status === 200 && prof.json) {
      const has = (f) => (f in prof.json ? "yes" : "no");
      record("pass", "Profile fields", `surname:${has("surname")} ruleset:${has("ruleset")} realm:${has("realm")} active_spec:${has("active_spec")} active_title:${has("active_title")}`);
    } else if (prof.status === 404) {
      record("warn", "Character 404 hint", "characters only appear from level 10 and after logging out");
    }
    if (prof.status === 200) {
      const subs = ["achievements", "appearance", "collections", "encounters", "equipment", "mythic-keystone-profile",
        "professions", "pvp-summary", "quests", "reputations", "specializations", "statistics", "titles"];
      for (const s of subs) await check(`Character /${s}`, `${base}/${s}`, NS.profile);
      await check("Character /character-media", `${base}/character-media`, NS.profile, 200, "warn");
      await check("Character /hunter-pets (reported 404)", `${base}/hunter-pets`, NS.profile, 404, "warn");
    }
  } else {
    record("skip", "Character endpoints", "pass --character=name-surname to run");
  }

  // Guilds
  if (args.guild) {
    const slug = encodeURIComponent(String(args.guild).toLowerCase());
    const g = await check(`Guild ${slug}`, `/data/wow/guild/${slug}`, NS.profile);
    if (g.status === 200) {
      record("ruleset" in (g.json ?? {}) ? "pass" : "warn", "Guild has ruleset field");
      const roster = await check("Guild /roster", `/data/wow/guild/${slug}/roster`, NS.profile);
      const m = roster.json?.members?.[0]?.character;
      if (m) record(m.surname !== undefined ? "pass" : "warn", "Roster members have surname", `first: ${m.name ?? "?"} ${m.surname ?? ""}`);
      await check("Guild /activity", `/data/wow/guild/${slug}/activity`, NS.profile);
      await check("Guild /achievements", `/data/wow/guild/${slug}/achievements`, NS.profile);
    }
  } else {
    record("skip", "Guild endpoints", "pass --guild=guild-slug to run");
  }

  // Summary
  const count = (s) => results.filter((r) => r.status === s).length;
  console.log(`\n${count("pass")} passed, ${count("warn")} warnings, ${count("fail")} failed, ${count("skip")} skipped`);
  process.exitCode = count("fail") ? 1 : 0;
}

main().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
