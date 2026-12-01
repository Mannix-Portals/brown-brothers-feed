"""
Brown Brothers Automotive -> Meta (Facebook/Instagram) vehicle catalog feed.

Crawls the dealer's Carsforsale.com inventory pages, skips vehicles with no
listed price, and writes feed/brown-brothers-vehicles.csv.

Safety: if the scrape finds far fewer vehicles than yesterday's feed (site
down, layout changed), the old feed is kept and the run fails so GitHub
emails you instead of wiping the Meta catalog.
"""

import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse, parse_qs, urlencode, urlunparse

import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------- settings
DEALER = {
    "name": "Brown Brothers Automotive Sales And Service LLC",
    "base_url": "https://www.brownbrothersautomotive.com",
    "inventory_path": "/cars-for-sale",
    "addr1": "3749 Burgoyne Ave",
    "city": "Hudson Falls",
    "region": "NY",
    "postal_code": "12839",
    "country": "United States",
    "phone": "(518) 516-5446",
}
OUTPUT_FILE = "feed/brown-brothers-vehicles.csv"
MIN_KEEP_RATIO = 0.5      # new feed must have >= 50% of yesterday's rows
MAX_IMAGES = 10           # photos per vehicle in the feed
REQUEST_DELAY = 1.0       # seconds between requests (be polite)

# Site category page -> Meta body_style value
BODY_STYLE_PAGES = {
    "/suv-for-sale": "SUV",
    "/pickup-for-sale": "TRUCK",
    "/sedan-for-sale": "SEDAN",
    "/wagon-for-sale": "WAGON",
    "/minivan-for-sale": "MINIVAN",
    "/hatchback-for-sale": "HATCHBACK",
}

MULTI_WORD_MAKES = ["Mercedes-Benz", "Land Rover", "Alfa Romeo", "Aston Martin", "Rolls-Royce"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

KNOWN_MAKES = [
    "Acura", "Alfa Romeo", "Audi", "BMW", "Buick", "Cadillac", "Chevrolet", "Chrysler", "Dodge",
    "Fiat", "Ford", "Genesis", "GMC", "Honda", "Hyundai", "INFINITI", "Jaguar", "Jeep", "Kia",
    "Land Rover", "Lexus", "Lincoln", "Mazda", "Mercedes-Benz", "MINI", "Mitsubishi", "Nissan",
    "Polestar", "Porsche", "Ram", "Rivian", "Subaru", "Tesla", "Toyota", "Volkswagen", "Volvo",
]
DETAIL_RE = re.compile(r"/Inventory/Details/([0-9a-fA-F-]{36})")
VIN_RE = re.compile(r"\b([A-HJ-NPR-Z0-9]{17})\b")
MONEY_RE = re.compile(r"\$\s?([\d,]+(?:\.\d{2})?)")

session = requests.Session()
session.headers.update(HEADERS)


# ---------------------------------------------------------------- helpers
def get(url):
    for attempt in range(3):
        try:
            r = session.get(url, timeout=30)
            if r.status_code == 200:
                time.sleep(REQUEST_DELAY)
                return r.text
            print(f"  HTTP {r.status_code} for {url}")
        except requests.RequestException as e:
            print(f"  error {e} for {url}")
        time.sleep(15 * (attempt + 1))
    return None


def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


def labeled_value(lines, label):
    """Find 'Label: value' or 'Label' on one line and value on the next."""
    same_line = re.compile(rf"^{re.escape(label)}\s*:\s*(.+)$", re.I)
    alone = re.compile(rf"^{re.escape(label)}\s*:?$", re.I)
    for i, line in enumerate(lines):
        m = same_line.match(line)
        if m:
            return m.group(1).strip()
        if alone.match(line) and i + 1 < len(lines):
            return lines[i + 1].strip()
    return ""


def set_query(url, key, value):
    parts = urlparse(url)
    q = parse_qs(parts.query)
    q[key] = [str(value)]
    return urlunparse(parts._replace(query=urlencode(q, doseq=True)))


# ---------------------------------------------------------------- listing pages
def card_for(soup, guid):
    """Smallest element containing this vehicle's links and no other vehicle."""
    link = soup.find("a", href=re.compile(guid))
    node, best = link, link
    while node is not None and node.parent is not None:
        parent = node.parent
        guids = set(DETAIL_RE.findall(str(parent)))
        if guids and guids != {guid}:
            break
        best = parent
        node = parent
    return best


def parse_card(card, guid, base):
    lines = [clean(t) for t in card.get_text("\n").split("\n") if clean(t)]
    text = "\n".join(lines)

    title = ""
    for h in card.find_all(["h2", "h3", "h4"]):
        if re.match(r"^\d{4}\s", clean(h.get_text())):
            title = clean(h.get_text())
            break
    if not title:
        for a in card.find_all("a", href=DETAIL_RE):
            if re.match(r"^\d{4}\s", clean(a.get_text())):
                title = clean(a.get_text())
                break

    price = None
    if not re.search(r"request price|call for price", text, re.I):
        idx = next((i for i, l in enumerate(lines) if l.lower().startswith("price")), None)
        search_area = "\n".join(lines[idx:idx + 3]) if idx is not None else text
        m = MONEY_RE.search(search_area)
        if m:
            price = float(m.group(1).replace(",", ""))

    mileage = re.sub(r"[^\d]", "", labeled_value(lines, "Mileage"))

    img = ""
    for tag in card.find_all("img"):
        src = tag.get("src") or tag.get("data-src") or ""
        if "carsforsale.com" in src:
            img = src
            break

    return {
        "guid": guid,
        "url": f"{base}/Inventory/Details/{guid}",
        "title": title,
        "price": price,
        "mileage": mileage,
        "engine": labeled_value(lines, "Engine"),
        "transmission": labeled_value(lines, "Transmission"),
        "drivetrain": labeled_value(lines, "Drivetrain"),
        "exterior_color": labeled_value(lines, "Ext. Color"),
        "images": [img] if img else [],
    }


def total_count(text):
    m = re.search(r"Showing\s+[\d,]+\s*-\s*[\d,]+\s+of\s+([\d,]+)", text, re.I)
    if not m:
        m = re.search(r"([\d,]+)\s+(?:Vehicles|Results|Cars)\b", text, re.I)
    return int(m.group(1).replace(",", "")) if m else None


def add_from_html(html, vehicles):
    soup = BeautifulSoup(html, "html.parser")
    gained = 0
    for guid in dict.fromkeys(DETAIL_RE.findall(html)):
        if guid not in vehicles:
            vehicles[guid] = parse_card(card_for(soup, guid), guid, DEALER["base_url"])
            gained += 1
    return soup, gained


def read_page(url):
    """One listing page -> ({guid: card}, site_total, html). Only page 1 is reachable on this site."""
    html = get(url)
    if not html:
        return {}, None, ""
    vehicles = {}
    soup, _ = add_from_html(html, vehicles)
    return vehicles, total_count(soup.get_text(" ")), html


def slug(name):
    return name.lower().replace(" ", "-")


def crawl_listing(start_url, debug_name=None):
    """All vehicles under a listing URL. If it has more than one page, split it by make, then model."""
    vehicles, total, html = read_page(start_url)
    print(f"  {start_url}: {len(vehicles)} of {total}")
    if not (total and len(vehicles) < total):
        return vehicles, total

    base = DEALER["base_url"]
    lines = {clean(t).lower() for t in BeautifulSoup(html, "html.parser").get_text("\n").split("\n")}
    makes = [m for m in KNOWN_MAKES if m.lower() in lines]
    print(f"  Splitting by make: {', '.join(makes)}")
    for make in makes:
        mv, mt, mhtml = read_page(f"{base}/{slug(make)}-for-sale")
        vehicles.update(mv)
        print(f"    {make}: {len(mv)} of {mt}")
        if mt and len(mv) < mt:
            for model in sorted(model_names_from_filters(mhtml)):
                url = f"{base}/{slug(make)}/{model.lower().replace(' ', '+')}-for-sale"
                v2, t2, _ = read_page(url)
                vehicles.update(v2)
                if v2:
                    print(f"      {model}: {len(v2)} of {t2}")

    if len(vehicles) < total:
        print(f"  WARNING: found {len(vehicles)} of {total} vehicles")
        if debug_name and html:
            os.makedirs("feed", exist_ok=True)
            with open(f"feed/{debug_name}", "w", encoding="utf-8") as f:
                f.write(html)
    return vehicles, total


def sitemap_guids():
    """Vehicle ids listed in the site's sitemap(s), if any."""
    guids, todo, seen = [], [DEALER["base_url"] + "/sitemap.xml"], set()
    while todo and len(seen) < 20:
        url = todo.pop(0)
        if url in seen:
            continue
        seen.add(url)
        xml = get(url) or ""
        guids += DETAIL_RE.findall(xml)
        todo += [u for u in re.findall(r"<loc>\s*([^<]+\.xml[^<]*)\s*</loc>", xml) if u not in seen]
    return list(dict.fromkeys(guids))


def card_from_detail(guid):
    """Build listing-style data from a vehicle's own page (used for sitemap-only vehicles)."""
    url = f"{DEALER['base_url']}/Inventory/Details/{guid}"
    html = get(url)
    if not html:
        return None
    soup = BeautifulSoup(html, "html.parser")
    lines = [clean(t) for t in soup.get_text("\n").split("\n") if clean(t)]
    ld = json_ld_vehicle(soup)
    title = ""
    for h in soup.find_all(["h1", "h2"]):
        if re.match(r"^\d{4}\s", clean(h.get_text())):
            title = clean(h.get_text())
            break
    price = None
    offers = ld.get("offers") or {}
    offers = offers[0] if isinstance(offers, list) and offers else offers
    try:
        price = float(str(offers.get("price", "")).replace(",", "")) or None
    except (ValueError, AttributeError):
        price = None
    if price is None and not re.search(r"request price|call for price", " ".join(lines[:200]), re.I):
        m = MONEY_RE.search(labeled_value(lines, "Price"))
        price = float(m.group(1).replace(",", "")) if m else None
    odo = ld.get("mileageFromOdometer") or {}
    mileage = re.sub(r"[^\d]", "", str(odo.get("value", "")) if isinstance(odo, dict) else str(odo)) \
        or re.sub(r"[^\d]", "", labeled_value(lines, "Mileage"))
    og = soup.find("meta", property="og:image")
    return {
        "guid": guid, "url": url, "title": title, "price": price, "mileage": mileage,
        "engine": labeled_value(lines, "Engine"),
        "transmission": labeled_value(lines, "Transmission"),
        "drivetrain": labeled_value(lines, "Drivetrain"),
        "exterior_color": labeled_value(lines, "Ext. Color") or labeled_value(lines, "Exterior Color"),
        "images": [og["content"]] if og and og.get("content") else [],
    }


# ---------------------------------------------------------------- detail pages
def json_ld_vehicle(soup):
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data])
        for item in items:
            t = item.get("@type", "")
            t = " ".join(t) if isinstance(t, list) else t
            if any(k in t for k in ("Car", "Vehicle", "Product")):
                return item
    return {}


def enrich_from_detail(v):
    html = get(v["url"])
    if not html:
        return
    soup = BeautifulSoup(html, "html.parser")
    lines = [clean(t) for t in soup.get_text("\n").split("\n") if clean(t)]
    ld = json_ld_vehicle(soup)

    brand = ld.get("brand")
    v["make"] = clean(brand.get("name") if isinstance(brand, dict) else brand or "") or labeled_value(lines, "Make")
    v["model"] = clean(ld.get("model") if isinstance(ld.get("model"), str) else "") or labeled_value(lines, "Model")
    v["trim"] = labeled_value(lines, "Trim")
    v["vin"] = clean(ld.get("vehicleIdentificationNumber", "")) or labeled_value(lines, "VIN")
    if not VIN_RE.fullmatch(v["vin"] or ""):
        m = VIN_RE.search(" ".join(lines))
        v["vin"] = m.group(1) if m else ""
    v["stock"] = labeled_value(lines, "Stock") or labeled_value(lines, "Stock #")
    v["exterior_color"] = v["exterior_color"] or clean(ld.get("color", "")) or labeled_value(lines, "Exterior Color")
    v["body_style"] = labeled_value(lines, "Body Style") or labeled_value(lines, "Bodystyle")
    v["fuel_type"] = meta_fuel(v.get("engine", "") + " " + labeled_value(lines, "Fuel Type"))

    # gallery photos: largest carsforsale CDN images, de-duplicated by file
    imgs = []
    og = soup.find("meta", property="og:image")
    if og and og.get("content"):
        imgs.append(og["content"])
    for tag in soup.find_all(["img", "source", "a"]):
        for attr in ("data-src", "src", "data-full", "data-zoom", "href", "srcset"):
            val = tag.get(attr) or ""
            for u in re.findall(r"https://cdn\d*\.carsforsale\.com/[^\s,\"']+", val):
                imgs.append(u)
    by_file, order = {}, []
    for u in imgs:
        key = urlparse(u).path.strip("/").split("/")[0]
        w = int((parse_qs(urlparse(u).query).get("width") or ["0"])[0] or 0)
        if key not in by_file:
            order.append(key)
            by_file[key] = (w, u)
        elif w > by_file[key][0]:
            by_file[key] = (w, u)
    dealer_logo_paths = {k for k in order if k == "67687ae64fb827771f13640b0244be3b"}
    gallery = [by_file[k][1] for k in order if k not in dealer_logo_paths]
    if gallery:
        v["images"] = gallery[:MAX_IMAGES]


# ---------------------------------------------------------------- mapping
def split_title(title, models):
    """'2024 Jeep Grand Cherokee L Limited' -> (2024, Jeep, Grand Cherokee L, Limited)."""
    m = re.match(r"^(\d{4})\s+(.*)$", title)
    if not m:
        return "", "", "", ""
    year, rest = m.groups()
    make = next((mk for mk in MULTI_WORD_MAKES if rest.lower().startswith(mk.lower())), rest.split(" ")[0])
    rest = rest[len(make):].strip()
    best = ""
    for mod in models:
        if (rest.lower() == mod.lower() or rest.lower().startswith(mod.lower() + " ")) and len(mod) > len(best):
            best = mod
    model = rest[:len(best)] if best else rest.split(" ")[0]
    trim = rest[len(model):].strip()
    return year, make, model, trim


def model_names_from_filters(html):
    """Read model names from the 'Name (count)' filter list on the inventory page."""
    soup = BeautifulSoup(html, "html.parser")
    names = set()
    for line in soup.get_text("\n").split("\n"):
        m = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9 .\-/]+?)\s*\((\d+)\)\s*$", line)
        if m:
            names.add(m.group(1).strip())
    return names


def meta_body(s):
    s = (s or "").lower()
    for word, value in (("pickup", "TRUCK"), ("truck", "TRUCK"), ("cab", "TRUCK"), ("suv", "SUV"),
                        ("sport utility", "SUV"), ("crossover", "CROSSOVER"), ("minivan", "MINIVAN"),
                        ("van", "VAN"), ("wagon", "WAGON"), ("hatch", "HATCHBACK"),
                        ("coupe", "COUPE"), ("convertible", "CONVERTIBLE"), ("sedan", "SEDAN")):
        if word in s:
            return value
    # every non-SUV category on this site fits on one page, so anything unmatched is from the SUV list
    return "SUV"


def meta_fuel(s):
    s = (s or "").lower()
    for word, value in (("plug-in", "PLUGIN_HYBRID"), ("hybrid", "HYBRID"), ("electric", "ELECTRIC"),
                        ("diesel", "DIESEL"), ("flex", "FLEX"), ("gas", "GASOLINE")):
        if word in s:
            return value
    return ""


def meta_drivetrain(s):
    s = (s or "").lower()
    if "all wheel" in s or "awd" in s:
        return "AWD"
    if "four wheel" in s or "4wd" in s or "4x4" in s:
        return "4X4"
    if "front wheel" in s or "fwd" in s:
        return "FWD"
    if "rear wheel" in s or "rwd" in s:
        return "RWD"
    return "OTHER" if s else ""


def meta_transmission(s):
    s = (s or "").lower()
    if not s:
        return ""
    return "MANUAL" if "manual" in s and "automatic" not in s else "AUTOMATIC"


def to_row(v, body_styles, models):
    year, make, model, trim = split_title(v["title"], models)
    make = v.get("make") or make
    model = v.get("model") or model
    trim = v.get("trim") or trim
    desc_bits = [
        f"{int(v['mileage']):,} miles" if v["mileage"] else "",
        v["engine"], v["transmission"], v["drivetrain"],
        f"{v['exterior_color']} exterior" if v["exterior_color"] else "",
    ]
    description = f"Used {v['title']}. " + ", ".join(b for b in desc_bits if b) + f". Available at {DEALER['name']} in {DEALER['city']}, {DEALER['region']}."
    row = {
        "vehicle_id": v.get("vin") or v["guid"],
        "vin": v.get("vin", ""),
        "title": v["title"],
        "description": description,
        "url": v["url"],
        "make": make,
        "model": model,
        "year": year,
        "trim": trim,
        "mileage.value": v["mileage"],
        "mileage.unit": "MI",
        "price": f"{v['price']:.2f} USD",
        "state_of_vehicle": "USED",
        "body_style": body_styles.get(v["guid"]) or meta_body(v.get("body_style", "")),
        "exterior_color": v.get("exterior_color", ""),
        "transmission": meta_transmission(v["transmission"]),
        "drivetrain": meta_drivetrain(v["drivetrain"]),
        "fuel_type": v.get("fuel_type") or meta_fuel(v.get("engine", "")),
        "availability": "AVAILABLE",
        "dealer_name": DEALER["name"],
        "dealer_phone": DEALER["phone"],
        "address.addr1": DEALER["addr1"],
        "address.city": DEALER["city"],
        "address.region": DEALER["region"],
        "address.postal_code": DEALER["postal_code"],
        "address.country": DEALER["country"],
    }
    for i in range(MAX_IMAGES):
        row[f"image[{i}].url"] = v["images"][i] if i < len(v["images"]) else ""
    return row


# ---------------------------------------------------------------- main
def previous_row_count():
    if not os.path.exists(OUTPUT_FILE):
        return 0
    with open(OUTPUT_FILE, newline="", encoding="utf-8") as f:
        return max(sum(1 for _ in f) - 1, 0)


def main():
    base = DEALER["base_url"]
    start = base + DEALER["inventory_path"]

    print("Reading inventory pages...")
    first_html = get(start) or ""
    if not first_html:
        print("ABORT: the dealer site is returning errors right now (down or blocking). Keeping old feed.")
        sys.exit(1)
    models = model_names_from_filters(first_html)
    vehicles, total = crawl_listing(start, debug_name="debug_inventory_page.html")
    if total and len(vehicles) < total:
        print("Checking sitemap for vehicles missed by paging...")
        for guid in sitemap_guids():
            if guid not in vehicles:
                card = card_from_detail(guid)
                if card and card["title"]:
                    vehicles[guid] = card
        print(f"  now {len(vehicles)} of {total}")

    print("Reading body style pages...")
    body_styles = {}
    for path, style in BODY_STYLE_PAGES.items():
        found, cat_total, _ = read_page(base + path)
        for guid in found:
            body_styles[guid] = style
        print(f"  {style}: {len(found)} of {cat_total}")

    priced = {g: v for g, v in vehicles.items() if v["price"]}
    skipped = [v["title"] for v in vehicles.values() if not v["price"]]
    print(f"Found {len(vehicles)} vehicles, {len(priced)} with prices, {len(skipped)} skipped (no price).")

    print("Reading vehicle detail pages...")
    for v in priced.values():
        enrich_from_detail(v)

    rows = [to_row(v, body_styles, models) for v in priced.values() if v["title"]]
    # vehicle_id must be unique; fall back to the site's listing id on any clash
    ids = [r["vehicle_id"] for r in rows]
    for r, v in zip(rows, [v for v in priced.values() if v["title"]]):
        if ids.count(r["vehicle_id"]) > 1:
            r["vehicle_id"] = v["guid"]

    prev = previous_row_count()
    if prev >= 10 and len(rows) < prev * MIN_KEEP_RATIO:
        print(f"ABORT: only {len(rows)} vehicles vs {prev} yesterday. Keeping old feed.")
        sys.exit(1)
    if not rows:
        print("ABORT: no vehicles found. Keeping old feed.")
        sys.exit(1)

    os.makedirs(os.path.dirname(OUTPUT_FILE), exist_ok=True)
    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    with open("feed/last_run.txt", "w", encoding="utf-8") as f:
        f.write(
            f"Last run: {datetime.now(timezone.utc).isoformat()}\n"
            f"Vehicles on site (site's count): {total}\n"
            f"Vehicles found: {len(vehicles)}\n"
            f"Vehicles in feed: {len(rows)}\n"
            f"Skipped (no price): {len(skipped)}\n" + "".join(f"  - {t}\n" for t in skipped)
        )
    print(f"Wrote {len(rows)} vehicles to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
