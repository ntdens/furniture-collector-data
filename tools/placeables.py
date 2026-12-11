"""Placeables: things you earn elsewhere and show off in your house, not furniture you build.
Trophies (boss, slayer, fishing and Leagues trophies, mounted on wall mounts and pedestals) from the
wiki's "Trophies" page, and capes (hung on a mahogany gilded cape stand) from the stand's page.

Each: name, group, source (who or what gives it), how (how you get it, in words), display (what it
sits on), rate (boss drop rate), stuff (true: needs the taxidermist first), items (item ids, every
version), stuffed (the stuffed versions' ids), locs (its scenery once placed), skill / level / price
(capes bought once you reach a level in a skill), from the wiki's item and scenery buckets and the game
cache's scenery names."""
import hashlib
import re

GROUPS = ["Boss trophies", "Slayer trophies", "Fishing trophies", "Leagues trophies", "Capes"]
SECTION_GROUP = {"Boss trophies": "Boss trophies", "Slayer trophies": "Slayer trophies",
                 "Leagues trophies": "Leagues trophies", "Fishing trophies": "Fishing trophies"}
DISPLAYS = ["Wall mount", "Large wall mount", "Small pedestal", "Large pedestal", "Huge pedestal"]
# The game's skill order (Player.GetXPUncapped ids 0-28), by the names the capes use.
SKILLS = ["Attack", "Defence", "Strength", "Constitution", "Ranged", "Prayer", "Magic", "Cooking", "Woodcutting",
          "Fletching", "Fishing", "Firemaking", "Crafting", "Smithing", "Mining", "Herblore", "Agility", "Thieving",
          "Slayer", "Farming", "Runecrafting", "Hunter", "Construction", "Summoning", "Dungeoneering",
          "Divination", "Invention", "Archaeology", "Necromancy"]
CAPE_PRICE, MASTER_PRICE = 99000, 120000
TAXIDERMY = 50000
REWORK_FIRST_LOC = 138000

LINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]")
PLINK = re.compile(r"\{\{plink[tp]?\|([^}]*)\}\}")


def _plink(args):
    """{{plinkt|Name|pic=..|link=Page|txt=Text}}: (page, shown name)."""
    parts = args.split("|")
    named = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
    page = named.get("link", parts[0]).strip()
    return page, named.get("txt", parts[0]).strip()


def parse_trophies(text):
    out, group, league, display = [], None, None, None
    for line in text.split("\n"):
        h = re.match(r"^==\s*([^=]+?)\s*==\s*$", line)
        if h:
            group = SECTION_GROUP.get(h.group(1))
            continue
        if not group or not line.startswith("|") or line.startswith(("|-", "|}")):
            continue
        p = PLINK.search(line)
        if not p:
            continue
        page, name = _plink(p.group(1))
        links = [(m.group(1).strip(), (m.group(2) or m.group(1)).strip()) for m in LINK.finditer(line)]
        shown = [l for l in links if l[0] not in DISPLAYS]
        mount = next((l[0] for l in links if l[0] in DISPLAYS), None)
        if group == "Leagues trophies":
            lm = re.search(r"rowspan=\"?\d+\"?\s*\|\s*\[\[([^\]|]+)", line)
            if lm:
                league = lm.group(1).strip()
            display = mount or display
            source = league
        else:
            display = mount
            source = shown[0][1] if shown else ""
        furniture = links[-1][0] if links and links[-1][0] not in DISPLAYS else None
        rate = re.search(r"\b1/\d+\b", line)
        out.append({
            "name": name, "group": group, "page": page, "source": source, "display": display,
            "rate": rate.group(0) if rate else None, "stuff": "{{yes}}" in line.lower(),
            "furniturePage": furniture,
        })
    return out


def parse_capes(text):
    out = []
    body = text.split("==Capes==", 1)[-1]
    for line in body.split("\n"):
        if not line.startswith("|") or line.startswith(("|-", "|}")):
            continue
        m = LINK.search(line)
        pages = [_plink(a)[0] for a in PLINK.findall(line)]
        if not m or not pages:
            continue
        name = (m.group(2) or m.group(1)).strip()
        entry = {"name": name, "group": "Capes", "pages": pages, "display": "Cape stand"}
        sm = re.match(r"^(\w+) (master )?cape$", name, re.I)
        if sm and sm.group(1).capitalize() in SKILLS:
            master = bool(sm.group(2))
            entry.update(skill=sm.group(1).capitalize(), level=120 if master else 99,
                         price=MASTER_PRICE if master else CAPE_PRICE,
                         source=sm.group(1).capitalize() + (" mastery" if master else ""))
        else:
            entry["source"] = ""
        out.append(entry)
    return out


def _ids(v):
    if isinstance(v, list):
        return [int(x) for x in v if str(x).lstrip("-").isdigit()]
    return [int(v)] if str(v).lstrip("-").isdigit() else []


def _bucket(b, bucket, fields, pages, cache_dir, tag):
    """bucket_by_pages with cache file names of its own."""
    rows, pages = [], sorted(set(p for p in pages if p))
    for i in range(0, len(pages), 40):
        part = pages[i:i + 40]
        where = ".where(bucket.Or(%s))" % ",".join("{'page_name',%s}" % b.quote(p) for p in part)
        query = "bucket('%s').select(%s)%s.limit(5000).run()" % (bucket, b.fields_sql(["page_name"] + fields), where)
        key = hashlib.md5("|".join(part).encode()).hexdigest()[:10]
        rows += b.bucket_query(query, cache_dir, "placeables_%s_%s_%s.json" % (tag, bucket, key))
    return rows


def build(b, cache_dir, game_root):
    """b: the build_data module (its wiki helpers)."""
    trophies = parse_trophies(b.wikitext("Trophies", cache_dir))
    capes = parse_capes(b.wikitext("Mahogany gilded cape stand", cache_dir))
    item_pages = [t["page"] for t in trophies] + [p for c in capes for p in c["pages"]]
    # Older trophies (the slayer heads, the fish) keep their stuffed version on a page of its own.
    item_pages += [t["page"] + " (stuffed)" for t in trophies if t["stuff"]]
    items = {}
    for r in _bucket(b, "infobox_item", ["item_id", "configname"], item_pages, cache_dir, "items"):
        ids = _ids(r.get("item_id"))
        e = items.setdefault(r["page_name"], {"ids": [], "stuffed": []})
        for i in ids:
            if i not in e["ids"]:
                e["ids"].append(i)
            if (r.get("configname") or "").endswith("_stuffed") and i not in e["stuffed"]:
                e["stuffed"].append(i)
    scenery = {}
    for r in _bucket(b, "infobox_scenery", ["object_id"], [t["furniturePage"] for t in trophies], cache_dir, "locs"):
        for i in _ids(r.get("object_id")):
            scenery.setdefault(r["page_name"], [])
            if i not in scenery[r["page_name"]]:
                scenery[r["page_name"]].append(i)
    locs_by_name, objs_by_name, cache = {}, {}, None
    try:
        import game_cache
        root = game_cache.find_root(game_root)
        if root:
            cache = game_cache.GameCache(root)
            locs_by_name = cache.loc_ids_by_name(REWORK_FIRST_LOC)
            objs_by_name = cache.obj_ids_by_name()
    except Exception as e:
        print("  placeables: no names from the game cache (%s)" % e)

    def agrees(name_of, i, keys):
        n = name_of(i)
        return bool(n) and any(game_cache.names_agree(n, k) for k in keys)

    fixed = []

    def check_ids(keys, ids, stuffed, stuff):
        """The wiki's item ids for the newer trophies are often someone else's (Chaos Elemental's
        head gave "Corrupted Surge"): when any id's cache name doesn't match, take the cache's items
        of that name instead. Two of the same name: the second is the stuffed one."""
        if not cache or not ids:
            return ids, stuffed
        if all(agrees(cache.obj_name, i, keys) for i in ids):
            return ids, stuffed
        for k in keys:
            found = objs_by_name.get(k.lower())
            if found:
                fixed.append(keys[0])
                found = sorted(found)
                return found, (found[1:] if stuff else [])
        return [i for i in ids if agrees(cache.obj_name, i, keys)], [i for i in stuffed if agrees(cache.obj_name, i, keys)]

    def check_locs(keys, locs):
        """Only scenery named like the trophy (the wiki lists placeholders, "ph", and others'
        scenery); none left, the cache's scenery of that name."""
        if not cache:
            return locs
        good = [l for l in locs if agrees(cache.loc_name, l, keys)]
        if not good:
            for k in keys:
                if locs_by_name.get(k.lower()):
                    return sorted(locs_by_name[k.lower()])
        return good

    out, no_items, no_locs = [], [], []
    for t in trophies:
        it = items.get(t["page"], {"ids": [], "stuffed": []})
        extra = items.get(t["page"] + " (stuffed)")
        if extra:
            it = {"ids": it["ids"] + [i for i in extra["ids"] if i not in it["ids"]],
                  "stuffed": it["stuffed"] + [i for i in extra["ids"] if i not in it["stuffed"]]}
        # Scenery: the furniture page's, else the game's scenery named like it ("Mounted swordfish",
        # "Soul obelisk" for "Soul obelisk (trophy)").
        locs = scenery.get(t["furniturePage"])
        for key in ((t["furniturePage"] or "").lower(), t["name"].lower(),
                    re.sub(r"\s*\(trophy\)$", "", t["name"].lower())):
            if locs:
                break
            locs = locs_by_name.get(key)
        keys = [k for k in (t["page"], t["name"], re.sub(r"\s*\(trophy\)$", "", t["name"])) if k]
        ids, stuffed = check_ids(keys, it["ids"], it["stuffed"], t["stuff"])
        locs = check_locs(keys + ([t["furniturePage"]] if t["furniturePage"] else []), locs or [])
        p = {"name": t["name"], "group": t["group"], "source": t["source"], "display": t["display"],
             "items": ids, "locs": sorted(locs)}
        if t["rate"]:
            p["rate"] = t["rate"]
        if t["stuff"]:
            p["stuff"] = True
            p["stuffed"] = stuffed
        out.append(p)
    for c in capes:
        ids, locs = [], []
        for page in c["pages"]:
            for i in items.get(page, {"ids": []})["ids"]:
                if i not in ids:
                    ids.append(i)
            for l in locs_by_name.get(page.lower(), []):
                if l not in locs:
                    locs.append(l)
        p = {"name": c["name"], "group": "Capes", "source": c["source"], "display": c["display"],
             "items": ids, "locs": locs}
        for k in ("skill", "level", "price"):
            if k in c:
                p[k] = c[k]
        out.append(p)
    if fixed:
        print("  placeables with item ids from the game cache (the wiki's named something else): %s"
              % ", ".join(fixed))
    for p in out:
        if not p["items"]:
            no_items.append(p["name"])
        if not p["locs"]:
            no_locs.append(p["name"])
    print("  placeables %d (%s)" % (len(out), ", ".join("%s %d" % (g, sum(1 for p in out if p["group"] == g))
                                                         for g in GROUPS)))
    if no_items:
        print("  placeables with no item ids: %s" % ", ".join(no_items))
    if no_locs:
        print("  placeables with no scenery: %s" % ", ".join(no_locs))
    return out
