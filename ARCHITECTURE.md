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
Fill in after running evals: what failed, why, what you changed, the new score.
