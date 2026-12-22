"""One FastAPI app: REST API, MCP server at /mcp, and the Genie web page."""
import asyncio, contextlib, json, secrets, sqlite3
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel
import core, genie

class Dish(BaseModel):
    id: str; name: str; price: int; veg_type: str; spice_level: int; allergens: list[str]
    rating: float; restaurant_id: str; restaurant: str; eta_minutes: int
class Line(Dish): qty: int
class Cart(BaseModel): items: list[Line]; total: int; over_budget: bool
class Preview(Cart): confirmation_id: str; expires_in_seconds: int; needs_large_order_confirmation: bool
class Menu(BaseModel): restaurant_id: str; name: str; open: bool; dishes: list[Dish]
class Order(BaseModel): order_id: int; total: int; status: str
class Results(BaseModel): dishes: list[Dish]

mcp = FastMCP("twiggy", stateless_http=True, json_response=True,
              transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

def extract_bearer(header: str) -> str:
    parts = (header or "").split(None, 1)
    return parts[1].strip() if len(parts) == 2 and parts[0].lower() == "bearer" else ""

def me(ctx: Context):
    u = core.auth(extract_bearer(ctx.request_context.request.headers.get("authorization", "")))
    if not u: raise ValueError("missing or invalid bearer token")
    return u

@mcp.tool()
def search_restaurants(ctx: Context, query: str = "", cuisine: str = "", max_price: int | None = None,
                       min_rating: float = 0, max_eta: int | None = None, min_spice: int = 0, veg_only: bool = False) -> Results:
    """Search open restaurants' dishes in the user's city, already filtered for their diet and allergens. Leave query empty unless searching a specific dish, restaurant, or cuisine name (use min_spice, veg_only, max_price, max_eta for filters)."""
    return Results(dishes=core.search(me(ctx), query, cuisine, max_price, min_rating, max_eta, min_spice, veg_only))
@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> Menu:
    """Menu of one restaurant (only dishes safe for this user)."""
    return Menu(**core.menu(me(ctx), restaurant_id))
@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, quantity: int = 1) -> Cart:
    """SET the quantity of a dish in the cart; 0 removes it."""
    return Cart(**core.add_to_cart(me(ctx), dish_id, quantity))
@mcp.tool()
def view_cart(ctx: Context) -> Cart:
    """Show the cart."""
    return Cart(**core.cart(me(ctx)))
@mcp.tool()
def preview_order(ctx: Context) -> Preview:
    """Price the cart and get a confirmation id. Show it to the user and wait for a yes."""
    return Preview(**core.preview(me(ctx)))
@mcp.tool()
def place_order(ctx: Context, confirmation_id: str, confirmed_large_total: int | None = None) -> Order:
    """Place the order, only after the user said yes. Above 2000, ask a second time and pass the total."""
    return Order(**core.place(me(ctx), confirmation_id, confirmed_large_total))
@mcp.tool()
def track_order(ctx: Context, order_id: int) -> Order:
    """Order status."""
    return Order(**core.track(me(ctx), order_id))
@mcp.tool()
def cancel_order(ctx: Context, order_id: int) -> Order:
    """Cancel before preparation starts."""
    return Order(**core.cancel(me(ctx), order_id))

mcp_app = mcp.streamable_http_app()
@contextlib.asynccontextmanager
async def lifespan(_):
    async with mcp.session_manager.run(): yield
app = FastAPI(title="Twiggy", lifespan=lifespan)

@app.middleware("http")
async def guard_mcp(request: Request, call_next):
    if request.url.path.startswith("/mcp") and not core.auth(extract_bearer(request.headers.get("authorization", ""))):
        return JSONResponse({"error": "missing or invalid bearer token"}, 401)
    return await call_next(request)

@app.exception_handler(ValueError)
async def bad(_, e): return JSONResponse({"error": str(e)}, 400)
@app.exception_handler(sqlite3.IntegrityError)
async def dup(_, e): return JSONResponse({"error": "email already registered"}, 409)

def user(authorization: str = Header("")):
    if u := core.auth(extract_bearer(authorization)): return u
    raise HTTPException(401, "invalid token")

@app.post("/api/signup")
def signup(b: dict = Body()):
    return {"token": core.create_user(b.pop("email"), b.pop("password"), b)}
@app.post("/api/login")
def login(b: dict = Body()): return {"token": core.login(b["email"], b["password"])}
@app.post("/api/eval/token")
def eval_token(profile: dict = Body()):  # required by the brief; creates a throwaway user only
    return {"token": core.create_user(f"eval-{secrets.token_hex(8)}", secrets.token_hex(8), profile)}
@app.get("/api/restaurants")
def restaurants(u=Depends(user), query: str = "", cuisine: str = "", max_price: int | None = None,
                min_rating: float = 0, max_eta: int | None = None, veg_only: bool = False):
    return core.search(u, query, cuisine, max_price, min_rating, max_eta, veg_only=veg_only)
@app.get("/api/restaurants/{rid}/menu")
def menu(rid: str, u=Depends(user)): return core.menu(u, rid)
@app.get("/api/cart")
def get_cart(u=Depends(user)): return core.cart(u)
@app.post("/api/cart")
def set_cart(b: dict = Body(), u=Depends(user)): return core.add_to_cart(u, b["dish_id"], b.get("quantity", 1))
@app.post("/api/orders/preview")
def preview(u=Depends(user)): return core.preview(u)
@app.post("/api/orders")
def place(b: dict = Body(), u=Depends(user)): return core.place(u, b["confirmation_id"], b.get("confirmed_large_total"))
@app.get("/api/profile")
def profile(u=Depends(user)): return u
@app.get("/api/orders")
def orders(u=Depends(user)): return core.list_orders(u)
@app.get("/api/orders/{oid}")
def track(oid: int, u=Depends(user)): return core.track(u, oid)
@app.get("/api/orders/{oid}/stream")
async def track_stream(oid: int, u=Depends(user)):
    async def events():
        last = None
        for _ in range(120):
            cur = core.track(u, oid)
            if cur["status"] != last:
                last = cur["status"]
                yield f"data: {json.dumps(cur)}\n\n"
            if cur["status"] in ("DELIVERED", "CANCELLED"): break
            await asyncio.sleep(2)
    return StreamingResponse(events(), media_type="text/event-stream")
@app.post("/api/orders/{oid}/cancel")
def cancel(oid: int, u=Depends(user)): return core.cancel(u, oid)

@app.post("/api/groups")
def create_group(u=Depends(user)): return core.create_group(u)
@app.get("/api/groups/{code}")
def get_group(code: str): return core.get_group(code)
@app.get("/api/groups/{code}/dishes")
def group_dishes(code: str, query: str = ""): return core.group_dishes(code, query)
@app.post("/api/groups/{code}/items")
def add_group_item(code: str, b: dict = Body()): return core.add_group_item(code, b.get("member", ""), b["dish_id"], b.get("quantity", 1))
@app.post("/api/groups/{code}/checkout")
def checkout_group(code: str, u=Depends(user)): return core.checkout_group(u, code)

@app.post("/api/chat")
def chat(request: Request, b: dict = Body(), u=Depends(user)):
    url = str(request.base_url).rstrip("/") + "/mcp"
    prefs = core.past_preferences(u)
    return StreamingResponse(genie.sse(url, request.headers["authorization"], u["id"], b["message"], prefs), media_type="text/event-stream")
@app.get("/")
def home(): return FileResponse(core.ROOT / "static" / "index.html")
app.mount("/", mcp_app)
