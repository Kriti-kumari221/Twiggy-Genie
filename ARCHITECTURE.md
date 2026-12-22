# Architecture and Trade-offs

## System Diagram
```mermaid
flowchart LR
  UI["Genie Web UI (static/index.html)"] -->|POST /api/chat + SSE| API["FastAPI (server.py)"]
  UI -->|GET /api/orders/:id/stream| API
  EXT["External MCP Client (Claude / Cursor / Inspector)"] -->|Streamable HTTP + Bearer| MCP["/mcp (FastMCP)"]
  API --> AGENT["Genie Agent (genie.py)"]
  AGENT -->|Streamable HTTP + Bearer| MCP
  AGENT -->|Tool-calling completions| LLM["LLM (Gemini 2.5 Flash)"]
  API --> CORE["Commerce & Guardrails (core.py)"]
  MCP --> CORE
  CORE --> DATA["In-memory Dataset (restaurants.json, dishes.json)"]
  CORE --> DB["SQLite (twiggy.db)"]
```

## Data Model
- **In-memory Catalogue:** `RESTAURANTS` (120 restaurants across 6 cities) and `DISHES` (3,000 dishes) loaded at startup from `data/`. Restaurant `description` is never serialized in any API or MCP response.
- **SQLite Tables (`twiggy.db`):**
  - `users(id, email, salt, pw, token, profile)` — PBKDF2-HMAC-SHA256 password hash, SHA-256 hashed bearer token, JSON profile (`diet`, `city`, `allergens`, `budget`, `address`, `lat`, `lng`).
  - `carts(user_id, dish_id, qty)` — per-user active cart (single-restaurant enforced).
  - `confirmations(id, user_id, cart, total, expires)` — single-use, 300s TTL confirmation token bound to user and exact cart snapshot.
  - `orders(id, user_id, cart, total, placed, cancelled)` — order history & time-stepped simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`).

## Key Decisions & Trade-offs
- **Rules live in code (`core.py`), not just prompts:** Allergen (with plural/alias normalization), diet (`veg`, `jain`, `eggetarian`, `nonveg`), and closed-restaurant checks run on search, add, preview, and place. *Trade-off:* slightly stricter backend rejections, but guarantees `0` safety violations even under adversarial prompts.
- **Confirmation ID in code:** Random 12-byte token, per-user, 5-minute TTL, single-use, and tied to the exact cart + price snapshot. *Trade-off:* requires an extra `preview_order` round-trip before `place_order`, preventing stale or unconfirmed orders.
- **Human `"yes"` gate:** Genie's LLM never receives the `place_order` tool; `genie.py` calls `place_order` only when the user replies with an explicit `"yes"` right after `preview_order` (and asks a second time above `₹2,000`). External MCP clients rely on client-side tool approval.
- **Prompt-injection defense:** Restaurant descriptions are stripped before leaving `core.py`, and no tool can modify a user's delivery address.
- **SQLite vs. Postgres:** Chosen for zero-config portability and fast Docker builds. *Trade-off:* single-instance only, and free-tier container restarts reset `twiggy.db` (mitigated because `/api/eval/token` creates fresh users on demand).
- **Assumptions:** City centre coordinates when no address coordinates are given, travel speed 25 km/h for ETA, and user budget is a soft warning (`over_budget`) rather than a hard block.

## Eval Failure and Fix
- **What failed:** Initial eval run (`4/40`) surfaced two issues: (1) `"order something spicy..."` and `"get me a light jain lunch"` returned `[]` because the LLM passed `"spicy"` and `"light jain lunch"` into `search_restaurants(query=...)`, matching dish names literally; (2) `cuisine="Jain"` failed exact equality; (3) free-tier rate limits (`429`) aborted back-to-back runs.
- **What I changed:** Added `STOP_WORDS` filtering and substring/diet-alias cuisine matching in `core.search()`, instructed Genie to trust `search_restaurants` diet/allergen filtering and call `add_to_cart` + `preview_order` for clear requests, and added exponential backoff on `429`/`503` in `genie.py` plus pacing in `evals.py`.
- **New score:** `22/25` passed with **`0` constraint violations**, `2.6` avg tool calls, and `14.3s` avg latency on `gemini-2.5-flash` (see `EVALS.md`). Remaining 3 misses are cases where no matching dish exists in that city (e.g. a non-existent restaurant name).
