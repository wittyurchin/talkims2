#!/usr/bin/env python3
"""The demo company in InvenTree: Rachit Packaging, a printed-carton maker in Bhopal.

    uv run python -m talkims.inventree_seed [--url http://localhost:8090]
                                            [--user talkims] [--password talkims-demo]

`python -m talkims.identity.seed` runs it too (so does the VM's seed job). Python standard
library only: `python3 backend/src/talkims/inventree_seed.py` works anywhere as well.
Safe to re-run: every record is looked up (by name, reference or SKU) before it is created,
so a half-finished run is completed; once the last purchase order exists, a run stops at once.

What it creates: board, reel, ink and chemical SKUs with their suppliers and prices; stock
in the plant's godowns; the finished cartons with bills of materials; the customers' real
purchase orders as sales orders; production (build) orders; and purchase orders for the
materials running low.

Sources: customer POs from Arian Foods (PO101N0106, PO101N0152), Manohar Foods (267100405,
267100950), Lapp India (4700018053) and Noble Dehydrates (ND/26-27/50, ND/26-27/75); the
Arian SKU and BOM sheets (RawSKU, FinishedGoods). Corrections and inventions:
- Four SKU codes were shared by two items (ARIAN1122 kraft reel 30" / GP, ARIAN1455 kraft
  reel 18" / pasting starch, ARIAN1788 kraft reel 20" / lamination adhesive, ARIAN2121
  kraft reel 25" / lamination film). The paper reels keep them (the BOMs use them that
  way); GP, starch, adhesive and film get new codes ARIAN2783, ARIAN2803, ARIAN2802,
  ARIAN2801.
- Arian's POs print HSN 0703 (onions) and garbled tax columns: cartons are HSN 4819.
  Lapp's PO shows only state GST. Taxes are not modelled; prices are before tax.
- Noble's POs carry no rates: ₹3.40 and ₹11.20 are invented. Supplier prices, stock levels,
  minimums, BOMs of the non-Arian cartons and sheet yields not in the sheets are invented.
- Paper reels are stocked in kg: a sheet cut from a reel uses width x length x GSM, plus 5%
  trim. Inks and press-room chemicals are consumable BOM lines ("check availability").
- Dates: each sales order keeps its customer's PO date in its description; due dates are
  set relative to the day the script runs, so the orders are always current in a demo.
- Customers' contact people, phones and e-mails are left out on purpose.
"""

from __future__ import annotations

import argparse
import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

COMPANY = "Rachit Packaging"
PENDING = 10  # InvenTree's status code of an order not yet issued

# --- the plant: 14-D Sector G, Industrial Area Govindpura, Bhopal ------------------------

# The plant's stores (InvenTree stock locations), name: description
LOCATIONS = {
    "Paper Godown": "Board sheets and paper reels, Govindpura Plant",
    "Ink & Chemical Store": "Inks, press-room chemicals, adhesives, starch, Govindpura Plant",
    "Finished Goods Store": "Printed and pasted cartons ready to dispatch, Govindpura Plant",
    "Dispatch Bay": "Packed orders waiting for the transporter, Govindpura Plant",
}

# name: (parent, description, keywords every part in it gets)
CATEGORIES = {
    "Raw Materials": (None, "Bought-in materials", ""),
    "Paper & Board": ("Raw Materials", "FBB board sheets, kraft and duplex reels",
                      "kagaz paper gatta board"),
    "Inks": ("Raw Materials", "Offset process inks", "ink syahi colour"),
    "Press Room Chemicals": ("Raw Materials", "Wash and plate chemicals", "chemical"),
    "Films & Adhesives": ("Raw Materials", "Lamination film and adhesive", "lamination"),
    "Gum & Starch": ("Raw Materials", "Pasting starch for box making", "gond lai paste"),
    "Packing Consumables": ("Raw Materials", "Strapping and packing material", "packing"),
    "Finished Goods": (None, "Printed cartons and boxes we make", ""),
    "Cake & Pastry Boxes": ("Finished Goods", "Bakery boxes", "dabba box"),
    "Food Packaging": ("Finished Goods", "Thali jackets, container lids", "dabba"),
    "Mono Cartons": ("Finished Goods", "Printed single-product cartons", "carton dabba"),
}  # fmt: skip

# name, city, description
SUPPLIERS = [
    ("Monit Paper Sales Agency", "Bhopal", "FBB and duplex board"),
    ("Rajdhani Papers", "Bhopal", "FBB and duplex board (second source)"),
    ("Harihar Marketing", "Indore", "Kraft paper reels"),
    ("Paras Products", "Bhopal", "Offset inks and press-room chemicals"),
    ("Jain Traders", "Bhopal", "Lamination film and adhesive"),
    ("Gold Gum", "Bhopal", "Pasting starch"),
    ("Rahul Traders", "Bhopal", "Bundling strip"),
]

# name, GSTIN, address
CUSTOMERS = [
    ("Arian Foods", "23AAFFA4255J1ZN",
     "Central WH, Plot 14, Commercial Complex, E-5, Arera Colony, Bhopal 462041"),
    ("Manohar Foods", "23AAFFM4057Q1ZX", "6, Hamidia Road, Bhopal 462001"),
    ("Lapp India", "23AAACL3002G1ZB",
     "Plot E16-E19, AKVN Industrial Area, Pilukhedi, Narsinghgarh, Rajgarh 465667"),
    ("Noble Dehydrates", "08AAUFN1780A1Z6",
     "6th km Stone, Aklera-Kota NH 52, Maithoon, Aklera 326033, Rajasthan"),
]  # fmt: skip

# --- raw materials -----------------------------------------------------------------------

# SKU code, name, category, unit, description, keywords, minimum, (location, quantity),
# [(supplier, price per unit in ₹)]
RAW = [
    ("ARIAN123", "FBB Board 29x36", "Paper & Board", "sheets", "300 GSM folding box board",
     "fbb sheet", 1000, ("Paper Godown", 2400),
     [("Monit Paper Sales Agency", 19.20), ("Rajdhani Papers", 19.60)]),
    ("ARIAN456", "FBB Board 31x41", "Paper & Board", "sheets", "300 GSM folding box board",
     "fbb sheet", 1500, ("Paper Godown", 800),
     [("Monit Paper Sales Agency", 23.50), ("Rajdhani Papers", 23.90)]),
    ("ARIAN789", "FBB Board 25x30", "Paper & Board", "sheets", "300 GSM folding box board",
     "fbb sheet", 1000, ("Paper Godown", 3000),
     [("Monit Paper Sales Agency", 13.80), ("Rajdhani Papers", 14.10)]),
    *[(sku, f'Kraft Paper Reel {w}"', "Paper & Board", "kg", "100 GSM brown kraft reel",
       "kraft brown reel", minimum, ("Paper Godown", qty), [("Harihar Marketing", 48.00)])
      for sku, w, qty, minimum in [
          ("ARIAN1455", 18, 420, 200), ("ARIAN1788", 20, 380, 200),
          ("ARIAN2454", 23, 510, 200), ("ARIAN2121", 25, 150, 300),
          ("ARIAN2789", 26, 640, 200), ("ARIAN1122", 30, 1250, 400),
          ("ARIAN2788", 36, 900, 300)]],
    *[(sku, f'Duplex Board Reel {w}"', "Paper & Board", "kg", "230 GSM duplex board reel",
       "duplex reel", minimum, ("Paper Godown", qty),
       [("Monit Paper Sales Agency", 62.00), ("Rajdhani Papers", 63.50)])
      for sku, w, qty, minimum in [
          ("ARIAN2790", 18, 260, 300), ("ARIAN2791", 20, 540, 300),
          ("ARIAN2793", 23, 720, 300), ("ARIAN2792", 25, 610, 300),
          ("ARIAN2794", 26, 480, 300), ("ARIAN2787", 30, 1800, 500),
          ("ARIAN2795", 36, 1100, 300)]],
    ("ARIAN1459", "Cyan Ink", "Inks", "kg", "Offset process ink", "blue neela", 10,
     ("Ink & Chemical Store", 22), [("Paras Products", 560.00)]),
    ("ARIAN1456", "Magenta Ink", "Inks", "kg", "Offset process ink", "pink red lal", 10,
     ("Ink & Chemical Store", 6), [("Paras Products", 580.00)]),
    ("ARIAN1457", "Yellow Ink", "Inks", "kg", "Offset process ink", "peela", 10,
     ("Ink & Chemical Store", 18), [("Paras Products", 540.00)]),
    ("ARIAN1458", "Black Ink", "Inks", "kg", "Offset process ink", "kala", 10,
     ("Ink & Chemical Store", 30), [("Paras Products", 380.00)]),
    ("ARIAN2782", "Roll Wash", "Press Room Chemicals", "litres", "Blanket and roller wash",
     "wash solvent", 20, ("Ink & Chemical Store", 35), [("Paras Products", 160.00)]),
    ("ARIAN2783", "GP (Plate Gum)", "Press Room Chemicals", "litres",
     "Plate gum; was coded ARIAN1122 in the sheet", "gp gum", 15,
     ("Ink & Chemical Store", 12), [("Paras Products", 220.00)]),
    ("ARIAN2801", 'Lamination Film Gloss 15"', "Films & Adhesives", "kg",
     "BOPP gloss film; was coded ARIAN2121 in the sheet", "film gloss", 25,
     ("Ink & Chemical Store", 70), [("Jain Traders", 210.00)]),
    ("ARIAN2802", "Lamination Adhesive", "Films & Adhesives", "kg",
     "Was coded ARIAN1788 in the sheet", "adhesive", 20, ("Ink & Chemical Store", 40),
     [("Jain Traders", 180.00)]),
    ("ARIAN2803", "Pasting Starch", "Gum & Starch", "kg",
     "Box pasting starch; was coded ARIAN1455 in the sheet", "starch", 50,
     ("Ink & Chemical Store", 160), [("Gold Gum", 42.00)]),
    ("ARIAN1470", "Bundling Strip", "Packing Consumables", "kg", "PP strapping for bundles",
     "strap patti", 20, ("Dispatch Bay", 45), [("Rahul Traders", 130.00)]),
]  # fmt: skip

# --- finished goods and their bills of materials -----------------------------------------


def sheet(sku: str, per_sheet: int) -> tuple[str, float, bool]:
    """A board sheet that yields per_sheet cartons."""
    return (sku, round(1 / per_sheet, 5), False)


def reel(sku: str, width_in: float, length_in: float, gsm: int) -> tuple[str, float, bool]:
    """kg of a reel for one sheet width x length (inches), plus 5% trim."""
    return (sku, round(width_in * length_in * 0.00064516 * gsm / 1000 * 1.05, 5), False)


def checked(*skus: str) -> list[tuple[str, float, bool]]:
    """Inks and chemicals: consumable lines, only their availability is checked."""
    per_carton = {"kg": 0.0004, "litres": 0.0002}
    units = {r[0]: r[3] for r in RAW}
    return [(s, per_carton.get(units[s], 0.001), True) for s in skus]


CMYK = ("ARIAN1459", "ARIAN1456", "ARIAN1457", "ARIAN1458")
PRESS = ("ARIAN2782", "ARIAN2783")

# SKU, name, category, description, keywords, price ₹/pc, minimum, stock, BOM
FINISHED = [
    ("FG-CB-1KG", "Cake Box 1 Kg", "Cake & Pastry Boxes", "Arian Foods. Blank 29x18 in",
     "cake box ek kilo", 14.50, 500, 600, [sheet("ARIAN123", 2), *checked(*PRESS, *CMYK)]),
    ("FG-CB-500G", "Cake Box Half Kg", "Cake & Pastry Boxes",
     "Arian Foods (their 'Cake 500g'). Final size 15x25 in", "cake box aadha kilo 500g",
     10.71, 1000, 1200, [sheet("ARIAN789", 2), *checked(*PRESS, *CMYK)]),
    ("FG-PB-SINGLE", "Pastry Box Single", "Cake & Pastry Boxes",
     "Arian Foods. Final size 15x10 in", "pastry box single", 7.04, 1000, 900,
     [sheet("ARIAN456", 8), *checked(*PRESS, *CMYK)]),
    ("FG-PB-DOUBLE", "Pastry Box Double", "Cake & Pastry Boxes",
     "Arian Foods. Final size 13x19 in", "pastry box double", 6.83, 300, 350,
     [sheet("ARIAN456", 5), *checked(*PRESS, *CMYK)]),
    ("FG-PIZZA", "Pizza Box", "Cake & Pastry Boxes",
     'Arian Foods. Sheet 15x30 in: duplex laminated on kraft, both from 30" reels',
     "pizza box", 11.00, 300, 450,
     [reel("ARIAN2787", 15, 30, 230), reel("ARIAN1122", 15, 30, 100),
      *checked(*PRESS, *CMYK, "ARIAN2803")]),
    *[(f"FG-CB-{kg}KG", f"Cake Box {kg} Kg", "Cake & Pastry Boxes",
       f"Arian Foods. Top {top}x{top} in from {tr}\" reels, bottom {bot}x{bot} in from "
       f"{br}\" reels; duplex on kraft", f"cake box {kg} kilo", price, minimum, stock,
       [reel(dt, top, top, 230), reel(kt, top, top, 100),
        reel(db, bot, bot, 230), reel(kb, bot, bot, 100),
        *checked(*PRESS, "ARIAN1459", "ARIAN1456", "ARIAN2803")])
      for kg, top, tr, bot, br, dt, kt, db, kb, price, minimum, stock in [
          (2, 17, 18, 23, 23, "ARIAN2790", "ARIAN1455", "ARIAN2793", "ARIAN2454", 24, 200, 250),
          (3, 20, 20, 26, 26, "ARIAN2791", "ARIAN1788", "ARIAN2794", "ARIAN2789", 32, 150, 180),
          (5, 25, 25, 36, 36, "ARIAN2792", "ARIAN2121", "ARIAN2795", "ARIAN2788", 48, 100, 60),
      ]],
    ("FG-MF-THALI", "Jacket Premium Thali", "Food Packaging",
     "Manohar Foods. Printed sleeve for the premium thali tray", "thali jacket sleeve",
     3.85, 2000, 4000, [sheet("ARIAN123", 8), *checked(*PRESS, *CMYK)]),
    ("FG-MF-LID450", "Lid Aluminium Container 450g", "Food Packaging",
     "Manohar Foods. Printed board lid for the 450 g foil container", "lid dhakkan",
     0.92, 5000, 7500, [sheet("ARIAN789", 28), *checked(*PRESS, "ARIAN1456", "ARIAN1458")]),
    ("FG-LAPP-INFRA4", "Olflex INFRA Mono Carton 4.0 mm²", "Mono Cartons",
     "Lapp India material RI001419", "olflex infra lapp cable carton", 22.70, 500, 0,
     [sheet("ARIAN456", 2), *checked(*PRESS, "ARIAN1456", "ARIAN1457", "ARIAN1458",
                                     "ARIAN2803")]),
    ("FG-LAPP-UNI05", "Olflex Uniplus Mono Carton 0.5 mm²", "Mono Cartons",
     "Lapp India material RI001458", "olflex uniplus lapp cable carton", 5.94, 1000, 1800,
     [sheet("ARIAN456", 8), *checked(*PRESS, "ARIAN1456", "ARIAN1457", "ARIAN1458",
                                     "ARIAN2803")]),
    ("FG-LAPP-FRLS05", "Olflex Uniplus FRLS Mono Carton 0.5 mm²", "Mono Cartons",
     "Lapp India material RI001919", "olflex frls lapp cable carton", 6.60, 1000, 0,
     [sheet("ARIAN456", 8), *checked(*PRESS, "ARIAN1456", "ARIAN1457", "ARIAN1458",
                                     "ARIAN2803")]),
    ("FG-NB-METHI28", "MC PR Rani Organic Kasoori Methi 28g", "Mono Cartons",
     "Noble Dehydrates. Size 85x35x130 mm. New artwork", "kasoori methi rani noble",
     3.40, 0, 0, [sheet("ARIAN123", 12), *checked(*PRESS, *CMYK, "ARIAN2803")]),
    ("FG-NB-TIKKI510", "MC PR Verka Aloo Tikki 510g 15pcs", "Mono Cartons",
     "Noble Dehydrates. 450+60 g pack, size 192x142x55 mm", "aloo tikki verka noble",
     11.20, 0, 0, [sheet("ARIAN456", 3), *checked(*PRESS, *CMYK, "ARIAN2803")]),
]  # fmt: skip

# --- orders ------------------------------------------------------------------------------

# customer, their PO number, PO date, [(SKU, quantity, ₹/pc)], due in days, issued?
SALES_ORDERS = [
    ("Lapp India", "4700018053", "13.04.2026",
     [("FG-LAPP-INFRA4", 5000, 22.70), ("FG-LAPP-UNI05", 5000, 5.94),
      ("FG-LAPP-FRLS05", 3000, 6.60)], 4, True),
    ("Manohar Foods", "267100405", "13/04/2026", [("FG-MF-THALI", 10000, 3.85)], 3, True),
    ("Arian Foods", "PO101N0106", "04-May-2026",
     [("FG-CB-500G", 1000, 9.98), ("FG-PB-SINGLE", 2000, 5.72), ("FG-PB-DOUBLE", 600, 6.83)],
     2, True),
    ("Noble Dehydrates", "ND/26-27/50", "28-Apr-26", [("FG-NB-METHI28", 1300, 3.40)], 6, True),
    ("Manohar Foods", "267100950", "11/05/2026", [("FG-MF-LID450", 20000, 0.92)], 9, True),
    ("Arian Foods", "PO101N0152", "15-May-2026",
     [("FG-CB-500G", 2000, 10.71), ("FG-PB-SINGLE", 1500, 7.04)], 10, False),
    ("Noble Dehydrates", "ND/26-27/75", "19-May-26", [("FG-NB-TIKKI510", 1100, 11.20)], 14, False),
]  # fmt: skip

# title, SKU, quantity, for the customer PO, due in days
BUILDS = [
    ("Olflex INFRA cartons for Lapp", "FG-LAPP-INFRA4", 5000, "4700018053", 3),
    ("Olflex FRLS cartons for Lapp", "FG-LAPP-FRLS05", 3000, "4700018053", 3),
    ("Thali jackets for Manohar", "FG-MF-THALI", 6000, "267100405", 2),
    ("Kasoori Methi cartons for Noble (new artwork)", "FG-NB-METHI28", 1300, "ND/26-27/50", 5),
    ("Half kg cake boxes for Arian", "FG-CB-500G", 2000, "PO101N0152", 8),
]

# supplier, description, [(SKU, quantity)], destination, due in days, issued?
PURCHASE_ORDERS = [
    ("Monit Paper Sales Agency", "FBB 31x41 restock: below minimum",
     [("ARIAN456", 3000)], "Paper Godown", 4, True),
    ("Harihar Marketing", 'Kraft 25" reel restock: below minimum',
     [("ARIAN2121", 600)], "Paper Godown", 6, True),
    ("Monit Paper Sales Agency", 'Duplex 18" reel restock: below minimum',
     [("ARIAN2790", 500)], "Paper Godown", 6, False),
    ("Paras Products", "Ink and plate gum restock",
     [("ARIAN1456", 25), ("ARIAN2783", 20)], "Ink & Chemical Store", 3, False),
]  # fmt: skip


# --- InvenTree REST ----------------------------------------------------------------------


class InvenTree:
    def __init__(self, url: str, user: str, password: str) -> None:
        self.url = url.rstrip("/")
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {token}", "Content-Type": "application/json"}

    def call(self, method: str, path: str, body: dict | None = None, **params):
        query = f"?{urllib.parse.urlencode(params)}" if params else ""
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            f"{self.url}/api/{path}{query}", data, self.headers, method=method
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode()[:400]
            raise SystemExit(f"{method} /api/{path} -> {e.code}: {detail}") from None
        return json.loads(raw) if raw else None

    def find(self, path: str, match: dict, **params) -> dict | None:
        """The first row of a list whose fields equal match."""
        rows = self.call("GET", path, **params)
        rows = rows["results"] if isinstance(rows, dict) else rows
        return next((r for r in rows if all(r.get(k) == v for k, v in match.items())), None)

    def ensure(self, path: str, match: dict, body: dict, **params) -> tuple[dict, bool]:
        """The row matching match, created from match | body if there is none."""
        if found := self.find(path, match, **params):
            return found, False
        return self.call("POST", path, {**match, **body}), True

    def setting(self, key: str, value: str) -> None:
        try:
            self.call("PATCH", f"settings/global/{key}/", {"value": value})
        except SystemExit as e:  # overridden by the server's environment: fine
            print(f"  (setting {key} left as is: {e})")


# --- loading -----------------------------------------------------------------------------


def load(api: InvenTree) -> None:
    # Purchase orders are made last: if the last one is there, so is everything else.
    last = PURCHASE_ORDERS[-1][1]
    if api.find("order/po/", {"description": last}, search=last):
        print(f"{COMPANY} is already loaded into {api.url}.")
        return
    today = date.today()
    made: dict[str, int] = {}

    def count(kind: str, created: bool) -> None:
        made[kind] = made.get(kind, 0) + created

    codes = api.call("GET", "settings/global/CURRENCY_CODES/")["value"]
    if "INR" not in codes.split(","):
        api.setting("CURRENCY_CODES", f"INR,{codes}")
    api.setting("INVENTREE_DEFAULT_CURRENCY", "INR")
    api.setting("INVENTREE_INSTANCE", COMPANY)
    api.setting("INVENTREE_COMPANY_NAME", COMPANY)
    # Board is counted in sheets, which InvenTree's unit registry doesn't know.
    api.ensure("units/", {"name": "sheet"}, {"definition": "1", "symbol": "sht"})

    where = {}
    for name, description in LOCATIONS.items():
        where[name], new = api.ensure(
            "stock/location/", {"name": name, "parent": None},
            {"description": description}, search=name,
        )  # fmt: skip
        count("locations", new)

    categories, extra_words = {}, {}
    for name, (parent, description, words) in CATEGORIES.items():
        parent_pk = categories[parent]["pk"] if parent else None
        categories[name], new = api.ensure(
            "part/category/", {"name": name, "parent": parent_pk},
            {"description": description}, search=name,
        )  # fmt: skip
        extra_words[name] = words
        count("categories", new)

    companies = {}
    for name, city, description in SUPPLIERS:
        companies[name], new = api.ensure(
            "company/", {"name": name},
            {"description": f"{description}. {city}", "is_supplier": True, "currency": "INR"},
            search=name,
        )  # fmt: skip
        count("suppliers", new)
    for name, gstin, address in CUSTOMERS:
        companies[name], new = api.ensure(
            "company/", {"name": name},
            {"description": address, "tax_id": gstin, "is_customer": True, "currency": "INR"},
            search=name,
        )  # fmt: skip
        count("customers", new)

    parts, supplier_parts, buy_price = {}, {}, {}
    for sku, name, cat, unit, description, words, minimum, (loc, qty), sources in RAW:
        parts[sku], new = api.ensure(
            "part/", {"IPN": sku},
            {"name": name, "category": categories[cat]["pk"], "units": unit,
             "description": description, "keywords": f"{words} {extra_words[cat]}".strip(),
             "minimum_stock": minimum, "purchaseable": True, "component": True,
             "default_location": where[loc]["pk"]},
            search=sku,
        )  # fmt: skip
        count("raw materials", new)
        for n, (supplier, price) in enumerate(sources, start=1):
            sp, new = api.ensure(
                "company/part/",
                {"part": parts[sku]["pk"], "supplier": companies[supplier]["pk"]},
                {"SKU": f"{sku}-S{n}", "description": f"{name} from {supplier}"},
                part=parts[sku]["pk"],
            )  # fmt: skip
            supplier_parts.setdefault(sku, sp)  # the first supplier is the preferred one
            buy_price.setdefault(sku, price)
            _, new = api.ensure(
                "company/price-break/", {"part": sp["pk"]},
                {"quantity": 1, "price": price, "price_currency": "INR"}, part=sp["pk"],
            )  # fmt: skip
            count("supplier prices", new)
        _, new = api.ensure(
            "stock/", {"part": parts[sku]["pk"], "location": where[loc]["pk"]},
            {"quantity": qty, "supplier_part": supplier_parts[sku]["pk"],
             "batch": f"GRN-{today:%y%m}-{sku[-3:]}"},
            part=parts[sku]["pk"],
        )  # fmt: skip
        count("stock items", new)

    goods_store = where["Finished Goods Store"]["pk"]
    for sku, name, cat, description, words, price, minimum, stock, bom in FINISHED:
        parts[sku], new = api.ensure(
            "part/", {"IPN": sku},
            {"name": name, "category": categories[cat]["pk"], "units": "pcs",
             "description": description, "keywords": f"{words} {extra_words[cat]}".strip(),
             "minimum_stock": minimum, "assembly": True, "salable": True,
             "component": False, "purchaseable": False,
             "default_location": goods_store},
            search=sku,
        )  # fmt: skip
        count("finished goods", new)
        api.ensure(
            "pricing/sale-price/", {"part": parts[sku]["pk"]},
            {"quantity": 1, "price": price, "price_currency": "INR"}, part=parts[sku]["pk"],
        )  # fmt: skip
        for sub, quantity, consumable in bom:
            _, new = api.ensure(
                "bom/", {"part": parts[sku]["pk"], "sub_part": parts[sub]["pk"]},
                {"quantity": quantity, "consumable": consumable},
                part=parts[sku]["pk"],
            )  # fmt: skip
            count("BOM lines", new)
        if stock:
            _, new = api.ensure(
                "stock/", {"part": parts[sku]["pk"], "location": goods_store},
                {"quantity": stock}, part=parts[sku]["pk"],
            )  # fmt: skip
            count("stock items", new)

    sales_orders = {}
    for customer, po, po_date, lines, due, issued in SALES_ORDERS:
        so, new = api.ensure(
            "order/so/", {"customer_reference": po},
            {"customer": companies[customer]["pk"], "order_currency": "INR",
             "description": f"{customer} PO {po} dated {po_date}",
             "target_date": str(today + timedelta(days=due))},
            search=po,
        )  # fmt: skip
        sales_orders[po] = so
        count("sales orders", new)
        for sku, quantity, price in lines:
            api.ensure(
                "order/so-line/", {"order": so["pk"], "part": parts[sku]["pk"]},
                {"quantity": quantity, "sale_price": price, "sale_price_currency": "INR"},
                order=so["pk"],
            )  # fmt: skip
        if issued and so["status"] == PENDING:
            api.call("POST", f"order/so/{so['pk']}/issue/", {})

    for title, sku, quantity, po, due in BUILDS:
        _, new = api.ensure(
            "build/", {"title": title},
            {"part": parts[sku]["pk"], "quantity": quantity,
             "sales_order": sales_orders[po]["pk"],
             "destination": where["Finished Goods Store"]["pk"],
             "target_date": str(today + timedelta(days=due))},
            search=title,
        )  # fmt: skip
        count("build orders", new)

    for supplier, description, lines, destination, due, issued in PURCHASE_ORDERS:
        order, new = api.ensure(
            "order/po/", {"description": description},
            {"supplier": companies[supplier]["pk"], "order_currency": "INR",
             "destination": where[destination]["pk"],
             "target_date": str(today + timedelta(days=due))},
            search=description.split(":")[0],
        )  # fmt: skip
        count("purchase orders", new)
        for sku, quantity in lines:
            api.ensure(
                "order/po-line/", {"order": order["pk"], "part": supplier_parts[sku]["pk"]},
                {"quantity": quantity, "purchase_price": buy_price[sku],
                 "purchase_price_currency": "INR"},
                order=order["pk"],
            )  # fmt: skip
        if issued and order["status"] == PENDING:
            api.call("POST", f"order/po/{order['pk']}/issue/", {})

    print(f"{COMPANY} loaded into {api.url}:")
    for kind, n in made.items():
        print(f"  {kind}: {n} created")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", default="http://localhost:8090")
    parser.add_argument("--user", default="talkims")
    parser.add_argument("--password", default="talkims-demo")
    args = parser.parse_args()
    load(InvenTree(args.url, args.user, args.password))


if __name__ == "__main__":
    main()
