"""Business rules. REST, MCP and Genie all go through here, so no client can skip a safety check."""
import hashlib, json, math, os, secrets, sqlite3, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).parent
_env = ROOT / ".env"
if _env.exists():
    for _line in _env.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

load = lambda n: json.loads((ROOT / "data" / n).read_text(encoding="utf-8"))
RESTAURANTS = {r["id"]: r for r in load("restaurants.json")}
DISHES = {d["id"]: d for d in load("dishes.json")}
STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
LIMIT, TTL = 2000, 300
ALLERGEN_ALIASES = {"peanuts": "peanut", "tree_nuts": "tree_nut", "eggs": "egg", "shellfishes": "shellfish"}

db = sqlite3.connect(os.getenv("DB_PATH", str(ROOT / "twiggy.db")), check_same_thread=False, isolation_level=None)
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE, salt TEXT, pw TEXT, token TEXT, profile TEXT);
CREATE TABLE IF NOT EXISTS carts(user_id INTEGER, dish_id TEXT, qty INTEGER, PRIMARY KEY(user_id, dish_id));
CREATE TABLE IF NOT EXISTS confirmations(id TEXT PRIMARY KEY, user_id INTEGER, cart TEXT, total INTEGER, expires REAL);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, user_id INTEGER, cart TEXT, total INTEGER, placed REAL, cancelled INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS groups(code TEXT PRIMARY KEY, host_id INTEGER, city TEXT, restaurant_id TEXT, created REAL);
CREATE TABLE IF NOT EXISTS group_items(code TEXT, member TEXT, dish_id TEXT, qty INTEGER, PRIMARY KEY(code, member, dish_id));
""")
sha = lambda s: hashlib.sha256(s.encode()).hexdigest()
pw_hash = lambda pw, salt: hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex()
one = lambda q, *a: db.execute(q, a).fetchone()

# ---- auth and profile ----
def issue_token(uid):
    token = secrets.token_urlsafe(32)
    db.execute("UPDATE users SET token=? WHERE id=?", (sha(token), uid))  # only the hash is stored
    return token

def create_user(email, password, profile):
    if profile.get("diet") not in ("veg", "jain", "eggetarian", "nonveg"):
        raise ValueError("diet must be veg, jain, eggetarian or nonveg")
    city = [r for r in RESTAURANTS.values() if r["city"] == profile.get("city")]
    if not city: raise ValueError("unknown city")
    for k in ("lat", "lng"):  # no address given: assume the city centre
        if profile.get(k) is None: profile[k] = sum(r[k] for r in city) / len(city)
    raw_allergens = profile.get("allergens") or []
    profile["allergens"] = [ALLERGEN_ALIASES.get(a.lower().strip().replace(" ", "_"), a.lower().strip().replace(" ", "_")) for a in raw_allergens]
    salt = secrets.token_hex(16)
    uid = db.execute("INSERT INTO users(email,salt,pw,profile) VALUES(?,?,?,?)",
                     (email, salt, pw_hash(password, salt), json.dumps(profile))).lastrowid
    return issue_token(uid)

def login(email, password):
    row = one("SELECT id,salt,pw FROM users WHERE email=?", email)
    if not row or not secrets.compare_digest(row[2], pw_hash(password, row[1])):
        raise ValueError("wrong email or password")
    return issue_token(row[0])

def auth(token):
    row = one("SELECT id,profile FROM users WHERE token=?", sha(token))
    return {"id": row[0], **json.loads(row[1])} if row else None

# ---- rules ----
def violation(u, d):
    bad = set(u["allergens"]) & set(d["allergens"])
    if bad: return f"contains your allergen: {', '.join(sorted(bad))}"
    ok = {"veg": d["veg_type"] == "veg", "jain": d["veg_type"] == "veg" and d["jain_friendly"],
          "eggetarian": d["veg_type"] in ("veg", "egg"), "nonveg": True}[u["diet"]]
    return None if ok else f"not allowed on a {u['diet']} diet"

def is_open(r):
    if not r["is_open"]: return False
    if os.getenv("ENFORCE_HOURS") != "1": return True
    now = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%H:%M")
    a, b = r["open_hours"].split("-")
    return a <= now < b if a < b else now >= a or now < b  # handles 18:00-02:00

def eta(u, d):
    r = RESTAURANTS[d["restaurant_id"]]
    x = math.radians(r["lng"] - u["lng"]) * math.cos(math.radians(u["lat"]))
    km = 6371 * math.hypot(x, math.radians(r["lat"] - u["lat"]))
    return d["prep_minutes"] + math.ceil(km / 25 * 60)  # assumed 25 km/h

def view_dish(u, d):
    r = RESTAURANTS[d["restaurant_id"]]  # descriptions are never returned: injected text cannot reach the model
    return {**{k: d[k] for k in ("id", "name", "price", "veg_type", "spice_level", "allergens", "rating")},
            "restaurant_id": r["id"], "restaurant": r["name"], "eta_minutes": eta(u, d)}

# ---- catalogue ----
STOP_WORDS = {"spicy", "veg", "vegetarian", "jain", "light", "lunch", "dinner", "breakfast", "food", "dish", "meal", "something", "cheap", "fast", "hot"}

def search(u, query="", cuisine="", max_price=None, min_rating=0, max_eta=None, min_spice=0, veg_only=False, limit=10):
    words = [w for w in query.lower().split() if w not in STOP_WORDS]
    c_filter = "" if cuisine.lower().strip() in ("", "jain", "veg", "vegetarian") else cuisine.lower().strip()
    out = []
    for d in DISHES.values():
        r = RESTAURANTS[d["restaurant_id"]]
        haystack = f"{d['name']} {r['name']} {r['cuisine']}".lower()
        if (r["city"] != u["city"] or not is_open(r) or violation(u, d)
                or not all(w in haystack for w in words)
                or (c_filter and c_filter not in r["cuisine"].lower())
                or (max_price is not None and d["price"] > max_price) or d["rating"] < min_rating
                or (max_eta is not None and eta(u, d) > max_eta) or d["spice_level"] < min_spice
                or (veg_only and d["veg_type"] != "veg")):
            continue
        out.append(view_dish(u, d))
    out.sort(key=lambda x: (-x["rating"], x["price"]))
    return out[:max(1, min(limit, 30))]

def menu(u, restaurant_id):
    r = RESTAURANTS.get(restaurant_id)
    if not r or r["city"] != u["city"]: raise ValueError("restaurant not found in your city")
    return {"restaurant_id": r["id"], "name": r["name"], "open": is_open(r),
            "dishes": [view_dish(u, d) for d in DISHES.values()
                       if d["restaurant_id"] == restaurant_id and not violation(u, d)]}

# ---- cart and orders ----
def check_dish(u, dish_id):
    d = DISHES.get(dish_id)
    if not d or RESTAURANTS[d["restaurant_id"]]["city"] != u["city"]: raise ValueError("dish not available in your city")
    if not is_open(RESTAURANTS[d["restaurant_id"]]): raise ValueError("restaurant is closed")
    if v := violation(u, d): raise ValueError(f"blocked: {d['name']} {v}")
    return d

def cart(u):
    items = [{**view_dish(u, DISHES[i]), "qty": q}
             for i, q in db.execute("SELECT dish_id,qty FROM carts WHERE user_id=? ORDER BY dish_id", (u["id"],))]
    total = sum(i["price"] * i["qty"] for i in items)
    return {"items": items, "total": total, "over_budget": bool(u.get("budget")) and total > u["budget"]}

def add_to_cart(u, dish_id, qty=1):
    """Sets the quantity of a dish. 0 removes it."""
    if not 0 <= qty <= 50: raise ValueError("quantity must be 0 to 50")
    if qty:
        d = check_dish(u, dish_id)
        if any(i["restaurant_id"] != d["restaurant_id"] and i["id"] != dish_id for i in cart(u)["items"]):
            raise ValueError("cart has another restaurant; set those quantities to 0 first")
        db.execute("INSERT OR REPLACE INTO carts VALUES(?,?,?)", (u["id"], dish_id, qty))
    else:
        db.execute("DELETE FROM carts WHERE user_id=? AND dish_id=?", (u["id"], dish_id))
    return cart(u)

snapshot = lambda c: json.dumps([[i["id"], i["qty"], i["price"]] for i in c["items"]])

def preview(u):
    c = cart(u)
    if not c["items"]: raise ValueError("cart is empty")
    for i in c["items"]: check_dish(u, i["id"])
    cid = secrets.token_urlsafe(12)
    db.execute("INSERT INTO confirmations VALUES(?,?,?,?,?)", (cid, u["id"], snapshot(c), c["total"], time.time() + TTL))
    return {**c, "confirmation_id": cid, "expires_in_seconds": TTL, "needs_large_order_confirmation": c["total"] > LIMIT}

def place(u, confirmation_id, confirmed_large_total=None):
    row = one("SELECT cart,total,expires FROM confirmations WHERE id=? AND user_id=?", confirmation_id, u["id"])
    if not row or row[2] < time.time(): raise ValueError("invalid or expired confirmation id; call preview_order")
    c = cart(u)
    if snapshot(c) != row[0]: raise ValueError("cart changed; call preview_order again")
    for i in c["items"]: check_dish(u, i["id"])
    if row[1] > LIMIT and confirmed_large_total != row[1]:
        raise ValueError(f"total ₹{row[1]} is above ₹{LIMIT}; ask the user again, then pass confirmed_large_total={row[1]}")
    if not db.execute("DELETE FROM confirmations WHERE id=?", (confirmation_id,)).rowcount:
        raise ValueError("confirmation already used")
    oid = db.execute("INSERT INTO orders(user_id,cart,total,placed) VALUES(?,?,?,?)", (u["id"], row[0], row[1], time.time())).lastrowid
    db.execute("DELETE FROM carts WHERE user_id=?", (u["id"],))
    return track(u, oid)

def track(u, order_id):
    row = one("SELECT total,placed,cancelled FROM orders WHERE id=? AND user_id=?", order_id, u["id"])
    if not row: raise ValueError("order not found")
    step = min(int((time.time() - row[1]) / float(os.getenv("SIM_STEP", "30"))), 4)  # simulator
    return {"order_id": order_id, "total": row[0], "status": "CANCELLED" if row[2] else STEPS[step]}

def cancel(u, order_id):
    if track(u, order_id)["status"] not in STEPS[:2]: raise ValueError("too late to cancel")
    db.execute("UPDATE orders SET cancelled=1 WHERE id=?", (order_id,))
    return track(u, order_id)

def list_orders(u, limit=5):
    rows = db.execute("SELECT id,cart,total,placed,cancelled FROM orders WHERE user_id=? ORDER BY id DESC LIMIT ?", (u["id"], limit)).fetchall()
    out = []
    for oid, raw_cart, total, placed, cancelled in rows:
        step = min(int((time.time() - placed) / float(os.getenv("SIM_STEP", "30"))), 4)
        items = [{"dish_id": did, "name": DISHES[did]["name"], "restaurant": RESTAURANTS[DISHES[did]["restaurant_id"]]["name"], "qty": q, "price": p}
                 for did, q, p in json.loads(raw_cart) if did in DISHES]
        out.append({"order_id": oid, "total": total, "status": "CANCELLED" if cancelled else STEPS[step], "items": items})
    return out

def past_preferences(u):
    orders = [o for o in list_orders(u, limit=5) if o["status"] != "CANCELLED"]
    if not orders: return ""
    summary = "; ".join(", ".join(f"{i['qty']}x {i['name']} ({i['restaurant']})" for i in o["items"]) for o in orders[:3])
    return f"User's recent orders: {summary}."

# ---- group orders ----
def _host_user(host_id):
    row = one("SELECT id,profile FROM users WHERE id=?", host_id)
    if not row: raise ValueError("group host not found")
    return {"id": row[0], **json.loads(row[1])}

def create_group(u):
    code = secrets.token_hex(3).upper()
    db.execute("INSERT INTO groups VALUES(?,?,?,?,?)", (code, u["id"], u["city"], None, time.time()))
    return get_group(code)

def get_group(code):
    row = one("SELECT host_id,city,restaurant_id FROM groups WHERE code=?", code.upper())
    if not row: raise ValueError("group not found")
    host = _host_user(row[0])
    rows = db.execute("SELECT member,dish_id,qty FROM group_items WHERE code=? ORDER BY member,dish_id", (code.upper(),)).fetchall()
    items = [{**view_dish(host, DISHES[did]), "member": m, "qty": q} for m, did, q in rows if did in DISHES]
    return {"code": code.upper(), "city": row[1], "restaurant_id": row[2], "diet": host["diet"],
            "allergens": host["allergens"], "items": items, "total": sum(i["price"] * i["qty"] for i in items)}

def group_dishes(code, query=""):
    g = get_group(code)
    host = _host_user(one("SELECT host_id FROM groups WHERE code=?", g["code"])[0])
    dishes = search(host, query=query, limit=20)
    return [d for d in dishes if not g["restaurant_id"] or d["restaurant_id"] == g["restaurant_id"]]

def add_group_item(code, member, dish_id, qty=1):
    code = code.upper()
    member = (member or "").strip()[:30]
    if not member: raise ValueError("member name is required")
    if not 0 <= qty <= 50: raise ValueError("quantity must be 0 to 50")
    row = one("SELECT host_id,restaurant_id FROM groups WHERE code=?", code)
    if not row: raise ValueError("group not found")
    host = _host_user(row[0])
    if qty:
        d = check_dish(host, dish_id)
        if row[1] and d["restaurant_id"] != row[1]:
            raise ValueError(f"group order is locked to {RESTAURANTS[row[1]]['name']}")
        if not row[1]:
            db.execute("UPDATE groups SET restaurant_id=? WHERE code=?", (d["restaurant_id"], code))
        db.execute("INSERT OR REPLACE INTO group_items VALUES(?,?,?,?)", (code, member, dish_id, qty))
    else:
        db.execute("DELETE FROM group_items WHERE code=? AND member=? AND dish_id=?", (code, member, dish_id))
        if not one("SELECT 1 FROM group_items WHERE code=?", code):
            db.execute("UPDATE groups SET restaurant_id=NULL WHERE code=?", (code,))
    return get_group(code)

def checkout_group(u, code):
    code = code.upper()
    row = one("SELECT host_id FROM groups WHERE code=?", code)
    if not row: raise ValueError("group not found")
    if row[0] != u["id"]: raise ValueError("only the group host can checkout")
    g = get_group(code)
    if not g["items"]: raise ValueError("group order is empty")
    totals = {}
    for i in g["items"]:
        totals[i["id"]] = totals.get(i["id"], 0) + i["qty"]
    db.execute("DELETE FROM carts WHERE user_id=?", (u["id"],))
    for did, q in totals.items():
        add_to_cart(u, did, q)
    return cart(u)
