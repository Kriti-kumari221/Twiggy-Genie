# Architecture and learnings
`Genie UI -> genie.py -> /mcp (server.py) -> core.py -> SQLite`. REST routes call the same core.py.
The catalogue is loaded from the dataset into memory; users, carts, confirmations and orders are in SQLite.

## Decisions (and what I learned)
- **Rules live in code.** A model can be tricked, so allergen (with plural/alias normalization), diet and closed checks run at search, add, preview and place.
- **Confirmation id:** random, per user, 5 minutes, single use, tied to the exact cart and prices.
- **Human "yes":** Genie's model never gets `place_order`; code places it only on a yes right after a preview.
  External MCP clients are different: the server cannot prove a human said yes, so it relies on the client's tool approval.
- **Injection:** restaurant descriptions are never returned by any tool, and no tool can change the address.
- **Ask or act:** act when a food or cuisine is named; ask one question when the request is vague.
- **Preference memory & live tracking:** recent non-cancelled orders from SQLite are summarized into Genie's context; placed orders stream live status transitions (`PLACED` → `DELIVERED`) over SSE (`/api/orders/{oid}/stream`).
- **Assumptions:** city centre when no coordinates, travel at 25 km/h, budget is a warning, not a block.

## Eval failure and fix
- **What failed:** On the initial eval run (`4/40`), two issues surfaced: (1) Intent 1 (`"order something spicy..."`) and Intent 2 (`"get me a light jain lunch"`) returned `[]` because the LLM passed `"spicy"` and `"light jain lunch"` into `search_restaurants(query=...)`, which matched dish names literally; (2) Groq's free tier returned `429 Too Many Requests` after 4 consecutive intents.
- **What I changed:** Added `STOP_WORDS` filtering and substring/diet-alias cuisine matching in `core.search()`, instructed Genie to add the top safe match + call `preview_order` when the request is clear, and added exponential backoff on 429/503 in `genie.py` plus pacing in `evals.py`.
- **New score:** `19/25` passed with **`0` constraint violations**, `2.7` avg tool calls, and `12.5s` avg latency on `gemini-2.5-flash` (see `EVALS.md`). Remaining misses are intents where no matching dish exists in that city (e.g. a non-existent restaurant name) or the model asked a clarifying question.
