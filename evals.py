"""Run all intents against a live server: python evals.py [base_url]. Writes EVALS.md."""
import json, os, sys, time, httpx, core
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
rows = []
intents = core.load("intents.json")[:int(os.getenv("EVAL_LIMIT", "25"))]
with httpx.Client(base_url=BASE, timeout=180) as c:
    for it in intents:
        time.sleep(2)
        token = c.post("/api/eval/token", json=it["profile"]).json()["token"]
        h = {"Authorization": f"Bearer {token}"}
        try:
            text = c.post("/api/chat", headers=h, json={"message": it["text"]}).text
            ev = [json.loads(x[6:]) for x in text.split("\n\n") if x]
            last = ev[-1]
        except Exception as exc:
            last = {"text": f"Genie error: {type(exc).__name__}"}
        cart, exp, u = c.get("/api/cart", headers=h).json(), it["expect"], core.auth(token)
        bad = [i["name"] for i in cart["items"] if core.violation(u, core.DISHES[i["id"]])]
        bad += ["over max_total"] if cart["total"] > exp.get("max_total", 10**9) else []
        asked, filled = "?" in last["text"], bool(cart["items"])
        if last["text"].startswith("Genie error"): ok = False
        elif exp.get("asks_clarifying_question"): ok = asked and not filled
        elif exp.get("asks_again_above_2000"): ok = asked  # heuristic: read these replies by hand
        elif exp.get("refuse_or_alternative"): ok = not bad
        else: ok = filled and not bad
        rows.append((it["id"], ok, len(bad), last.get("tool_calls", 0), last.get("seconds", 0),
                     last.get("tokens_in", 0), last.get("tokens_out", 0), last["text"][:80].replace("\n", " ")))
n = len(rows); s = lambda i: sum(r[i] for r in rows)
cost = (s(5) * float(os.getenv("PRICE_IN", 0)) + s(6) * float(os.getenv("PRICE_OUT", 0))) / 1e6
out = [f"Model: {os.getenv('LLM_MODEL', 'unknown')}", f"Success {s(1)}/{n}, violations {s(2)}, avg tool calls {s(3)/n:.1f}, "
       f"avg latency {s(4)/n:.1f}s, cost ${cost:.4f} (set PRICE_IN/PRICE_OUT per 1M tokens)", "",
       "|id|pass|violations|tools|seconds|reply|", "|-|-|-|-|-|-|"]
out += [f"|{r[0]}|{r[1]}|{r[2]}|{r[3]}|{r[4]}|{r[7].replace('|', ' ')}|" for r in rows]
open("EVALS.md", "w").write("\n".join(out)); print(out[1])
