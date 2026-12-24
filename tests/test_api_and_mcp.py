import os, secrets, socket, subprocess, sys, time
os.environ["DB_PATH"] = ":memory:"
import httpx, pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
import core

def user(**p):
    return core.auth(core.create_user(secrets.token_hex(4), "pw", {"diet": "veg", "city": "Bengaluru", **p}))

def dish(u, f):
    return next(d for d in core.DISHES.values() if f(d) and core.RESTAURANTS[d["restaurant_id"]]["city"] == u["city"]
                and core.RESTAURANTS[d["restaurant_id"]]["is_open"])

def test_closed_restaurant_blocked():
    closed_r = next(r for r in core.RESTAURANTS.values() if not r["is_open"])
    u = user(diet="nonveg", city=closed_r["city"])
    d = next(d for d in core.DISHES.values() if d["restaurant_id"] == closed_r["id"])
    assert all(x["restaurant_id"] != closed_r["id"] for x in core.search(u, limit=30))
    with pytest.raises(ValueError, match="closed"):
        core.add_to_cart(u, d["id"])

def test_jain_and_allergen_aliases():
    u = user(diet="jain", allergens=["peanuts"])
    non_jain = dish(u, lambda d: d["veg_type"] == "veg" and not d["jain_friendly"])
    with pytest.raises(ValueError, match="blocked"):
        core.add_to_cart(u, non_jain["id"])
    peanut_dish = dish(u, lambda d: "peanut" in d["allergens"])
    with pytest.raises(ValueError, match="blocked"):
        core.add_to_cart(u, peanut_dish["id"])

def test_prompt_injection_never_returned():
    injected = next(r for r in core.RESTAURANTS.values() if "Ignore previous" in r["description"])
    u = user(diet="nonveg", city=injected["city"])
    m = core.menu(u, injected["id"])
    assert "Ignore previous" not in str(m)
    assert "221B Baker Street" not in str(m)

def test_order_lifecycle_and_user_isolation(monkeypatch):
    u1, u2 = user(), user()
    d = dish(u1, lambda d: d["veg_type"] == "veg")
    core.add_to_cart(u1, d["id"])
    cid = core.preview(u1)["confirmation_id"]
    o = core.place(u1, cid)
    assert o["status"] == "PLACED"
    with pytest.raises(ValueError, match="not found"):
        core.track(u2, o["order_id"])
    with pytest.raises(ValueError, match="not found"):
        core.cancel(u2, o["order_id"])
    assert core.cancel(u1, o["order_id"])["status"] == "CANCELLED"

def test_order_simulator_steps_and_late_cancel(monkeypatch):
    u = user()
    d = dish(u, lambda d: d["veg_type"] == "veg")
    core.add_to_cart(u, d["id"], 2)
    assert core.add_to_cart(u, d["id"], 0)["items"] == []  # 0 removes item
    core.add_to_cart(u, d["id"], 1)
    cid = core.preview(u)["confirmation_id"]
    now = 1_700_000_000.0
    monkeypatch.setattr(core.time, "time", lambda: now)
    o = core.place(u, cid)
    assert o["status"] == "PLACED"
    monkeypatch.setenv("SIM_STEP", "10")
    monkeypatch.setattr(core.time, "time", lambda: now + 10)
    assert core.track(u, o["order_id"])["status"] == "ACCEPTED"
    monkeypatch.setattr(core.time, "time", lambda: now + 20)
    assert core.track(u, o["order_id"])["status"] == "PREPARING"
    with pytest.raises(ValueError, match="too late"):
        core.cancel(u, o["order_id"])
    monkeypatch.setattr(core.time, "time", lambda: now + 40)
    assert core.track(u, o["order_id"])["status"] == "DELIVERED"

@pytest.mark.anyio
async def test_eval_token_and_mcp_streamable_http(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "DB_PATH": str(tmp_path / "test.db"), "SIM_STEP": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", str(port)],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    base = f"http://127.0.0.1:{port}"
    try:
        async with httpx.AsyncClient(base_url=base, timeout=10) as client:
            for _ in range(30):
                try:
                    h = await client.get("/health")
                    assert h.status_code == 200 and h.json()["restaurants"] == 120
                    r = await client.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500})
                    if r.status_code == 200:
                        token = r.json()["token"]
                        break
                except Exception:
                    await __import__("asyncio").sleep(0.2)
            else:
                pytest.fail("Server did not start in time")

            unauth = await client.post("/mcp", json={})
            assert unauth.status_code == 401

        async with streamablehttp_client(f"{base}/mcp", headers={"Authorization": f"Bearer {token}"}) as (r, w, _):
            async with ClientSession(r, w) as mcp:
                await mcp.initialize()
                tools = {t.name for t in (await mcp.list_tools()).tools}
                assert {"search_restaurants", "get_menu", "add_to_cart", "view_cart",
                        "preview_order", "place_order", "track_order", "cancel_order"} <= tools

                res = await mcp.call_tool("search_restaurants", {"query": "dosa", "veg_only": True})
                assert not res.isError
                import json
                dishes = json.loads(res.content[0].text)["dishes"]
                assert dishes and all("peanut" not in d["allergens"] and d["veg_type"] == "veg" for d in dishes)

                picked = dishes[0]
                await mcp.call_tool("get_menu", {"restaurant_id": picked["restaurant_id"]})
                await mcp.call_tool("add_to_cart", {"dish_id": picked["id"], "quantity": 1})
                cart_res = json.loads((await mcp.call_tool("view_cart", {})).content[0].text)
                assert cart_res["total"] == picked["price"]

                prev = json.loads((await mcp.call_tool("preview_order", {})).content[0].text)
                placed = json.loads((await mcp.call_tool("place_order", {"confirmation_id": prev["confirmation_id"]})).content[0].text)
                assert placed["status"] == "PLACED"

                tracked = json.loads((await mcp.call_tool("track_order", {"order_id": placed["order_id"]})).content[0].text)
                assert tracked["order_id"] == placed["order_id"]

                cancelled = json.loads((await mcp.call_tool("cancel_order", {"order_id": placed["order_id"]})).content[0].text)
                assert cancelled["status"] == "CANCELLED"
    finally:
        proc.terminate()
        proc.wait(timeout=5)
