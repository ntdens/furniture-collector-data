"""Where materials can be bought from NPC shops, and the nail types, for the shopping list.

- materials[m].shops = [ { shop, at (where), price (coins each), stock (per visit; None: unlimited) } ],
  from the wiki's `storeline` bucket: coin shops only, current (not historical) stock, cheapest first.
- Every nail type is a material with nail = { low, high } (its bend chart on the wiki's Nails page:
  the chance a nail is used, not bent, is the skilling chance from low at level 1 to high at 99);
  black nails also get avoid = true (never bought or used: they cost far more).
- The furniture's own nail materials ("Nails", "Steel nails", "Bronze nails") get anyNail = true:
  any nail type does. "Nails" was linked to a quest item of that name; it gets steel nails' id.
- data.nails = indices of the nail materials, lowest tier first (written by build_data.write).
"""
import hashlib
import html
import re

# The wiki's Nails page: Construction bend chart (low, high) per type, lowest tier first.
NAILS = [
    ("Bronze nails", 64, 200),
    ("Iron nails", 96, 300),
    ("Steel nails", 128, 400),
    ("Black nails", 144, 450),
    ("Mithril nails", 160, 500),
    ("Adamant nails", 192, 600),
    ("Rune nails", 224, 700),
]
STEEL_NAILS_ID = 1539
MAX_SHOPS = 4


def _num(v):
    m = re.fullmatch(r"\s*([\d,]+(?:\.\d+)?)\s*", str(v or ""))
    return float(m.group(1).replace(",", "")) if m else None


def _place(text):
    """'[[Prifddinas]]' -> 'Prifddinas', '[[A|B]]' -> 'B'."""
    text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", str(text or ""))
    text = re.sub(r"<[^>]*>", "", text)
    text = html.unescape(text).replace("\u00a0", " ")
    # "1st floor[UK]2nd floor[US] of X": the UK floor only.
    text = re.sub(r"(\d+\w\w floor)\[UK\]\d+\w\w floor\[US\]", r"\1", text)
    text = re.sub(r"<[^>]*>|'''?|\{\{[^}]*\}\}", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _yes(v):
    return v not in (None, "", False, 0, "0", "false", "no")


def _storelines(b, names, cache_dir, batch=40):
    rows, names = [], sorted(set(names))
    fields = ["page_name", "sold_item", "store_sell_price", "store_currency", "store_stock", "store_stock_infinite",
              "quantity", "is_historical", "store_location"]
    for i in range(0, len(names), batch):
        part = names[i:i + batch]
        where = ".where(bucket.Or(%s))" % ",".join("{'sold_item',%s}" % b.quote(n) for n in part)
        query = "bucket('storeline').select(%s)%s.limit(5000).run()" % (b.fields_sql(fields), where)
        key = hashlib.md5("|".join(part).encode()).hexdigest()[:10]
        rows += b.bucket_query(query, cache_dir, "storeline_%d_%s.json" % (i, key))
    return rows


def add(b, materials, mapping, cache_dir):
    """b: the build_data module. Extends `materials` in place; returns data.nails (indices)."""
    index = {m["name"]: i + 1 for i, m in enumerate(materials)}
    ge_by_name = {m["name"].lower(): m["id"] for m in mapping if m.get("name")}
    ge_ids = {m["id"] for m in mapping}

    # The furniture's nail materials: any nail type does.
    for m in materials:
        if m["name"] in ("Nails",) or m["name"] in [n for n, _, _ in NAILS]:
            m["anyNail"] = True
        if m["name"] == "Nails":
            m["items"], m["ge"] = [STEEL_NAILS_ID], True

    # Every nail type, as a material.
    new = [n for n, _, _ in NAILS if n not in index]
    ids_by_name = {}
    for r in (b.bucket_by_pages("infobox_item", ["item_id"], new, cache_dir) if new else []):
        for i in b.all_ints(r.get("item_id")):
            ids_by_name.setdefault(r["page_name"], [])
            if i not in ids_by_name[r["page_name"]]:
                ids_by_name[r["page_name"]].append(i)
    for name in new:
        ids = ids_by_name.get(name) or ([ge_by_name[name.lower()]] if name.lower() in ge_by_name else [])
        index[name] = len(materials) + 1
        materials.append({"name": name, "items": ids, "ge": any(i in ge_ids for i in ids)})
    nails = []
    for name, low, high in NAILS:
        mat = materials[index[name] - 1]
        mat["nail"] = {"low": low, "high": high}
        if name == "Black nails":
            mat["avoid"] = True
        nails.append(index[name])

    # Shops.
    rows = _storelines(b, [m["name"] for m in materials], cache_dir)
    by_item = {}
    for r in rows:
        if _yes(r.get("is_historical")):
            continue
        cur = r.get("store_currency") or []
        cur = cur if isinstance(cur, list) else [cur]
        if [c.lower() for c in cur] != ["coins"]:
            continue
        price, qty = _num(r.get("store_sell_price")), _num(r.get("quantity")) or 1
        if not price or price <= 0:
            continue
        stock = None if _yes(r.get("store_stock_infinite")) else _num(r.get("store_stock"))
        if stock is not None and stock <= 0:
            stock = None if str(r.get("store_stock") or "").strip() in ("", "inf", "∞") else stock
            if stock is not None:
                continue
        shop = {"shop": r["page_name"], "at": _place(r.get("store_location")) or None,
                "price": int(round(price / qty)) or 1, "stock": int(stock * qty) if stock else None}
        lst = by_item.setdefault(r["sold_item"], {})
        old = lst.get(shop["shop"])
        # The same shop twice (two stock lines): keep the cheaper, then the bigger stock.
        if old is None or (shop["price"], -(shop["stock"] or 1e12)) < (old["price"], -(old["stock"] or 1e12)):
            lst[shop["shop"]] = shop
    count = 0
    for m in materials:
        shops = sorted(by_item.get(m["name"], {}).values(), key=lambda s: (s["price"], -(s["stock"] or 1e12), s["shop"]))
        if shops:
            m["shops"] = [{k: v for k, v in s.items() if v is not None} for s in shops[:MAX_SHOPS]]
            count += 1
    print("  materials sold in shops: %d of %d; nail types: %d" % (count, len(materials), len(nails)))
    return nails
