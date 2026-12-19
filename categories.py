"""
categories.py - EVERY category the tracker can crawl, and the search "prompts" used to crawl it.
==========================================================================================
Edit this file to add / remove categories or change what is searched. No other file needs to change.

One line per category:

    C(key, "Display name", [search prompts...], min_price=..., must=regex-or-None, dept=..., junk=..., bands=..., brands=[...], guess=regex)

  key        short id, lower-case, no spaces. Used for the dashboard, Telegram routing (TELEGRAM_BOT_TOKEN_<KEY>,
             TELEGRAM_CHAT_ID_<KEY>) and `python tracker.py discover --category <key>`.
  prompts    every search phrase that is crawled for this category (a category can have many: "atta", "rice", "dal" ...).
  min_price  products cheaper than this are ignored (kills accessories/junk for expensive categories).
  must       regex the title must match to be kept (None = keep everything the search returns).
  dept       Amazon.in search department (i=...). Use "aps" for all departments if a department returns nothing.
  junk       True = drop cases / covers / chargers / spares etc. (right for phones, laptops, TVs ...; wrong for accessories).
  bands      price bands crawled one by one so a category with thousands of products is fully covered (see BAND sets below).
  brands     extra "<brand> <prompt>" crawls to dig deeper into big categories.
  guess      regex used to guess the category of a product you add by hand (first match wins, top to bottom).
"""
import re
from typing import Any, Dict, List, Optional

from common import env_f

# the cheapest product kept per category (rupees). Anything cheaper found by a crawl is ignored, and cheaper crawler-added ones are removed at start.
# Change in .env: MIN_PRICE_MOBILES=9000  MIN_PRICE_LAPTOPS=12000
MIN_PRICE_MOBILES = env_f("MIN_PRICE_MOBILES", 9000)
MIN_PRICE_LAPTOPS = env_f("MIN_PRICE_LAPTOPS", 12000)

# ----------------------------------------------------------------------------- price band sets (rupees)
BAND_MOBILES = [(0, 7000), (7000, 10000), (10000, 13000), (13000, 16000), (16000, 20000), (20000, 25000), (25000, 30000),
                (30000, 40000), (40000, 60000), (60000, 100000), (100000, 400000)]
BAND_LAPTOPS = [(0, 25000), (25000, 35000), (35000, 45000), (45000, 55000), (55000, 70000), (70000, 90000), (90000, 120000),
                (120000, 200000), (200000, 700000)]
BAND_TVS = [(0, 10000), (10000, 15000), (15000, 20000), (20000, 30000), (30000, 45000), (45000, 70000), (70000, 120000), (120000, 800000)]
GENERIC_BANDS = [(0, 1500), (1500, 3000), (3000, 6000), (6000, 12000), (12000, 25000), (25000, 60000), (60000, 500000)]
BAND_CHEAP = [(0, 100), (100, 250), (250, 500), (500, 1000), (1000, 2500), (2500, 10000), (10000, 100000)]   # daily essentials, beauty ...
BAND_MID = [(0, 300), (300, 600), (600, 1000), (1000, 2000), (2000, 4000), (4000, 8000), (8000, 20000), (20000, 100000)]  # fashion, home ...

BRAND_MOBILES = ["samsung", "apple iphone", "xiaomi", "redmi", "realme", "oneplus", "vivo", "oppo", "iqoo", "poco", "motorola",
                 "nothing", "google pixel", "infinix", "tecno", "lava", "itel", "honor", "nokia", "ai+"]
BRAND_LAPTOPS = ["hp", "dell", "lenovo", "asus", "acer", "msi", "apple macbook", "samsung", "infinix", "gigabyte"]
BRAND_TVS = ["samsung", "lg", "sony", "mi", "redmi", "tcl", "hisense", "vu", "acer", "toshiba", "oneplus", "motorola", "haier"]

CAT_DEFS: Dict[str, Dict[str, Any]] = {}
GUESS_ORDER: List[str] = []


def C(key: str, name: str, prompts: List[str], min_price: float = 0, must: Optional[str] = None, dept: str = "aps", junk: bool = False,
      bands: Optional[list] = None, brands: Optional[List[str]] = None, guess: Optional[str] = None, group: str = "") -> None:
    CAT_DEFS[key] = dict(name=name, prompts=prompts, min_price=min_price, must=must, dept=dept, junk=junk,
                         bands=bands or GENERIC_BANDS, brands=brands or [], guess=guess, group=group)
    if guess:
        GUESS_ORDER.append(key)


# ============================================================================= ELECTRONICS
C("mobiles", "Mobiles", ["smartphone", "5g mobile phone"], MIN_PRICE_MOBILES, r"\b\d+\s?GB\b", "electronics", True, BAND_MOBILES, BRAND_MOBILES,
  r"smartphone|\b5G\b|\b\d+\s?GB\b", "Electronics")
C("laptops", "Laptops", ["laptop", "gaming laptop", "macbook"], MIN_PRICE_LAPTOPS, r"laptop|notebook|macbook|chromebook", "computers", True, BAND_LAPTOPS, BRAND_LAPTOPS,
  r"laptop|notebook|macbook|chromebook", "Electronics")
C("tvs", "TVs", ["smart tv", "led tv 4k"], 4000, r"\bTV\b|television", "electronics", True, BAND_TVS, BRAND_TVS, r"\bTV\b|television", "Electronics")
C("tablets", "Tablets", ["tablet", "ipad"], 3000, r"tablet|\btab\b|ipad", "electronics", True, None, None, r"\btablet\b|ipad|\btab\b", "Electronics")
C("smartwatches", "Smartwatches", ["smartwatch", "fitness band"], 500, r"watch|band", "electronics", True, None, None, r"smart ?watch", "Electronics")
C("headphones", "Headphones & Earbuds", ["wireless earbuds", "headphones", "neckband"], 300, r"earbud|headphone|earphone|neckband|buds",
  "electronics", True, None, None, r"earbud|headphone|earphone|neckband|\bbuds\b", "Electronics")
C("speakers", "Speakers & Soundbars", ["bluetooth speaker", "soundbar", "home theatre"], 400, r"speaker|soundbar|theatre", "electronics", True,
  None, None, r"speaker|soundbar", "Electronics")
C("monitors", "Monitors", ["monitor", "gaming monitor"], 4000, r"monitor", "computers", True, None, None, r"\bmonitor\b", "Electronics")
C("cameras", "Cameras", ["camera", "dslr mirrorless", "action camera"], 3000, r"camera|dslr|mirrorless|gopro", "electronics", True, None, None,
  r"\bcamera\b|dslr|mirrorless|gopro", "Electronics")
C("acs", "Air Conditioners", ["air conditioner", "inverter split ac"], 15000, r"\bAC\b|air conditioner|split|inverter", "home-improvement", True,
  None, None, r"air conditioner|\bsplit ac\b|\bAC\b", "Electronics")
C("refrigerators", "Refrigerators", ["refrigerator", "double door fridge"], 8000, r"refrigerator|fridge", "home-improvement", True, None, None,
  r"refrigerator|\bfridge\b", "Electronics")
C("washing_machines", "Washing Machines", ["washing machine", "front load washing machine"], 6000, r"washing machine|washer", "home-improvement",
  True, None, None, r"washing machine", "Electronics")
C("microwaves", "Microwaves & Ovens", ["microwave oven", "otg oven", "air fryer"], 2500, r"microwave|oven|air fryer", "kitchen", True, None, None,
  r"microwave|\botg\b|air fryer", "Electronics")
C("water_heaters", "Geysers & Heaters", ["water heater geyser", "room heater"], 1500, r"geyser|heater", "home-improvement", True, None, None,
  r"geyser|water heater|room heater", "Electronics")
C("fans_coolers", "Fans & Coolers", ["ceiling fan", "air cooler", "table fan"], 800, r"fan|cooler", "home-improvement", True, None, None,
  r"ceiling fan|air cooler|table fan|\bfan\b", "Electronics")
C("air_purifiers", "Air & Water Purifiers", ["air purifier", "water purifier ro"], 2000, r"purifier", "home-improvement", True, None, None,
  r"purifier", "Electronics")
C("vacuums", "Vacuum Cleaners", ["vacuum cleaner", "robot vacuum"], 1500, r"vacuum|robot", "home-improvement", True, None, None, r"vacuum", "Electronics")
C("printers", "Printers & Scanners", ["printer", "inkjet printer"], 2500, r"printer|scanner", "computers", True, None, None, r"printer|scanner", "Electronics")
C("routers", "Routers & Networking", ["wifi router", "mesh wifi"], 600, r"router|mesh|wi-?fi|modem", "computers", True, None, None,
  r"\brouter\b|mesh wi-?fi", "Electronics")
C("storage", "Storage (SSD / HDD / Pendrive)", ["ssd", "external hard disk", "pendrive", "memory card"], 400, r"ssd|hdd|hard (disk|drive)|pen ?drive|memory card|flash drive|\bsd\b",
  "computers", True, None, None, r"\bssd\b|hard (disk|drive)|pen ?drive|memory card", "Electronics")
C("pc_peripherals", "Keyboards, Mice & PC Parts", ["gaming keyboard", "wireless mouse", "graphics card", "processor"], 300, None, "computers", True,
  None, None, r"keyboard|mouse|graphics card|motherboard|processor", "Electronics")
C("gaming", "Gaming Consoles", ["gaming console", "playstation", "xbox"], 2000, r"playstation|xbox|nintendo|console|gaming", "videogames", True,
  None, None, r"playstation|xbox|nintendo|console", "Electronics")
C("powerbanks", "Power Banks", ["power bank"], 500, r"power ?bank", "electronics", False, None, None, r"power ?bank", "Electronics")
C("projectors", "Projectors", ["projector", "portable projector"], 3000, r"projector", "electronics", True, None, None, r"projector", "Electronics")
C("cctv", "CCTV & Smart Home", ["cctv camera", "smart plug", "video doorbell", "smart lock"], 500, r"cctv|camera|doorbell|smart|lock", "electronics",
  True, None, None, r"cctv|doorbell|smart plug|smart lock", "Electronics")
C("mobile_accessories", "Mobile Accessories", ["mobile charger", "phone case", "usb cable", "screen protector"], 0, None, "electronics", False,
  BAND_CHEAP, None, None, "Electronics")

# ============================================================================= DAILY ESSENTIALS / GROCERY
C("daily_essentials", "Daily Essentials", ["atta", "rice", "toor dal", "cooking oil", "sugar", "salt", "ghee", "detergent powder",
                                           "dish wash", "floor cleaner", "toilet cleaner", "tissue paper", "handwash"], 5, None, "grocery", False,
  BAND_CHEAP, None, r"\batta\b|\brice\b|\bdal\b|cooking oil|detergent|dish ?wash|floor cleaner|tissue|handwash", "Daily essentials")
C("snacks_beverages", "Snacks & Beverages", ["snacks", "biscuits", "chips", "tea", "coffee", "soft drink", "chocolate", "noodles"], 5, None,
  "grocery", False, BAND_CHEAP, None, r"biscuit|chips|namkeen|\btea\b|coffee|chocolate|noodles", "Daily essentials")
C("dry_fruits_spices", "Dry Fruits & Spices", ["almonds", "cashew", "dry fruits", "masala", "turmeric", "honey"], 20, None, "grocery", False,
  BAND_CHEAP, None, r"almond|cashew|raisin|dry fruit|masala|turmeric|\bhoney\b", "Daily essentials")
C("packaged_food", "Packaged Food & Oils", ["breakfast cereal", "oats", "pasta", "sauce ketchup", "pickle", "jam"], 20, None, "grocery", False,
  BAND_CHEAP, None, r"cereal|oats|pasta|ketchup|pickle|\bjam\b", "Daily essentials")
C("personal_care", "Personal Care", ["shampoo", "soap", "toothpaste", "face wash", "deodorant", "body lotion", "sanitary pads"], 10, None, "beauty",
  False, BAND_CHEAP, None, r"shampoo|\bsoap\b|toothpaste|face ?wash|deodorant|body lotion|sanitary", "Daily essentials")
C("baby_care", "Baby Care", ["diapers", "baby wipes", "baby food", "baby lotion"], 20, None, "baby", False, BAND_CHEAP, None,
  r"diaper|baby wipes|baby food|baby lotion", "Daily essentials")
C("pet_supplies", "Pet Supplies", ["dog food", "cat food", "pet shampoo", "cat litter"], 50, None, "pets", False, BAND_MID, None,
  r"dog food|cat food|\bpet\b|cat litter", "Daily essentials")

# ============================================================================= BEAUTY & HEALTH
C("beauty", "Beauty & Makeup", ["lipstick", "foundation", "serum", "sunscreen", "perfume", "hair oil", "moisturizer"], 50, None, "beauty", False,
  BAND_MID, None, r"lipstick|foundation|serum|sunscreen|perfume|hair oil|moisturi[sz]er|kajal|mascara", "Beauty & Health")
C("health", "Health & Supplements", ["protein powder", "multivitamin", "omega 3", "bp monitor", "glucometer", "thermometer"], 100, None, "hpc", False,
  BAND_MID, None, r"protein|vitamin|omega|bp monitor|glucometer|thermometer|supplement", "Beauty & Health")
C("grooming", "Grooming & Appliances", ["hair dryer", "hair straightener", "epilator", "beard trimmer"], 300, r"dryer|straight|epilator|trimmer|shaver",
  "beauty", True, None, None, r"hair dryer|straightener|epilator|beard trimmer", "Beauty & Health")
C("trimmers", "Trimmers & Shavers", ["trimmer", "electric shaver"], 400, r"trimmer|shaver|razor", "beauty", True, None, None,
  r"trimmer|shaver|razor", "Beauty & Health")

# ============================================================================= HOME, KITCHEN & FURNITURE
C("kitchen_appliances", "Kitchen Appliances", ["mixer grinder", "induction cooktop", "electric kettle", "pressure cooker", "toaster", "juicer"], 500,
  None, "kitchen", True, BAND_MID, None, r"mixer grinder|induction|kettle|pressure cooker|toaster|juicer", "Home & Kitchen")
C("cookware", "Cookware & Dining", ["non stick pan", "cookware set", "dinner set", "water bottle", "lunch box", "storage containers"], 100, None,
  "kitchen", False, BAND_MID, None, r"non[- ]stick|cookware|dinner set|water bottle|lunch box|container", "Home & Kitchen")
C("furniture", "Furniture", ["office chair", "study table", "sofa", "bed", "wardrobe", "shoe rack", "bookshelf"], 500, None, "home-improvement",
  False, GENERIC_BANDS, None, r"office chair|study table|\bsofa\b|\bbed\b|wardrobe|shoe rack|bookshelf|mattress", "Home & Kitchen")
C("bedding", "Bedding & Furnishing", ["bedsheet", "pillow", "blanket", "curtains", "mattress", "towel"], 100, None, "home-improvement", False,
  BAND_MID, None, r"bedsheet|pillow|blanket|curtain|towel", "Home & Kitchen")
C("home_decor", "Home Decor & Lighting", ["led bulb", "wall decor", "table lamp", "led strip lights", "clock"], 50, None, "home-improvement", False,
  BAND_MID, None, r"led bulb|wall decor|lamp|led strip|wall clock", "Home & Kitchen")
C("tools", "Tools & Hardware", ["drill machine", "tool kit", "screwdriver set", "angle grinder", "multimeter"], 200, None, "home-improvement", False,
  BAND_MID, None, r"drill|tool kit|screwdriver|grinder|multimeter", "Home & Kitchen")
C("garden", "Garden & Outdoors", ["plant pot", "garden tools", "seeds", "lawn mower"], 50, None, "garden", False, BAND_MID, None,
  r"plant pot|garden|\bseeds\b|lawn", "Home & Kitchen")

# ============================================================================= FASHION
C("men_fashion", "Men's Clothing", ["men tshirt", "men jeans", "men shirt", "men jacket", "men track pants"], 100, None, "apparel", False, BAND_MID,
  None, r"\bmen'?s?\b.*(t-?shirt|jeans|shirt|jacket|trousers)", "Fashion")
C("women_fashion", "Women's Clothing", ["women kurti", "women dress", "saree", "women jeans", "women top", "leggings"], 100, None, "apparel", False,
  BAND_MID, None, r"\bwomen'?s?\b.*(kurti|dress|jeans|top)|saree|kurta set|leggings", "Fashion")
C("kids_fashion", "Kids' Clothing", ["boys clothing", "girls dress", "kids tshirt"], 100, None, "apparel", False, BAND_MID, None,
  r"\b(boys?|girls?|kids?)\b.*(dress|tshirt|t-shirt|clothing)", "Fashion")
C("footwear", "Footwear", ["men sports shoes", "women sandals", "sneakers", "running shoes", "slippers", "formal shoes"], 200, None, "shoes", False,
  BAND_MID, None, r"shoes?|sandals?|sneakers?|slippers?|flip flops?|loafers?", "Fashion")
C("watches", "Watches", ["men watch", "women watch", "analog watch"], 300, r"watch", "watches", False, BAND_MID, None, r"\bwatch\b", "Fashion")
C("jewellery", "Jewellery", ["gold plated necklace", "earrings", "silver jewellery", "bracelet", "ring"], 100, None, "jewelry", False, BAND_MID,
  None, r"necklace|earrings?|bracelet|jewell?ery|pendant", "Fashion")
C("bags_luggage", "Bags & Luggage", ["backpack", "trolley bag", "laptop bag", "handbag", "wallet"], 200, None, "luggage", False, BAND_MID, None,
  r"backpack|trolley|luggage|handbag|wallet|duffle", "Fashion")
C("eyewear", "Sunglasses & Eyewear", ["sunglasses", "men sunglasses", "women sunglasses"], 150, r"sunglass|eyewear|glasses", "apparel", False,
  BAND_MID, None, r"sunglass|eyewear", "Fashion")

# ============================================================================= OTHERS
C("toys", "Toys & Games", ["toys", "lego", "remote control car", "board games", "soft toy", "puzzle"], 50, None, "toys", False, BAND_MID, None,
  r"\btoys?\b|lego|remote control|board game|soft toy|puzzle", "Others")
C("baby_gear", "Baby Products", ["baby stroller", "baby cot", "baby carrier", "feeding bottle"], 200, None, "baby", False, BAND_MID, None,
  r"stroller|baby cot|baby carrier|feeding bottle", "Others")
C("sports_fitness", "Sports & Fitness", ["dumbbells", "yoga mat", "badminton racket", "cricket bat", "treadmill", "cycle", "gym gloves"], 100, None,
  "sporting", False, BAND_MID, None, r"dumbbell|yoga mat|badminton|cricket|treadmill|bicycle|gym", "Others")
C("books", "Books", ["books", "bestseller novel", "upsc books", "exam guide", "kids story book"], 30, None, "books", False, BAND_CHEAP, None,
  r"paperback|hardcover|novel|\bbook\b", "Others")
C("stationery", "Stationery & Office", ["notebook", "pen", "office chair mat", "calculator", "printer paper a4", "marker"], 10, None, "office-products",
  False, BAND_CHEAP, None, r"notebook|\bpen\b|calculator|printer paper|marker", "Others")
C("automotive", "Car & Bike Accessories", ["car accessories", "bike helmet", "car vacuum cleaner", "dash cam", "engine oil", "car cover"], 100, None,
  "automotive", False, BAND_MID, None, r"car accessor|helmet|dash ?cam|engine oil|car cover|bike", "Others")
C("music", "Musical Instruments", ["guitar", "keyboard piano", "ukulele", "microphone", "audio interface"], 300, None, "musical-instruments", False,
  BAND_MID, None, r"guitar|piano|ukulele|microphone", "Others")
C("industrial", "Industrial & Scientific", ["safety gloves", "lab equipment", "welding", "ladder"], 100, None, "industrial", False, BAND_MID, None,
  r"safety gloves|welding|ladder", "Others")

# ----------------------------------------------------------------------------- derived views (kept for the rest of the code)
CATEGORIES = {k: (v["prompts"][0], v["min_price"], v["must"], None) for k, v in CAT_DEFS.items()}   # key -> (first prompt, min price, must, -)
CATEGORY_NAMES = {k: v["name"] for k, v in CAT_DEFS.items()}
BANDS = {k: v["bands"] for k, v in CAT_DEFS.items()}
BRANDS = {k: v["brands"] for k, v in CAT_DEFS.items() if v["brands"]}
GROUPS = ["Electronics", "Daily essentials", "Beauty & Health", "Home & Kitchen", "Fashion", "Others"]

JUNK = re.compile(r"\b(case|cover|charger|charging|cable|protector|tempered|glass|stand|holder|adapter|screen guard|skin|pouch|sleeve|"
                  r"bag|backpack|stylus|remote|mount|bracket|wall mount|refurbished|renewed|used|pre-owned|spare|replacement|"
                  r"cleaning|stickers?|strap|band for|compatible with|keyboard cover|power bank|sim tray|battery for|bettary|batteries|back ?panel|housing|bumper|tpu|"
                  r"flash charg\w*|fast charg\w*|data cable|ring light|tripod|gimbal|selfie stick)\b", re.I)
# "<something> for <phone brand>" = an accessory made for a phone / laptop (battery, back panel, charger, case ...), never the device itself
FOR_DEVICE = re.compile(r"\b(for|fits|fit for|suitable for|replacement for|compatible with)\s+(the\s+|new\s+|all\s+)?(apple|iphone|ipad|macbook|samsung|galaxy|vivo|iqoo|oppo|realme|oneplus|one plus|redmi|xiaomi|mi|poco|"
                        r"moto|motorola|nokia|honor|infinix|tecno|itel|lava|nothing|google|pixel|huawei|lenovo|asus|hp|dell|acer)\b", re.I)


def guess_category(title: str) -> Optional[str]:
    """Best-effort category for products added by hand (so per-category switches / bots apply to them too)."""
    t = title or ""
    specific_first = [k for k in GUESS_ORDER if k not in ("mobiles",)] + ["mobiles"]    # 'NN GB' is the weakest signal
    for k in specific_first:
        rx = CAT_DEFS[k]["guess"]
        if rx and re.search(rx, t, re.I):
            return k
    return None


def prompts_for(cat: str) -> List[str]:
    return list(CAT_DEFS[cat]["prompts"])