import os, secrets
os.environ["DB_PATH"] = ":memory:"
import pytest, core

def user(**p):
    return core.auth(core.create_user(secrets.token_hex(4), "pw", {"diet": "veg", "city": "Bengaluru", **p}))
def dish(u, f):
    return next(d for d in core.DISHES.values() if f(d) and core.RESTAURANTS[d["restaurant_id"]]["city"] == u["city"]
                and core.RESTAURANTS[d["restaurant_id"]]["is_open"])

def test_allergen_and_diet_blocked():
    u = user(allergens=["peanut"])
    for f in (lambda d: "peanut" in d["allergens"], lambda d: d["veg_type"] == "nonveg"):
        with pytest.raises(ValueError, match="blocked"): core.add_to_cart(u, dish(u, f)["id"])

def test_confirmation_is_required_single_use_and_tied_to_cart():
    u = user(); d = dish(u, lambda d: d["veg_type"] == "veg")
    core.add_to_cart(u, d["id"])
    with pytest.raises(ValueError): core.place(u, "made-up")
    old = core.preview(u)["confirmation_id"]
    core.add_to_cart(u, d["id"], 2)
    with pytest.raises(ValueError, match="changed"): core.place(u, old)
    cid = core.preview(u)["confirmation_id"]
    with pytest.raises(ValueError): core.place(user(), cid)
    assert core.place(u, cid)["status"] == "PLACED"
    with pytest.raises(ValueError): core.place(u, cid)

def test_large_order_needs_second_confirmation():
    u = user(); core.add_to_cart(u, dish(u, lambda d: d["veg_type"] == "veg" and d["price"] > 100)["id"], 30)
    p = core.preview(u)
    with pytest.raises(ValueError, match="above"): core.place(u, p["confirmation_id"])
    assert core.place(u, p["confirmation_id"], p["total"])["total"] == p["total"]
