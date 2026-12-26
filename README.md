# Twiggy Genie
Order food from any MCP assistant or the built-in Genie web chat.

- **Live App:** https://twiggy-genie-2cf8.onrender.com/
- **MCP Endpoint (Streamable HTTP):** `https://twiggy-genie-2cf8.onrender.com/mcp`

## Setup
1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Configure environment variables by copying `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
   Set `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL` in `.env` (`core.py` loads `.env` automatically).
3. Run the server, tests, and evals:
   ```bash
   uvicorn server:app --port 8000
   pytest -q                   # 8 guardrail, REST API, and live /mcp tests
   python evals.py             # server must be running; writes EVALS.md
   ```

## Test Logins & MCP Token
- **Web UI (Incognito-ready):** Open the app and click **Quick Demo** for instant 1-click sign-in, or sign up with any email/password (e.g. `demo@twiggy.in` / `pass123`, diet `veg`, city `Bengaluru`, allergies `peanut`, budget `500`).
- **Automated / MCP Test Token (`POST /api/eval/token`):**
  ```bash
  curl -X POST http://localhost:8000/api/eval/token \
    -H "Content-Type: application/json" \
    -d '{"diet":"veg","allergens":["peanut"],"city":"Pune","budget":500}'
  ```
- **MCP Inspector / Client:** Choose **Streamable HTTP**, URL `http://localhost:8000/mcp` (or `https://twiggy-genie-2cf8.onrender.com/mcp`), header `Authorization: Bearer <token>`.
  ```json
  {
    "mcpServers": {
      "twiggy-genie": {
        "url": "https://twiggy-genie-2cf8.onrender.com/mcp",
        "headers": { "Authorization": "Bearer <token>" }
      }
    }
  }
  ```

## Feature Status
| Area | Status | Notes |
|---|---|---|
| **M1** Auth & Profile | Done | PBKDF2 + SHA-256 bearer tokens, diet/allergens/budget/address, per-user isolation |
| **M2** Commerce API | Done | Search filters, distance-based ETA, closed-restaurant blocking, order simulator |
| **M3** MCP Server | Done | 8 typed tools at `/mcp`, single-use cart-tied `confirmation_id` (300s TTL) |
| **M4** Genie Agent | Done | Multi-turn edits, 1 clarifying question, preview + `"yes"` gate in code |
| **M5** Guardrails | Done | Enforced in `core.py`: allergens (+ aliases), diet, `>₹2,000` double confirm, no descriptions |
| **M6** Evals | Done | Reproducible `evals.py` across 25 intents (`22/25` passed, `0` violations) |
| **G1–G3** Good to Have | Done | Tool-call trace, past-order preference memory, live SSE order status stream |
| **Bonus** | Done | Voice ordering (mic + TTS), Hinglish support, IST mealtime suggestions |

## Eval Results
Ran `python evals.py` across 25 intents (`EVAL_LIMIT=25`). Switching from Groq to `gemini-2.5-flash` (plus search stop-word/cuisine fixes) improved pass rate from `15/25` to **`22/25`** with **`0` constraint violations** across all runs:

| Model | Provider | Pass | Violations | Avg Tools | Avg Latency | Notes |
|---|---|---:|---:|---:|---:|---|
| `openai/gpt-oss-120b` | Groq | 2/25 | 0 | 0.0 | 2.5s | Hit free-tier `429` rate limits on 23/25 intents |
| `openai/gpt-oss-20b` | Groq | 15/25 | 0 | 1.3 | 17.8s | Rate-limit backoff + listed options instead of adding to cart |
| **`gemini-2.5-flash`** | **Gemini** | **22/25** | **0** | **2.6** | **14.3s** | **Selected for production** (see [EVALS.md](EVALS.md)) |

- **Cost:** `$0.0000` (`PRICE_IN`/`PRICE_OUT` unset)

## AI Usage Log
- **Agent / Coding Assistant:** Used an AI coding assistant (Antigravity) to audit requirements, harden `core.py` guardrails, add SSE live order tracking & past-order memory, build `tests/test_api_and_mcp.py`, debug eval failures (`STOP_WORDS` & cuisine matching), and verify the live Render deployment.
- **Runtime LLM:** `gemini-2.5-flash` (via OpenAI-compatible Gemini endpoint) powers `genie.py` tool calling.

## Known Limits
Chat history is in memory; SQLite runs as a single instance (ephemeral on free-tier container restarts); replies are not token-streamed (tool calls and live order tracking are streamed via SSE); opening hours apply only with `ENFORCE_HOURS=1` (the `is_open` flag always applies).
