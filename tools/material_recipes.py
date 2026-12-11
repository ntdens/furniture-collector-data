"""Recipes for the materials furniture uses, and for what those are made from, down to things
that are gathered or bought (logs, ores, cloth): the shopping list's "build from scratch" tiers.

From the wiki's "recipe" bucket. A material can have several recipes (an oak plank from the
Sawmill, from a sawmill operator for coins, or by Plank Make); one is kept, preferring a skill
recipe made at a facility over a spell or an NPC service. Each kept recipe becomes
materials[m].recipe = { out (how many one batch makes), inputs = { { m, n } }, skill, level, how }.
Ingredients that aren't materials yet are added to the materials list (with item ids from the
wiki's item infoboxes, else the GE's item names)."""
import json

MAX_DEPTH = 5           # tiers below a furniture material
NEVER_EXPAND = {"coins"}  # a fee, not something you make
# Divination transmutes gathered things into others (logs into oak logs, ore into coal, fish into
# better fish): those stay at the bottom of the tree, gathered or bought, not made.
SKIP_SKILLS = {"Divination"}


def gathered(name):
    """Logs, ores and raw fish: gathered or bought, never expanded (even where some recipe makes
    them: magic logs from cursed ones, gold ore from nuggets)."""
    n = name.lower()
    return n in NEVER_EXPAND or n.endswith(" logs") or n == "logs" or n.endswith(" ore") or n in ("coal", "luminite")         or n.startswith("raw ")


def _qty(v, default=1):
    try:
        q = float(str(v).replace(",", ""))
        return int(q) if q == int(q) else q
    except (TypeError, ValueError):
        return default


def _score(rec):
    """Lower is better: a skill recipe at a facility, then any skill recipe, then services and
    spells last; fewer inputs breaks ties."""
    score = 0
    if rec.get("process"):
        score += 100  # a spell (Plank Make, Superheat Item): needs runes
    if not rec.get("skill"):
        score += 10   # an NPC service
    if not rec.get("facility"):
        score += 1
    return score * 100 + len(rec.get("materials") or [])


def _recipe_rows(b, names, cache_dir):
    rows = b.bucket_by_pages("recipe", ["production_json"], names, cache_dir)
    by = {}
    for r in rows:
        try:
            rec = json.loads(r.get("production_json") or "")
        except ValueError:
            continue
        by.setdefault(r["page_name"], []).append(rec)
    return by


def _pick(name, recs):
    good = []
    for rec in recs:
        outs = [o for o in rec.get("outputs") or [] if (o.get("name") or o.get("page")) == name]
        mats = [m for m in rec.get("materials") or [] if m.get("name")]
        if not outs or not mats:
            continue
        if any(m["name"] == name for m in mats):
            continue  # makes itself (a repair, a recharge)
        if any(s.get("name") in SKIP_SKILLS for s in rec.get("skills") or []):
            continue
        good.append((_score(rec), rec, outs[0], mats))
    if not good:
        return None
    good.sort(key=lambda g: g[0])
    _, rec, out, mats = good[0]
    skill = (rec.get("skills") or [{}])[0]
    how = rec.get("facility") or rec.get("process") or rec.get("tool") or ""
    return {"out": _qty(out.get("quantity")), "inputs": [(m["name"], _qty(m.get("quantity"))) for m in mats],
            "skill": skill.get("name") or None, "level": _qty(skill.get("level"), None) if skill.get("level") else None,
            "how": how if isinstance(how, str) else ", ".join(how)}


def add(b, materials, mapping, cache_dir):
    """b: the build_data module. Extends `materials` in place."""
    index = {m["name"]: i + 1 for i, m in enumerate(materials)}
    ge_by_name = {m["name"].lower(): m["id"] for m in mapping if m.get("name")}
    ge_ids = {m["id"] for m in mapping}
    recipes, depth_of = {}, {m["name"]: 0 for m in materials}
    todo = [m["name"] for m in materials if not gathered(m["name"])]
    depth = 0
    while todo and depth <= MAX_DEPTH:
        by = _recipe_rows(b, todo, cache_dir)
        nxt = []
        for name in todo:
            rec = _pick(name, by.get(name) or [])
            if not rec:
                continue
            recipes[name] = rec
            for iname, _ in rec["inputs"]:
                if iname not in depth_of:
                    depth_of[iname] = depth + 1
                    if not gathered(iname):
                        nxt.append(iname)
        todo = sorted(set(nxt))
        depth += 1

    # New ingredients become materials, with item ids.
    new = sorted(n for n in depth_of if n not in index)
    ids_by_name = {}
    if new:
        for r in b.bucket_by_pages("infobox_item", ["item_id"], new, cache_dir):
            for i in b.all_ints(r.get("item_id")):
                ids_by_name.setdefault(r["page_name"], [])
                if i not in ids_by_name[r["page_name"]]:
                    ids_by_name[r["page_name"]].append(i)
    missing = []
    for name in new:
        ids = ids_by_name.get(name) or ([ge_by_name[name.lower()]] if name.lower() in ge_by_name else [])
        if not ids:
            missing.append(name)
        index[name] = len(materials) + 1
        materials.append({"name": name, "items": ids, "ge": any(i in ge_ids for i in ids)})

    # A recipe whose ingredient isn't an item (a spell: "Lvl-5 enchant") can't be shopped for.
    bad = {n for n in new if not (ids_by_name.get(n) or n.lower() in ge_by_name)}
    for name in [n for n, rec in recipes.items() if any(i in bad and i not in recipes for i, _ in rec["inputs"])]:
        del recipes[name]
    for name, rec in recipes.items():
        mat = materials[index[name] - 1]
        mat["recipe"] = {"out": rec["out"], "inputs": [{"m": index[n], "n": q} for n, q in rec["inputs"]],
                         "skill": rec["skill"], "level": rec["level"], "how": rec["how"]}
    print("  material recipes: %d (ingredients added: %d, with no item id: %s)" % (
        len(recipes), len(new), ", ".join(missing[:20]) + (" ..." if len(missing) > 20 else "") if missing else "none"))
