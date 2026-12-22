# Twiggy Genie
Order food from any MCP assistant or the built-in chat.

## Run
```bash
pip install -r requirements.txt
cp .env.example .env        # add LLM_API_KEY and LLM_MODEL (core.py loads .env automatically)
uvicorn server:app --port 8000
pytest -q                   # guardrail, REST API, and live /mcp integration tests
python evals.py             # server must be running with LLM configured; writes EVALS.md
```

## Test token and MCP
    curl -X POST localhost:8000/api/eval/token -H "Content-Type: application/json" \
      -d '{"diet":"veg","allergens":["peanut"],"city":"Pune","budget":500}'
In MCP Inspector choose Streamable HTTP, URL `http://localhost:8000/mcp`, header `Authorization: Bearer <token>`.

## Eval results
Ran `python evals.py` across 25 intents (`EVAL_LIMIT=25`) on `gemini-2.5-flash` (see [EVALS.md](EVALS.md)):
- **Model:** `gemini-2.5-flash`
- **Success:** `22/25`
- **Constraint violations:** `0`
- **Avg tool calls:** `2.6`
- **Avg latency:** `14.3s`
- **Cost:** `$0.0000` (`PRICE_IN`/`PRICE_OUT` unset)

## Bonus & Good-to-Have Features
- **G1 / G2 / G3:** Collapsible tool-call trace, past-order preference memory, and live SSE order status tracking (`/api/orders/{oid}/stream`).
- **Bonus:** Voice ordering (speech-to-text mic + text-to-speech replies via Web Speech API), Hinglish support, IST mealtime-aware suggestions, and Group Orders via a shared `/?group=CODE` link.

## Known limits
Chat history is in memory; SQLite runs as a single instance; replies are not token-streamed (tool calls and live order tracking are streamed via SSE);
opening hours apply only with `ENFORCE_HOURS=1` (the `is_open` flag always applies).
