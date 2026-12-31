"""Fake model API for the tests: Anthropic- and OpenAI-shaped, and strict about message
structure (alternating roles, every tool call answered). Usage: fake_api.py PORT CONTEXT [list|nolist]"""
import json, sys, re, time, math
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
CTX = int(sys.argv[2]) if len(sys.argv) > 2 else 100000
LIST_CTX = sys.argv[3] != "nolist" if len(sys.argv) > 3 else True
import os
HICCUPS = {}
EMPTY = {}                  # "empty-reply" in a message: the first two answers to it are empty
SUMMARY_DONE = set()        # the late long-summary answer belongs to one wrap-up, not every later turn
RATE = {"until": 0.0, "mode": None, "count": 0, "seen": set()}
LOG = open(os.environ.get("FAKE_API_LOG", "fake_api.log"), "a")
def flat(content):
    """A tool result or user content as text (lists hold text and image parts)."""
    if isinstance(content, str): return content
    return " ".join(b.get("text", "") if b.get("type") == "text" else "[" + b.get("type", "") + "]" for b in content)
def last_text(blocks):
    return "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")
def decide(last_user_texts, tool_results, summary):
    m = re.search(r"while that is still running:\]\n(.*?)\n\[hobkin: answer them", last_user_texts, re.S)
    if summary and m and "STOP-IT" in m.group(1) and "[INTERRUPT]" in last_user_texts: return ("text", "[INTERRUPT]\nStopping it now.")
    if summary and m: return ("text", "FRONT DESK: still on it, re: " + m.group(1).strip()[:60])
    if summary: return ("text", "SUMMARY: handoff note")
    if tool_results: return ("text", "Done. Output was: " + tool_results[-1][:60].replace("\n", " ") + ".")
    t = re.sub(r"(?m)^\[(message from [^\]]*|from hobkin[^\]]*)\]\n", "", last_user_texts)   # sender labels
    t = re.sub(r"(?m)\n?^\[hobkin: [^\n]*\]$", "", t)                                          # nudges
    t = re.sub(r"(?s)\n?\[hobkin: from the field lore.*$", "", t)                              # recall (it comes last)
    if "You're the librarian of the field lore" in t:          # a librarian brownie: its brief quotes the chat
        return ("text", "REPORT: nothing durable to file")
    m = re.search(r"multi-call:\s*(\[.*\])\s*$", t, re.S)        # several tool calls in one reply: [[TOOL, {input}], ...]
    if m: return ("multi", json.loads(m.group(1)))
    m = re.search(r"noplan-call:\s*(\w+)\s+(\{.*\})\s*$", t, re.S)   # a call without saying a plan first
    if m: return ("noplan", (m.group(1), json.loads(m.group(2))))
    m = re.search(r"call:\s*(\w+)\s+(\{.*\})\s*$", t, re.S)      # call: TOOL {json input}
    if m: return ("tool", (m.group(1), json.loads(m.group(2))))
    m = re.search(r"silent-run:\s*(.+)", t, re.S)                 # a tool call with no words at all
    if m: return ("silent", ("bash", {"command": m.group(1).strip()}))
    m = re.search(r"run:\s*(.+)", t, re.S)
    if m: return ("tool", ("bash", {"command": m.group(1).strip()}))
    return ("text", "echo: " + (t.strip()[:80] or "(nothing)"))
def lazy(all_user_text, calls, forced):
    """A model that stops early, like some do: given "lazy-goal: N", it sets a goal of N steps, then after every
    step says what it'll do next and stops, without doing it. Only a required tool call makes it tick the next
    step. calls: its own earlier tool calls, as (name, input)."""
    m = re.search(r"lazy-goal: (\d+)", all_user_text)
    if not m:
        return None
    n = int(m.group(1))
    if not any(c[0] == "goal" and c[1].get("steps") for c in calls):
        return ("tool", ("goal", {"goal": "lazy work", "how_it_works": "looked", "why_it_doesnt": "not done yet",
                                  "what_would": "doing each step", "steps": [f"step {i + 1}" for i in range(n)]}))
    ticked = sum(1 for c in calls if c[0] == "goal" and c[1].get("done"))
    if ticked >= n:
        return None
    return ("tool", ("goal", {"done": [ticked + 1]})) if forced else ("text", f"Next I'll do step {ticked + 1}.")
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, obj, headers=None):
        b = json.dumps(obj).encode(); self.send_response(code); self.send_header("content-type", "application/json")
        for k, v in (headers or {}).items(): self.send_header(k, v)
        self.send_header("content-length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path.startswith("/set_ctx/"):          # the window changes (a server restarted)
            global CTX; CTX = int(self.path.split("/")[-1]); return self.send(200, {"ctx": CTX})
        if self.path == "/stats":
            return self.send(200, {"rate_429s": RATE["count"]})
        if self.path.startswith("/v1/models/"):
            return self.send(200, {"id": self.path.split("/")[-1], "max_input_tokens": CTX, "max_tokens": 4096})
        if self.path == "/v1/models":     # asked the Anthropic way, it also offers a model only served that way
            ms = ("fake", "fake-costly") + (("fake-messages-only",) if self.headers.get("anthropic-version") else ())
            return self.send(200, {"data": [{"id": m, **({"context_length": CTX} if LIST_CTX else {})} for m in ms]})
        self.send(404, {"error": "nope"})
    def do_POST(self):
        try:
            return self._post()
        except AssertionError as e:
            LOG.write(json.dumps({'INVALID': str(e)}) + '\n'); LOG.flush()
            return self.send(422, {'error': {'message': 'INVALID: ' + str(e)}})
    def _post(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        LOG.write(json.dumps({"path": self.path, "body": body}) + "\n"); LOG.flush()
        tc = body.get("tool_choice")
        if body.get("model") == "fake-noforce" and (tc == "required" or isinstance(tc, dict) and tc.get("type") == "any"):
            return self.send(400, {"error": {"message": "tool_choice 'required' is not supported by this endpoint"}})
        if body.get("model") == "fake-messages-only" and self.path.endswith("/chat/completions"):
            return self.send(404, {"error": {"message": "The model `fake-messages-only` does not exist", "code": "model_not_found"}})
        if body.get("model") == "fake-gone":         # a model that's been withdrawn
            return self.send(404, {"error": {"message": "No endpoints found for fake-gone.", "code": 404}})
        size = len(json.dumps(body)) // 4
        # Rate limiting like a real provider: "ratelimit:SECONDS:MODE" in a message blocks every request
        # for SECONDS; MODE says how the reset is given (header / epoch / body / none)
        # ("ratelimit@PORT:..." limits only the fake on that port)
        m = re.search(r"ratelimit(?:@(\d+))?:(\d+):(\w+)", json.dumps(body.get("messages", [])[-1:]))
        if m and m.group(0) not in RATE["seen"] and m.group(1) in (None, sys.argv[1]):
            RATE["seen"].add(m.group(0)); RATE["until"] = time.time() + int(m.group(2)); RATE["mode"] = m.group(3)
        if time.time() < RATE["until"]:
            RATE["count"] += 1
            left, mode = RATE["until"] - time.time(), RATE["mode"]
            headers = {"Retry-After": str(math.ceil(left))} if mode == "header" else \
                      {"X-RateLimit-Reset": str(int(RATE["until"] * 1000))} if mode == "epoch" else {}
            err = {"code": 429, "message": "Rate limit exceeded"}
            if mode == "body":
                err["metadata"] = {"headers": {"X-RateLimit-Reset": str(int(RATE["until"] * 1000))}}
            return self.send(429, {"type": "error", "error": {"type": "rate_limit_error", **err}}
                             if self.path == "/v1/messages" else {"error": err}, headers)
        last_msg = json.dumps(body.get("messages", [])[-1:])
        m = re.search(r"slow:(\d+)", last_msg)
        if m and not body.get("tool_choice"):         # a slow model (the front desk isn't slowed)
            time.sleep(int(m.group(1)))
        if "empty-reply" in last_msg or "always-empty" in last_msg:
            key = "always" if "always-empty" in last_msg else last_msg
            EMPTY[key] = EMPTY.get(key, 0) + 1
            if EMPTY[key] <= (3 if key == "always" else 2):
                return self.send(200, {"content": [], "stop_reason": "end_turn", "usage": {"input_tokens": size}}
                                 if self.path == "/v1/messages" else
                                 {"choices": [{"message": {"role": "assistant", "content": ""}, "finish_reason": "stop"}],
                                  "usage": {"prompt_tokens": size}})
        if "hiccup" in json.dumps(body.get("messages", [])[-1:]) and not HICCUPS.get(self.path):
            HICCUPS[self.path] = True                  # once per API: an error inside a 200 response
            return self.send(200, {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}
                             if self.path == "/v1/messages" else
                             {"id": "gen-1", "error": {"message": "Upstream idle timeout exceeded", "code": 504}})
        if self.path == "/v1/messages":
            assert self.headers.get("x-api-key"), "missing key"
            missing = [k for k in ("model", "max_tokens", "messages") if k not in body]
            assert not missing, f"the Messages API requires {', '.join(missing)}"
            msgs = body["messages"]; prev_calls = set()
            for i, m in enumerate(msgs):
                assert m["role"] == ("user" if i % 2 == 0 else "assistant"), f"roles must alternate at {i}"
                blocks = m["content"]
                if m["role"] == "user":
                    ids = [b["tool_use_id"] for b in blocks if b["type"] == "tool_result"]
                    assert set(ids) == prev_calls, f"tool results {ids} don't match calls {prev_calls} at {i}"
                    prev_calls = set()
                else:
                    prev_calls = {b["id"] for b in blocks if b["type"] == "tool_use"}
            assert not prev_calls, "last assistant tool calls unanswered"
            if size > CTX:
                return self.send(400, {"type": "error", "error": {"type": "invalid_request_error", "message": f"prompt is too long: {size} tokens > {CTX} maximum"}})
            last = msgs[-1]["content"]
            kind, val = decide(last_text(last), [flat(b["content"]) for b in last if b["type"] == "tool_result"], body.get("tool_choice", {}).get("type") == "none")
            lz = lazy("\n".join(last_text(m["content"]) for m in msgs if m["role"] == "user"),
                      [(b["name"], b["input"]) for m in msgs if m["role"] == "assistant" for b in m["content"] if b["type"] == "tool_use"],
                      body.get("tool_choice", {}).get("type") == "any")
            if lz:
                kind, val = lz
            everything = "\n".join(last_text(m["content"]) for m in msgs if m["role"] == "user")
            m = re.search(r"one-by-one: (\d+)", everything)       # a model that makes its calls one reply at a time
            done = sum(1 for x in msgs if x["role"] == "assistant" for b in x["content"]
                       if b["type"] == "tool_use" and str(b["input"].get("command", "")).startswith("echo chain-"))
            if m and done < int(m.group(1)) and "wrap-up check" not in last_text(last):
                kind, val = "tool", ("bash", {"command": f"echo chain-{done + 1}"})
            if "long-summary" in everything and "[hobkin: wrap-up check!" in last_text(last) \
                    and self.path not in SUMMARY_DONE:       # its summary, given late, exactly once
                SUMMARY_DONE.add(self.path)
                kind, val = "text", "Here's what I did:\n\n- read the files\n- fixed the bug\n\nAll tests pass now, and the change is pushed."
            if kind == "multi":
                content = [{"type": "text", "text": "**What would:** these."}] + [
                    {"type": "tool_use", "id": f"toolu_{len(msgs)}_{i}", "name": n, "input": inp} for i, (n, inp) in enumerate(val)]
                return self.send(200, {"content": content, "stop_reason": "tool_use", "usage": {"input_tokens": size}})
            content = [{"type": "text", "text": val}] if kind == "text" else ([] if kind == "silent" else [{"type": "text", "text": "Running it." if kind == "noplan" else "**What would:** running it."}]) + [{"type": "tool_use", "id": f"toolu_{len(msgs)}", "name": val[0], "input": val[1]}]
            return self.send(200, {"content": content, "stop_reason": "tool_use" if kind == "tool" else "end_turn", "usage": {"input_tokens": size}})
        if self.path == "/v1/chat/completions":
            msgs = body["messages"]; assert msgs[0]["role"] == "system"; pending = set()
            for i, m in enumerate(msgs[1:], 1):
                if m["role"] == "tool":
                    assert m["tool_call_id"] in pending, f"stray tool result at {i}"; pending.discard(m["tool_call_id"])
                else:
                    assert not pending, f"unanswered calls before {i}"
                    if m["role"] == "assistant": pending = {c["id"] for c in m.get("tool_calls") or []}
            if size > CTX:
                return self.send(400, {"error": {"message": f"This model's maximum context length is {CTX} tokens. However, you requested {size} tokens."}})
            tail = []; 
            for m in reversed(msgs):
                if m["role"] == "assistant": break
                tail.insert(0, m)
            texts = "\n".join(flat(m["content"]) for m in tail if m["role"] == "user")
            kind, val = decide(texts, [m["content"] for m in tail if m["role"] == "tool"], body.get("tool_choice") == "none")
            lz = lazy("\n".join(flat(m["content"]) for m in msgs if m["role"] == "user"),
                      [(c["function"]["name"], json.loads(c["function"]["arguments"])) for m in msgs if m["role"] == "assistant"
                       for c in m.get("tool_calls") or []], body.get("tool_choice") == "required")
            if lz:
                kind, val = lz
            msg = {"role": "assistant", "content": val} if kind == "text" else {"role": "assistant", "content": None if kind == "silent" else ("Running it." if kind == "noplan" else "**What would:** running it."), "tool_calls": [{"id": f"call_{len(msgs)}", "type": "function", "function": {"name": val[0], "arguments": json.dumps(val[1])}}]}
            return self.send(200, {"choices": [{"message": msg, "finish_reason": "tool_calls" if kind == "tool" else "stop"}], "usage": {"prompt_tokens": size, **({"cost": 0.4} if body.get("model") == "fake-costly" else {})}})
        self.send(404, {})
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
