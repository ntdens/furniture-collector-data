"""Builds src/furniture_data.lua from the RuneScape Wiki's furniture pages.

Run from the furniture-collector folder:   python tools/build_data.py
Add --cache DIR to keep the downloads and reuse them on the next run (handy while
changing the parser); without it everything is downloaded fresh.

Sources (all public, read-only):
  * Bucket "furniture": every piece of furniture since the July 2026 house rework, with its
    furniture storage category, subcategory and plans page (when it needs plans).
  * Bucket "infobox_item": item ids of the furniture and of the plans, tradeable, members.
  * Bucket "infobox_scenery": the scenery (loc) ids furniture has once placed in the house.
  * Bucket "recipe" (facility Furniture workbench): Construction level, XP and materials.
  * Template:Furniture plans list: how each plan is obtained, where, and what it costs.
  * prices.runescape.wiki /api/v2/rs/mapping: which item ids the Grand Exchange trades.
  * The RuneScape client's cache on this PC (tools/game_cache.py): each piece's model size, so
    the preview can frame it. Pass --game-cache DIR if it isn't in C:\ProgramData\Jagex;
    without a cache the pieces get no size and the preview frames by footprint.

Published updates (the furniture-collector-data repository): --json-out writes the same data as
JSON. A release's JSON is its base there; the weekly build there runs this with --snapshot (a
snapshot of the game cache, made here with --write-snapshot), since GitHub has no game cache.

Wiki content is CC BY-NC-SA 3.0; the plugin's README credits it.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

WIKI_API = "https://runescape.wiki/api.php"
MAPPING_URL = "https://prices.runescape.wiki/api/v2/rs/mapping"
USER_AGENT = "furniture-collector-plugin-data-builder/1.0"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT_PATH = os.path.join(HERE, "..", "src", "furniture_data.lua")

# Furniture storage's own category order (from its interface, per the wiki page).
CATEGORY_ORDER = ["Furnishings", "Functional", "Teleports", "Decor", "Lighting", "Trophies", "Garden", "Misc"]


# ---------------------------------------------------------------------------------------
# Downloading
# ---------------------------------------------------------------------------------------

def fetch(url, cache_dir, cache_name):
    if cache_dir:
        path = os.path.join(cache_dir, cache_name)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return f.read()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        text = resp.read().decode("utf-8")
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
        with open(os.path.join(cache_dir, cache_name), "w", encoding="utf-8") as f:
            f.write(text)
    time.sleep(0.5)  # be gentle with the wiki
    return text


def bucket_query(query, cache_dir, cache_name):
    url = WIKI_API + "?" + urllib.parse.urlencode({"action": "bucket", "query": query, "format": "json"})
    data = json.loads(fetch(url, cache_dir, cache_name))
    if "bucket" not in data:
        sys.exit("bucket query failed: %s\n%s" % (query, data.get("error")))
    return data["bucket"]


def fields_sql(fields):
    return ",".join("'%s'" % f for f in fields)


def bucket_all(bucket, fields, cache_dir, where="", page_size=5000):
    rows, offset = [], 0
    while True:
        query = "bucket('%s').select(%s)%s.limit(%d).offset(%d).run()" % (
            bucket, fields_sql(fields), where, page_size, offset)
        page = bucket_query(query, cache_dir, "%s_%d.json" % (bucket, offset))
        rows += page
        offset += page_size
        if len(page) < page_size:
            return rows


def quote(s):
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def bucket_by_pages(bucket, fields, pages, cache_dir, batch=40):
    """Rows of a bucket for the given page names, asked for in batches of OR filters."""
    rows, pages = [], sorted(set(pages))
    for i in range(0, len(pages), batch):
        part = pages[i:i + batch]
        where = ".where(bucket.Or(%s))" % ",".join("{'page_name',%s}" % quote(p) for p in part)
        query = "bucket('%s').select(%s)%s.limit(5000).run()" % (bucket, fields_sql(["page_name"] + fields), where)
        key = hashlib.md5("|".join(part).encode()).hexdigest()[:10]
        rows += bucket_query(query, cache_dir, "%s_pages_%d_%s.json" % (bucket, i, key))
    return rows


def wikitext(page, cache_dir):
    url = WIKI_API + "?" + urllib.parse.urlencode(
        {"action": "parse", "page": page, "prop": "wikitext", "format": "json", "formatversion": 2})
    return json.loads(fetch(url, cache_dir, re.sub(r"\W", "_", page) + ".json"))["parse"]["wikitext"]


# ---------------------------------------------------------------------------------------
# Wiki markup to plain text
# ---------------------------------------------------------------------------------------

def plain(text):
    """Strips the wiki markup used in the plans table down to readable text."""
    t = text
    t = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>", "", t, flags=re.S)
    t = re.sub(r"<br\s*/?>", ", ", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = re.sub(r"\{\{FloorNumber\|(\d+)\}\}", lambda m: {"1": "ground floor", "2": "1st floor", "3": "2nd floor"}.get(
        m.group(1), "floor " + m.group(1)), t)
    # {{plinkp|X}} / {{plink|X|txt=Y}} / {{QuestIcon|X}} / {{Coins|N}}: keep the useful text.
    t = re.sub(r"\{\{Coins\|([^}|]+)[^}]*\}\}", r"\1 coins", t, flags=re.I)

    def template(m):
        parts = m.group(1).split("|")
        name = parts[0].strip().lower()
        args = [p for p in parts[1:] if "=" not in p]
        named = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
        if "txt" in named:
            return named["txt"]
        if name in ("plinkp", "plink", "plinkt", "questicon", "skillclickpic", "skill clickpic", "sic", "scp"):
            return args[0] if args else ""
        return args[0] if args else ""
    for _ in range(3):
        t = re.sub(r"\{\{([^{}]*)\}\}", template, t)
    t = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", t)
    t = re.sub(r"'{2,}", "", t)
    t = t.replace("&nbsp;", " ")
    return re.sub(r"\s+", " ", t).strip(" ,")


# ---------------------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------------------

def first_int(v):
    if isinstance(v, list):
        v = v[0] if v else None
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def all_ints(v):
    vals = v if isinstance(v, list) else [v]
    out = []
    for x in vals:
        n = first_int(x)
        if n is not None and n not in out:
            out.append(n)
    return out


def parse_plans_table(text):
    """Rows of Template:Furniture plans list: page, level, category, subcategory, method, source, price."""
    plans = []
    for row in text.split("|- data-rowid")[1:]:
        row = row.split("\n|}")[0]
        cells = [c.strip() for c in re.split(r"\n\|\s?", row)[1:]]
        if len(cells) < 7:
            continue
        m = re.search(r"\{\{plinkt\|([^|}]+)", cells[0])
        if not m:
            continue
        plans.append({
            "page": m.group(1).strip(),
            "level": first_int(cells[1]),
            "category": plain(cells[2]),
            "subcategory": plain(cells[3]),
            "method": plain(cells[4]),
            "source": plain(cells[5]),
            "price": plain(cells[6]) if len(cells) > 6 else "",
        })
    return plans


CONFIG_PREFIX = "construction_house_furniture_"


def link_by_configname(furniture, plans):
    """Some furniture pages don't name their plans (the Hallowe'en and Bogolin ones), so a plan
    nothing points at is matched on config names: the plan's minus "_recipe" against the
    furniture's, exactly, then as a prefix ("spooky_headstones" -> spooky_headstone_1/2/3),
    then as a set of words ("totem_small" -> totem_toad_small, totem_mollusk_small, ...)."""
    def words(name):
        return [w[:-1] if w.endswith("s") and len(w) > 3 else w for w in name.split("_")]

    for pi, plan in enumerate(plans, 1):
        if plan["furniture"] or not plan.get("configname"):
            continue
        base = plan["configname"][len(CONFIG_PREFIX):] if plan["configname"].startswith(CONFIG_PREFIX) else None
        if not base or not base.endswith("_recipe"):
            continue
        base = base[:-len("_recipe")]
        free = [(fi, f["configname"][len(CONFIG_PREFIX):]) for fi, f in enumerate(furniture, 1)
                if (f.get("configname") or "").startswith(CONFIG_PREFIX) and not f.get("plan")]
        stem = "_".join(words(base))
        tries = [
            lambda c: c == base,
            lambda c: c.startswith(stem + "_") or c == stem,
            lambda c: set(words(base)) <= set(words(c)),
        ]
        for test in tries:
            hits = [fi for fi, c in free if test(c)]
            if hits:
                break
        for fi in hits:
            furniture[fi - 1]["plan"] = pi
            plan["furniture"].append(fi)
        print("  linked %s -> %s" % (plan["page"], ", ".join(furniture[fi - 1]["name"] for fi in hits) or "NOTHING"))


VARBITS_PATH = os.path.join(HERE, "plan_varbits.txt")


def varbit_candidates(configname):
    """The names a plan's learned flag may have, most likely first. Most are the plan's config
    name + "_UNLOCKED"; the ritual markers' are "_BLUEPRINT_OWNED" and the Bogolin totems'
    have BOGOLIN_ in them (the mossy one is a "_SKIN_")."""
    c = configname.upper()
    base = c[:-len("_RECIPE")] if c.endswith("_RECIPE") else c
    bogolin = base.replace("CONSTRUCTION_HOUSE_FURNITURE_", "CONSTRUCTION_HOUSE_FURNITURE_BOGOLIN_", 1)
    return [c + "_UNLOCKED", base + "_BLUEPRINT_OWNED", bogolin + "_RECIPE_UNLOCKED", bogolin + "_SKIN_UNLOCKED"]


def link_varbits(plans):
    """Each plan's learned flag: a varbit (its id, as var.VarPlayer.FromID takes it, and its name
    so the plugin can check it), from tools/plan_varbits.txt, which lists the varbits
    furniture-probe found ("<id> <name> <value>", id positive)."""
    if not os.path.exists(VARBITS_PATH):
        print("  no tools/plan_varbits.txt: plans get no learned flag")
        return
    by_name = {}
    with open(VARBITS_PATH, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 2 and parts[0].isdigit():
                by_name[parts[1]] = int(parts[0])
    missing = []
    for plan in plans:
        for name in varbit_candidates(plan.get("configname") or ""):
            if name in by_name:
                plan["varbit"], plan["varbitName"] = -by_name[name], name
                break
        else:
            missing.append(plan["page"])
    if missing:
        print("  plans with no learned flag:", ", ".join(missing))


# Scenery the cache names differently from the wiki (only used to find a piece's size).
LOC_NAME_ALIASES = {"toad totem": "toadtem", "elemental totem": "'fenmoor' totem"}

# The Fenmoor totems' scenery, small, medium and large from the first (the wiki gives none): one model
# each kind, scaled by the scenery's config. By name they can't be told apart.
TOTEM_LOCS = {"toad": 142185, "mollusk": 142188, "frogeel": 142191, "elemental": 142194}
TOTEM_SIZES = ("small", "medium", "large")


def totem_loc(configname):
    m = re.fullmatch(CONFIG_PREFIX + r"totem_([a-z]+)_([a-z]+)", configname or "")
    if m and m.group(1) in TOTEM_LOCS and m.group(2) in TOTEM_SIZES:
        return TOTEM_LOCS[m.group(1)] + TOTEM_SIZES.index(m.group(2))
    return None


def add_market_flags(furniture, game_root):
    """Marketplace pieces' unlock flags: the variable the game's Furniture Construction menu
    checks ("Unlocked the associated furniture plans via the Marketplace."), from the game cache.
    Stored as the plugin API's varbit id (~ the cache's id; checked against the plans' flags)."""
    import game_cache
    root = game_cache.find_root(game_root)
    if not root:
        print("  no game cache found: Marketplace pieces get no unlock flag")
        return
    unlocks = game_cache.GameCache(root).furniture_unlocks()
    missing = []
    for f in furniture:
        if not (f.get("configname") or "").startswith(CONFIG_PREFIX + "mtx"):
            continue
        hit = next((unlocks[i] for i in f.get("items") or [] if i in unlocks), None) or unlocks.get(f["name"].lower())
        if hit:
            f["marketVarbit"] = ~hit[0]
        else:
            missing.append(f["name"])
    print("  Marketplace pieces with no unlock flag: %s" % (", ".join(missing) or "none"))


TROPHY_HEIGHT = 1.6  # a trophy and its pedestal against the pedestal alone (Catalyst rune: 730 / 463)


def add_boxes(furniture, game_root, check_names=True):
    """Each piece's model bounding box from the game's cache (see tools/game_cache.py).
    check_names: only scenery named like the piece (the wiki's ids are sometimes wrong). Off for
    overrides, whose scenery was already picked by name (and is often named otherwise, like the
    Mossy totems' "Toadtem")."""
    import game_cache
    root = game_cache.find_root(game_root)
    if not root:
        print("  no game cache found: pieces get no size")
        return
    cache = game_cache.GameCache(root)
    missing = []
    by_name = None
    override_locs = set(cache.override_unlocks()) if check_names else set()
    for f in furniture:
        box, used = None, None
        for loc in f.get("locs") or []:
            box = cache.loc_box(loc, f["name"] if check_names else None)
            if box:
                used = loc
                break
        if not box and not f.get("locs") and totem_loc(f.get("configname")):
            used = totem_loc(f["configname"])
            box = cache.loc_box(used)
        if not box and not f.get("locs"):
            # No scenery ids on the wiki (the totems, say): the scenery of that name, newest first
            # (the house rework's are the newest). Only for the size: the ids aren't kept, since
            # they also mark pieces placed in your house.
            if by_name is None:
                by_name = cache.loc_ids_by_name()
            name = f["name"].lower()
            base = re.sub(r"\s*\([^)]*\)$", "", name)
            for key in (name, base, LOC_NAME_ALIASES.get(base)):
                for loc in reversed(by_name.get(key) or []):
                    if loc in override_locs:
                        continue  # an override's scenery, though named like the piece (Mossy totems)
                    box = cache.loc_box(loc)
                    if box:
                        used = loc
                        break
                if box:
                    break
        if box and used is not None and f.get("group") and f.get("group") != "Capes" \
                and cache.loc_unread_parts(used):
            # A trophy whose trophy model can't be read: the box is only its pedestal or mount. Its
            # twin of the same shape (Catalyst for Equilibrium) stands about 1.6 times as tall.
            box = list(box)
            box[3] = box[2] + int((box[3] - box[2]) * TROPHY_HEIGHT)
        if box:
            f["box"] = box
        else:
            missing.append(f["name"])
        # Its colours: one model is often shared by pieces that differ only in their scenery's
        # recolours and rematerials (the party balloons), which the preview has to apply itself.
        loc = used or (f.get("locs") or [None])[0]
        if loc is not None:
            recol, remat = game_cache.loc_recolours(cache.loc_config(loc))
            if recol:
                f["recol"] = recol
            if remat:
                f["remat"] = remat
            # Its size and place: the scenery's config scales its models (the totems' sizes) and moves
            # them (shelves out from the wall), which the preview has to do itself.
            scale, offset = game_cache.loc_transform(cache.loc_config(loc))
            if scale:
                f["scale"] = scale
            if offset:
                f["offset"] = offset
    print("  model sizes from %s: %d of %d%s" % (root, len(furniture) - len(missing), len(furniture),
          (" (none for: " + ", ".join(missing[:15]) + (" ..." if len(missing) > 15 else "") + ")") if missing else ""))


def build(cache_dir):
    furniture_rows = bucket_all("furniture", ["page_name", "category", "subcategory", "plans"], cache_dir)
    plans_table = parse_plans_table(wikitext("Template:Furniture plans list", cache_dir))
    plan_pages = sorted({p["page"] for p in plans_table} | {r["plans"] for r in furniture_rows if r.get("plans")})
    furniture_pages = sorted({r["page_name"] for r in furniture_rows})

    items = bucket_by_pages("infobox_item", ["item_name", "item_id", "tradeable", "is_members_only", "configname",
                                             "version_anchor"], furniture_pages + plan_pages, cache_dir)
    scenery = bucket_by_pages("infobox_scenery", ["object_id", "configname"], furniture_pages, cache_dir)
    recipes = bucket_all("recipe", ["page_name", "production_json"], cache_dir,
                         where=".where('uses_facility','Furniture workbench')")
    mapping = json.loads(fetch(MAPPING_URL, cache_dir, "mapping.json"))
    ge_ids = {m["id"] for m in mapping}

    item_by_page = {}
    for r in items:
        item_by_page.setdefault(r["page_name"], []).append(r)
    loc_by_page = {}
    for r in scenery:
        loc_by_page.setdefault(r["page_name"], []).extend(all_ints(r.get("object_id")))
    recipe_by_page = {}
    for r in recipes:
        try:
            recipe_by_page.setdefault(r["page_name"], json.loads(r["production_json"]))
        except (TypeError, ValueError):
            pass

    def item_info(page):
        rows = item_by_page.get(page, [])
        ids = []
        for r in rows:
            for i in all_ints(r.get("item_id")):
                if i not in ids:
                    ids.append(i)
        members = any(r.get("is_members_only") in (True, "true", 1, "1") for r in rows)
        configname = next((r.get("configname") for r in rows if r.get("configname")), None)
        return ids, members, configname

    # Plans ------------------------------------------------------------------------------
    plans, plan_index = [], {}
    for p in plans_table:
        if p["page"] in plan_index:
            continue
        ids, _, configname = item_info(p["page"])
        plans.append({
            "name": re.sub(r"^Furniture plans: ", "", p["page"]),
            "page": p["page"], "items": ids, "configname": configname,
            "level": p["level"], "method": p["method"], "source": p["source"], "price": p["price"],
            "ge": any(i in ge_ids for i in ids), "furniture": [],
        })
        plan_index[p["page"]] = len(plans)
    for page in plan_pages:  # plans the bucket names but the list template doesn't have
        if page not in plan_index:
            ids, _, configname = item_info(page)
            plans.append({"name": re.sub(r"^Furniture plans: ", "", page), "page": page, "items": ids,
                          "configname": configname, "level": None, "method": "", "source": "", "price": "",
                          "ge": any(i in ge_ids for i in ids), "furniture": []})
            plan_index[page] = len(plans)

    # Furniture --------------------------------------------------------------------------
    furniture, missing_item, missing_recipe = [], [], []
    # The wiki spells a few subcategories two ways ("Wall Decor" / "Wall decor"): use the commoner one.
    spellings = {}
    for r in furniture_rows:
        sub = r.get("subcategory") or ""
        spellings.setdefault(sub.lower(), {}).setdefault(sub, 0)
        spellings[sub.lower()][sub] += 1
    for r in furniture_rows:
        sub = r.get("subcategory") or ""
        options = spellings[sub.lower()]
        r["subcategory"] = max(options, key=lambda k: (options[k], k))
    for r in sorted(furniture_rows, key=lambda r: (
            CATEGORY_ORDER.index(r.get("category")) if r.get("category") in CATEGORY_ORDER else 99,
            r.get("subcategory") or "", r["page_name"])):
        page = r["page_name"]
        ids, members, configname = item_info(page)
        recipe = recipe_by_page.get(page) or {}
        skill = next((s for s in recipe.get("skills", []) if s.get("name") == "Construction"), {})
        mats = [{"name": m.get("name") or m.get("page"), "qty": first_int(m.get("quantity")) or 1}
                for m in recipe.get("materials", [])]
        if not ids:
            missing_item.append(page)
        if not recipe:
            missing_recipe.append(page)
        entry = {
            "name": re.sub(r" \((furniture|scenery)\)$", "", page), "page": page,
            "category": r.get("category") or "Misc", "subcategory": r.get("subcategory") or "",
            "items": ids, "locs": loc_by_page.get(page, []), "configname": configname,
            "level": first_int(skill.get("level")), "xp": skill.get("experience"),
            "members": members or recipe.get("members") == "Yes",
            "materials": mats, "ge": any(i in ge_ids for i in ids),
            "plan": plan_index.get(r.get("plans")) if r.get("plans") else None,
        }
        furniture.append(entry)
        if entry["plan"]:
            plans[entry["plan"] - 1]["furniture"].append(len(furniture))

    link_by_configname(furniture, plans)
    link_varbits(plans)
    materials = link_materials(furniture, mapping, cache_dir)
    link_reclaim(furniture, cache_dir)

    print("furniture %d (no item id: %d, no recipe: %d), plans %d (on the GE: %d)" % (
        len(furniture), len(missing_item), len(missing_recipe), len(plans), sum(p["ge"] for p in plans)))
    if missing_item:
        print("  no item id:", ", ".join(missing_item[:20]), "..." if len(missing_item) > 20 else "")
    unused = [p["page"] for p in plans if not p["furniture"]]
    if unused:
        print("  plans that unlock no listed furniture:", ", ".join(unused))
    return furniture, plans, materials


# The piece's own page saying it is reclaimed from Diango (holiday items storage), not built:
# "It can be reclaimed from [[Diango's Item Retrieval]]", "|destroy = You can reclaim it from Diango".
RECLAIM_RE = re.compile(r"(it can be reclaimed from|you can reclaim it from)[^.\n]{0,40}Diango", re.I)


# Each reclaimable piece's "you can reclaim it" flag, found by scanning variable names in game
# (Dec 2026): name -> (varbit id for var.VarPlayer.FromID, its name, checked in game). Non-zero
# means you can reclaim it. Pieces without one show as reclaimable without knowing.
RECLAIM_FLAGS = {
    "Wintumber tree": (-1105, "XMAS_2006_WINTUMBER_TREE"),
    "Player-owned house diorama": (-61465, "CONSTRUCTION_HOUSE_LOGIN_GIFT_POH_DIORAMA_UNLOCKED"),
    # A count, 0 for a player who can't reclaim it: presumably how many they've won.
    "Chinchompa gravestone": (-61202, "CONSTRUCTION_HOUSE_WOF52_GRAVESTONE_COUNT"),
}


def link_reclaim(furniture, cache_dir):
    """Marks furniture you reclaim from Diango (f["reclaim"] = True): pages in the furniture bucket
    that mention Diango (a wiki search), whose text says the piece itself is reclaimed there."""
    url = WIKI_API + "?" + urllib.parse.urlencode({
        "action": "query", "list": "search", "format": "json", "srlimit": 100, "srnamespace": 0,
        "srsearch": 'insource:"BucketPut|furniture" insource:"Diango"'})
    hits = [h["title"] for h in json.loads(fetch(url, cache_dir, "search_diango_furniture.json"))["query"]["search"]]
    by_page = {f["page"]: f for f in furniture}
    found = []
    for page in hits:
        f = by_page.get(page)
        if f and RECLAIM_RE.search(wikitext(page, cache_dir)):
            f["reclaim"] = True
            found.append(f["name"])
            if f["name"] in RECLAIM_FLAGS:
                f["reclaimVarbit"], f["reclaimVarbitName"] = RECLAIM_FLAGS[f["name"]]
    print("  reclaimed from Diango: %s (of %d pages naming him)" % (", ".join(found) or "none", len(hits)))


def link_materials(furniture, mapping, cache_dir):
    """Every material the recipes use, with its item ids (from the wiki's item infoboxes, else
    the GE's item names), so the plugin can count what you have. Each recipe material gets `m`,
    its index into the list."""
    names = sorted({m["name"] for f in furniture for m in f["materials"] if m.get("name")})
    rows = bucket_by_pages("infobox_item", ["item_id"], names, cache_dir)
    ids_by_name = {}
    for r in rows:
        for i in all_ints(r.get("item_id")):
            ids_by_name.setdefault(r["page_name"], [])
            if i not in ids_by_name[r["page_name"]]:
                ids_by_name[r["page_name"]].append(i)
    ge_by_name = {m["name"].lower(): m["id"] for m in mapping if m.get("name")}
    ge_ids = {m["id"] for m in mapping}
    materials, index, missing = [], {}, []
    for name in names:
        ids = ids_by_name.get(name) or ([ge_by_name[name.lower()]] if name.lower() in ge_by_name else [])
        if not ids:
            missing.append(name)
        index[name] = len(materials) + 1
        materials.append({"name": name, "items": ids, "ge": any(i in ge_ids for i in ids)})
    for f in furniture:
        for m in f["materials"]:
            m["m"] = index.get(m["name"])
    print("  materials %d (no item id: %s)" % (len(materials), ", ".join(missing) or "none"))
    return materials


# ---------------------------------------------------------------------------------------
# Writing Lua
# ---------------------------------------------------------------------------------------

def lua(v):
    if v is None:
        return "nil"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        if re.fullmatch(r"-?\d+", v):
            return v
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    if isinstance(v, list):
        return "{" + ", ".join(lua(x) for x in v) + "}"
    if isinstance(v, dict):
        parts = ["%s = %s" % (k, lua(x)) for k, x in v.items() if x is not None and x != "" and (x != [] or k == "furniture")]
        return "{ " + ", ".join(parts) + " }"
    raise TypeError(type(v))


COST_RE = re.compile(r"([0-9][0-9,]*)\s+([A-Za-z][A-Za-z' ]*?)\s*(\(not consumed\))?\s*(?:,|$|\band\b|\bor\b)")


# Currencies whose name many items share (coin trophies and the like): the one item that counts.
ITEM_CURRENCIES = {"coins": [995]}

# Currencies held in the currency pouch, read from a variable (found by src/scan.lua, Dec 2026):
# lower-case name -> (id for var.VarPlayer.FromID: varbits negative, varps positive, its name).
CURRENCY_VARS = {
    "chimes": (6528, "CURRENCY_ARC_CHIMES"),
    "taijitu": (6529, "CURRENCY_ARC_TAIJITU"),
    "spooky tokens": (-56082, "CURRENCY_SPOOKY_TOKENS"),
    "beans": (-41707, "CURRENCY_POF"),
    "sandy sand": (-61091, "CURRENCY_BEACH_SAND"),
}


def parse_costs(plans, game_root):
    """Each plan's price as costs { c, n, keep } over a list of currencies, so the plugin can
    show how much of each you hold: "7,500 Spooky tokens", "10,000 Chimes, and 10 Taijitu",
    "50 Totems Completed (not consumed)". A currency that is an item (coins, Taijitu) gets its
    item ids from the game cache; the rest are read in game from variables (src/currency.lua)."""
    import game_cache
    root = game_cache.find_root(game_root)
    by_item = game_cache.GameCache(root).obj_ids_by_name() if root else {}
    currencies, index = [], {}
    for p in plans:
        costs = []
        price = p.get("price") or ""
        for amount, name, kept in COST_RE.findall(price):
            kept = kept or "not consumed" in price
            name = name.strip()
            key = name.lower().rstrip("s")
            if key not in index:
                items = ITEM_CURRENCIES.get(name.lower())
                for n in ([] if items else (name, name.rstrip("s"), name + "s")):
                    if by_item.get(n.lower()):
                        items = sorted(by_item[n.lower()])
                        break
                index[key] = len(currencies) + 1
                entry = {"name": name, "items": items}
                if name.lower() in CURRENCY_VARS:
                    entry["var"], entry["varName"] = CURRENCY_VARS[name.lower()]
                currencies.append(entry)
            costs.append({"c": index[key], "n": int(amount.replace(",", "")), "keep": bool(kept)})
        if costs:
            p["costs"] = costs
    print("  currencies: " + ", ".join("%s%s" % (c["name"], " (item)" if c["items"] else "") for c in currencies))
    return currencies


# Unlock flags for overrides with no plans (Marketplace and event sets), found by src/scan.lua
# (Dec 2026). Each override is known if any of its flags is set: its own, or a bundle's.
ARCANE_ALL = (-62630, "MTX163_ARCANE_ARTEFACTS_UNLOCKED")
FESTIVE_BUNDLES = [(-62675, "MTX166_FESTIVE_FURNITURE_BUNDLE_UNLOCKED"), (-62676, "MTX166_FESTIVE_MEGA_BUNDLE_UNLOCKED")]
BLOOM_ARCH = (-61959, "MTX157_BLOOMING_ARCHWAY_BENCH_UNLOCKED")
BLOOM_TRELLIS = (-61960, "MTX157_BLOOMING_GARDENS_TRELLIS_UNLOCKED")
BOOKCASES = [(-62641, "MTX163_ARCANE_ARTEFACTS_BOOKCASE_BUNDLE_UNLOCKED"), ARCANE_ALL]
LECTERNS = [(-62642, "MTX163_ARCANE_ARTEFACTS_LECTERN_BUNDLE_UNLOCKED"), ARCANE_ALL]
ARMCHAIRS = [(-62668, "MTX166_FESTIVE_ARMCHAIR_UNLOCKED")] + FESTIVE_BUNDLES
BENCHES = [(-62667, "MTX166_FESTIVE_BENCH_UNLOCKED")] + FESTIVE_BUNDLES
FIREPLACES = [(-62666, "MTX166_FESTIVE_FIREPLACE_UNLOCKED")] + FESTIVE_BUNDLES
OVERRIDE_FLAGS = {
    "arcane bookcase (1)": BOOKCASES, "arcane bookcase (2)": BOOKCASES, "arcane bookcase (3)": BOOKCASES,
    "arcane bookcase (4)": BOOKCASES, "arcane bookcase with ladder": BOOKCASES, "arcane corner bookcase": BOOKCASES,
    "wizard's lectern": LECTERNS, "dark wizard's lectern": LECTERNS,
    "arcane telescope": [(-62637, "MTX163_ARCANE_ARTEFACTS_TELESCOPE_UNLOCKED"), ARCANE_ALL],
    "arcane crystal of power": [(-62638, "MTX163_ARCANE_ARTEFACTS_CRYSTAL_BALL_UNLOCKED"), ARCANE_ALL],
    "chest of arcane artefacts": [(-62636, "MTX163_ARCANE_ARTEFACTS_CHEST_OF_MAGICAL_ITEMS_UNLOCKED"), ARCANE_ALL],
    "rose bench": [BLOOM_ARCH],
    "candlelit rose posh fountain": [(-61958, "MTX157_BLOOMING_FOUNTAIN_UNLOCKED")],
    "rose posh fountain": [(-61958, "MTX157_BLOOMING_FOUNTAIN_UNLOCKED")],
    "poison ivy trellis archway": [BLOOM_ARCH], "poison ivy trellis archway (large)": [BLOOM_ARCH],
    "rose trellis archway": [BLOOM_ARCH], "rose trellis archway (large)": [BLOOM_ARCH],
    "poison ivy trellis (2-tile)": [BLOOM_TRELLIS], "rose trellis (2-tile)": [BLOOM_TRELLIS],
    "poison ivy trellis (4-tile)": [BLOOM_TRELLIS], "rose trellis (4-tile)": [BLOOM_TRELLIS],
    "poison ivy trellis (6-tile)": [BLOOM_TRELLIS], "rose trellis (6-tile)": [BLOOM_TRELLIS],
    "chaotic grandmaster portal nexus": [(-61986, "MTX160_CHAOTIC_PORTAL_NEXUS_UNLOCKED")],
    "cobweb trellis archway": [(-62349, "MTX161_COBWEB_TRELLIS_ARCHES_UNLOCKED")],
    "large cobweb trellis archway": [(-62349, "MTX161_COBWEB_TRELLIS_ARCHES_UNLOCKED")],
}
for _w in ("wooden", "oak", "teak", "mahogany", "mahogany gilded", "eternal"):
    OVERRIDE_FLAGS["festive %s armchair" % _w] = ARMCHAIRS
for _w in ("oak", "teak", "mahogany", "mahogany gilded", "eternal", "eternal gilded"):
    OVERRIDE_FLAGS["festive %s bench" % _w] = BENCHES
for _w in ("stone", "marble"):
    OVERRIDE_FLAGS["festive %s fireplace" % _w] = FIREPLACES


LINK_RE = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")


def parse_overrides(furniture, plans, cache_dir, game_root):
    """Every furniture override from the wiki's "Furniture overrides" page: its tables list each
    override (its link) and the pieces it overrides (a bullet list of links), under section
    headings (Arcane Artefacts, Leagues, ...) used as groups. Each is linked to the plans that
    unlock it, where there are some, and to its scenery in the game cache, for the preview."""
    text = wikitext("Furniture overrides", cache_dir)
    by_page = {}
    for fi, f in enumerate(furniture, 1):
        by_page.setdefault(f["page"].lower(), fi)
        by_page.setdefault(f["name"].lower(), fi)

    def plan_key(name):
        return re.sub(r"\s+", " ", name.lower().replace("grandmaster ", "").replace("furniture plans: ", "")).strip()

    plan_by_name = {plan_key(p["name"]): pi for pi, p in enumerate(plans, 1)}
    locs_by_name, unlocks = {}, {}
    try:
        import game_cache
        root = game_cache.find_root(game_root)
        if root:
            cache = game_cache.GameCache(root)
            locs_by_name = cache.loc_ids_by_name(REWORK_FIRST_LOC)
            unlocks = cache.override_unlocks()
    except Exception as e:
        print("  overrides: no scenery from the game cache (%s)" % e)

    overrides, group, current = [], None, None
    base_seen = {}  # base name (no brackets) -> how many overrides of it so far: sizes come in order

    def find_locs(*names, count=True):
        base = re.sub(r"\s*\([^)]*\)$", "", names[0]).lower()
        k = base_seen.get(base, 0)
        if count:
            base_seen[base] = k + 1
        for n in names:
            locs = locs_by_name.get(n.lower())
            if locs:
                return locs[:1]
        locs = locs_by_name.get(base)
        if locs and k < len(locs):
            return [locs[k]]
        return None

    for line in text.split("\n"):
        heading = re.match(r"^(=+)\s*(.*?)\s*=+\s*$", line)
        if heading:
            group = heading.group(2)
            current = None
            continue
        image = re.match(r"^\|\s*\[\[File:(.*?)(?: \(scenery\))?\.png", line)
        if image:
            if current is not None and not current.get("locs"):
                locs = find_locs(image.group(1), count=False)
                if locs:
                    current["locs"] = locs
            continue
        row = re.match(r"^\|\s*\[\[", line)
        if row:
            m = LINK_RE.search(line)
            page, label = m.group(1).strip(), (m.group(2) or m.group(1)).strip()
            current = {"name": label, "group": group, "furniture": []}
            pi = plan_by_name.get(plan_key(label)) or plan_by_name.get(plan_key(page))
            if pi:
                current["plan"] = pi
                plans[pi - 1]["override"] = True
            locs = find_locs(label, page)
            if not locs and pi and plans[pi - 1].get("locs"):
                locs = plans[pi - 1]["locs"][:1]
            if locs:
                current["locs"] = locs
            flags = OVERRIDE_FLAGS.get(label.lower())
            if flags:
                current["varbits"] = [f[0] for f in flags]
                current["varbitNames"] = [f[1] for f in flags]
            overrides.append(current)
            continue
        item = re.match(r"^\*\s*\[\[", line)
        if item and current is not None:
            m = LINK_RE.search(line)
            fi = by_page.get(m.group(1).strip().lower())
            if fi:
                current["furniture"].append(fi)
    # Scenery found by name can be the base piece's (the Mossy totems' "Toadtem" is both): where the
    # override table has scenery of that name, use it instead.
    if unlocks:
        table_by_name = {}
        for loc in sorted(unlocks):
            table_by_name.setdefault((cache.loc_name(loc) or "").lower(), []).append(loc)
        moved = []
        for o in overrides:
            locs = o.get("locs") or []
            if not locs or locs[0] in unlocks:
                continue
            same = table_by_name.get((cache.loc_name(locs[0]) or "").lower())
            if same:
                base = [l for l in locs_by_name.get((cache.loc_name(locs[0]) or "").lower(), []) if l not in unlocks]
                k = base.index(locs[0]) if locs[0] in base else 0
                first = same[k] if k < len(same) else same[0]
                # One per piece it overrides (a size each), the table's scenery running on from the first.
                n = max(1, len(o.get("furniture") or []))
                o["locs"] = [first + i for i in range(n) if first + i in unlocks]
                moved.append(o["name"])
        if moved:
            print("  overrides moved to the override table's scenery: %s" % ", ".join(moved))
    # The game's own flag for each override (its override table, by scenery id) beats
    # OVERRIDE_FLAGS: it's the one flag the game checks. A name is kept where OVERRIDE_FLAGS agrees.
    from_cache = 0
    for o in overrides:
        hit = unlocks.get((o.get("locs") or [None])[0])
        if hit and "Marketplace" in hit[1]:
            o["market"] = True
        if o.get("plan") or hit is None:
            continue
        v = hit[0]
        names = dict(zip(o.get("varbits") or [], o.get("varbitNames") or []))
        o["varbits"] = [~v]
        o.pop("varbitNames", None)
        if names.get(~v):
            o["varbitNames"] = [names[~v]]
        from_cache += 1
    print("  override flags from the game cache: %d" % from_cache)
    no_plan = sum(1 for o in overrides if not o.get("plan"))
    unread = [o["name"] for o in overrides if not o.get("plan") and not o.get("varbits")]
    print("  overrides with no plans or flag: %s" % (", ".join(unread) or "none"))
    unused = set(OVERRIDE_FLAGS) - {o["name"].lower() for o in overrides}
    if unused:
        print("  OVERRIDE_FLAGS not on the page: %s" % ", ".join(sorted(unused)))
    no_locs = [o["name"] for o in overrides if not o.get("locs")]
    print("  overrides %d (with plans: %d, no scenery found: %s)" % (
        len(overrides), len(overrides) - no_plan, ", ".join(no_locs) or "none"))
    return overrides


def lua_values(v):
    """v as the Lua writer (lua()) leaves it, for the JSON copy: no None, "" or [] in tables (but a
    plan's empty furniture list), and strings of digits as numbers. The plugin reads the JSON
    (published updates) into the same tables as src/furniture_data.lua."""
    if isinstance(v, str) and re.fullmatch(r"-?\d+", v):
        return int(v)
    if isinstance(v, list):
        return [lua_values(x) for x in v]
    if isinstance(v, dict):
        return {k: lua_values(x) for k, x in v.items() if x is not None and x != "" and (x != [] or k == "furniture")}
    return v


def dumps(v):
    """The JSON text of the data and of update lines: one line, the same text for the same data."""
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def as_json(furniture, plans, materials, currencies, overrides, placeables, nails):
    return lua_values({"categories": CATEGORY_ORDER, "furniture": furniture, "plans": plans, "materials": materials,
                  "nails": nails or [], "currencies": currencies, "overrides": overrides, "placeables": placeables})


def write(furniture, plans, materials, currencies, overrides, placeables, nails=None, out_path=OUT_PATH,
          json_path=None):
    # Names as shown: some wiki pages end in a full stop ("'Perfect' petrified log.").
    for f in furniture:
        f.pop("page", None)
        for m in f.get("materials") or []:
            m["name"] = m["name"].rstrip(".")
    for m in materials:
        m["name"] = m["name"].rstrip(".")
    out = [
        "-- Generated by tools/build_data.py from the RuneScape Wiki (CC BY-NC-SA 3.0). Don't edit by hand.",
        "-- furniture[i]: name, category, subcategory, items (item ids, the first is the main one),",
        "--   locs (scenery ids once placed), configname, level, xp, members, materials {name, qty, m},",
        "--   ge (tradeable on the Grand Exchange), plan (index into plans, when plans unlock it),",
        "--   box (the models' bounds from the game cache: minX, maxX, minY, maxY, minZ, maxZ; y up),",
        "--   recol / remat (the scenery's recolours and rematerials, as from, to, from, to...).",
        "--   scale / offset (the scenery's model scale x, y, z, 128 = full size, and offset x, y, z).",
        "-- plans[i]: name, page, items, configname, level, method (Purchase/Drop/Unlock), source,",
        "--   price (as the wiki writes it), ge, furniture (indices into furniture), varbit (the learned",
        "--   flag's id for var.VarPlayer.FromID) and varbitName (its name, checked before trusting it).",
        "-- furniture reclaim = true: reclaimed from Diango, not built; reclaimVarbit / reclaimVarbitName:",
        "--   the flag saying you can (non-zero), where known.",
        "-- furniture marketVarbit: a Marketplace piece's unlock flag (non-zero: bought), from the cache.",
        "-- furniture override = true: no item, an override (another look) of a piece, unlocked by plans.",
        "-- plans override = true: its plans unlock an override, not a piece of their own; overrideConfig",
        "--   and locs: the override's scenery, for the preview. costs: { c (index into currencies), n,",
        "--   keep (true: a total you must reach, not spent) }, parsed from price.",
        "-- materials[m]: name, items (item ids), ge, recipe (how it's made, see tools/material_recipes.py:",
        "--   out = how many a batch makes, inputs = { { m, n } }, skill, level, how). Materials past the",
        "--   furniture's own are ingredients, for the shopping list's build-from-scratch tiers.",
        "--   shops = { { shop, at, price (coins each), stock (per visit; none: unlimited) } }, cheapest first.",
        "--   nail = { low, high }: a nail type's bend chart; avoid = true: never bought or used (black nails);",
        "--   anyNail = true: a recipe's nails, any type does (see tools/material_shops.py).",
        "-- nails: the nail types (indices into materials), lowest tier first.",
        "-- plans place = { x, z, plane, at, who }: where a plan's shop is, in game tile coordinates (its",
        "--   owner's map pin on the wiki; see tools/plan_places.py), for the map in its details.",
        "-- currencies[c]: name, items (item ids, where it's an item), var / varName (the variable that",
        "--   holds it in the currency pouch, where known).",
        "-- overrides[o]: name, group (as the wiki groups them), furniture (indices of the pieces it",
        "--   overrides), plan (index into plans, when plans unlock it), locs (its scenery, for the preview),",
        "--   varbits / varbitNames (unlock flags, any one set means it's yours), market (sold on the",
        "--   Marketplace, by the game's override table).",
        "-- placeables[k]: trophies and capes you earn and show off (see tools/placeables.py): name, group,",
        "--   source, display, rate, stuff / stuffed (needs the taxidermist; the stuffed versions' ids),",
        "--   items, locs, skill / level / price (capes you buy once you reach a level), box, recol, remat, scale, offset.",
        "local data = {}",
        "data.categories = " + lua(CATEGORY_ORDER),
        "data.furniture = {",
    ]
    out += ["    " + lua(f) + "," for f in furniture]
    out += ["}", "data.plans = {"]
    out += ["    " + lua(p) + "," for p in plans]
    out += ["}", "data.materials = {"]
    out += ["    " + lua(m) + "," for m in materials]
    out += ["}", "data.nails = " + lua(nails or [])]
    out += ["data.currencies = {"]
    out += ["    " + lua(c) + "," for c in currencies]
    out += ["}", "data.overrides = {"]
    out += ["    " + lua(o) + "," for o in overrides]
    out += ["}", "data.placeables = {"]
    out += ["    " + lua(p) + "," for p in placeables]
    out += ["}", "return data", ""]
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out))
    print("wrote", os.path.normpath(out_path))
    if json_path:
        os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
        with open(json_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(dumps(as_json(furniture, plans, materials, currencies, overrides, placeables, nails)) + "\n")
        print("wrote", os.path.normpath(json_path))


REWORK_FIRST_ITEM = 61800  # furniture and plan items start about here (61881 is the first house portal)
REWORK_FIRST_LOC = 138000  # and their scenery about here (138099 is the oak table)


def fix_locs(furniture, plans, game_root):
    """Checks each piece's scenery ids against the cache's scenery names, as fix_item_ids does
    for items: the wiki points some (the leagues pieces) at flowers. A wrong id is replaced by
    the scenery with the piece's name when exactly one rework scenery has it, else dropped, so
    the preview never shows something else. Pieces with no config name get their plan's, less
    "_recipe" (the leagues pieces have no item, so the wiki gives them none)."""
    import game_cache
    root = game_cache.find_root(game_root)
    if not root:
        return
    cache = game_cache.GameCache(root)
    by_name = cache.loc_ids_by_name(REWORK_FIRST_LOC)
    fixed, dropped = [], []
    for f in furniture:
        if not f.get("configname") and f.get("plan"):
            plan_config = plans[f["plan"] - 1].get("configname") or ""
            if plan_config.endswith("_recipe") and len(plans[f["plan"] - 1]["furniture"]) == 1:
                f["configname"] = plan_config[:-len("_recipe")]
                fixed.append("%s configname %s" % (f["name"], f["configname"]))
                if not f.get("items"):
                    # No item: an override (another look) of a piece, like the leagues Guthixian
                    # torch and portals, unlocked by learning its plans.
                    f["override"] = True
        locs = f.get("locs") or []
        good = [l for l in locs if game_cache.names_agree(f["name"], cache.loc_name(l))]
        if locs and len(good) == len(locs):
            continue
        for name in (f.get("page"), f["name"], strip_paren(f["name"])):
            found = by_name.get((name or "").lower())
            if found and len(found) == 1:
                good = found
                break
        if good != locs:
            (fixed if good else dropped).append("%s %s -> %s (%s)" % (
                f["name"], locs, good, ", ".join(str(cache.loc_name(l)) for l in locs)))
            f["locs"] = good
    for p in plans:
        # Plans that unlock no piece of their own (Mossy totems, Harvest Hollow portal nexus) and
        # plans whose pieces are all overrides unlock overrides of other pieces.
        if p["furniture"] and not all(furniture[fi - 1].get("override") for fi in p["furniture"]):
            continue
        p["override"] = True
        if not p["furniture"]:
            if (p.get("configname") or "").endswith("_recipe"):
                p["overrideConfig"] = p["configname"][:-len("_recipe")]
            found = by_name.get(p["name"].lower()) or by_name.get(strip_paren(p["name"]).lower())
            if found:
                p["locs"] = found[:1]
            fixed.append("override plan %s: config %s, scenery %s" % (p["name"], p.get("overrideConfig"), found))
    print("  scenery fixed from the game cache: %d, dropped (named otherwise): %d" % (len(fixed), len(dropped)))
    for line in fixed + ["dropped: " + d for d in dropped]:
        print("    " + line)


def strip_paren(name):
    return re.sub(r"\s*\([^)]*\)$", "", name)


def fix_item_ids(furniture, plans, materials, game_root, ge_ids):
    """Checks every item id against the game cache's item names, and looks up by name the ones
    that don't match: for some newer furniture (Havenhythe, the marketplace) the wiki's ids are
    stale, pointing at neighbouring items (Elemental totem (medium) at "Bogwart"). Ids whose
    item has no name in the cache, or whose name can't be found, are left as they are."""
    import game_cache
    root = game_cache.find_root(game_root)
    if not root:
        print("  no game cache found: item ids are the wiki's, unchecked")
        return
    cache = game_cache.GameCache(root)
    by_name = cache.obj_ids_by_name()
    report = {"fixed": [], "unfound": []}

    def fix(entry, names, what):
        # The wiki adds "(corner)", "(teak)" and the like to tell pieces apart; the game often
        # doesn't (all three oak kitchen cabinets are "Oak kitchen cabinet"). So an id whose
        # name matches without the brackets is fine, but a bracket-less name is only looked up
        # when exactly one item has it.
        names = [n for n in names if n]
        wanted = {n.lower() for n in names} | {strip_paren(n).lower() for n in names}
        ids = entry.get("items") or []
        if ids and all((cache.obj_name(i) or "").lower() in wanted for i in ids):
            return
        def ids_named(name):
            found = by_name.get(name.lower()) or []
            # Furniture and plans are items from the house rework, ids from REWORK_FIRST_ITEM up:
            # an older item with the same name (a fern, a fishing net) is something else.
            if what != "material":
                found = [i for i in found if i >= REWORK_FIRST_ITEM]
            else:
                # A material named like a piece (Amulet of glory, Cape of legends) isn't the piece.
                found = [i for i in found if i not in piece_ids]
            return found or None

        exact = [ids_named(n) for n in names]
        loose = [ids_named(strip_paren(n)) for n in names]
        for found in exact + [f for f in loose if f and len(f) == 1]:
            if found:
                found = sorted(found, reverse=True)  # the newest first: the icon uses the first
                if found != ids:
                    report["fixed"].append("%s %s %s -> %s" % (what, names[0], ids, found))
                    entry["items"] = found
                    if "ge" in entry:
                        entry["ge"] = any(i in ge_ids for i in found)
                return
        if ids or what == "furniture":
            unfound.append((entry, names, what))

    unfound = []
    piece_ids = set()
    for f in furniture:
        fix(f, [f.get("page"), f["name"]], "furniture")
    for p in plans:
        fix(p, [p.get("page")], "plan")
    piece_ids = {i for e in furniture + plans for i in e.get("items") or []}
    for m in materials:
        m["items"] = [i for i in m.get("items") or [] if i not in piece_ids]
        fix(m, [m["name"]], "material")

    # Sets the game names alike (three "Headstone"s for small, medium and large): when the items
    # with that name that no other piece uses are as many as the unmatched pieces, pair them in
    # order, the wiki's ids and the game's both running small to large.
    used = {i for f in furniture for i in f.get("items") or []}
    sets = {}
    for entry, names, what in unfound:
        if what == "furniture":
            sets.setdefault(strip_paren(entry["name"]).lower(), []).append(entry)
    paired = set()
    for loose, entries in sets.items():
        free = sorted(i for i in by_name.get(loose, []) if i >= REWORK_FIRST_ITEM and i not in used or
                      any(i in (e.get("items") or []) for e in entries))
        if len(free) == len(entries) > 0:
            for e, item in zip(sorted(entries, key=lambda e: (e.get("items") or [0])[0]), free):
                report["fixed"].append("furniture %s %s -> [%d] (in a set)" % (e["name"], e.get("items"), item))
                e["items"] = [item]
                e["ge"] = item in ge_ids
                paired.add(id(e))
    for entry, names, what in unfound:
        ids = entry.get("items") or []
        if id(entry) not in paired and ids:
            report["unfound"].append("%s %s %s (cache: %s)" % (what, names[0], ids,
                                                                 ", ".join(str(cache.obj_name(i)) for i in ids)))
    print("  item ids fixed from the game cache: %d (materials still without one: %d)" % (
        len(report["fixed"]), sum(1 for m in materials if not m.get("items"))))
    for line in report["fixed"]:
        print("    " + line)
    if report["unfound"]:
        print("  item ids not matching any cache name (kept): %d" % len(report["unfound"]))
        for line in report["unfound"]:
            print("    " + line)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cache", help="keep downloads in this folder and reuse them")
    ap.add_argument("--game-cache", help="the RuneScape client's cache folder (default: found in C:/ProgramData/Jagex)")
    ap.add_argument("--snapshot", help="read the game cache's answers from this snapshot instead (where there's no game, "
                                       "like the weekly build on GitHub)")
    ap.add_argument("--write-snapshot", help="after building, save what the game cache gave as a snapshot here")
    ap.add_argument("--out", default=OUT_PATH, help="the Lua file to write (default: src/furniture_data.lua)")
    ap.add_argument("--json-out", help="also write the data as JSON here (a release's base, or a weekly build)")
    args = ap.parse_args()
    sys.path.insert(0, HERE)
    import game_cache
    if args.snapshot and args.write_snapshot:
        sys.exit("--snapshot and --write-snapshot can't go together: a snapshot is made from the game's cache")
    if args.snapshot:
        game_cache.use_snapshot(args.snapshot)
    elif args.write_snapshot and not game_cache.find_root(args.game_cache):
        sys.exit("--write-snapshot needs the game's cache, and none was found")
    furniture, plans, materials = build(args.cache)
    mapping = json.loads(fetch(MAPPING_URL, args.cache, "mapping.json"))
    ge_ids = {m["id"] for m in mapping}
    fix_item_ids(furniture, plans, materials, args.game_cache, ge_ids)
    import material_recipes
    material_recipes.add(sys.modules[__name__], materials, mapping, args.cache)
    import material_shops
    nails = material_shops.add(sys.modules[__name__], materials, mapping, args.cache)
    import plan_places
    plan_places.add(sys.modules[__name__], plans, args.cache)
    # A piece that's an ingredient of another (a basic jewellery box in the fancy one): its item.
    piece_items = {f["name"]: f["items"] for f in furniture if f.get("items")}
    for m in materials:
        if not m.get("items") and m["name"] in piece_items:
            m["items"], m["piece"] = piece_items[m["name"]], True
    fix_locs(furniture, plans, args.game_cache)
    currencies = parse_costs(plans, args.game_cache)
    overrides = parse_overrides(furniture, plans, args.cache, args.game_cache)
    add_market_flags(furniture, args.game_cache)
    add_boxes(furniture, args.game_cache)
    # Overrides, and plans that unlock one, show their own scenery: frame it too.
    add_boxes(overrides + [p for p in plans if p.get("override") and p.get("locs")], args.game_cache, False)
    import placeables as placeables_mod
    placeables = placeables_mod.build(sys.modules[__name__], args.cache, args.game_cache)
    add_boxes(placeables, args.game_cache, False)
    write(furniture, plans, materials, currencies, overrides, placeables, nails, args.out, args.json_out)
    if args.write_snapshot:
        game_cache.write_snapshot(game_cache.find_root(args.game_cache), args.write_snapshot)


if __name__ == "__main__":
    main()
