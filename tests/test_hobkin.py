"""End-to-end tests: real hobkin processes against tests/fake_api.py (no real model, no cost).

    python3 tests/test_hobkin.py                 # everything, dependency components in parallel (up to 4 workers)
    python3 tests/test_hobkin.py --jobs 1        # the original sequential runner
    python3 tests/test_hobkin.py --jobs 12       # more workers, on a machine that has the CPUs and RAM
    python3 tests/test_hobkin.py --only mcp      # the sections whose name or check tags contain a word (repeat, or a,b)
    python3 tests/test_hobkin.py --list          # the sections, their tags, and what each needs run first

Each block of checks is a section (a function below, marked @section). A section sets up what it uses: the fake APIs
(fake_apis(), done for it unless apis=False), the fake web server (fake_web()), its own home. Where one carries on
from another's agent (the s1 setup and its lore, say), it names that section in needs=, and --only runs that first.
"""
import argparse, gzip, inspect, json, os, types, re, select, socket, urllib.request, subprocess, sys, time, shutil, signal, tempfile
# Run from inside an agent (a hobkin or claudekin shell), these would leak in: the test agents would think they're it
for _k in [k for k in os.environ if k.startswith(("HOBKIN_", "CLAUDEKIN_"))]:
    if _k not in {"HOBKIN_TEST_JOBS", "HOBKIN_TEST_PROFILE"}:
        del os.environ[_k]
HERE = os.path.dirname(os.path.abspath(__file__))
HOB = os.path.join(HERE, "..", "hobkin.py")
sys.path.insert(0, os.path.join(HERE, ".."))          # `import hobkin` in the sections that look inside it
BASE = tempfile.mkdtemp(prefix="hobkin-test-")
LOG = os.path.join(BASE, "fake_api.log")
os.environ["FAKE_API_LOG"] = LOG
procs = []
mocks = {}
STOP_TIMEOUT = 30                                    # cleanup only: parallel workers may be scheduled late
def polls(seconds, every):
    """Keep the original timeout while polling more often."""
    return range(round(seconds / every))
def wait_port(port, process, timeout=5):
    """Wait until a fixture accepts connections, rather than sleeping through its startup."""
    end = time.monotonic() + timeout
    while True:
        if process.poll() is not None:
            raise RuntimeError(f"fixture on port {port} exited with {process.returncode}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                return
        except OSError:
            if time.monotonic() >= end:
                raise RuntimeError(f"fixture on port {port} didn't start within {timeout}s")
            time.sleep(0.02)

def mock(port, ctx, listctx="list"):
    # One fake API per port: a section run on its own starts what it uses; in a whole run, the first start stands
    if port not in mocks:
        mocks[port] = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_api.py"), str(port), str(ctx), listctx])
        procs.append(mocks[port]); wait_port(port, mocks[port])
    return mocks[port]
def home(name, model_cfg, extra=None):
    h = os.path.join(BASE, name); os.makedirs(h + "/_shared", exist_ok=True)
    # Guided mode, unless a test says otherwise: most of these checks are of the routine and its hints, which are
    # guided mode's; free mode (the default for real installs) has its own checks below
    cfg = {"model": "m", "models": {"m": model_cfg}, "idle_seconds": 300, "guided": True, **(extra or {})}
    json.dump(cfg, open(h + "/_shared/config.json", "w")); return h
def start(h, aid=None, **extra_env):
    env = {**os.environ, "HOBKIN_HOME": h, "TESTKEY": "test-key", **extra_env}
    p = subprocess.Popen([sys.executable, HOB] + ([aid] if aid else []), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    procs.append(p)
    if not aid: aid = p.stdout.readline().strip()
    d = os.path.join(h, aid)
    for _ in polls(5, 0.02):
        if os.path.exists(d + "/in") and "up:" in open(d + "/out").read() if os.path.exists(d + "/out") else False: break
        time.sleep(0.02)
    return p, aid, d
def say(d, text):
    # Non-blocking: an agent that has died (nothing reading its FIFO) fails the test at once, never hangs it
    fd = os.open(d + "/in", os.O_WRONLY | os.O_NONBLOCK)
    os.set_blocking(fd, True)
    with os.fdopen(fd, "w") as f: f.write(text + "\n")
def wait_for(d, needle, t=15, file="out"):
    end = time.time() + t
    while time.time() < end:
        if os.path.exists(os.path.join(d, file)) and needle in open(os.path.join(d, file)).read(): return True
        time.sleep(0.02)
    raise AssertionError(f"timeout waiting for {needle!r} in {file}:\n" + open(os.path.join(d, "out")).read()[-1500:])
def hk_default_agents():                                    # hobkin's built-in persona, read from the source
    import ast
    tree = ast.parse(open(HOB).read())
    return next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and any(getattr(t, "id", None) == "DEFAULT_AGENTS_MD" for t in n.targets))


def read_or_empty(path):                                   # (older archives are gzipped)
    if not os.path.exists(path): return ""
    if path.endswith(".gz"):
        with gzip.open(path, "rt") as f: return f.read()
    return open(path).read()
def ctx(d): return [json.loads(l) for l in open(d + "/context.jsonl")]
def last_results(d):
    """The last user message that carries tool results (the wrap-up check may follow it)."""
    return [m for m in ctx(d) if m["role"] == "user" and any(b.get("type") == "tool_result" for b in m["content"])][-1]
def is_running_(d):
    st = json.load(open(d + "/state.json"))
    return st.get("status") not in ("stopped",)
def check(name, cond, info=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  {info}")); 
    if not cond: global failed; failed = True
failed = False
def until(cond, t=30):
    end = time.time() + t
    while time.time() < end:
        try:
            if cond(): return True
        except (OSError, ValueError, KeyError): pass
        time.sleep(0.05)
    return False
def st_of(d): return json.load(open(d + "/state.json"))
def fake_apis():
    """The fake APIs most sections talk to: Anthropic style on 48701, OpenAI style on 48702, both a 100k window."""
    mock(48701, 100000); mock(48702, 100000)
web_certs = []
def fake_web():
    """The fake web server (pages, SSO, search, a hearthboard) on 48790, and over TLS with client certificates on 48791."""
    if web_certs: return web_certs[0]
    certs = os.path.join(BASE, "certs"); os.makedirs(certs)
    def ossl(*a):
        subprocess.run(["openssl", *a], cwd=certs, check=True, capture_output=True)
    # The extensions a real CA sets: Python 3.13+ checks them (VERIFY_X509_STRICT)
    ossl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-days", "2", "-subj", "/CN=Test CA",
         "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    leaf = "authorityKeyIdentifier=keyid,issuer\nsubjectKeyIdentifier=hash\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
    open(os.path.join(certs, "server.cnf"), "w").write(leaf + "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1,DNS:localhost\n")
    open(os.path.join(certs, "client.cnf"), "w").write(leaf + "extendedKeyUsage=clientAuth\n")
    for who, extra in (("server", ["-extfile", "server.cnf"]), ("client", ["-extfile", "client.cnf"])):
        ossl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{who}.key", "-out", f"{who}.csr", "-subj", f"/CN=hobkin-{who}")
        ossl("x509", "-req", "-in", f"{who}.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
             "-out", f"{who}.pem", "-days", "2", *extra)
    web = subprocess.Popen([sys.executable, os.path.join(HERE, "fake_web.py"), "48790", "48791", certs]); procs.append(web)
    wait_port(48790, web)                    # both sockets are bound before the plain server enters serve_forever
    web_certs.append(certs); return certs
# free mode's homes (the default outside these tests: most checks here are of guided mode)
def free_home(name, port=48762, extra=None, model_extra=None):
    return home(name, {"api": "anthropic", "base_url": f"http://127.0.0.1:{port}", "model": f"fake{port}",
                       "key_env": "TESTKEY", "max_output_tokens": 200, **(model_extra or {})},
                {"guided": False, "field_lore": False, **(extra or {})})
ctxt = lambda d: open(d + "/context.jsonl").read()
outt = lambda d: open(d + "/out").read()

SECTIONS = []
def section(name, needs=(), apis=True, final=False):
    """Marks a block of checks. needs: sections whose agents or state it carries on with (run first under --only);
    apis: start the fake APIs first; final: a check over the whole run, run after any selection that used the APIs."""
    def add(fn):
        src = inspect.getsource(fn)
        tags = set(re.findall(r'check\(f?"\[([^\]]+)\]', src))
        if "{api}" in tags: tags = (tags - {"{api}"}) | {"anthropic", "openai"}
        SECTIONS.append(types.SimpleNamespace(name=name, fn=fn, needs=needs, apis=apis, final=final, tags=sorted(tags)))
        return fn
    return add
def chosen_sections(words):
    """The sections to run for --only WORDs: those whose name or check tags contain a word, and what they need."""
    if not words: return list(SECTIONS)
    by_name = {s.name: s for s in SECTIONS}
    want = {s.name for s in SECTIONS if not s.final and any(w in s.name or any(w in t.lower() for t in s.tags) for w in words)}
    todo = list(want)
    while todo:
        for n in by_name[todo.pop()].needs:
            if n not in want: want.add(n); todo.append(n)
    return [s for s in SECTIONS if s.name in want or (s.final and want)]
def chosen_exact(names):
    """Exact section names for parallel children (unlike --only, never reselect by check tag)."""
    by_name = {s.name: s for s in SECTIONS}
    want = set(names)
    unknown = want - set(by_name)
    if unknown:
        raise ValueError(f"unknown sections: {', '.join(sorted(unknown))}")
    todo = list(want)
    while todo:
        for name in by_name[todo.pop()].needs:
            if name not in want:
                want.add(name); todo.append(name)
    return [s for s in SECTIONS if s.name in want or (s.final and want)]


def any_working(states):
    for path in states:
        try:
            if json.load(open(path)).get("status") == "working": return True
        except (OSError, ValueError):
            pass
    return False


def run_sections(chosen, whole):
    for s in chosen:
        if s.final and not whole and not os.path.exists(LOG): continue      # (no fake API ran: nothing to look at)
        if s.apis: fake_apis()
        started = time.monotonic()
        if os.environ.get("HOBKIN_TEST_PROFILE"):
            print(f"[profile] START {s.name}", flush=True)
        try:
            s.fn()
            if s is not chosen[-1]:               # don't let one section's wrap-up leak into the next section
                states = [os.path.join(root, "state.json") for root, _, files in os.walk(BASE) if "state.json" in files]
                if not until(lambda: not any_working(states), 30):
                    raise AssertionError(f"agents still working after section {s.name}")
        finally:
            if os.environ.get("HOBKIN_TEST_PROFILE"):
                print(f"[profile] {s.name}: {time.monotonic() - started:.2f}s", flush=True)


@section("unit", apis=False)
def sec_unit():
    # Context from a models list: llama-server's meta.n_ctx, and a one-model server answers to any name
    import importlib.util
    _spec = importlib.util.spec_from_file_location("hobkin_mod", HOB)
    hk = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(hk)
    _listing = {"data": [{"id": "Qwen-27B.gguf", "meta": {"n_ctx": 203264, "n_ctx_train": 262144}}]}
    hk.http_json = lambda method, url, *a, **k: _listing if url.endswith("/models") else {}
    # A board message that came in just before the agent began waiting wakes it (it slept out the wait: up to an hour)
    _r, _w = os.pipe(); os.set_blocking(_r, False)
    _stub = types.SimpleNamespace(pending=[], paused=False, compact_requested=False, restart_requested=False,
                                  limits_requested=False, models_requested=False, model_wanted=None, greet_wanted=False,
                                  working=False, board_q=[{"id": 5}], fifo_r=_r, fifo_buf=b"", stop=False,
                                  _drain_queue=lambda: None, _take=lambda t: None)
    _t0 = time.time(); hk.Agent.poll_input(_stub, 5)
    check("[board] a chat message queued before the agent starts waiting wakes it at once", time.time() - _t0 < 1, time.time() - _t0)
    col = hk.help_text(hk.__doc__, True)
    check("--help: coloured as argparse colours its help (usage, headings, options, commands), the words unchanged; plain when not on a terminal",
          re.sub(r"\x1b\[[0-9;]*m", "", col) == hk.__doc__ and "\x1b[1;34musage: " in col and "\x1b[1;36m--chat\x1b[0m" in col
          and "\x1b[1;34magents:" in col and hk.help_text(hk.__doc__, False) == hk.__doc__
          and subprocess.run([sys.executable, HOB, "--help"], capture_output=True, text=True).stdout.count("\x1b") == 0)
    check("llama-server n_ctx, any name, one model",
          hk.endpoint_model("http://x/v1", "qwen", None, None).query_limits()[0] == 203264)
    _listing["data"].append({"id": "other", "context_length": 9})
    check("two models: no guessing which", hk.endpoint_model("http://x/v1", "qwen", None, None).query_limits()[0] is None)
    check("two models: its own entry", hk.endpoint_model("http://x/v1", "other", None, None).query_limits()[0] == 9)

    # A message mid-turn, in the after-report chores: the answer to it is talk, not a hidden aside.
    ag = hk.Agent.__new__(hk.Agent)
    ag.pending, ag.after_report, ag.who = ["still there?"], True, "operator"
    ag.from_operator = lambda text, busy=False: f"[operator, while you work] {text}"
    ag.timeline = lambda text: None
    res = []
    ag.fold_pending(res)
    check("[chat] a message during the after-report chores gets an answer the chat shows",
          ag.after_report is False and ag.pending == [] and res == [{"type": "text", "text": "[operator, while you work] still there?"}], res)

    # A text-only model: no view_image offered, a call refused; a proxy's "Request too large" counts as too long
    ag = hk.Agent.__new__(hk.Agent)
    ag.cfg, ag.model = {}, types.SimpleNamespace(cfg={"images": False})
    ag.own_tools, ag.panes_ok = (lambda: ([], {})), (lambda: False)
    names = [t["name"] for t in ag.tools()]
    msg, err = ag.view_image("x.png")
    ag.model.cfg = {}
    check('[image] "images": false hides view_image and refuses a call; the default offers it',
          "view_image" not in names and err and "can't see images" in msg and "view_image" in [t["name"] for t in ag.tools()], names)
    check("[compact] a 413 'Request too large' is too long (so the history is shrunk and retried)",
          bool(hk.is_too_long(hk.ApiError(413, '{"error":{"message":"Request too large"}}'))))

    import parallel_runner as pr
    remapped, mapped = pr.check_remapping()
    check("[parallel] worker port remapping covers URLs and command payloads", remapped, mapped)
    fake = [{"name": "a", "needs": [], "final": False}, {"name": "b", "needs": ["a"], "final": False},
            {"name": "c", "needs": [], "final": False}, {"name": "z", "needs": [], "final": True}]
    check("[parallel] dependency components stay ordered and final checks stay in their children",
          [[s["name"] for s in job] for job in pr.components(fake)] == [["a", "b"], ["c"]])
    blocks = [{p + pr.SLOT_BASE + k * pr.SLOT_STEP for p in pr.PORTS} for k in range(16)]
    check("[parallel] worker ports stay under the ephemeral range (32768+), each slot its own",
          max(map(max, blocks)) < 32768 and min(map(min, blocks)) > 1024 and len(set().union(*blocks)) == 16 * len(pr.PORTS))
    with open(os.path.join(HERE, "test_hobkin.py"), encoding="utf-8") as f:
        literals = {int(x) for x in re.findall(r"(?<![\d.])(48[0-9]{3})(?!\d)", f.read())}
    check("[parallel] every 48xxx port in the tests is one the workers move", literals <= set(pr.PORTS), sorted(literals - set(pr.PORTS)))
    check("[parallel] exact child selection never reselects a section by tag",
          [s.name for s in chosen_exact(["mcp"])] == ["mcp", "invalid-requests"])
    check("[prompt] completion reminders replace blocking waits",
          "Never block on `wait`" in hk.DEFAULT_AGENTS_MD and "completion condition" in hk.DEFAULT_AGENTS_MD
          and "Never block on `wait`" in hk.HARNESS_INSTRUCTIONS and "completion condition" in hk.HARNESS_INSTRUCTIONS)

    # Atomic writes keep the destination's mode and don't share a predictable temp file between writers.
    import threading
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "context.jsonl")
        with open(path, "w") as f: f.write("old\n")
        os.chmod(path, 0o600)
        errors = []
        def writer(i):
            try: hk.write_atomic(path, f"value-{i}\n")
            except Exception as e: errors.append(e)
        threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
        for t in threads: t.start()
        for t in threads: t.join()
        check("[atomic] concurrent writers keep the mode, leave no temp files, and don't collide",
              not errors and os.stat(path).st_mode & 0o7777 == 0o600 and os.listdir(td) == ["context.jsonl"]
              and open(path).read() in {f"value-{i}\n" for i in range(8)}, (errors, os.listdir(td), oct(os.stat(path).st_mode)))

    # A broken JSON file is set aside (every byte kept, and said), and the update still lands.
    import contextlib, io
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "limits.json")
        broken = '{"hits": [this is not json\n'
        with open(path, "w") as f: f.write(broken)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = hk.update_json_locked(path, lambda d: d.update(changed=True), {"hits": []})
        aside = [n for n in os.listdir(td) if n.startswith("limits.json.broken-")]
        check("[json] corrupt JSON is set aside, never lost, and the update still lands",
              len(aside) == 1 and open(os.path.join(td, aside[0])).read() == broken and result == {"hits": [], "changed": True}
              and json.load(open(path)) == result and "set it aside" in err.getvalue(), (os.listdir(td), err.getvalue()))

    # The secret inventory is best effort: a key file that isn't on this machine is skipped, never fatal
    with tempfile.TemporaryDirectory() as td:
        old_shared = hk.SHARED
        hk.SHARED = os.path.join(td, "shared")
        agent = os.path.join(td, "agent")
        os.makedirs(hk.SHARED); os.makedirs(agent)
        try:
            with open(os.path.join(td, "here.key"), "w") as f: f.write("key-from-file\n")
            with open(os.path.join(hk.SHARED, "config.json"), "w") as f:
                json.dump({"models": {"m": {"key_file": os.path.join(td, "missing.key")}, "n": {"key_file": os.path.join(td, "here.key"),
                                       "headers": {"X-Auth": "header-value"}}, "bad": []}}, f)
            got = hk.secret_values(agent)
            with open(os.path.join(hk.SHARED, "config.json"), "w") as f: f.write("{broken")
            broken_ok = hk.secret_values(agent) == []
            check("[stash] the secret inventory takes key files and headers, and skips what isn't there or is broken",
                  set(got) == {"key-from-file", "header-value"} and broken_ok, (got, broken_ok))
        finally:
            hk.SHARED = old_shared

    # The persona is built in, never written down: a _shared/AGENTS.md (the copy older hobkins wrote) is removed if it's
    # just hobkin's, else set aside as .old (said once); _shared/HOUSE.md (the house rules) comes right after the persona;
    # an agent's own AGENTS.md replaces the persona
    with tempfile.TemporaryDirectory() as td:
        old_shared = hk.SHARED
        hk.SHARED = os.path.join(td, "shared")
        os.makedirs(os.path.join(td, "agent"))
        try:
            hk.ensure_shared()
            fresh = not os.path.exists(os.path.join(hk.SHARED, "AGENTS.md"))
            with open(os.path.join(hk.SHARED, "AGENTS.md"), "w") as f: f.write(hk.DEFAULT_AGENTS_MD)
            hk.ensure_shared()
            copy_gone = not os.path.exists(os.path.join(hk.SHARED, "AGENTS.md")) and not os.path.exists(os.path.join(hk.SHARED, "AGENTS.md.old"))
            with open(os.path.join(hk.SHARED, "AGENTS.md"), "w") as f: f.write("# My hand-edited persona\n")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                hk.ensure_shared()
                hk.ensure_shared()                                   # a second start: nothing more to set aside
            kept = open(os.path.join(hk.SHARED, "AGENTS.md.old")).read()
            check("[prompt] the persona is never written down; an old _shared/AGENTS.md goes (hobkin's copy) or is set aside as .old (said once)",
                  fresh and copy_gone and kept == "# My hand-edited persona\n" and not os.path.exists(os.path.join(hk.SHARED, "AGENTS.md"))
                  and err.getvalue().count("set ") == 1, (fresh, copy_gone, kept, err.getvalue()))
            ag = hk.Agent.__new__(hk.Agent)
            ag.dir = os.path.join(td, "agent"); ag.p = lambda n: os.path.join(ag.dir, n)
            with open(os.path.join(hk.SHARED, "HOUSE.md"), "w") as f: f.write("# House rules\nNo hunting.\n")
            with open(os.path.join(hk.SHARED, "AGENTS.md"), "w") as f: f.write("# Stale shared persona\n")   # (never read)
            with open(os.path.join(td, "agent", "NOTES.md"), "w") as f: f.write("# This agent's notes\n")
            files = ag.prompt_files()
            with open(os.path.join(td, "agent", "AGENTS.md"), "w") as f: f.write("# This agent's own\n")
            own = dict(ag.prompt_files())["AGENTS.md"]
            check("[prompt] the built-in persona, then HOUSE.md (the house rules), then the rest; an agent's own AGENTS.md replaces the persona",
                  [n for n, _ in files] == ["AGENTS.md", "HOUSE.md", "NOTES.md"] and files[0][1] == hk.DEFAULT_AGENTS_MD
                  and "No hunting" in files[1][1] and own == "# This agent's own\n", ([n for n, _ in files], own))
        finally:
            hk.SHARED = old_shared


@section("api-basics", apis=False)     # (it starts the fake APIs itself)
def sec_api_basics():
    for api, port in (("anthropic", 48701), ("openai", 48702)):
        mock(port, 100000)
        base = f"http://127.0.0.1:{port}" + ("/v1" if api == "openai" else "")
        h = home(api, {"api": api, "base_url": base, "model": "fake", "key_env": "TESTKEY"})
        p, aid, d = start(h)
        def settled():                            # a log line can precede the rest of its turn and wrap-up
            if not until(lambda: st_of(d).get("status") == "idle", 15):
                raise AssertionError("agent didn't become idle: " + open(d + "/out").read()[-500:])
        st = json.load(open(d + "/state.json"))
        check(f"[{api}] a new agent gets a pronounceable name", re.fullmatch(r"[bdfghjlmnprstvz][aeiou][bdglmnprstvz]kin", aid), aid)
        check(f"[{api}] context size from API", st.get("context_tokens") == 100000, st)
        say(d, "run: echo hello > a.txt && cat a.txt && echo FOO=$FOO KEY=${TESTKEY:-unset}")
        wait_for(d, "Done. Output was")
        check(f"[{api}] command ran in workspace", open(d + "/work/a.txt").read() == "hello\n")
        for _ in polls(10, 0.05):                                   # the wrap-up exchange follows the reply
            c = ctx(d)
            if len(c) >= 7: break
            time.sleep(0.05)
        check(f"[{api}] context file: system, task, tool round, reply, wrap-up check, reply",
              [m["role"] for m in c] == ["system", "user", "assistant", "user", "assistant", "user", "assistant"]
              and c[5]["content"][0]["text"].startswith("[hobkin: wrap-up check!"), [m["role"] for m in c])
        wait_for(d, "aside> ")
        settled()
        out_ = open(d + "/out").read()
        check(f"[{api}] what it says in the wrap-up, after its report, is an aside (chat hides it by default)",
              out_.index("agent> Done. Output was") < out_.index("aside> "), out_[-400:])
        check(f"[{api}] model key hidden from the shell", "KEY=unset" in open(d + "/out").read())
        if api == "anthropic":
            os.makedirs(h + "/zbodkin", exist_ok=True)              # a neighbour (not running): its folder is enough
            r = subprocess.run([sys.executable, HOB, "send", "zbodkin", "hello neighbour"],
                               env={**os.environ, "HOBKIN_HOME": h, "HOBKIN_ID": aid}, capture_output=True, text=True)
            queued = read_or_empty(h + "/zbodkin/queue")
            say(d, "run: echo neighbours"); wait_for(d, "Output was: neighbours")
            settled()
            sysp = json.dumps(ctx(d)[0])
            check("[neighbours] the prompt names the other hobkins here and how to reach them; a send from a hobkin says who it's from",
                  "zbodkin" in sysp and "own folder" in sysp and "send NAME" in sysp and f"[from {aid}] hello neighbour" in queued,
                  (queued, sysp[-1200:]))
            shutil.rmtree(h + "/zbodkin")
            say(d, "one-by-one: 5")                           # a model making its calls one reply at a time
            for _ in polls(20, 0.05):
                texts = [b.get("text", "") for m in ctx(d) if m["role"] == "user" for b in m["content"] if isinstance(b, dict)]
                if any("replies in a row with one tool call each" in t for t in texts) and "chain-5" in open(d + "/out").read():
                    break
                time.sleep(0.05)
            nudges = sum("replies in a row with one tool call each" in t for t in texts)
            check("[batching] replies with one tool call each, four in a row: hobkin says so, once a turn", nudges == 1, nudges)
            settled()
            say(d, "run: echo summary && echo long-summary")  # its report comes only after the wrap-up check
            wait_for(d, "All tests pass now")
            tail = open(d + "/out").read().split("echo summary")[-1]
            check("[chat] a summary given at the wrap-up is talk, not an aside", "agent> Here's what I did:" in tail, tail[-500:])
            settled()                                             # the report precedes the rest of the wrap-up turn
        # the shell keeps its folder between calls (and says where it is)
        say(d, "run: mkdir -p sub/deeper && cd sub/deeper")
        wait_for(d, "now in sub/deeper/ in your workspace"); settled()
        say(d, "run: pwd && echo $HOBKIN_MEMORY")
        wait_for(d, "    " + d + "/work/sub/deeper\n    " + d + "/MEMORY.md"); settled()
        check(f"[{api}] cd carries over; HOBKIN_MEMORY set", True)
        say(d, "run: cd .. && rmdir deeper")
        wait_for(d, "now in sub/ in your workspace"); settled()
        say(d, "run: cd $HOBKIN_WORK && echo back-home"); wait_for(d, "Done. Output was: back-home"); settled()
        if api == "anthropic":   # images arrive inside the tool result
            import base64 as _b64
            open(d + "/work/dot.png", "wb").write(_b64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=="))
            say(d, 'call: view_image {"path": "dot.png"}'); wait_for(d, '"media_type": "image/png"', 10, file="context.jsonl")
            res = last_results(d)["content"][0]["content"]
            check("[image] anthropic: an image block inside the tool result", isinstance(res, list)
                  and res[1]["type"] == "image" and res[1]["source"]["media_type"] == "image/png", str(res)[:200])
            settled()
        # an error inside a 200 response (OpenRouter's 504, Anthropic's overloaded) is retried, not a pause
        say(d, "hiccup please"); wait_for(d, "echo: hiccup please", 20)
        check(f"[{api}] an upstream error in a 200 body is retried", "model busy (5" in open(d + "/out").read()
              and "pausing until you send" not in open(d + "/out").read())
        settled()
        # secrets + live send via CLI
        open(d + "/secrets.env", "w").write("FOO=bar\n")
        r = subprocess.run([sys.executable, HOB, "send", aid, "run: echo FOO=$FOO"], env={**os.environ, "HOBKIN_HOME": h}, capture_output=True, text=True)
        check(f"[{api}] send to running agent", "sent to" in r.stdout, r.stdout + r.stderr)
        wait_for(d, "FOO=bar"); settled()
        # second process on same id refuses
        r = subprocess.run([sys.executable, HOB, aid], env={**os.environ, "HOBKIN_HOME": h}, capture_output=True, text=True, timeout=10)
        check(f"[{api}] lock prevents double start", "already running" in r.stderr, r.stderr)
        # interrupt a long command
        say(d, "run: sleep 30")
        wait_for(d, "$> sleep 30"); say(d, "/interrupt")
        wait_for(d, "interrupted by the operator")
        until(lambda: st_of(d).get("status") == "idle")   # the turn and its wrap-up check done, or the next message races it
        # message while a command runs rides along with the result
        say(d, "run: sleep 2; echo slept")
        wait_for(d, "$> sleep 2"); say(d, "also check the wiki")
        wait_for(d, "Done. Output was: slept")
        last_user = last_results(d)
        check(f"[{api}] a message while a command runs: answered then (front desk), and the worker hears it with the result",
              any("you answered straight away" in b.get("text", "") and "operator: also check the wiki" in b.get("text", "")
                  and "FRONT DESK: still on it" in b.get("text", "") for b in last_user["content"]), last_user)
        # stop, queue while stopped, resume (at a clean boundary: no repair message is owed)
        settled()
        say(d, "/stop"); p.wait(STOP_TIMEOUT)
        check(f"[{api}] /stop exits", p.returncode == 0, p.stderr.read())
        r = subprocess.run([sys.executable, HOB, "send", aid, "hello while you were out"], env={**os.environ, "HOBKIN_HOME": h}, capture_output=True, text=True)
        check(f"[{api}] queued when stopped", "queued" in r.stdout, r.stdout)
        n = len(ctx(d))
        p, _, d = start(h, aid)
        wait_for(d, "echo: hello while you were out")
        check(f"[{api}] resumed with context kept", len(ctx(d)) == n + 2, (n, len(ctx(d))))
        settled()
        r = subprocess.run([sys.executable, HOB, "list"], env={**os.environ, "HOBKIN_HOME": h}, capture_output=True, text=True)
        check(f"[{api}] list shows it", aid in r.stdout and "idle" in r.stdout, r.stdout)
        # chat, piped: sends, prints the reply, exits
        r = subprocess.run([sys.executable, HOB, "chat", aid], input="hi from a pipe\n", env={**os.environ, "HOBKIN_HOME": h},
                           capture_output=True, text=True, timeout=30)
        check(f"[{api}] chat (piped) prints the reply, under the agent's name", f"{aid}> echo: hi from a pipe" in r.stdout
              and "agent>" not in r.stdout and "operator>" not in r.stdout, r.stdout + r.stderr)
        # chat, interactive: in a pseudo-terminal, the plain fallback (hearthside is the full editor)
        import pty
        pid, fd = pty.fork()
        if pid == 0:
            os.environ["HOBKIN_HOME"] = h
            os.environ["HOBKIN_CHAT"] = "plain"
            os.environ["TERM"] = "xterm"
            os.chdir(HERE)                                   # the folder chat tells the agent about
            os.execv(sys.executable, [sys.executable, HOB, "chat", aid])
        buf = b""
        def pump(until, t=20):
            nonlocal_buf = [b""]
            end = time.time() + t
            while time.time() < end:
                r_, _, _ = select.select([fd], [], [], 0.2)
                if r_:
                    try: nonlocal_buf[0] += os.read(fd, 4096)
                    except OSError: break
                if until(nonlocal_buf[0]): break
            return nonlocal_buf[0]
        buf += pump(lambda b: b"chatting with" in b)
        os.write(fd, b"typed in a terminal\r")
        buf += pump(lambda b: b"echo: typed in a terminal" in b)
        os.write(fd, b"\x1b[A\r")                      # up arrow recalls, Enter sends
        again = pump(lambda b: b"echo: typed in a terminal" in b)
        check(f"[{api}] chat (terminal) up arrow resends from history", b"echo: typed in a terminal" in again, again[-300:])
        os.write(fd, b"first line \\\r"); time.sleep(0.5); os.write(fd, b"second line\r")
        two = pump(lambda b: b"echo: first line" in b)
        check(f"[{api}] chat (terminal) a line ending in \\ carries on: one message of two lines",
              "(2 lines, sent as one message)" in open(d + "/out").read(), two[-300:])
        os.write(fd, b"dropped-by-ctrl-c"); time.sleep(0.3); os.write(fd, b"\x03"); time.sleep(0.5)
        os.write(fd, b"after ctrl-c\r")
        cc = pump(lambda b: b"echo: after ctrl-c" in b)
        check(f"[{api}] chat (terminal) Ctrl-C drops the typed line and stays, no KeyboardInterrupt",
              b"echo: after ctrl-c" in cc and b"^C" in cc and b"KeyboardInterrupt" not in cc
              and "echo: dropped-by-ctrl-c" not in open(d + "/out").read(), cc[-400:])
        stops = open(d + "/out").read().count("command /stop")      # an earlier test stopped it once
        say(d, "a paste with\n/stop\nin the middle")
        wait_for(d, "echo: a paste with")
        check(f"[{api}] a command inside pasted lines is text, not a command",
              open(d + "/out").read().count("command /stop") == stops and is_running_(d), open(d + "/out").read()[-300:])
        os.write(fd, b"/help\r")
        hp = pump(lambda b: b"keys: Enter sends" in b, 5)
        check(f"[{api}] chat (terminal) /help lists the commands, answered there, not sent",
              b"/model [N | NAME" in hp and "/help" not in open(d + "/out").read(), hp[-300:])
        os.write(fd, b"/copy\r")
        cp = pump(lambda b: b"copy" in b and b")" in b.split(b"/copy")[-1], 5)
        check(f"[{api}] chat (terminal) /copy is answered there, not sent", b"no code blocks to copy yet" in cp
              and "/copy" not in open(d + "/out").read(), cp[-300:])
        os.write(fd, b"\x04")   # Ctrl-D leaves
        _, status = os.waitpid(pid, 0)
        check(f"[{api}] chat (terminal) round trip and Ctrl-D", b"echo: typed in a terminal" in buf and status == 0, buf[-400:])
        check(f"[{api}] chat (terminal) tells the agent the folder it was opened in", "from " + HERE + " (their terminal's folder"
              in open(d + "/context.jsonl").read(), open(d + "/context.jsonl").read()[-600:])
        check(f"[{api}] chat history saved",     # libedit (macOS, some builds) writes spaces as \040
              "typed in a terminal" in open(d + "/.chat_history").read().replace("\\040", " "))
        p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
        # crash repair: context ending in an unanswered tool call
        c = ctx(d); assert c[-1]["role"] == "assistant"; c[-1] = {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_crash", "name": "bash", "input": {"command": "echo never"}}]}
        open(d + "/context.jsonl", "w").write("\n".join(json.dumps(m) for m in c) + "\n")
        p, _, d = start(h, aid)
        wait_for(d, "Done. Output was: Not run: hobkin restarted")
        check(f"[{api}] crash repaired and continued", True)
        p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
        check(f"[{api}] no invalid requests", "INVALID" not in open(LOG).read())



@section("compaction")
def sec_compaction():
    # compaction on a tiny context; context size learned from error when the API doesn't list it
    for api, port, listctx in (("anthropic", 48703, "list"), ("openai", 48704, "nolist")):
        mock(port, 12000, listctx)
        base = f"http://127.0.0.1:{port}" + ("/v1" if api == "openai" else "")
        h = home(api + "-small", {"api": api, "base_url": base, "model": "fake", "key_env": "TESTKEY", "max_output_tokens": 200})
        p, aid, d = start(h)
        def said_anywhere(needle):                           # compaction can archive the log just after it's said
            logs = [d + "/out"] + [f"{d}/archive/{n}" for n in (os.listdir(d + "/archive") if os.path.isdir(d + "/archive") else [])
                                   if n.startswith("out-")]
            return any(needle in read_or_empty(f) for f in logs)
        for i in range(20):                                  # until the window has overflowed and been compacted
            say(d, f"run: seq 1 {1000 + i}")
            end = time.time() + 20
            while time.time() < end and not said_anywhere(f"{1000 + i}"): time.sleep(0.05)
            assert said_anywhere(f"{1000 + i}"), "timeout waiting for " + str(1000 + i) + ":\n" + open(d + "/out").read()[-1500:]
            time.sleep(0.3)
            if "compacted; note" in open(d + "/out").read() and i >= 3:
                break
        last_n = 1000 + i
        out = open(d + "/out").read()
        st = json.load(open(d + "/state.json"))
        check(f"[{api}] compacted", "compacted; note" in out and os.listdir(d + "/archive"), out[-800:])
        arch = [n for n in os.listdir(d + "/archive") if n.startswith("context-")]
        check(f"[{api}] the archive holds the conversation, not the system prompt", arch and all(
            json.loads(l)["role"] != "system" for n in arch for l in read_or_empty(f"{d}/archive/{n}").splitlines()), arch)
        check(f"[{api}] out starts afresh at compaction, the old log archived", "up:" not in out
              and any(n.startswith("out-") and "up:" in read_or_empty(f"{d}/archive/{n}") for n in os.listdir(d + "/archive")), out[:300])
        check(f"[{api}] context size known ({st.get('context_source')})", st.get("context_tokens") == 12000, st)
        check(f"[{api}] handoff note points at the archive", "Your whole earlier conversation is saved in" in open(d + "/context.jsonl").read())
        def survived():                    # (a request that came in mid-compaction waits its turn: give it one)
            logs = [d + "/out"] + [f"{d}/archive/{n}" for n in os.listdir(d + "/archive") if n.startswith("out-")]
            return f"seq 1 {last_n}" in open(d + "/context.jsonl").read() or any(
                str(last_n) in seg for f in logs for seg in read_or_empty(f).split("compacted; note")[1:])
        for _ in polls(10, 0.05):
            if survived(): break
            time.sleep(0.05)
        check(f"[{api}] request survives compaction (in the context, or answered after a compaction, in any log: a later "
              "compaction can archive the answer)", survived())
        for _ in polls(20, 0.05):                                   # let the last turn finish first
            if json.load(open(d + "/state.json")).get("status") == "idle": break
            time.sleep(0.05)
        say(d, "still there?")
        # answered in the chat: by the agent, or (when it's still mid-turn, as on a loaded CI runner) by the front desk
        answered = lambda t: "agent> echo:" in t or "agent> FRONT DESK: still on it, re: still there?" in t
        for _ in polls(60, 0.05):                   # (an idle compaction right after may archive the message and the answer)
            logs = "".join(read_or_empty(f"{d}/archive/{n}") for n in sorted(os.listdir(d + "/archive")) if n.startswith("out-"))
            tail = (logs + open(d + "/out").read()).split("operator> still there?")
            seen = "".join(read_or_empty(f"{d}/archive/{n}") for n in os.listdir(d + "/archive") if n.startswith("context-")) + open(d + "/context.jsonl").read()
            if len(tail) > 1 and answered(tail[-1]) and "still there?" in seen: break
            time.sleep(0.05)
        tail = tail[-1] if len(tail) > 1 else ""
        seen = "".join(read_or_empty(f"{d}/archive/{n}") for n in os.listdir(d + "/archive") if n.startswith("context-")) + open(d + "/context.jsonl").read()
        check(f"[{api}] answers after compaction, with the message in its context", answered(tail) and "still there?" in seen,
              {"answer": answered(tail), "question": "still there?" in seen, "tail": tail[-3000:], "context": seen[-1500:],
               "state": {k: v for k, v in json.load(open(d + "/state.json")).items() if k in ("status", "compactions", "context_tokens")}})
        p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("front-desk")
def sec_front_desk():
    # the front desk: a message while a command runs is answered then, the command keeps going, the worker hears it
    h = home("frontdesk", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None})
    p, aid, d = start(h)
    say(d, "run: sleep 4; echo slow-done")
    wait_for(d, "$> sleep 4"); time.sleep(1)
    say(d, "how's it going?")
    wait_for(d, "FRONT DESK: still on it, re: how's it going?", 10)
    wait_for(d, "Done. Output was: slow-done", 15)
    out = open(d + "/out").read()
    check("[front desk] answered while the command ran, before it finished", out.index("FRONT DESK") < out.index("\n    slow-done"), out[-600:])
    worker_sees = json.dumps(last_results(d))
    check("[front desk] the worker gets the exchange with its command's result", "you answered straight away" in worker_sees
          and "FRONT DESK: still on it" in worker_sees, worker_sees[-400:])
    reqs = [json.loads(l)["body"] for l in open(LOG) if '"path": "/v1/messages"' in l]
    reqs = [r for r in reqs if "/frontdesk/" in json.dumps(r.get("system"))]          # this agent's requests
    fd = [i for i, r in enumerate(reqs) if "while that is still running" in json.dumps(r["messages"][-1:])]
    same = fd and len(reqs) > fd[-1] + 1 and reqs[fd[-1]]["messages"][:-1] == reqs[fd[-1] + 1]["messages"][:len(reqs[fd[-1]]["messages"]) - 1]
    check("[front desk] its request is the worker's conversation plus the message (a local KV cache is reused)", same,
          [len(r["messages"]) for r in reqs[-3:]])
    # told the command is the wrong thing, the front desk stops it at once ([INTERRUPT], not shown) and the worker hears why
    t0 = time.time()
    say(d, "run: sleep 30; echo never-printed")
    wait_for(d, "$> sleep 30"); time.sleep(1)
    say(d, "STOP-IT, that's the wrong folder")
    wait_for(d, "front desk stopped the running command", 15)
    wait_for(d, "interrupted", 15)
    out = open(d + "/out").read()
    check("[front desk] asked to stop, it stops the running command at once ([INTERRUPT] hidden), and says so",
          time.time() - t0 < 20 and "Stopping it now." in out and "[INTERRUPT]" not in out.split("STOP-IT")[-1]
          and "\n    never-printed" not in out, out[-600:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("context-budget")
def sec_context_budget():
    # context: a budget below the model's window; compaction at good moments; the goal carried over
    h = home("ctxbudget", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY",
                           "max_output_tokens": 200}, {"idle_prompt": None, "context_budget": 24000, "compact_early": 0.5})
    p, aid, d = start(h)
    base = json.load(open(d + "/state.json"))
    say(d, 'call: goal {"goal": "count them", "what_would": "z", "steps": ["count", "report"]}')
    wait_for(d, "Goal set")
    for _ in polls(5, 0.02):
        if json.load(open(d + "/state.json")).get("status") == "idle": break
        time.sleep(0.02)
    say(d, 'multi-call: [["bash", {"command": "seq 1 9000"}], ["goal", {"done": [1]}]]')
    wait_for(d, "compacted; note", 20)
    why = "".join(read_or_empty(f"{d}/archive/{n}") for n in os.listdir(d + "/archive") if n.startswith("out-"))
    first = ctx(d)[1]["content"][0]["text"]
    check("[context] the window is capped by context_budget (the model says 100000)", base.get("context_tokens") == 100000)
    check("[context] a ticked goal step past half the budget: compacted there, not mid-step",
          "compacting context (a goal step is done" in why, why[-400:])
    check("[context] the goal goes over word for word", "Your goal, as it is now" in first and "- [x] 1. count" in first
          and "- [ ] 2. report" in first, first[:600])
    check("[goal] no file is written for it", not any(f.upper() == "CHECKLIST.MD" for _, _, fs in os.walk(d) for f in fs))
    check("[context] mid-task, the last two command results come over (what it was just looking at)",
          "[Result of the command before it]" in first and "9000" in first and "[Result of your last command]" in first,
          first[-1500:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("context-default")
def sec_context_default():
    # The default compact_early is 0.75: the same work, past half but under three quarters, isn't compacted on a tick
    h = home("ctxdefault", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY",
                            "max_output_tokens": 200}, {"idle_prompt": None, "context_budget": 24000})
    p, aid, d = start(h)
    say(d, 'call: goal {"goal": "count them", "what_would": "z", "steps": ["count", "report"]}')
    wait_for(d, "Goal set")
    for _ in polls(5, 0.02):
        if json.load(open(d + "/state.json")).get("status") == "idle": break
        time.sleep(0.02)
    say(d, 'multi-call: [["bash", {"command": "seq 1 9000"}], ["goal", {"done": [1]}]]')
    for _ in polls(10, 0.02):
        if "Ticked" in open(d + "/context.jsonl").read() and json.load(open(d + "/state.json")).get("status") == "idle": break
        time.sleep(0.02)
    time.sleep(1)
    st = json.load(open(d + "/state.json"))
    share = (st.get("last_input_tokens") or 0) / 24000
    check("[context] by default, past half but under 0.75: a ticked step doesn't compact",
          "compacting" not in open(d + "/out").read() and not os.path.isdir(d + "/archive"), (share, open(d + "/out").read()[-400:]))
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("context-idle")
def sec_context_idle():
    # Between tasks: past half, it compacts while idle, and doesn't wake itself up for it
    h = home("ctxidle", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY",
                         "max_output_tokens": 200}, {"idle_prompt": None, "context_budget": 24000, "compact_early": 0.5,
                                                     "output_limit": 50000})
    p, aid, d = start(h)
    say(d, "run: seq 1 7000")              # past half the budget, but not nearly full (that compacts mid-task)
    wait_for(d, "compacted; note", 20)
    why = "".join(read_or_empty(f"{d}/archive/{n}") for n in os.listdir(d + "/archive") if n.startswith("out-"))
    for _ in polls(5, 0.02):
        if json.load(open(d + "/state.json")).get("status") == "idle": break
        time.sleep(0.02)
    time.sleep(1)
    msgs = ctx(d)[1:]
    check("[context] between tasks it compacts while idle, without waking itself", len(msgs) == 1
          and "compacting context (a task is done" in why
          and "nothing in progress" in msgs[0]["content"][0]["text"], [m["role"] for m in msgs])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("skills")
def sec_skills():
    # skills: shared, overridden per agent, extra dirs from config; listed (not inlined) in the prompt
    extra = os.path.join(BASE, "extra-skills")
    h = home("skills", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"skill_dirs": [extra]})
    def skill(root, folder, header, body="SECRET-BODY-TEXT"):
        os.makedirs(os.path.join(root, folder), exist_ok=True)
        open(os.path.join(root, folder, "SKILL.md"), "w").write(f"---\n{header}\n---\n\n{body}\n")
    skill(h + "/_shared/skills", "greet", "name: greet\ndescription: Say hello properly.")
    skill(h + "/_shared/skills", "deploy", "name: deploy\ndescription: >\n  Ship a release:\n  build, tag and push.")
    skill(extra, "greet", "name: greet\ndescription: lower priority, should lose")
    skill(extra, "notes", 'name: "notes"\ndescription: "Keep tidy notes."')
    skill(h + "/_shared/skills", "nofront", "", body="no front matter here")
    p, aid, d = start(h)
    skill(d + "/skills", "greet", "name: greet\ndescription: The agent's own greeting rules.")
    say(d, "run: cat " + d + "/skills/greet/SKILL.md")
    wait_for(d, "Done. Output was")
    system = ctx(d)[0]["content"]
    check("[skills] listed with descriptions", "**deploy**: Ship a release: build, tag and push." in system
          and "**notes**: Keep tidy notes." in system, system[-900:])
    check("[skills] agent's own skill wins, then shared over extra", "The agent's own greeting rules." in system
          and "lower priority" not in system, system[-900:])
    check("[skills] bodies aren't inlined", "SECRET-BODY-TEXT" not in system)
    check("[skills] folder name used when there's no front matter", "**nofront**: (no description)" in system, system[-900:])
    check("[skills] the agent can read one", "SECRET-BODY-TEXT" in open(d + "/out").read())
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("shell")
def sec_shell():
    # shell state carries over; secrets never saved; reset; login profile on a fresh shell
    fake_home = os.path.join(BASE, "fakehome"); os.makedirs(fake_home)
    open(os.path.join(fake_home, ".profile"), "w").write("export LOGIN_MARK=from-profile\n")
    h = home("shell", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"})
    os.environ["HOME"], real_home = fake_home, os.environ["HOME"]
    try:
        p, aid, d = start(h)
    finally:
        os.environ["HOME"] = real_home
    open(d + "/secrets.env", "w").write("SECRET_TOKEN=hunter2\n")
    def run(cmd, marker):
        say(d, "run: " + cmd); wait_for(d, "Done. Output was: " + marker)
    run("echo login=$LOGIN_MARK", "login=from-profile")
    run("export A=1; B='two words'; arr=(x y); greet() { echo hi $1; }; alias ll='echo listed'; mkdir -p v/bin; "
        "printf '#!/bin/sh\\necho venv-python\\n' > v/bin/py; chmod +x v/bin/py; export PATH=$PWD/v/bin:$PATH; cd v",
        "[exit code 0; now in v/")
    say(d, "run: echo A=$A B=$B arr=${arr[1]}; greet bob; ll; py; echo token=$SECRET_TOKEN")
    wait_for(d, "    A=1 B=two words arr=y\n    hi bob\n    listed\n    venv-python\n    token=hunter2\n")
    saved = open(d + "/shell.sh").read()
    check("[shell] state carries over (vars, arrays, functions, aliases, PATH, folder)", True)
    check("[shell] secrets and HOBKIN_* never saved in shell.sh", "hunter2" not in saved and "HOBKIN_WORK" not in saved and "SECRET_TOKEN" not in saved, saved[:300])
    run("exit 3", "[exit code 3")
    run("echo still A=$A", "still A=1")
    say(d, 'call: bash {"command": "echo fresh A=$A login=$LOGIN_MARK; pwd", "reset": true}')
    wait_for(d, "Done. Output was: fresh A= login=")
    after = open(d + "/out").read().split("(fresh shell)")[-1]
    check("[shell] reset starts fresh in the workspace", "=> (exit code 0; now in your workspace)\n    fresh A= login=from-profile" in after, after[:400])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("files")
def sec_files():
    # file tools: exact text in and out, helpful edit errors, paging; the skill tool
    h = home("files", {"api": "openai", "base_url": "http://127.0.0.1:48702/v1", "model": "fake", "key_env": "TESTKEY"})
    os.makedirs(h + "/_shared/skills/release/scripts")
    open(h + "/_shared/skills/release/SKILL.md", "w").write("---\nname: release\ndescription: Ship it.\n---\n\nRun scripts/go.sh\n")
    open(h + "/_shared/skills/release/scripts/go.sh", "w").write("echo go\n")
    p, aid, d = start(h)
    tricky = 'say "hi" & echo $HOME \\n `x` \'q\'\n\ttab\nline3\nline4\nline3\n'
    def call(tool, args, marker):
        say(d, f"call: {tool} " + json.dumps(args)); wait_for(d, marker, file="context.jsonl")
    call("write_file", {"path": "t/a.txt", "content": tricky}, "Created ")
    check("[files] write_file keeps text exactly", open(d + "/work/t/a.txt").read() == tricky)
    call("read_file", {"path": "t/a.txt", "offset": 2, "limit": 2}, "showing lines 2-3 of 5")
    check("[files] read_file says how much is unread", "2 more lines unread (offset=4)" in json.dumps(last_results(d)))
    call("write_file", {"path": "t/REVIEW.md", "content": "A robust, comprehensive, production-ready framework."}, "reads like a committee wrote it")
    call("write_file", {"path": "t/plain.md", "content": "Ha! The parser eats its own tail at line 40. Fixed."}, "plain.md (1 lines)")
    check("[voice] plain writing gets no committee nudge", "committee" not in json.dumps(last_results(d)))
    call("edit_file", {"path": "t/a.txt", "old_text": "line3", "new_text": "L3"}, "appears 2 times (lines 3, 5)")
    call("edit_file", {"path": "t/a.txt", "old_text": "    3| line3\n    4| line4", "new_text": "LINE3\nline4"}, "line numbers from read_file removed")
    check("[files] edit with pasted line numbers still works", open(d + "/work/t/a.txt").read().endswith("LINE3\nline4\nline3\n"))
    call("edit_file", {"path": "t/a.txt", "old_text": "lime4", "new_text": "x"}, "The closest text in the file is lines 4-4")
    call("edit_file", {"path": "$HOBKIN_MEMORY", "old_text": "nothing", "new_text": "x"}, "The file is empty")
    call("write_file", {"path": "$HOBKIN_MEMORY", "content": "Current task: test\n"}, "Replaced ")
    check("[files] $HOBKIN_MEMORY path works", open(d + "/MEMORY.md").read() == "Current task: test\n")
    # write_file won't overwrite a file it hasn't read, or one that changed since it read it (someone else's work)
    open(d + "/work/t/theirs.txt", "w").write("someone else's lines\n")
    call("write_file", {"path": "t/theirs.txt", "content": "mine\n"}, "you haven't read it")
    call("read_file", {"path": "t/theirs.txt"}, "someone else's lines")
    open(d + "/work/t/theirs.txt", "a").write("and one more, just now\n")
    call("write_file", {"path": "t/theirs.txt", "content": "mine\n"}, "has changed since you last read it")
    check("[files] write_file won't overwrite a file unread, or changed since it was read",
          open(d + "/work/t/theirs.txt").read() == "someone else's lines\nand one more, just now\n")
    call("read_file", {"path": "t/theirs.txt"}, "and one more, just now")
    call("write_file", {"path": "t/theirs.txt", "content": "mine\n"}, "theirs.txt (1 lines)")
    check("[files] ...and does once it has read the file as it is", open(d + "/work/t/theirs.txt").read() == "mine\n")
    # images: an image result reaches an OpenAI-style API as a user message after the tool result
    import base64 as _b64
    png = _b64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==")
    open(d + "/work/t/dot.png", "wb").write(png)
    before = open(LOG).read().count('"image_url"')
    call("view_image", {"path": "t/dot.png"}, "Done. Output was: ")
    for _ in polls(5, 0.02):
        if open(LOG).read().count('"image_url"') > before: break
        time.sleep(0.02)
    check("[image] openai-style: sent as image_url after the tool result", open(LOG).read().count('"image_url"') > before)
    open(d + "/work/t/big.png", "wb").write(png + b"0" * (6 * 1024 * 1024))
    call("view_image", {"path": "t/big.png"}, "images must be under 5 MB")
    call("view_image", {"path": "t/a.txt"}, "isn't a PNG, JPEG, GIF or WebP")
    call("write_file", {"path": "$HOBKIN_BLOOPERS", "content": "- Tripped over my own heredoc. Lesson: use write_file!\n"}, "BLOOPERS.md (1 lines)")
    say(d, "hi"); wait_for(d, "echo: hi")
    check("[bloopers] the reel is in the prompt", "Tripped over my own heredoc" in ctx(d)[0]["content"])
    call("skill", {"name": "Release"}, "Skill: release")
    last = last_results(d)["content"][0]["content"]
    check("[skill] tool gives folder, files and instructions", d.split("/files/")[0] + "/files/_shared/skills/release" in last
          and "scripts/go.sh" in last and "Run scripts/go.sh" in last, last)
    call("skill", {"name": "nope"}, "No skill named 'nope'. Skills: ")
    check("[skill] an unknown skill names the ones there are (with lorewell, the history skill too)",
          re.search(r"No skill named 'nope'\. Skills: (history, )?release", open(d + "/context.jsonl").read()) is not None)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("rpm")
def sec_rpm():
    # requests_per_minute: shared across agents on the same API/model/key
    h = home("rpm", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY",
                     "requests_per_minute": 3})
    p1, a1, d1 = start(h); p2, a2, d2 = start(h)
    say(d1, "one"); wait_for(d1, "echo: one")
    say(d2, "two"); wait_for(d2, "echo: two")
    say(d1, "three"); wait_for(d1, "echo: three")
    say(d2, "four"); wait_for(d2, "waiting for a request slot (3/min)", 10)
    time.sleep(1)
    check("[rpm] 4th request across two agents waits", "echo: four" not in open(d2 + "/out").read())
    rate_files = [f for f in os.listdir(h + "/_shared") if f.startswith(".requests-")
                  and not f.endswith((".usage", ".lock", ".json", ".blocked"))]     # (its companions: usage, limits)
    check("[rpm] one shared request log, no key in it", len(rate_files) == 1 and "test-key" not in rate_files[0]
          and len(open(h + "/_shared/" + rate_files[0]).read().split()) == 3, rate_files)
    say(d2, "/stop"); p2.wait(STOP_TIMEOUT)
    check("[rpm] /stop works while waiting", p2.returncode == 0)
    p1.send_signal(signal.SIGTERM); p1.wait(STOP_TIMEOUT)


@section("keys")
def sec_keys():
    # a model that expects a key but has none: stop with a clear message, no request sent
    h = home("nokey", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake",
                       "key_env": "NO_SUCH_KEY_VAR", "key_file": "~/no-such-key-file"})
    before = len(open(LOG).read())
    r = subprocess.run([sys.executable, HOB, "nokey1"], env={**os.environ, "HOBKIN_HOME": h}, capture_output=True, text=True, timeout=20)
    check("[keys] missing key stops with a clear message", r.returncode != 0 and "no API key for model m (fake via" in r.stderr
          and "NO_SUCH_KEY_VAR" in r.stderr and "~/no-such-key-file" in r.stderr, r.stderr)
    check("[keys] no request was sent", len(open(LOG).read()) == before)


@section("config")
def sec_config():
    # config: models come only from the files; "model" must name one of them
    h = home("cfg", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"})
    cfg = json.load(open(h + "/_shared/config.json")); cfg["model"] = "claude"          # the deleted default
    json.dump(cfg, open(h + "/_shared/config.json", "w"))
    r = subprocess.run([sys.executable, HOB, "cfg1"], env={**os.environ, "HOBKIN_HOME": h, "TESTKEY": "test-key"},
                       capture_output=True, text=True, timeout=20)
    check("[config] a model deleted from config.json isn't brought back by the defaults",
          r.returncode != 0 and "\"model\" is 'claude', which isn't one of the models defined in" in r.stderr and ": m." in r.stderr, r.stderr)
    del cfg["model"]; json.dump(cfg, open(h + "/_shared/config.json", "w"))
    p, aid, d = start(h, "cfg2")
    check("[config] the only model is used when \"model\" isn't set", "up: m (fake via" in open(d + "/out").read())
    os.makedirs(d, exist_ok=True)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    json.dump({"models": {"m": {"requests_per_minute": 99}, "extra": {"api": "openai", "base_url": "http://x/v1", "model": "y"}}},
              open(d + "/config.json", "w"))
    r = subprocess.run([sys.executable, HOB, "cfg2"], env={**os.environ, "HOBKIN_HOME": h, "TESTKEY": "test-key"},
                       capture_output=True, text=True, timeout=20)
    check("[config] two models and no \"model\": asks you to pick", r.returncode != 0 and "\"model\" isn't set" in r.stderr
          and "m, extra" in r.stderr, r.stderr)


@section("reminders")
def sec_reminders():
    # reminders: fire while idle, validation, list/cancel, prompt section, late + repeating after a restart
    h = home("remind", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"})
    p, aid, d = start(h)
    def tool(name, args, marker):
        say(d, f"call: {name} " + json.dumps(args)); wait_for(d, marker, file="context.jsonl")
    tool("remind", {"message": "check the build log", "in": "2s"}, "Reminder #1 set for")
    wait_for(d, "reminder> [Reminder #1", 20)
    wait_for(d, "agent> echo: [Reminder #1", 10)
    check("[remind] fires on its own while idle", json.load(open(d + "/reminders.json"))["items"] == [])
    # due in the middle of a command: not an interruption; it arrives with that command's result
    tool("remind", {"message": "mid-task nudge", "in": "11s"}, "Reminder #2 set for")
    say(d, "run: sleep 15; echo finished-sleeping"); wait_for(d, "reminder> [Reminder #2", 25)
    wait_for(d, "agent> Done. Output was: finished-sleeping")
    last_user = last_results(d)["content"]
    check("[remind] due mid-command: command not interrupted, reminder rides with its result",
          last_user[0]["type"] == "tool_result" and "finished-sleeping" in last_user[0]["content"]
          and any("[Reminder #2" in b.get("text", "") and "mid-task nudge" in b.get("text", "") for b in last_user[1:]), last_user)
    tool("remind", {"message": "doorbell", "every": "1s"}, "Otherwise, enjoy the doorbell!")
    tool("reminders", {"cancel": 3}, "Cancelled reminder #3")
    tool("remind", {"message": "x", "at": "2000-01-01 10:00"}, "in the past: it's now")
    tool("remind", {"message": "x", "in": "soon"}, "can't read 'soon' as a length of time")
    tool("remind", {"message": "later", "in": "2h"}, "Reminder #4 set for")
    tool("remind", {"message": "daily standup notes", "at": "tomorrow 09:00", "every": "1d"}, "Reminder #5 set for")
    tool("reminders", {}, "Your reminders:")
    check("[remind] listed in the system prompt", "# Your reminders" in ctx(d)[0]["content"] and "daily standup notes" in ctx(d)[0]["content"])
    tool("reminders", {"cancel": 4}, "Cancelled reminder #4")
    say(d, "/reminders"); wait_for(d, "#5: ")
    say(d, "/stop"); p.wait(STOP_TIMEOUT)
    data = json.load(open(d + "/reminders.json"))
    check("[remind] cancel removed it", [r["id"] for r in data["items"]] == [5], data)
    three_days_ago = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 3 * 86400 - 600))
    data["items"][0]["due"] = three_days_ago
    json.dump(data, open(d + "/reminders.json", "w"))
    p, _, d = start(h, aid)
    wait_for(d, "late (hobkin wasn't running then); 3 earlier times were missed; repeats, next", 15)
    nxt = json.load(open(d + "/reminders.json"))["items"][0]["due"]
    check("[remind] late repeating reminder delivered once, rescheduled ahead", nxt > time.strftime("%Y-%m-%d %H:%M:%S"), nxt)
    open(d + "/reminders.json", "w").write("{broken")
    say(d, "hello"); wait_for(d, "echo: hello"); say(d, "again"); wait_for(d, "echo: again")
    check("[remind] a broken reminders.json is reported once", open(d + "/out").read().count("isn't valid JSON") == 1)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("operator")
def sec_operator():
    # operator: names the sender of direct messages; automatic ones are marked as such
    h = home("who", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"operator": "frank", "idle_prompt": "Check for new work.", "idle_seconds": 1})
    p, aid, d = start(h)
    wait_for(d, "echo: Check for new work.", 10)
    say(d, "hello there"); wait_for(d, "echo: hello there")
    users = [m for m in ctx(d) if m["role"] == "user"]
    texts = [b.get("text", "") for m in users for b in m["content"]]
    check("[who] direct messages say who sent them", any(re.match(r"\[message from frank, \w+ [\d-]+ [\d:]+: they're talking with you now\. Answer them in your reply\]\nhello there\n\[hobkin: a task or an idea\?", t) for t in texts), texts)
    check("[who] idle prompt is marked automatic", any(re.match(r"\[from hobkin: idle prompt, \w+ [\d-]+ [\d:]+\]\nCheck for new work\.$", t) for t in texts), texts)
    for _ in range(3):                                   # past the 1s idle setting: they'd fire by now if not paused
        time.sleep(1)
    after_hello = open(d + "/out").read().split("frank> hello there")[-1]
    check("[chat] idle prompts wait while someone's talking with it", "idle prompt" not in after_hello, after_hello[-400:])
    say(d, "silent-run: echo shh"); wait_for(d, "Done. Output was: shh")
    check("[chat] acting on a direct message without a word gets one reminder that they're waiting",
          "frank is waiting for an answer" in json.dumps(last_results(d)), last_results(d))
    check("[who] system prompt names the operator", "Messages that arrive here directly are from frank" in ctx(d)[0]["content"])
    check("[memory] the prompt says memory is a sketch to check", "A sketch of where you were, not the truth" in ctx(d)[0]["content"]
          and "Memory is a sketch" in ctx(d)[0]["content"])
    check("[who] out log uses the name", "frank> hello there" in open(d + "/out").read())
    say(d, 'run: echo "Hi frank, working on the tickets now!"'); wait_for(d, "Done. Output was: Hi frank")
    say(d, "run: echo done-marker"); wait_for(d, "Done. Output was: done-marker")
    results = [b["content"] for m in ctx(d) if m["role"] == "user" for b in m["content"] if b.get("type") == "tool_result"]
    check("[who] talking through echo gets nudged; script echos don't",
          "just say that in your reply" in results[-2] and "just say that in your reply" not in results[-1], results[-2:])
    r = subprocess.run([sys.executable, HOB, "chat", aid], input="via chat\n", env={**os.environ, "HOBKIN_HOME": h},
                       capture_output=True, text=True, timeout=30)
    check("[who] chat doesn't echo your own (named) messages", "echo: via chat" in r.stdout and "frank> via chat" not in r.stdout, r.stdout)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("thinking")
def sec_thinking():
    # thinking, effort and extra_body reach the request, in each API's own shape
    for api, port, path_ in (("anthropic", 48701, "/v1/messages"), ("openai", 48702, "/chat/completions")):
        base = f"http://127.0.0.1:{port}" + ("/v1" if api == "openai" else "")
        h = home("think-" + api, {"api": api, "base_url": base, "model": "fake", "key_env": "TESTKEY",
                                   "thinking": "adaptive", "effort": "high", "extra_body": {"metadata": {"user_id": "t"}}})
        p, aid, d = start(h)
        say(d, "think about it"); wait_for(d, "echo: think about it")
        sent = [json.loads(l) for l in open(LOG) if path_ in l and "think about it" in l][-1]["body"]
        want = ({"thinking": {"type": "adaptive"}, "output_config": {"effort": "high"}} if api == "anthropic"
                else {"reasoning_effort": "high"})
        check(f"[{api}] thinking/effort/extra_body in the request", all(sent.get(k) == v for k, v in want.items())
              and sent.get("metadata") == {"user_id": "t"}, {k: sent.get(k) for k in ("thinking", "output_config", "reasoning_effort", "metadata")})
        p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("config-warnings")
def sec_config_warnings():
    # config: typos and wrong types are warned about, and the agent still starts
    h = home("warn", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY",
                      "requests_per_minut": 5}, {"idel_seconds": 3, "compact_at": "0.8"})
    p, aid, d = start(h)
    out = open(d + "/out").read()
    check("[config] unknown keys and wrong types warned, with suggestions",
          "unknown setting 'idel_seconds' (did you mean 'idle_seconds'?)" in out
          and "unknown setting 'models.m.requests_per_minut' (did you mean 'models.m.requests_per_minute'?)" in out
          and "setting 'compact_at' should be int or float, not \"0.8\"" in out, out[:900])
    # committee-speak in a reply gets one voice nudge
    say(d, "robust comprehensive seamless synergy leverage")
    for _ in polls(10, 0.05):
        if any(b.get("text", "").startswith("[hobkin: that reads like a committee") for m in ctx(d) for b in m["content"] if m["role"] == "user"): break
        time.sleep(0.05)
    nudges = sum(b.get("text", "").startswith("[hobkin: that reads like a committee") for m in ctx(d) for b in m["content"] if m["role"] == "user")
    check("[voice] a committee-speak reply gets one nudge", nudges == 1, nudges)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("rate-limits")
def sec_rate_limits():
    # provider rate limits (429): wait exactly as long as the API says, guess well when it doesn't,
    # and share the cooldown so other agents on the same key don't poke it
    import urllib.request as _ur
    served = lambda: json.load(_ur.urlopen("http://127.0.0.1:48701/stats"))["rate_429s"]
    h = home("limits", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"})
    p1, a1, d1 = start(h); p2, a2, d2 = start(h)
    for mode, hint in (("header", "retry-after"), ("epoch", "x-ratelimit-reset"), ("body", "x-ratelimit-reset")):
        before, t0 = served(), time.time()
        say(d1, f"ratelimit:4:{mode} please"); wait_for(d1, f"echo: ratelimit:4:{mode} please", 30)
        took, out = time.time() - t0, open(d1 + "/out").read()
        check(f"[429] reset given as {mode}: one blocked call, then waits it out",
              served() - before == 1 and 3.5 <= took < 9 and f"the API said when ({hint})" in out, (served() - before, round(took, 1)))
    before, t0 = served(), time.time()
    say(d1, "ratelimit:4:none please"); wait_for(d1, "echo: ratelimit:4:none please", 40)
    check("[429] no reset given: guesses 15s, one blocked call", served() - before == 1 and time.time() - t0 >= 14
          and re.search(r"(no reset time given, so guessing|its limits have lasted about \w+): waiting 15s", open(d1 + "/out").read()),
          (served() - before, round(time.time() - t0, 1)))
    before = served()
    marker = "rate limited by the API; the API said when (retry-after)"
    seen = open(d1 + "/out").read().count(marker)
    say(d1, "ratelimit:6:header shared")
    for _ in polls(10, 0.02):                                   # a new occurrence, not one from earlier
        if open(d1 + "/out").read().count(marker) > seen: break
        time.sleep(0.02)
    say(d2, "hello from the second agent")
    wait_for(d2, "another agent on this key hit it", 10)
    for _ in polls(2, 0.02):                                    # the log line comes a moment before state.json
        if json.load(open(d2 + "/state.json")).get("status") == "waiting (rate limited)": break
        time.sleep(0.02)
    check("[429] the cooldown is shared: the other agent waits without calling", served() - before == 1
          and json.load(open(d2 + "/state.json"))["status"] == "waiting (rate limited)", served() - before)
    wait_for(d1, "echo: ratelimit:6:header shared", 20); wait_for(d2, "echo: hello from the second agent", 20)
    check("[429] both carry on afterwards, still one blocked call", served() - before == 1, served() - before)
    for p_ in (p1, p2): p_.send_signal(signal.SIGTERM); p_.wait(STOP_TIMEOUT)



@section("jobs")
def sec_jobs():
    # background jobs: report back when they finish, even across a restart
    h = home("jobs", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"})
    p, aid, d = start(h)
    say(d, 'call: bash {"command": "sleep 2; echo job-done-marker", "background": true}')
    wait_for(d, "Started background job #1", file="context.jsonl")
    wait_for(d, "Background job #1 finished: exit 0", 15)
    wait_for(d, "job-done-marker", 5, file="context.jsonl")
    check("[jobs] a background job reports back when it finishes", True)
    say(d, 'call: bash {"command": "sleep 3; echo after-restart", "background": true}')
    wait_for(d, "Started background job #2", file="context.jsonl")
    say(d, "/stop"); p.wait(STOP_TIMEOUT); time.sleep(4)
    p, _, d = start(h, aid)
    wait_for(d, "Background job #2 finished: exit 0", 15)
    check("[jobs] a job that finished while hobkin was stopped is reported after restart", "after-restart" in open(d + "/context.jsonl").read())
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("quiet-nudges")
def sec_quiet_nudges():
    # nudges stay quiet while the agent has its own wake-up set (a reminder or a job)
    h = home("quiet", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": "nag me", "idle_seconds": 1})
    os.makedirs(h + "/quiet1")
    due = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + 7200))
    json.dump({"next_id": 2, "items": [{"id": 1, "message": "later", "due": due, "every": None, "set": due}]},
              open(h + "/quiet1/reminders.json", "w"))
    p, aid, d = start(h, "quiet1", HOBKIN_CHAT_QUIET="1")     # this test isn't about the pause during a chat
    say(d, "run: echo quiet-check"); wait_for(d, "Done. Output was: quiet-check"); time.sleep(2)
    texts = [b.get("text", "") for m in ctx(d) if m["role"] == "user" for b in m["content"]]
    check("[quiet] with a reminder set: no hot take, no wrap-up, no idle nag",
          not any("[hobkin: a task or an idea" in t or "wrap-up check" in t for t in texts)
          and "idle prompt" not in open(d + "/out").read(), [t[:60] for t in texts])
    os.remove(d + "/reminders.json")
    wait_for(d, "tidy> idle prompt", 10)
    check("[quiet] once nothing's scheduled, the idle nag is back", True)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("announce")
def sec_announce():
    # announce first: outward-facing commands wait for an announcement and a delay; /veto stops them
    h = home("announce", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"announce_first": {"test rockets": "launch-rockets"}, "announce_delay": 2, "idle_prompt": None})
    p, aid, d = start(h)
    def tool(name, args, marker):                          # waits for a *new* occurrence of the marker
        seen = open(d + "/context.jsonl").read().count(marker)
        say(d, f"call: {name} " + json.dumps(args))
        for _ in polls(15, 0.02):
            if open(d + "/context.jsonl").read().count(marker) > seen: return
            time.sleep(0.02)
        raise AssertionError(f"no new {marker!r}: " + open(d + "/out").read()[-600:])
    say(d, "run: echo launch-rockets now"); wait_for(d, "this looks outward-facing (test rockets)", file="context.jsonl")
    check("[announce] not run until announced", "launch-rockets now\n" not in "".join(
        r for r in [json.dumps(m) for m in ctx(d)] if "tool_result" in r))
    tool("bash", {"command": "echo launch-rockets now", "announced": "chat with frank"}, "Announced. hobkin runs it for you at")
    tool("bash", {"command": "echo launch-rockets now", "announced": "chat with frank"}, "Already announced: hobkin runs it")
    wait_for(d, "Background job #1 finished", file="context.jsonl", t=20)
    ran = [json.dumps(m) for m in ctx(d) if "Background job" in json.dumps(m) and "launch-rockets now" in json.dumps(m)]
    check("[announce] hobkin runs it itself after the delay with no objection, and the result comes as a job's message",
          "nobody objected: running it" in open(d + "/out").read() and ran, open(d + "/out").read()[-600:])
    wait_for(d, "agent> echo: [Background job", t=20)                 # it's had the result: now ask again
    tool("bash", {"command": "echo launch-rockets now", "announced": "chat with frank"}, "hobkin already ran this for you")
    check("[announce] asked again after it ran: not run twice", True)
    tool("bash", {"command": "echo launch-rockets twice", "announced": "chat"}, "Announced. hobkin runs it for you at")
    say(d, "/veto"); wait_for(d, "vetoed 1 announced command"); time.sleep(2.5)
    wait_for(d, "what you announced won't run", file="context.jsonl")
    tool("bash", {"command": "echo launch-rockets twice", "announced": "chat"}, "vetoed this (test rockets)")
    check("[announce] /veto stops it, and the agent's told", "Background job" not in "".join(
        json.dumps(m) for m in ctx(d) if "launch-rockets twice" in json.dumps(m) and "Background" in json.dumps(m)))
    json.dump({"announce_delay": 60}, open(d + "/config.json", "w"))    # a long wait: only /approve can cut it short
    ups = open(d + "/out").read().count(" up: ")
    say(d, "/restart")
    for _ in polls(10, 0.02):
        if open(d + "/out").read().count(" up: ") > ups: break
        time.sleep(0.02)
    tool("bash", {"command": "echo launch-rockets thrice", "announced": "chat"}, "Announced. hobkin runs it for you at")
    say(d, "/approve"); wait_for(d, "approved 1 announced command")
    for _ in polls(20, 0.02):
        thrice = any("Background job" in json.dumps(m) and "launch-rockets thrice" in json.dumps(m) for m in ctx(d))
        if thrice: break
        time.sleep(0.02)
    check("[announce] /approve runs it now, without waiting out the delay", thrice, open(d + "/out").read()[-600:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("budget")
def sec_budget():
    # daily budget: one last turn to say so, then paused
    h = home("budget", {"api": "openai", "base_url": "http://127.0.0.1:48702/v1", "model": "fake-costly", "key_env": "TESTKEY"},
             {"daily_budget_usd": 1.0, "idle_prompt": None})
    p, aid, d = start(h)
    for word in ("one", "two", "three"):
        say(d, word); wait_for(d, f"echo: {word}")
    say(d, "four"); wait_for(d, "today's budget ($1.0) is used up", 10, file="context.jsonl")
    say(d, "five"); wait_for(d, "daily budget used up", 10)
    for _ in polls(2, 0.02):
        if json.load(open(d + "/state.json")).get("status") == "paused (budget)": break
        time.sleep(0.02)
    check("[budget] a notice turn, then paused for the day", json.load(open(d + "/state.json")).get("status") == "paused (budget)")
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("web")
def sec_web():
    # the web: pages as text, paging, JSON, downloads, meta refresh, SSO with cookies, search, client certificates
    certs = fake_web()
    W = "http://127.0.0.1:48790"
    h = home("web", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None, "web": {"search_url": W + "/ddg", "client_cert":
                 {"cert": os.path.join(certs, "client.pem"), "key": os.path.join(certs, "client.key"),
                  "ca": os.path.join(certs, "ca.pem")}}})
    p, aid, d = start(h)
    def tool(name, args, marker):                          # waits for a *new* occurrence of the marker
        seen = open(d + "/context.jsonl").read().count(marker)
        say(d, f"call: {name} " + json.dumps(args))
        for _ in polls(15, 0.02):
            if open(d + "/context.jsonl").read().count(marker) > seen: return last_results(d)["content"][0]["content"]
            time.sleep(0.02)
        raise AssertionError(f"no new {marker!r}: " + open(d + "/out").read()[-600:])
    page = tool("fetch_url", {"url": W + "/page"}, "Team Wiki: Deploys")
    check("[web] a page as text: title, links numbered, scripts gone", "# Deploys" in page and "the runbook [2]" in page
          and "[2] http://127.0.0.1:48790/runbook" in page and "alert" not in page and "- check the dashboard" in page, page)
    page = tool("fetch_url", {"url": W + "/long", "offset": 401, "limit": 100}, "lines 401-500 of 1000")
    check("[web] long pages come in parts", "line 401" in page and "500 more lines (offset=501)" in page, page[-200:])
    page = tool("fetch_url", {"url": W + "/data.json"}, "team: blue")
    check("[web] JSON as an outline", "deploys: [1, 2]" in page, page)
    page = tool("fetch_url", {"url": W + "/api/issues"}, "OPS-1")
    check("[web] API JSON trimmed: no nulls, empty lists, self-links, expand lists or icons; text over lines kept",
          "summary: Rotate the certs" in page and "name: In Progress" in page and "assignee" not in page
          and "self" not in page and "iconUrl" not in page and "expand" not in page and "labels: [urgent]" in page
          and "description: |" in page and "second line" in page, page)
    page = tool("fetch_url", {"url": W + "/api/issues", "select": "issues.*.fields.summary"}, "Patch the hosts")
    check("[web] select a JSON path, * for every item", "- Rotate the certs\\n- Patch the hosts" in json.dumps(page)
          and "OPS-1" not in page, page)
    page = tool("fetch_url", {"url": W + "/api/issues", "raw": True}, '\\"expand\\": \\"names,schema\\"')
    check("[web] raw: exactly as sent", '"self": "http://t/rest/search"' in page, page)
    page = tool("fetch_url", {"url": W + "/api/issues", "select": "issues.5.key"}, "no '5' on the way")
    check("[web] a JSON path that isn't there says which step", True)
    page = tool("fetch_url", {"url": W + "/wiki/long-page", "select": "#main-content"}, "Watch the graphs")
    check("[web] select an element: only its text, its own links numbered from 1",
          "Space 3" not in page and "Footer" not in page and "the policy [1]" in page and "[1] http://127.0.0.1:48790/policy" in page
          and "[2] http://127.0.0.1:48790/deploy" in page and "[3]" not in page, page)
    page = tool("fetch_url", {"url": W + "/wiki/long-page", "select": "deploying"}, "on a Tuesday")
    check("[web] select a heading's words: its section, smaller headings included, to the next heading as big",
          "## Deploying" in page and "### Rollback" in page and "Monitoring" not in page and "Intro" not in page
          and "deploy [1]" in page, page)
    page = tool("fetch_url", {"url": W + "/wiki/long-page", "select": ".nothing-here"}, "Ids on the page")
    check("[web] a select that matches nothing lists the page's ids", "div#main-content" in page and "nav#sidebar" in page, page)
    tool("fetch_url", {"url": W + "/img.png", "save_as": "dl/dot.png"}, "Saved http://127.0.0.1:48790/img.png")
    check("[web] save_as downloads the file", open(d + "/work/dl/dot.png", "rb").read().startswith(b"\x89PNG"))
    page = tool("fetch_url", {"url": W + "/refresh"}, "Team Wiki: Deploys")
    check("[web] meta refresh followed", "make deploy" in page)
    page = tool("fetch_url", {"url": W + "/wiki/secret"}, "deploy password is in the vault")
    check("[web] SSO: redirect, auto-submitted login form, cookie, back to the page", "# Secret" in page, page)
    check("[web] the SSO cookie is kept for next time", "session" in open(d + "/cookies.txt").read())
    page = tool("fetch_url", {"url": "https://127.0.0.1:48791/secret"}, "read with the certificate of")
    check("[web] the client certificate, offered where asked", "certificate of hobkin-client" in page, page)
    res = tool("web_search", {"query": "python html parser"}, "html.parser")
    check("[web] search: titles, real URLs (not DuckDuckGo redirects), snippets; ads skipped",
          "1. html.parser — Simple HTML and XHTML parser\n   https://docs.python.org/3/library/html.parser.html" in res
          and "2. Parsing HTML in Python\n   https://example.org/parsing" in res and "Buy parsers" not in res, res)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    h = home("web2", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None, "web": {"search_url": W + "/ddg-blocked"}})
    p, aid, d = start(h)
    res = tool("web_search", {"query": "anything"}, "asking for a human check")
    check("[web] DuckDuckGo's bot check is reported plainly", True)
    res = tool("fetch_url", {"url": "https://127.0.0.1:48791/secret"}, "Couldn't fetch")
    check("[web] no certificate configured: the internal host refuses", True)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("long-life")
def sec_long_life():
    # a long life: time stamps, size limits, fallback models and alerts, pruning, /restart
    h = home("long", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake-gone", "key_env": "TESTKEY"},
             {"idle_prompt": None, "fallback_models": ["n2", "nope"], "field_lore": False,   # the limits without the lore
              "alert_command": "echo \"$HOBKIN_ALERT\" >> " + os.path.join(BASE, "alerts.txt")})
    cfg = json.load(open(h + "/_shared/config.json"))
    cfg["models"]["n2"] = {"api": "openai", "base_url": "http://127.0.0.1:48702/v1", "model": "fake", "key_env": "TESTKEY"}
    json.dump(cfg, open(h + "/_shared/config.json", "w"))
    d = os.path.join(h, "longlived"); os.makedirs(d + "/archive"); os.makedirs(d + "/jobs/1")
    json.dump({"last_step": time.time() - 3 * 86400 - 7200}, open(d + "/state.json", "w"))
    open(d + "/BLOOPERS.md", "w").write("".join(f"- slip {i}: " + "x" * 120 + "\n" for i in range(70)))   # ~9.1 KB
    old = time.time() - 40 * 86400
    for n in ("context-20200101-000000.jsonl", "out-20200101-000000.log", "context-20200102-000000.jsonl"):
        open(f"{d}/archive/{n}", "w").write("{}\n"); os.utime(f"{d}/archive/{n}", (old, old))
    open(f"{d}/archive/context-20200101-120000.jsonl", "w").write('{"recent": 1}\n')    # not old, not the newest
    open(d + "/jobs/1/exit", "w").write("0\n"); os.utime(d + "/jobs/1/exit", (old, old))
    p, aid, d = start(h, "longlived")
    check("[prune] old archives and job folders go; the newest archive stays as it is, the others are gzipped",
          sorted(os.listdir(d + "/archive")) == ["context-20200101-120000.jsonl.gz", "context-20200102-000000.jsonl", "out-20200101-000000.log"]
          and read_or_empty(d + "/archive/context-20200101-120000.jsonl.gz") == '{"recent": 1}\n'
          and not os.path.exists(d + "/jobs/1"), os.listdir(d + "/archive"))
    out = open(d + "/out").read()
    check("[config] an unknown fallback model is warned about", "fallback_models has 'nope'" in out, out[:600])
    say(d, "hello after the weekend"); wait_for(d, "echo: hello after the weekend")
    first = [b["text"] for b in ctx(d)[1]["content"] if b.get("type") == "text"][0]
    check("[time] a message says when, and how long since it last worked", re.match(
        r"\[message from operator, \w+ [\d-]+ [\d:]+; 3d 2h since you last worked: they're talking with you now\. Answer them in your reply\]\nhello after the weekend", first), first)
    out = open(d + "/out").read()
    check("[fallback] a withdrawn model switches to the next", "refused (404), switching to n2" in out
          and json.load(open(d + "/state.json"))["model"].startswith("n2"), out[-600:])
    alerts = open(os.path.join(BASE, "alerts.txt")).read()
    check("[alert] the switch is announced through alert_command", "model m (fake-gone via" in alerts and "switched to n2" in alerts, alerts)
    check("[limits] an overgrown blooper reel (in bytes) is flagged in the prompt, with a target 40% under the limit (hysteresis)",
          "past its 8 KB limit. Cut it back to about 4.8 KB in one go (roughly"
          in ctx(d)[0]["content"] and "your memory is" not in ctx(d)[0]["content"])
    say(d, 'call: read_file {"path": "$HOBKIN_BLOOPERS"}'); wait_for(d, "BLOOPERS.md:     1|")
    check("[limits] and nudged when it opens it", "past its 8 KB limit. Cut it back to about 4.8 KB"
          in last_results(d)["content"][0]["content"])
    n_results = lambda: len([m for m in ctx(d) if m["role"] == "user" and any(b.get("type") == "tool_result" for b in m["content"])])
    before = n_results()
    say(d, 'call: read_file {"path": "$HOBKIN_BLOOPERS"}')
    for _ in polls(20, 0.05):                                 # the second read's result (the log already has the first)
        if n_results() > before: break
        time.sleep(0.05)
    check("[limits] said once while it's over, not on every touch (no trimming to the line)",
          "Cut it back" not in last_results(d)["content"][0]["content"])
    open(d + "/BLOOPERS.md", "w").write("".join(f"- slip {i}\n" for i in range(40)))     # cut back
    before = n_results()
    say(d, 'call: read_file {"path": "$HOBKIN_BLOOPERS"}')
    for _ in polls(20, 0.05):
        if n_results() > before: break
        time.sleep(0.05)
    check("[limits] cut back under the limit: no nudge, and nothing comes back until it's past the limit again",
          "Cut it back" not in last_results(d)["content"][0]["content"] and "Cut it back" not in ctx(d)[0]["content"]
          and "BLOOPERS.md" not in json.dumps(json.load(open(d + "/state.json")).get("prune_nudged")), last_results(d)["content"][0]["content"][-300:])
    say(d, "run: echo $PPID > pid-before && echo /restart > $HOBKIN_DIR/in"); wait_for(d, "restarting")
    for _ in polls(10, 0.02):
        if open(d + "/out").read().count("up:") >= 2 and json.load(open(d + "/state.json")).get("status") == "idle": break
        time.sleep(0.02)
    texts = [b.get("text", "") for m in ctx(d) if m["role"] == "user" for b in m["content"]]
    check("[restart] /restart: same pid, fresh start, and the agent is told", p.poll() is None
          and json.load(open(d + "/state.json"))["pid"] == p.pid and any(t.startswith("[from hobkin: restarted as asked") for t in texts),
          open(d + "/out").read()[-500:])
    out = open(d + "/out").read()
    check("[restart] starts on the first model again (and falls back again)",
          out.count("up: m (fake-gone") == 2 and out.count("switching to n2") == 2, out[-800:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    os.makedirs(h + "/lonely"); json.dump({"fallback_models": []}, open(h + "/lonely/config.json", "w"))
    p, aid, d = start(h, "lonely")
    say(d, "anyone?"); wait_for(d, "model error, pausing")
    for _ in polls(5, 0.02):
        if "paused" in open(os.path.join(BASE, "alerts.txt")).read(): break
        time.sleep(0.02)
    check("[alert] no fallback left: the pause is announced", "hobkin lonely paused: model" in open(os.path.join(BASE, "alerts.txt")).read())
    say(d, "/model n2"); wait_for(d, "echo: anyone?", 30)
    out = open(d + "/out").read()
    check("[model] paused on a refused model, /model switches and it carries on, no other message needed",
          "on another model now: carrying on" in out and json.load(open(d + "/state.json"))["model"].startswith("n2"), out[-600:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("limits")
def sec_limits():
    # /limits: the context window asked for again on demand
    mock(48705, 100000)
    h = home("limits", {"api": "anthropic", "base_url": "http://127.0.0.1:48705", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None})
    p, aid, d = start(h)
    say(d, "/limits"); wait_for(d, "limits (/limits): context 100000 (unchanged")
    wait_for(d, "working within 100,000 (auto: the whole window); instructions about")
    urllib.request.urlopen("http://127.0.0.1:48705/set_ctx/60000").read()
    say(d, "/limits"); wait_for(d, "context window now 60000 (was 100000")
    if not until(lambda: json.load(open(d + "/state.json")).get("context_tokens") == 60000, 5):
        raise AssertionError("context window log arrived without the state write")  # the log precedes the state write
    check("[limits] /limits picks up a changed window", json.load(open(d + "/state.json"))["context_tokens"] == 60000)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    h = home("limits2", {"api": "anthropic", "base_url": "http://127.0.0.1:48705", "model": "fake", "key_env": "TESTKEY",
                         "context_tokens": 1500}, {"idle_prompt": None})
    p, aid, d = start(h)
    say(d, "hello")
    wait_for(d, "window of 1500: the window is wrong", 30)
    check("[limits] a request bigger than the window it was given says the window is wrong", True)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("setup")
def sec_setup():
    # one-line setup: hobkin URL MODEL KEY --chat (in the background here; CI has no systemd)
    global hs, env, run, cfg, key_file, ctx_s1       # s1 and its home: the sections that need "setup" carry on with them
    hs = os.path.join(BASE, "setup")
    env = {**os.environ, "HOBKIN_HOME": hs}
    def run(*a, **k):                           # no inherited TTY: a setup without a key must not prompt for one
        if "input" not in k: k["input"] = ""
        return subprocess.run([sys.executable, HOB, *a], env=env, capture_output=True, text=True, timeout=60, **k)
    r = run("models", "http://127.0.0.1:48702/v1", "sk-x")
    check("[setup] hobkin models lists an endpoint's models", "2 models at http://127.0.0.1:48702/v1" in r.stdout
          and re.search(r"^ +1 +fake +100k context$", r.stdout, re.M), r.stdout + r.stderr)
    r = run("http://127.0.0.1:48702/v1", "fakr", "sk-x", "--no-service", "--id", "s1")
    check("[setup] a model the endpoint doesn't offer is refused, with the close ones", r.returncode != 0
          and "doesn't offer 'fakr'. Close: fake" in r.stderr and not os.path.exists(hs + "/s1"), r.stderr)
    chat = subprocess.Popen([sys.executable, HOB, "http://127.0.0.1:48702/v1", "fake", "sk-secret",
                             "--no-service", "--id", "s1", "--chat"], env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    ready = until(lambda: os.path.exists(hs + "/s1/state.json") and
                  json.load(open(hs + "/s1/state.json")).get("status") == "idle", 10)  # initial idle isn't a reply
    if not ready:
        chat.kill(); chat.wait(STOP_TIMEOUT)
        raise AssertionError("setup agent didn't become idle before chat input")
    try:
        stdout, stderr = chat.communicate("hello setup\n", timeout=60)
    except BaseException:
        chat.kill(); chat.wait(STOP_TIMEOUT); raise
    r = subprocess.CompletedProcess(chat.args, chat.returncode, stdout, stderr)
    cfg = json.load(open(hs + "/_shared/config.json"))
    key_file = cfg["models"]["fake"]["key_file"]
    check("[setup] configures the endpoint as the default, the key in a file only you can read",
          cfg["model"] == "fake" and cfg["models"]["fake"]["base_url"] == "http://127.0.0.1:48702/v1"
          and open(key_file).read().strip() == "sk-secret" and oct(os.stat(key_file).st_mode & 0o777) == "0o600"
          and "sk-secret" not in open(hs + "/_shared/config.json").read(), cfg)
    check("[setup] starts the agent and --chat talks to it", r.returncode == 0 and "s1> echo: hello setup" in r.stdout,
          r.stdout + r.stderr)
    run("send", "s1", "/guided on")        # the checks on s1 below are of guided mode's routine and live memory
    for _ in polls(5, 0.02):
        if json.load(open(hs + "/s1/state.json")).get("guided"): break
        time.sleep(0.02)
    if not until(lambda: json.load(open(hs + "/s1/state.json")).get("status") == "idle", 15):
        raise AssertionError("guided-mode agent didn't become idle")
    r = run("chat", "s1", input="/models\n")
    check("[setup] /models lists them in a chat, numbered, > in use, ★ configured", re.search(r"^ +\d+ >★ fake +100k context", r.stdout, re.M), r.stdout)
    r = run("chat", "s1", input="run: echo hidden-out-$((40+2))\n")
    check("[chat] tool calls are hidden, the reply shown", "$>" not in r.stdout and "=>" not in r.stdout
          and "    hidden-out-42" not in r.stdout and "s1> Done. Output was: hidden-out-42" in r.stdout, r.stdout)
    check("[chat] piped chat stays plain text (no colour codes)", "\x1b[" not in r.stdout, repr(r.stdout[:200]))
    import hobkin as hb
    g1, d1 = hb.antler("s1", 79)
    g2, _ = hb.antler("s1", 79)
    g3, _ = hb.antler("other", 79)
    check("[chat] the banner: the agent's name is its antler's burr and its seed, and it fits the terminal",
          g1 == g2 and g1 != g3 and "".join(g1[2]).startswith("(s1)=") and all(len(row) == 79 for row in g1)
          and d1[2][0] == -1 and max(len("".join(row).rstrip()) for row in g1) > 60, "\n".join("".join(r) for r in g1))
    painted = "\n".join(hb.chat_view(["2026-10-24 10:00:00 agent> **Done.** Fixed `parse()` in tests/a.py, see https://x.io/y.",
                                       "2026-10-24 10:00:01 => (exit code 1; now in ~/w)"], "frank> ", True, {}, True, "s1"))
    check("[chat] colour on a terminal: code and file paths green, bold, links underlined, failures red",
          "\x1b[32;48;5;236mparse()\x1b[0m" in painted and "\x1b[32mtests/a.py\x1b[0m" in painted and "\x1b[1mDone.\x1b[0m" in painted
          and "\x1b[4mhttps://x.io/y\x1b[0m." in painted and "\x1b[31m=> (exit code 1" in painted
          and "● s1" in painted and "agent>" not in painted, repr(painted))
    r = run("chat", "s1", "--full", input="run: echo shown-out-$((40+3))\n")
    check("[chat] --full shows tool calls and their output", "$> echo shown-out-$((40+3))" in r.stdout
          and "    shown-out-43" in r.stdout, r.stdout)
    view = hb.chat_view(["2026-10-24 10:00:00 tidy> compacting context (full)",
                         "2026-10-24 10:00:05 tidy> compacted; note:", "    the secret handoff note",
                         "2026-10-24 10:00:06 frank> what now?", "2026-10-24 10:00:07 agent> carrying on"],
                        "\0", False, {}, False, "s1", ("frank", "-----"))
    check("[chat] compaction is housekeeping, hidden by default; a rule above your messages",
          view == ["-----", "10:00:06 frank> what now?",
                   "10:00:07 s1> carrying on"], view)
    full_view = hb.chat_view(["2026-10-24 10:00:05 tidy> compacted; note:", "    the secret handoff note"], "\0", True, {})
    check("[chat] --full shows compaction's note", "    the secret handoff note" in full_view, full_view)
    log = ["2026-10-24 10:00:01 agent> Done! Report: fixed it.", "2026-10-24 10:00:02 $> ls", "2026-10-24 10:00:03 => (exit code 0)",
           "    a.txt", "2026-10-24 10:00:04 aside> Trimmed the blooper reel.", "2026-10-24 10:00:05 tidy> librarian: moved x",
           "2026-10-24 10:00:06 tidy> compacted; note:", "    secret note", "2026-10-24 10:00:07 agent> Correction: b.txt",
           "2026-10-24 10:00:08 hobkin> rate limited"]
    lv = [hb.chat_view(log, "\0", n, {}, False, "s1") for n in range(4)]
    check("[chat] levels: talk hides housekeeping and tools (a correction and hobkin's notices show); chores adds the "
          "housekeeping; tools the calls, not their output; full everything",
          lv[0] == ["10:00:01 s1> Done! Report: fixed it.", "10:00:07 s1> Correction: b.txt", "10:00:08 hobkin> rate limited"]
          and "10:00:04 s1 (aside)> Trimmed the blooper reel." in lv[1] and "10:00:05 tidy> librarian: moved x" in lv[1]
          and "10:00:02 $> ls" not in lv[1] and "10:00:02 $> ls" in lv[2] and "    a.txt" not in lv[2]
          and "    a.txt" in lv[3] and "    secret note" in lv[3] and "secret note" not in " ".join(lv[2]), lv)
    v = {"level": 0}
    check("[chat] /show sets the level, alone goes round to the next, and says what it shows",
          "showing: chores" in hb.show_level(v, "") and v["level"] == 1 and "showing: full" in hb.show_level(v, "full")
          and v["level"] == 3 and hb.show_level(v, "") and v["level"] == 0 and "not 'loud'" in hb.show_level(v, "loud"))
    check("[chat] the wrap-up asks for chores without a running commentary, a wrong report corrected in a line",
          "Correction:" in hb.WRAP_UP and "your report stands" in hb.WRAP_UP)
    talk = hb.chat_view(["2026-10-24 10:00:07 agent> Run this:", "    ```bash", "    cd /srv && make", "    ```",
                         "    Then check it.", "2026-10-24 10:00:08 $> ls", "2026-10-24 10:00:09 => (exit code 0)", "    a.txt"],
                        "\0", True, {}, False, "s1")
    check("[chat] prose keeps its indent under the name; code is flush left, full width (it copies as written); tool output keeps its indent",
          talk[1:5] == ["```bash", "cd /srv && make", "```", "    Then check it."] and "    a.txt" in talk, talk)
    blocks = hb.code_blocks(["2026-10-24 10:00:07 agent> Run:", "    ```bash", "    cd /srv && make", "      indented", "    ```",
                             "2026-10-24 10:00:08 frank> ```", "    not the agent's", "    ```",
                             "2026-10-24 10:00:09 agent> and", "    ```", "    two", "    ```"])
    painted = hb.chat_view(["2026-10-24 10:00:07 agent> See `a.py`:", "    ```python", "    open('a.py')", "    ```",
                            "    then `b.py`"], "\0", False, {}, True, "s1")
    check("[chat] in colour, code in a fence is left as written; text around it is painted",
          painted[4] == "open('a.py')" and "\x1b[32;48;5;236mb.py" in painted[6] and "\x1b[32;48;5;236ma.py" in painted[2]
          and "● s1" in painted[1], painted)
    helptext = hb.command_help()
    check("[help] /help lists every command, a line each; /help NAME gives one in full; a near miss is named",
          all(c in helptext for c in hb.COMMAND_HELP) and "/hello" not in helptext
          and "rate limit" in hb.command_help("model") and "NAME @SERVICE" in hb.command_help("/model")
          and "did you mean /model" in hb.command_help("modle"), helptext)
    mh = os.path.join(BASE, "choices"); os.makedirs(mh + "/_shared"); os.makedirs(mh + "/a1")
    json.dump({"model": "m", "models": {"m": {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake"},
                                        "n": {"api": "openai", "base_url": "https://openrouter.ai/api/v1", "model": "fake"}}},
              open(mh + "/_shared/config.json", "w"))
    old_shared = hb.SHARED; hb.SHARED = mh + "/_shared"
    hb.Model("n", {"api": "openai", "base_url": "https://openrouter.ai/api/v1", "model": "fake"}).block(time.time() + 3600)
    choices = dict(hb.model_choices(mh + "/a1")); hb.SHARED = old_shared
    check("[model] the picker's list: each model with its service, the one in use, and a rate limit it's waiting out",
          choices.get("m", "").startswith("fake at 127.0.0.1:48701 · in use") and "openrouter.ai · rate limited until" in choices.get("n", ""),
          choices)
    check("[chat] /copy finds the agent's code blocks, newest last, as written",
          blocks == [("bash", "cd /srv && make\n  indented"), ("", "two")], blocks)
    check("[chat] /copy joins a shell command split with backslashes into one line, other lines kept",
          hb.join_continued("docker run \\\n  -p 80:80 \\\n  nginx\nls -la\necho 'a\\\\'")
          == "docker run -p 80:80 nginx\nls -la\necho 'a\\\\'", hb.join_continued("docker run \\\n  -p 80:80 \\\n  nginx"))
    check("[chat] a one-line clip is the start and …, not the whole text again",
          hb.clip("running `" + "x" * 80 + "`", 20, 0) == "running `xxxxxxxxxx…", hb.clip("x" * 80, 20, 0))
    ctx_s1 = open(hs + "/s1/context.jsonl").read()
    check("[chat] agents are asked to backtick file names and paths", "`backticks` for paths, commands and names" in ctx_s1)
    check("[prompt] the default personality tests lightly, asks before any test harness, hands validation over",
          "**YOLO on testing.**" in ctx_s1 and "building a test harness" in ctx_s1
          and "**Team up on validation.**" in ctx_s1 and "verify the whole result" not in ctx_s1, ctx_s1[:300])
    check("[prompt] a check handed over goes where it reports, paste-ready; no handoff or checklist files",
          "hand it over where you report" in ctx_s1 and "paste and run" in ctx_s1
          and "HANDOFF" not in ctx_s1 and "CHECKLIST" not in ctx_s1 and "NOTES.md" not in ctx_s1, ctx_s1[:300])


@section("greet", needs=["setup"])
def sec_greet():
    # Opening a chat asks the agent to say hello first
    run("send", "s1", "/hello /home/frank/projects/site")
    for _ in polls(10, 0.05):
        if "just opened a chat with you" in open(hs + "/s1/context.jsonl").read(): break
        time.sleep(0.05)
    c1 = open(hs + "/s1/context.jsonl").read()
    check("[chat] opening a chat asks the agent to introduce itself by name", "just opened a chat with you" in c1
          and "(you're s1)" in c1 and "command /hello" not in open(hs + "/s1/out").read()
          and "from /home/frank/projects/site (their terminal's folder" in c1, c1[-400:])


@section("four-steps", needs=["setup"])
def sec_four_steps():
    # Four steps out loud: a file change before a plan's been said isn't run (once); planning files always are
    r = run("chat", "s1", input='noplan-call: write_file {"path": "fix.txt", "content": "x"}\n')
    check("[steps] a file change before **What would:** is said isn't run, and says why", "not run: no plan said yet" in open(hs + "/s1/out").read()
          and not os.path.exists(hs + "/s1/work/fix.txt"), r.stdout)
    r = run("chat", "s1", input='noplan-call: write_file {"path": "$HOBKIN_MEMORY", "content": "- on x"}\n')
    check("[steps] memory (part of planning) can always be written", "on x" in read_or_empty(hs + "/s1/MEMORY.md"), r.stdout)
    r = run("chat", "s1", input='call: write_file {"path": "fix.txt", "content": "x"}\n')
    check("[steps] with the plan said, the change goes through", os.path.exists(hs + "/s1/work/fix.txt"), r.stdout)
    check("[chat] an agent with no skills is told its work is what people ask, not the machine",
          "You have no work system" in ctx_s1 and "don't go looking for work" in ctx_s1, ctx_s1[:300])
    r = run("chat", "s1", input="/model fakr\n")
    check("[model] /model with a name nobody offers says so", "no model 'fakr'" in r.stdout and "Close: fake" in r.stdout, r.stdout)
    r = run("chat", "s1", input="/model fake-costly\n")
    acfg = json.load(open(hs + "/s1/config.json"))
    check("[model] /model switches to a model the API offers, saved in the agent's config",
          "switched from fake (fake via" in r.stdout and "to fake-costly (fake-costly via" in r.stdout
          and acfg["model"] == "fake-costly" and acfg["models"]["fake-costly"]["key_file"] == key_file
          and json.load(open(hs + "/s1/state.json"))["model"].startswith("fake-costly"), r.stdout + json.dumps(acfg))
    r = run("chat", "s1", input="/model\n")
    check("[model] /model alone lists the configured ones, each with its model and service",
          re.search(r"configured \(> in use\):\n(.*\n)* +\d+   fake +fake at 127\.0\.0\.1:48702\n +\d+ > fake-costly +fake-costly at 127\.0\.0\.1:48702", r.stdout), r.stdout)
    r = run("chat", "s1", input="/models @48702\n")
    check("[model] /models @SERVICE numbers that service's models, ★ the configured, > the one in use",
          re.search(r"^ +1  ★ fake ", r.stdout, re.M) and re.search(r"^ +2 >★ fake-costly ", r.stdout, re.M), r.stdout)
    r = run("chat", "s1", input="/models unstar 1 2\n")
    check("[model] unstar won't take a shared entry or the one in use", "not this agent's to remove" in r.stdout
          and "switch to another first" in r.stdout and "fake-costly" in json.load(open(hs + "/s1/config.json"))["models"], r.stdout)
    n_fake = next(i for i, n in enumerate(json.load(open(hs + "/_shared/config.json"))["models"], 1) if n == "fake")
    r = run("chat", "s1", input=f"/model {n_fake}\n")
    check("[model] /model N switches to number N of the list", json.load(open(hs + "/s1/config.json"))["model"] == "fake", r.stdout)
    r = run("chat", "s1", input="/models unstar 2\n")
    check("[model] /models unstar N takes it out of the agent's config", "removed (fake-costly)" in r.stdout
          and "fake-costly" not in json.load(open(hs + "/s1/config.json"))["models"], r.stdout)
    r = run("chat", "s1", input="/models star 2\n")
    check("[model] /models star N adds it to the agent's config", "added as fake-costly" in r.stdout
          and json.load(open(hs + "/s1/config.json"))["models"]["fake-costly"]["model"] == "fake-costly", r.stdout)
    r = run("chat", "s1", input="/model fake anthropic\nstyle switch hi\n")
    acfg = json.load(open(hs + "/s1/config.json"))
    sent = [json.loads(l) for l in open(LOG) if "style switch hi" in l]
    check("[model] /model NAME anthropic: the same host in Anthropic style, /v1 dropped from the URL, its own entry",
          acfg["model"] == "fake@127.0.0.1" and acfg["models"]["fake@127.0.0.1"]["api"] == "anthropic"
          and acfg["models"]["fake@127.0.0.1"]["base_url"] == "http://127.0.0.1:48702"
          and cfg["models"]["fake"]["base_url"] == "http://127.0.0.1:48702/v1"
          and sent and sent[-1]["path"] == "/v1/messages" and "echo: style switch hi" in r.stdout, r.stdout + json.dumps(acfg))
    r = run("chat", "s1", input="/model fake-costly openai\n")
    acfg = json.load(open(hs + "/s1/config.json"))
    check("[model] /model NAME openai from Anthropic style puts /v1 back",
          acfg["model"] == "fake-costly" and acfg["models"]["fake-costly"]["base_url"] == "http://127.0.0.1:48702/v1", r.stdout)
    r = run("chat", "s1", input="/model fake sideways\n")
    check("[model] /model with a second word that isn't a style says how it goes", "/model NAME [@SERVICE] [anthropic|openai]" in r.stdout, r.stdout)


@section("lore", needs=["setup"])
def sec_lore():
    # The field lore (lorewell): filed with the tool, recalled when it bears on a message, aliases joining names
    global lorewell, lore                             # s1's field lore: the sections that need "lore" look in it
    import lorewell
    lore = lorewell.Living(hs + "/_shared/field.lore.db")
    run("chat", "s1", input='call: field_lore {"action": "remember", "entries": [{"topic": "repo/widget/build", "text": '
                            '"Build widget with make; the slow suite takes 20 minutes. token=abc123secret"}, {"topic": '
                            '"people/frank/preferences", "text": "Frank likes short answers."}]}\n')
    t = lore.get("repo/widget/build")
    check("[lore] field_lore remember files topics, by the agent, with secrets redacted", t and t["by"] == "s1"
          and "abc123secret" not in t["body"] and lore.get("people/frank/preferences"), t)
    lore.alias("flynam", "frank")
    r = run("chat", "s1", input="how do I build widget with make?\n")
    last = [b["text"] for b in ctx(hs + "/s1")[-2]["content"] if b.get("type") == "text"][-1]
    check("[lore] recall: a message it bears on brings the topic along", "from the field lore" in last
          and "repo/widget/build" in last and "echo: how do I build widget with make?" in r.stdout, last[-400:])
    r = run("chat", "s1", input="how do I build widget with make, again?\n")
    last = [b["text"] for b in ctx(hs + "/s1")[-2]["content"] if b.get("type") == "text"][-1]
    check("[lore] ...once per context, not every time", "from the field lore" not in last, last[-400:])
    r = run("chat", "s1", input="what does flynam want from answers?\n")
    last = [b["text"] for b in ctx(hs + "/s1")[-2]["content"] if b.get("type") == "text"][-1]
    check("[lore] aliases: flynam finds what's filed under frank", "people/frank/preferences" in last, last[-400:])
    r = run("chat", "s1", input="yeah sounds good\n")
    last = [b["text"] for b in ctx(hs + "/s1")[-2]["content"] if b.get("type") == "text"][-1]
    check("[lore] chatter recalls nothing", "from the field lore" not in last, last[-300:])
    run("chat", "s1", input='call: field_lore {"action": "alias", "alias": "Linium F", "name": "flynam"}\n')
    check("[lore] field_lore alias joins a name to someone's (their canonical name)", lore.names_of("linium f")
          == ["frank", "flynam", "linium f"], lore.names_of("linium f"))
    run("chat", "s1", input='call: field_lore {"action": "topics"}\n')
    res = [b for m in ctx(hs + "/s1") if isinstance(m["content"], list) for b in m["content"] if b.get("type") == "tool_result"][-1]
    res = res["content"] if isinstance(res["content"], str) else " ".join(c.get("text", "") for c in res["content"])
    check("[lore] field_lore topics shows when each topic was last written or confirmed (so the tidy sees old ones)",
          re.search(r"repo/widget/build \(\d{4}-\d\d-\d\d\): ", res), res[:300])


@section("lore-one-home", needs=["lore"])
def sec_lore_one_home():
    # One fact, one home: a fact another topic holds isn't filed again; the batch's other entries still are
    lore.remember("repo/widget/why", "Widget keeps every order forever because the auditors ask for seven years of them.")
    r = run("chat", "s1", input='call: field_lore {"action": "remember", "entries": [{"topic": "repo/widget/gotchas", "text": '
                                '"Note: widget keeps every order forever, because the auditors ask for seven years of them."}, '
                                '{"topic": "env/printer", "text": "The printer is on the second floor."}]}\n')
    res = [b for m in ctx(hs + "/s1") if m["role"] == "user" for b in m["content"] if b.get("type") == "tool_result"][-1]
    check("[lore] one fact, one home: a fact another topic already holds is refused, naming it; the rest are filed",
          "not filed: repo/widget/gotchas" in json.dumps(res) and "repo/widget/why" in json.dumps(res)
          and lore.get("repo/widget/gotchas") is None and lore.get("env/printer"), res)


@section("own-files", needs=["setup"])
def sec_own_files():
    # It knows its own files; the blooper reel is in the prompt once; an instruction change shows in the chat
    open(hs + "/s1/BLOOPERS.md", "w").write("- tripped on the rug (marker-7731)\n")
    open(hs + "/s1/AGENTS.md", "w").write("Always say hi first.\n")
    run("chat", "s1", input="hello again\n")
    sp = ctx(hs + "/s1")[0]["content"]
    check("[self] the system prompt says where its files are and how its instructions work", "# Your own files" in sp
          and hs + "/s1" in sp and "Changes apply on your next step" in sp and "edit (or create) a file in your folder" in sp and "HOUSE.md is the house rules" in sp, sp[:300])
    check("[self] it knows its past is searchable: the archive, gzipped, zgrep", "Your past is searchable" in sp
          and "zgrep" in sp and "archive/" in sp, sp[-1500:])
    check("[self] it knows its own source is the truth about it, and how to find its way around it",
          "Your source is the truth about you" in sp and "grep -n '^# ----'" in sp, sp[-1500:])
    steps = [b.get("text", "") for m in ctx(hs + "/s1") if m["role"] == "user" and isinstance(m["content"], list)
             for b in m["content"] if b.get("type") == "text" and b.get("text", "").startswith("[budget: ")]
    check("[budget] each step's results end with the budget: context, requests in the last hour, the time",
          bool(steps) and " in the last hour" in steps[-1] and re.search(r" · \d\d:\d\d\]$", steps[-1]) is not None,
          [m for m in ctx(hs + "/s1")][-2:])
    check("[self] the blooper reel is in the prompt once (not also as an instruction file)", sp.count("marker-7731") == 1,
          sp.count("marker-7731"))
    out = open(hs + "/s1/out").read()
    check("[self] a new instruction file is shown in the chat, with what it says", "instructions new: " + hs + "/s1/AGENTS.md"
          in out and "+Always say hi first." in out, out[-600:])


@section("action-nudge", needs=["setup"])
def sec_action_nudge():
    # A reply that ends by announcing an action ("Let me commit it now."), with no action: nudged, once
    run("chat", "s1", input="Let me commit it now.\n")
    cx = open(hs + "/s1/context.jsonl").read()
    check("[nudge] a turn that ends announcing what it'll do, without doing it, is told to do it (once)",
          cx.count("you said what you'd do next") == 1 and "Let me commit it now." in cx, cx[-600:])


@section("lore-files", needs=["setup"])
def sec_lore_files():
    # With the field lore, the always-shown files are smaller, and say that the world's facts belong in the lore
    open(hs + "/s1/MEMORY.md", "w").write("".join(f"- note {i}: " + "y" * 120 + "\n" for i in range(70)))   # ~9 KB
    run("chat", "s1", input="and now?\n")
    sp = ctx(hs + "/s1")[0]["content"]
    check("[lore] with the field lore, memory's limit is smaller (8 KB, not 24) and says to move facts to the lore",
          "your memory is 9" in sp and "past its 8 KB limit" in sp and "belong in the field lore" in sp
          and "Keep here only what's yours" in sp, sp[-2500:])


@section("librarian-moved", needs=["lore"])
def sec_librarian_moved():
    # The librarian's MOVED lines come out of memory, but only what it really filed and what's really there
    import hobkin as hb
    open(hs + "/s1/MEMORY.md", "w").write("- working for Pat on the SSP\n- widget builds with make, 20 min suite\n"
                                          "- the NAS is at nas01\n")
    import types
    stub = types.SimpleNamespace(p=lambda f: hs + "/s1/" + f, lore=lore, logged=[])
    stub.log = lambda who, text: stub.logged.append(text)
    gone = hb.Agent.moved_to_lore(stub, "REPORT: updated repo/widget/build\n"
                                      "MOVED: repo/widget/build | - widget builds with make, 20 min suite\n"
                                      "MOVED: env/nas | - the NAS is at nas01\n"            # not filed: stays
                                      "MOVED: repo/widget/build | - a line that isn't there\n")
    check("[lore] the librarian's MOVED lines leave memory only when filed and still there word for word",
          gone == ["repo/widget/build: - widget builds with make, 20 min suite"]
          and open(hs + "/s1/MEMORY.md").read() == "- working for Pat on the SSP\n- the NAS is at nas01\n", gone)
    open(hs + "/s1/MEMORY.md", "w").write("")


@section("librarian-compaction", needs=["setup"])
def sec_librarian_compaction():
    # Free mode: no librarian at compaction (strong models do as well searching the raw history themselves)
    def librarians():
        import glob
        return sum(open(f, errors="replace").read().count("librarian (brownie #")
                   for f in [hs + "/s1/out"] + glob.glob(hs + "/s1/archive/out-*.log"))
    before = librarians()
    run("chat", "s1", input="/compact\n")
    time.sleep(1.5)
    check("[lore] in free mode, compaction sends no librarian", librarians() == before, open(hs + "/s1/out").read()[-600:])
    # Guided mode: compaction hands the conversation to a librarian brownie, in the background, its report only logged
    run("chat", "s1", input="/guided on\n")
    run("chat", "s1", input="/compact\n")
    for _ in polls(30, 0.05):
        if librarians() > before: break
        time.sleep(0.05)
    out = open(hs + "/s1/out").read()
    check("[lore] in guided mode, at compaction a librarian brownie gets the note, and reports to the log, not the agent",
          librarians() > before and not any("a brownie you sent reports back" in json.dumps(m) for m in ctx(hs + "/s1")),
          out[-800:])
    run("chat", "s1", input="/guided off\n")


@section("lore-tidy", needs=["lore"])
def sec_lore_tidy():
    # The lore's own tidy: once it has 10 topics, an idle hobkin has a librarian brownie tidy it (the first time at once)
    for i in range(10):
        lore.remember(f"tools/thing{i}", f"Thing {i} is used for job number {i} by the night shift.", overlap_ok=True)
    run("chat", "s1", input="anything new?\n")
    for _ in polls(30, 0.05):
        if "lore (brownie #" in open(hs + "/s1/out").read(): break
        time.sleep(0.05)
    import hobkin as hbt
    check("[lore] the tidy confirms, corrects or forgets old topics about hosts and tools with a quick look",
          "write it again unchanged" in hbt.LORE_TIDY and "Old topics" in hbt.LORE_TIDY, hbt.LORE_TIDY[-500:])
    check("[lore] the field lore gets a regular tidy by a librarian brownie, stamped so one hobkin a machine does it",
          "lore (brownie #" in open(hs + "/s1/out").read() and os.path.exists(hs + "/_shared/lore-tidied"),
          open(hs + "/s1/out").read()[-600:])


@section("stash", needs=["lore"])
def sec_stash():
    # Stash: to a folder store and back, onto another "machine" (another home)
    store = os.path.join(BASE, "stash-store")
    r = run("stash", "s1", store, "--keep-running")
    claim = json.load(open(store + "/s1/claim.json"))
    check("[stash] --keep-running: stashed, still running, claimed by this machine", r.returncode == 0
          and "stashed in" in r.stdout and os.uname().nodename == claim["host"], r.stdout + r.stderr)
    r = run("stash", "list", store)
    check("[stash] list says what's stashed and where it runs", "s1: 1 stash, latest" in r.stdout
          and "running on " + os.uname().nodename in r.stdout, r.stdout)
    h2 = os.path.join(BASE, "box2")
    env2 = {**env, "HOBKIN_HOME": h2}
    r = subprocess.run([sys.executable, HOB, "stash", "pop", "s1", store, "--no-start"], env=env2, capture_output=True,
                       text=True, timeout=60)
    names = os.listdir(h2 + "/s1")
    check("[stash] pop: the agent, its conversation and the field lore arrive; no keys or secrets",
          r.returncode == 0 and "context.jsonl" in names and "you've moved" in open(h2 + "/s1/queue").read()
          and lorewell.Living(h2 + "/_shared/field.lore.db").get("repo/widget/build")
          and not os.path.exists(h2 + "/_shared/keys") and "secrets.env" not in names, r.stdout + r.stderr)
    json.dump({"host": "another-box", "at": time.time()}, open(store + "/s1/claim.json", "w"))
    r = run("stash", "s1", store, "--auto")
    check("[stash] auto-stash after it was popped elsewhere: doesn't overwrite it, and says it moved (exit 3)",
          r.returncode == 3 and "popped on another-box" in r.stdout, r.stdout + r.stderr)
    run("send", "s1", "/stop")


@section("hearthboard", needs=["setup"])
def sec_hearthboard():
    # --hearthboard: join a board (the fake web server plays one); a bad token is refused before anything's written
    global ad                                         # the worker it makes: "board-projects" checks it too
    fake_web()
    r = run("--hearthboard", "http://127.0.0.1:48790/board", "hb-bad", "--no-service")
    check("[hearthboard] a token the board refuses stops it", r.returncode != 0 and "refused that token (HTTP 401)" in r.stderr,
          r.stdout + r.stderr)
    r = run("--hearthboard", "http://127.0.0.1:48790/board/", "hb-good", "--no-service", "--chat", input="hi board\n")
    ad = hs + "/worker-7"
    sec = open(ad + "/secrets.env").read() if os.path.exists(ad + "/secrets.env") else ""
    check("[hearthboard] joins: named after its board user, the board's skill and token its own",
          r.returncode == 0 and "joined http://127.0.0.1:48790/board as worker.7" in r.stdout
          and open(ad + "/skills/hearthboard/SKILL.md").read().startswith("---\nname: hearthboard")
          and not os.path.exists(hs + "/_shared/skills/hearthboard")
          and "HEARTHBOARD_TOKEN=hb-good" in sec and "hb-good" not in open(ad + "/config.json").read()
          and json.load(open(ad + "/config.json"))["chores"]["hearthboard"]["env"]["url"] == "HEARTHBOARD_URL"
          and oct(os.stat(ad + "/secrets.env").st_mode & 0o777) == "0o600", r.stdout + r.stderr + sec)
    check("[hearthboard] on the configured model, with hobkin waiting on the board and answering its chat (and saying so)",
          "hi board" in open(ad + "/context.jsonl").read() and "You're now a worker" in open(ad + "/context.jsonl").read()
          and "don't call /api/wait or /api/chat/inbox yourself" in open(ad + "/context.jsonl").read()
          and json.load(open(ad + "/config.json"))["inbox"]["deliver"] is True
          and json.load(open(ad + "/config.json"))["live"]["url"].endswith("/board/api/live")
          and "chat=0" in json.load(open(ad + "/config.json"))["wake"]["url"]
          and "/api/wait" in json.load(open(ad + "/config.json"))["wake"]["url"]
          and json.load(open(ad + "/config.json"))["inbox"]["url"].endswith("/api/chat/inbox?flat=1")
          and "hb-good" not in open(ad + "/context.jsonl").read(), r.stdout)
    check("[hearthboard] other agents here don't get the board's skill (s1 isn't a worker)",
          "You have no work system" in open(hs + "/s1/context.jsonl").read())


@section("setup-again", needs=["setup"])
def sec_setup_again():
    # A setup on a machine that's already set up changes nothing shared: the new model is that agent's own
    shared_before = open(hs + "/_shared/config.json").read()
    r = run("http://127.0.0.1:48702/v1", "fake-costly", "sk-other", "--no-service", "--id", "s2")
    acfg = json.load(open(hs + "/s2/config.json"))
    check("[setup] on an existing install, only the new agent gets the model; shared config and keys untouched",
          r.returncode == 0 and open(hs + "/_shared/config.json").read() == shared_before
          and acfg["model"] == "fake-costly" and open(acfg["models"]["fake-costly"]["key_file"]).read().strip() == "sk-other"
          and acfg["models"]["fake-costly"]["key_file"].startswith(hs + "/s2/")
          and json.load(open(hs + "/s2/state.json"))["model"].startswith("fake-costly"), r.stdout + r.stderr)
    run("send", "s2", "/stop")


@section("board-join-running", needs=["setup"])
def sec_board_join_running():
    # Two steps: an agent you already have (running) joins a board; it restarts in place and is told
    fake_web()
    r = run("http://127.0.0.1:48702/v1", "fake", "--no-service", "--id", "s3")
    ups = open(hs + "/s3/out").read().count(" up: ")
    r = run("--hearthboard", "http://127.0.0.1:48790/board", "hb-good", "--id", "s3")
    for _ in polls(20, 0.05):
        if "You're now a worker on the hearthboard" in open(hs + "/s3/context.jsonl").read(): break
        time.sleep(0.05)
    c3 = open(hs + "/s3/context.jsonl").read()
    check("[hearthboard] an agent you already have joins: restarted in place, conversation kept, and told",
          r.returncode == 0 and "an agent you already have (running)" in r.stdout and "restarted" in r.stdout
          and open(hs + "/s3/out").read().count(" up: ") > ups and os.path.exists(hs + "/s3/skills/hearthboard/SKILL.md")
          and "HEARTHBOARD_TOKEN=hb-good" in open(hs + "/s3/secrets.env").read()
          and "/api/wait" in json.load(open(hs + "/s3/config.json"))["wake"]["url"]
          and "You're now a worker on the hearthboard at http://127.0.0.1:48790/board, as worker.7" in c3, r.stdout + r.stderr)
    run("send", "s3", "/stop")


@section("board-projects", needs=["hearthboard"])
def sec_board_projects():
    # Projects: --project narrows a worker to some of its board projects, in its own config only; the board wait
    # asks for them, the wake names the ticket's project, and the heartbeat says which it serves
    shared_before = open(hs + "/_shared/config.json").read()
    r = run("--hearthboard", "http://127.0.0.1:48790/board", "hb-good", "--project", "records", "--id", "s4", "--no-service")
    s4 = json.load(open(hs + "/s4/config.json"))
    check("[hearthboard] --project: the worker's own config says which projects; the shared config is untouched",
          r.returncode == 0 and s4.get("projects") == ["records"] and "project=records" in s4["wake"]["url"]
          and open(hs + "/_shared/config.json").read() == shared_before, r.stdout + r.stderr + json.dumps(s4))
    told = lambda: "".join(json.dumps(m["content"], ensure_ascii=False) for m in ctx(hs + "/s4"))
    for _ in polls(20, 0.05):
        if 'File the records' in told(): break
        time.sleep(0.05)
    waits = json.loads(urllib.request.urlopen("http://127.0.0.1:48790/board/waits").read())
    check("[hearthboard] the board wait asks for its projects, and the wake names the ticket's project",
          any("project=records" in w for w in waits) and 'File the records' in told()
          and '\\"project\\": \\"records\\"' in told(), told()[-600:])
    from types import SimpleNamespace
    import hobkin as hbk
    idle = lambda cfg: hbk.Agent.duty(SimpleNamespace(paused=False, stop=False, waiting_note=None, working=False, state={},
                                                      cfg=cfg))
    check("[hearthboard] the heartbeat says which projects it serves",
          idle({"wake": {"url": "x"}, "projects": ["records", "legal"]}) == "on duty, waiting on the work system (projects: records, legal)"
          and idle({"wake": {"url": "x"}}) == "on duty, waiting on the work system")
    check("[hearthboard] without --project, the wait covers all its projects (as before)",
          "project=" in json.load(open(ad + "/config.json"))["wake"]["url"]
          and not any(w.endswith("project=records") and "worker" in w for w in waits)
          and "projects" not in json.load(open(ad + "/config.json")))
    check("[hearthboard] the board's skill is saved byte for byte",
          open(hs + "/s4/skills/hearthboard/SKILL.md").read() == "---\nname: hearthboard\ndescription: Work with the board\n---\n# Board skill\n")
    run("send", "s4", "/stop")
    run("send", "worker-7", "/stop")
    for _ in polls(10, 0.05):
        if json.load(open(ad + "/state.json")).get("status") == "stopped": break
        time.sleep(0.05)
    for _ in polls(10, 0.05):
        if json.load(open(hs + "/s1/state.json")).get("status") == "stopped": break
        time.sleep(0.05)



@section("safe-mode")
def sec_safe_mode():
    # safe mode: Landlock keeps commands' writes in the workspace, with no TCP (where the kernel has it)
    import hobkin as hbk
    abi = hbk.landlock_abi()
    h = home("safe", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None, "safe_mode": True})
    if not abi:
        env = {**os.environ, "HOBKIN_HOME": h, "TESTKEY": "test-key"}
        r = subprocess.run([sys.executable, HOB, "guard"], env=env, capture_output=True, text=True, timeout=30)
        check("[safe] no Landlock here: safe mode refuses to start", r.returncode != 0 and "needs Landlock" in r.stderr, r.stderr)
    else:
        p, aid, d = start(h, "guard")
        out = open(d + "/out").read()
        check(f"[safe] says what this kernel's Landlock (v{abi}) covers", "safe mode: Landlock v" in out, out[-500:])
        def bash(cmd, marker):                            # waits for the marker in the command's output
            seen = open(d + "/out").read().count("\n    " + marker)
            say(d, "run: " + cmd)
            for _ in polls(10, 0.02):
                if open(d + "/out").read().count("\n    " + marker) > seen: break
                time.sleep(0.02)
            return open(d + "/out").read().rsplit("$> " + cmd, 1)[-1]
        outside = os.path.join(BASE, "safe-outside.txt")
        bash("echo in > inside.txt; echo out > " + outside + "; echo cfg >> $HOBKIN_DIR/config.json; echo mem >> $HOBKIN_MEMORY; echo done-1", "done-1")
        check("[safe] commands write in the workspace and memory, not outside or to their own config",
              open(d + "/work/inside.txt").read() == "in\n" and not os.path.exists(outside)
              and "cfg" not in read_or_empty(d + "/config.json") and "cfg" not in read_or_empty(h + "/_shared/config.json")
              and "mem" in open(d + "/MEMORY.md").read())
        bash("cd sub 2>/dev/null || mkdir sub; cd sub; export KEPT=yes; echo done-2", "done-2")
        tail = bash("echo KEPT=$KEPT in $PWD; echo done-3", "done-3")
        check("[safe] the shell still keeps its folder and variables", "KEPT=yes in " in tail and "/work/sub" in tail, tail[:300])
        if abi >= 4:
            tail = bash("(exec 3<>/dev/tcp/127.0.0.1/48701 && echo CONNECTED) 2>&1; echo done-4", "done-4")
            check("[safe] no TCP connections from commands", "CONNECTED" not in tail, tail[:300])
        say(d, 'call: write_file {"path": "' + outside + '", "content": "x"}'); wait_for(d, "Not written: safe mode")
        check("[safe] write_file can't write outside the workspace either", not os.path.exists(outside))
        check("[safe] the agent is told how to work: read, then scripts for a human that log what they find",
              "write it as a script for a human" in open(d + "/context.jsonl").read()
              and "read the log in `for-review/logs/` yourself" in open(d + "/context.jsonl").read())
        p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("inbox-front-desk")
def sec_inbox_front_desk():
    # the front desk and a board's chat (the inbox): a message there is answered during a command, and posted back
    fake_web()
    h = home("inboxdesk", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None})
    os.makedirs(h + "/desk")
    json.dump({"inbox": {"url": "http://127.0.0.1:48790/board/api/chat/inbox", "reply": "http://127.0.0.1:48790/board/api/chat/{thread}/messages",
                         "headers": {"Authorization": "Bearer ${BOARD_TOKEN}"}, "every": 1}}, open(h + "/desk/config.json", "w"))
    open(h + "/desk/secrets.env", "w").write("BOARD_TOKEN=tok-9\n")
    p, aid, d = start(h, "desk")
    say(d, "run: sleep 5; echo built"); wait_for(d, "Done. Output was: built", 20)
    posted = json.loads(urllib.request.urlopen("http://127.0.0.1:48790/board/posted").read())
    check("[inbox] a board chat message is answered during the command and posted back, once, as text",
          len(posted) == 1 and posted[0]["path"] == "/board/api/chat/7/messages" and posted[0]["type"].startswith("text/plain")
          and "FRONT DESK: still on it, re: is the build done?" in posted[0]["body"] and posted[0]["auth"] == "Bearer tok-9", posted)
    check("[inbox] the worker hears it", "frank wrote in chat (frank) and you answered straight away, posted there"
          in open(d + "/context.jsonl").read())
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("inbox-deliver")
def sec_inbox_deliver():
    # the board's chat like a terminal's (inbox deliver): listened to all the time, delivered at once, the reply
    # posted back; a note only marked read; mid-command, the front desk answers; and the live feed, secrets masked
    fake_web()
    h = home("board2", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None})
    os.makedirs(h + "/hb")
    B2 = "http://127.0.0.1:48790/hb2"
    json.dump({"inbox": {"url": B2 + "/api/chat/inbox?flat=1", "reply": B2 + "/api/chat/{thread}/messages",
                         "read": B2 + "/api/chat/{thread}/read", "headers": {"Authorization": "Bearer ${BOARD_TOKEN}"},
                         "deliver": True, "wait": 2, "every": 1},
               "live": {"url": B2 + "/api/live", "headers": {"Authorization": "Bearer ${BOARD_TOKEN}"}}},
              open(h + "/hb/config.json", "w"))
    open(h + "/hb/secrets.env", "w").write("BOARD_TOKEN=tok-live-123456\n")
    p, aid, d = start(h, "hb")
    wait_for(d, "echo: is the build done?", 20)
    seen2 = lambda: json.loads(urllib.request.urlopen(B2 + "/seen").read())
    for _ in polls(10, 0.05):
        if seen2()["posted"]: break
        time.sleep(0.05)
    got = seen2()
    check("[board] its chat comes in at once and the agent's reply is posted to that conversation",
          [x["path"] for x in got["posted"]] == ["/hb2/api/chat/7/messages"] and got["posted"][0]["body"].startswith(
              "echo: is the build done?") and got["posted"][0]["auth"] == "Bearer tok-live-123456", got["posted"])
    c = open(d + "/context.jsonl").read()
    check("[board] it's told who wrote, where, and that its reply goes there; a note is only for reading (marked read)",
          "in the board's chat (frank)" in c and "what you say back is posted there" in c
          and "for reading; no reply needed" in c and "nightly is green" in c and got["read"] == ["/hb2/api/chat/8/read"], got)
    check("[board] the listener holds the request (wait, after the newest it has)",
          any("wait=2" in x and "after=6" in x for x in got["inbox"]), got["inbox"][-3:])
    say(d, "run: sleep 4; echo built")
    time.sleep(1.5)
    urllib.request.urlopen(urllib.request.Request(B2 + "/inject", data=json.dumps(
        {"id": 9, "thread": 7, "thread_name": "frank", "from": "frank", "text": "and the tests?", "needs_reply": True}).encode(),
        method="POST")).read()
    wait_for(d, "Done. Output was: built", 20)
    posted = [x["body"] for x in seen2()["posted"]]
    check("[board] mid-command, the front desk answers it and posts that", any(b.startswith("FRONT DESK: still on it, re: "
          "and the tests?") for b in posted) and "frank wrote in the board's chat (frank)" in open(d + "/context.jsonl").read(), posted)
    for _ in polls(10, 0.05):
        lines = [l for x in seen2()["live"] for l in x["body"]["lines"]]
        if any("echo: is the build done?" in l for l in lines): break
        time.sleep(0.05)
    live = seen2()["live"]
    lines = [l for x in live for l in x["body"]["lines"]]
    check("[live] what it says goes to the live feed as chat shows it: messages and replies, no tool calls",
          any("frank (board)> is the build done?" in l for l in lines) and any("hb> echo: is the build done?" in l for l in lines)
          and not any("$> sleep 4" in l for l in lines) and live[-1]["auth"] == "Bearer tok-live-123456"
          and "status" in live[-1]["body"], lines[-8:])
    check("[live] secrets never go out in it", not any("tok-live-123456" in l for l in lines)
          and any("<secret>" in l for l in lines), [l for l in lines if "token" in l])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("board-old-setup")
def sec_board_old_setup():
    # an agent that joined its board with an older hobkin is told, at start, how to set it up as this one does
    fake_web()
    h = home("oldboard", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None})
    os.makedirs(h + "/old")
    json.dump({"chores": {"hearthboard": {"settings": {"url": "http://127.0.0.1:48790/board"}}},
               "inbox": {"url": "http://127.0.0.1:48790/board/api/chat/inbox?flat=1", "reply": "x/{thread}"}},
              open(h + "/old/config.json", "w"))
    p, aid, d = start(h, "old")
    wait_for(d, "talk: echo")                        # the notice comes after "up", just before this line
    check("[board] an agent with older board settings is told how to update them",
          "joined its board with an older hobkin" in open(d + "/out").read()
          and "hobkin --hearthboard http://127.0.0.1:48790/board TOKEN --id old" in open(d + "/out").read(),
          open(d + "/out").read()[-600:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("heartbeat")
def sec_heartbeat():
    # heartbeat: on duty (working, or a wake-up scheduled) prints to stdout; waiting for a message is silent
    h = home("beat", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"heartbeat_seconds": 1, "idle_prompt": None})
    log = os.path.join(BASE, "beat-stdout.txt")
    p = subprocess.Popen([sys.executable, HOB, "beat1"], env={**os.environ, "HOBKIN_HOME": h, "TESTKEY": "test-key"},
                         stdout=open(log, "w"), stderr=subprocess.STDOUT); procs.append(p)
    d = os.path.join(h, "beat1")
    for _ in polls(5, 0.02):
        if os.path.exists(d + "/out") and "up:" in open(d + "/out").read(): break
        time.sleep(0.02)
    beats = lambda: [l for l in open(log).read().splitlines() if "hobkin beat1 active:" in l]
    time.sleep(3)
    check("[heartbeat] silent while only a message can wake it", beats() == [], beats())
    say(d, "run: sleep 4; echo slept-for-beat"); wait_for(d, "Done. Output was: slept-for-beat", 20)
    check("[heartbeat] 'working' while it works", any(l.endswith("active: working") for l in beats()), beats())
    say(d, 'call: remind {"message": "check the queue", "in": "2h"}'); wait_for(d, "Reminder #1 set for", file="context.jsonl")
    time.sleep(3)
    check("[heartbeat] 'on duty' with a reminder coming", any("on duty, next check in" in l and "(reminder #1)" in l for l in beats()), beats()[-3:])
    say(d, "/pause"); time.sleep(1.5); n = len(beats()); time.sleep(3)
    check("[heartbeat] silent when paused", len(beats()) == n, beats()[-3:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("break-glass")
def sec_break_glass():
    # break glass: lifted brakes, the timeline, extensions (by command and by config edit) alerted, --off ends properly
    import hobkin as hbk; abi = hbk.landlock_abi()
    alerts_file = os.path.join(BASE, "glass-alerts.txt")
    h = home("glass", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None, "alert_command": f'echo "$HOBKIN_ALERT" >> {alerts_file}',
              "announce_first": {"push to main": r"git push origin main"}})
    os.makedirs(h + "/ops"); json.dump({"safe_mode": True} if abi else {}, open(h + "/ops/config.json", "w"))
    p, aid, d = start(h, "ops")
    genv = {**os.environ, "HOBKIN_HOME": h, "TESTKEY": "test-key"}
    def glass(*a): return subprocess.run([sys.executable, HOB, "breakglass", "ops", *a], env=genv, capture_output=True, text=True, timeout=150)
    def alerts(): return read_or_empty(alerts_file)
    def timeline(): return read_or_empty(next((os.path.join(d, "work", f) for f in os.listdir(d + "/work") if f.startswith("incident-")), ""))
    def ups(): return open(d + "/out").read().count("break-glass mode: on until")
    r = glass("db down", "--for", "1h"); wait_for(d, "break-glass mode: on until")
    check("[glass] on: alerted, and the prompt says it's an incident", "break-glass mode ON until" in alerts()
          and "Break glass: an incident" in ctx(d)[0]["content"], r.stdout + r.stderr + alerts())
    if abi:
        outside = os.path.join(BASE, "glass-outside.txt")
        say(d, f"run: echo fix > {outside}; echo wrote-outside"); wait_for(d, "Done. Output was: wrote-outside")
        check("[glass] safe mode lifted: writes outside the workspace", os.path.exists(outside))
    say(d, "run: echo git push origin main"); wait_for(d, "Done. Output was: git push origin main")
    check("[glass] nothing waits to be announced", "outward-facing" not in open(d + "/context.jsonl").read())
    check("[glass] hobkin's timeline: commands, what it said, what it was told",
          "echo git push origin main" in timeline() and "said:" in timeline() and "told: [message from" in timeline(), timeline()[-800:])
    glass("db down", "--for", "2h")
    for _ in polls(10, 0.05):
        if "(extension 1)" in alerts(): break
        time.sleep(0.05)
    g = json.load(open(d + "/config.json"))["break_glass"]
    check("[glass] an extension is counted, attributed and alerted", g.get("extensions") == 1 and g.get("extended_by")
          and "(extension 1)" in alerts(), (g, alerts()))
    g["until"] += 3600; json.dump({**json.load(open(d + "/config.json")), "break_glass": g}, open(d + "/config.json", "w"))
    n = ups(); say(d, "/restart")
    for _ in polls(20, 0.05):
        if ups() > n and "outside `hobkin breakglass`" in alerts(): break
        time.sleep(0.05)
    check("[glass] an edit of config.json's end time is alerted too", "outside `hobkin breakglass`" in alerts(), alerts())
    r = glass("--off"); wait_for(d, "break-glass mode has ended", 20, file="context.jsonl")
    for _ in polls(5, 0.02):
        if "break_glass" not in json.load(open(d + "/state.json")): break
        time.sleep(0.02)
    check("[glass] --off: timeline line, alert, summary asked (with MEMORY.md), state cleared",
          "ended (switched off)" in timeline() and "OFF (switched off)" in alerts()
          and "MEMORY.md" in json.dumps([m for m in ctx(d) if "break-glass mode has ended" in json.dumps(m)][0])
          and "break_glass" not in json.load(open(d + "/state.json")), (timeline()[-400:], alerts()))
    if abi:
        os.remove(outside)
        say(d, f"run: echo again > {outside}; echo tried-again"); wait_for(d, "\n    tried-again"); time.sleep(0.5)
        check("[glass] back in safe mode afterwards", not os.path.exists(outside))
    # time's up: it ends on its own
    glass("still flaky", "--for", "6s"); t0 = time.time(); wait_for(d, "break-glass mode ended", 30)
    check("[glass] it ends on time, not at the next idle check", time.time() - t0 < 15, time.time() - t0)
    wait_for(d, "time's up", 20, file="context.jsonl")
    check("[glass] it ends when time's up, and asks for the summary", "OFF (time's up)" in alerts(), alerts())
    # salvage: nothing said (and the incident that ran out is over, not extended); an extension keeps it;
    # a reason makes it an ordinary incident
    r = glass("--for", "1h"); wait_for(d, "salvage what can't be replaced", 20)
    g = json.load(open(d + "/config.json"))["break_glass"]
    check("[salvage] no reason: a new salvage, with its brief (and stashing itself) in the prompt", g.get("salvage") is True
          and not g.get("extensions")
          and "No guidance given: salvage" in ctx(d)[0]["content"] and "$HOBKIN_SELF stash" in ctx(d)[0]["content"], r.stdout + r.stderr)
    glass("--for", "2h"); g = json.load(open(d + "/config.json"))["break_glass"]
    check("[salvage] an extension with nothing said stays a salvage", g.get("salvage") is True and g.get("extensions") == 1, g)
    glass("disk full", "--for", "2h"); g = json.load(open(d + "/config.json"))["break_glass"]
    check("[salvage] a reason given makes it an ordinary incident", g["reason"] == "disk full" and "salvage" not in g, g)
    r = glass("disk full", "--for", "2h", "--chore", os.path.join(HERE, "chores", "demo"), "--set", "folder=" + BASE)
    for _ in polls(20, 0.05):
        if "## Your playbook" in ctx(d)[0]["content"]: break
        time.sleep(0.05)
    g = json.load(open(d + "/config.json"))["break_glass"]
    check("[glass] --chore: the chore is given, and named as the incident's playbook",
          g.get("playbook") == "demo" and "follow your **demo** chore" in ctx(d)[0]["content"]
          and "demo" in json.load(open(d + "/config.json"))["chores"], r.stdout + r.stderr)
    n = alerts().count("OFF (switched off)"); glass("--off")
    for _ in polls(20, 0.05):
        if alerts().count("OFF (switched off)") > n: break
        time.sleep(0.05)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)

    # a command that rewrites an agent's config.json stops on a broken one, and leaves it as it was
    os.makedirs(h + "/broken"); open(h + "/broken/config.json", "w").write('{"safe_mode": true,')
    r = subprocess.run([sys.executable, HOB, "breakglass", "broken", "db down"], env=genv, capture_output=True, text=True, timeout=30)
    check("[config] a broken config.json stops breakglass with a clear message, untouched",
          r.returncode != 0 and "isn't valid JSON" in r.stderr and "Traceback" not in r.stderr
          and open(h + "/broken/config.json").read() == '{"safe_mode": true,', r.stderr)



@section("break-glass-budget")
def sec_break_glass_budget():
    # break glass has its own budget: an incident's spending doesn't pause the agent afterwards
    h = home("glassbudget", {"api": "openai", "base_url": "http://127.0.0.1:48702/v1", "model": "fake-costly", "key_env": "TESTKEY"},
             {"daily_budget_usd": 1.0, "idle_prompt": None})
    p, aid, d = start(h)
    genv = {**os.environ, "HOBKIN_HOME": h, "TESTKEY": "test-key"}
    subprocess.run([sys.executable, HOB, "breakglass", aid, "outage", "--for", "1h", "--budget", "none"], env=genv, capture_output=True, timeout=150)
    for word in ("one", "two", "three", "four", "five"):
        say(d, word); wait_for(d, f"echo: {word}")
    check("[glass budget] the incident's spending isn't the daily budget's", "budget" not in json.load(open(d + "/state.json")).get("status", ""))
    subprocess.run([sys.executable, HOB, "breakglass", aid, "--off"], env=genv, capture_output=True, timeout=150)
    say(d, "after"); wait_for(d, "echo: after", 20)
    check("[glass budget] and afterwards it isn't paused for it", "daily budget used up" not in open(d + "/out").read())
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("own-tools")
def sec_own_tools():
    # its own tools: work/tools/NAME/ with tool.json and an executable run; offered (here in the OpenAI shape), called, broken ones explained
    h = home("owntools", {"api": "openai", "base_url": "http://127.0.0.1:48702/v1", "model": "fake", "key_env": "TESTKEY"}, {"idle_prompt": None})
    p, aid, d = start(h)
    t = d + "/work/tools"
    os.makedirs(t + "/strum"); os.makedirs(t + "/broken"); os.makedirs(t + "/bash"); os.makedirs(t + "/hold"); os.makedirs(t + "/noexec")
    spec = {"description": "Strum a chord on the synth", "input_schema": {"type": "object", "properties": {"chord": {"type": "string"}}}}
    json.dump(spec, open(t + "/strum/tool.json", "w"))
    open(t + "/strum/run", "w").write("#!/usr/bin/env python3\nimport json, os, sys\nprint('strummed', json.load(sys.stdin)['chord'], 'in', os.path.basename(os.getcwd()))\n")
    os.chmod(t + "/strum/run", 0o755)
    open(t + "/broken/tool.json", "w").write("{")
    json.dump(spec, open(t + "/bash/tool.json", "w")); json.dump(spec, open(t + "/noexec/tool.json", "w"))
    json.dump(spec, open(t + "/hold/tool.json", "w")); open(t + "/hold/run", "w").write("#!/bin/sh\necho mine\n"); os.chmod(t + "/hold/run", 0o755); open(t + "/noexec/run", "w").write("echo hi\n")
    say(d, "run: mkdir -p songs && cd songs"); wait_for(d, "now in songs/")
    say(d, 'call: strum {"chord": "E minor"}'); wait_for(d, "Done. Output was: strummed E minor in songs")
    body = [json.loads(l)["body"] for l in open(LOG) if '"path"' in l and '"strum"' in l][-1]
    check("[own tools] offered in the API's shape, run with its input in the shell's folder",
          any(x.get("function", {}).get("name") == "strum" for x in body["tools"]), [x.get("function", {}).get("name") for x in body["tools"]])
    sysp = ctx(d)[0]["content"]
    check("[own tools] the ones that can't be offered are listed with why", "tools/broken: not offered: tool.json isn't valid JSON" in sysp
          and "tools/bash: not offered: that's the name of a built-in tool" in sysp
          and "tools/hold: not offered: that's the name of a built-in tool" in sysp and "tools/noexec: not offered: it has no executable `run`" in sysp, sysp[-900:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("stash-file")
def sec_stash_file():
    # An agent stashes itself into a file (as break glass's salvage does): no secrets, and it starts anywhere
    h = home("pack", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY",
                      "headers": {"X-Auth": "header-secret"}}, {"idle_prompt": None})
    cfg_path = h + "/_shared/config.json"; cfg = json.load(open(cfg_path))
    cfg["models"]["m"]["key_file"] = h + "/model.key"; json.dump(cfg, open(cfg_path, "w"))
    open(h + "/model.key", "w").write("file-secret\n")
    p, aid, d = start(h)
    open(d + "/secrets.env", "w").write("AWS_SECRET=very-secret\n")
    open(d + "/MEMORY.md", "w").write("Found: the orders db, dumped to s3://acme-backups/salvage/\n")
    open(d + "/work/salvaged.bin", "wb").write(b"x" * (3 * 1024 * 1024))
    open(d + "/work/secret.bin", "wb").write(b"\x00\xffvery-secret")
    open(d + "/work/secret.py", "w").write('TOKEN = "file-secret"\n')
    open(d + "/work/keep.py", "w").write('print("unchanged")\n')
    open(d + "/work/code.py", "w").write('api_key = os.environ["X"]\ntoken = next(it)\nself.session_id = new_id()\n')
    open(d + "/work/records.jsonl", "w").write(
        '{"text":"-----BEGIN PRIVATE KEY-----"}\n{"text":"file-secret -----END PRIVATE KEY-----"}\n')
    say(d, "remember very-secret file-secret header-secret")   # values available to the stash process must not survive
    wait_for(d, "echo: remember very-secret file-secret header-secret")
    say(d, "run: python3 $HOBKIN_SELF stash $HOBKIN_ID $HOBKIN_WORK/out --keep-running --max-mb 2 && ls $HOBKIN_WORK/out/$HOBKIN_ID")
    wait_for(d, "Done. Output was")
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    import tarfile
    bundles = [n for n in os.listdir(d + "/work/out/" + aid) if n.endswith(".tar.gz")]
    check("[stash] an agent stashes itself with $HOBKIN_SELF (into a folder)", len(bundles) == 1, os.listdir(d + "/work/out"))
    bundle = os.path.join(d, "work/out", aid, bundles[0])
    tar = tarfile.open(bundle); names = tar.getnames()
    blob = b"".join(tar.extractfile(m).read() for m in tar.getmembers() if m.isfile())
    secrets = (b"very-secret", b"file-secret", b"header-secret")
    leaks = {s.decode(): [m.name for m in tar.getmembers() if m.isfile()
                          and s in tar.extractfile(m).read()] for s in secrets if s in blob}
    check("[stash] no secrets, keys or model headers; each file once; files over --max-mb left out",
          not leaks and len(names) == len(set(names))
          and not any(n.endswith(("secrets.env", "salvaged.bin", "/in", "/lock")) for n in names)
          and "hobkin.py" in names and "RESTORE.md" in names, leaks or names)
    restore = tar.extractfile("RESTORE.md").read().decode()
    check("[stash] RESTORE.md says how to start it and what was left out", "stash pop " + bundles[0] in restore
          and "--id " + aid in restore and "salvaged.bin" in restore, restore)
    check("[stash] a binary containing possible secret material is left out and named, not shipped corrupted",
          not any(n.endswith("secret.bin") for n in names) and "secret.bin" in restore
          and "binary file contained possible secret material" in restore, (names, restore))
    check("[stash] source that would be altered is omitted; clean source stays byte-identical",
          not any(n.endswith("secret.py") for n in names) and "secret.py" in restore
          and tar.extractfile("agent/work/keep.py").read() == b'print("unchanged")\n', (names, restore))
    check("[stash] code that only looks like it holds a secret (token = next(it)) stays, byte for byte: exact values only",
          tar.extractfile("agent/work/code.py").read() == b'api_key = os.environ["X"]\ntoken = next(it)\nself.session_id = new_id()\n', names)
    record_lines = tar.extractfile("agent/work/records.jsonl").read().decode().splitlines()
    check("[stash] JSONL redaction never collapses records and every result remains valid JSON",
          len(record_lines) == 2 and all(isinstance(json.loads(line), dict) for line in record_lines)
          and "BEGIN PRIVATE KEY" in record_lines[0] and "END PRIVATE KEY" in record_lines[1], record_lines)
    top = os.path.join(BASE, "restored"); os.makedirs(top)
    tar.extract("hobkin.py", top)
    renv = {**os.environ, "HOBKIN_HOME": top + "/home"}
    r = subprocess.run([sys.executable, top + "/hobkin.py", "stash", "pop", bundle, "--no-start"], env=renv,
                       capture_output=True, text=True, timeout=60)
    check("[stash] pop FILE: a stash file itself, without a store", r.returncode == 0 and os.path.isdir(top + "/home/" + aid),
          r.stdout + r.stderr)
    r = subprocess.run([sys.executable, top + "/hobkin.py", "http://127.0.0.1:48701", "fake", "test-key", "--id", aid, "--no-service",
                        "--api", "anthropic"], env=renv, capture_output=True, text=True, timeout=60)
    rd = top + "/home/" + aid
    try:
        wait_for(rd, "agent> echo:")
        until(lambda: any("you've moved" in json.dumps(m) and "answer from those" in json.dumps(m) for m in ctx(rd)), 30)
        c = ctx(rd)
        check("[stash] the restored copy starts with its memory, told it moved and to answer from what it saved",
              "the orders db" in c[0]["content"] and any("you've moved" in json.dumps(m) and "answer from those" in json.dumps(m)
                                                        for m in c[1:]), r.stdout + r.stderr)
        check("[self] it knows hobkin's family: lorewell and eaveswatch, and how to install them",
              "**lorewell** (`" in c[0]["content"] and "**eaveswatch** (`" in c[0]["content"]
              and "pip install" in c[0]["content"], c[0]["content"][-1500:])
        made = [m for f in (rd + "/config.json", top + "/home/_shared/config.json") if os.path.exists(f)
                for m in (json.load(open(f)).get("models") or {}).values()
                if m.get("api") == "anthropic" and str(m.get("key_file", "")).startswith(top + "/home/")]   # setup's own
        check("[max_tokens] setup writes max_output_tokens into a new Anthropic-style model entry, where it shows",
              made and all(m.get("max_output_tokens") == 32000 for m in made), made)
    finally:
        subprocess.run([sys.executable, top + "/hobkin.py", "send", aid, "/stop"], env=renv)



@section("shared-incident")
def sec_shared_incident():
    # a shared incident: --with joins them; each sees the other's work; a teammate's hold stops a command once
    import hobkin as hbk
    alerts_file = os.path.join(BASE, "team-alerts.txt")
    h = home("team", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None, "alert_command": f'echo "$HOBKIN_ALERT" >> {alerts_file}'})
    pf, _, df = start(h, "fixer"); ps, _, ds = start(h, "saver")
    tenv = {**os.environ, "HOBKIN_HOME": h, "TESTKEY": "test-key"}
    def hob_(*a): return subprocess.run([sys.executable, HOB, *a], env=tenv, capture_output=True, text=True, timeout=150)
    hob_("breakglass", "fixer", "api returning 500s", "--for", "1h")
    r = hob_("breakglass", "saver", "--for", "1h", "--with", "fixer")
    gf, gs = (json.load(open(x + "/config.json"))["break_glass"] for x in (df, ds))
    check("[team] --with: one incident; the salvager salvages, the fixer keeps its reason and joins",
          gf.get("incident") and gf.get("incident") == gs.get("incident") and gs.get("salvage") and gf["reason"] == "api returning 500s"
          and "joins incident" in r.stdout, r.stdout + r.stderr)
    wait_for(df, "Others on this incident", 20, file="context.jsonl")
    say(ds, 'call: hold {"what": "dumping the orders db: do not restart postgres", "match": "restart postgres"}')
    wait_for(ds, "Hold #1 set", file="context.jsonl")
    check("[team] each is told who else is on it, with their timeline", "**saver**: salvage; its timeline: " + ds in ctx(df)[0]["content"]
          and "**fixer**: api returning 500s" in ctx(ds)[0]["content"], ctx(df)[0]["content"][-700:])
    check("[team] the hold tool is offered only on a shared incident",
          '"name": "hold"' in [l for l in open(LOG) if '"path"' in l][-1])
    say(df, "run: echo restart postgres > restarted.txt"); wait_for(df, "has a hold on this", file="context.jsonl")
    check("[team] a teammate's hold stops a matching command once, and says whose and why",
          not os.path.exists(df + "/work/restarted.txt") and "dumping the orders db" in json.dumps(last_results(df)))
    check("[team] the fixer hears what the salvager did since its last look",
          "on this incident since your last look" in json.dumps(last_results(df)) and "hold #1: dumping the orders db" in json.dumps(last_results(df)),
          json.dumps(last_results(df))[:600])
    n = open(df + "/out").read().count("Done. Output was")
    say(df, "run: echo restart postgres > restarted.txt")
    for _ in polls(10, 0.02):
        if open(df + "/out").read().count("Done. Output was") > n: break
        time.sleep(0.02)
    for _ in polls(5, 0.02):
        if os.path.exists(df + "/work/restarted.txt") and "overrode saver's hold #1" in read_or_empty(alerts_file): break
        time.sleep(0.02)
    check("[team] the same command again goes through, alerted and on the record",
          os.path.exists(df + "/work/restarted.txt") and "overrode saver's hold #1" in read_or_empty(alerts_file), read_or_empty(alerts_file))
    wait_for(df, "Done. Output was: [exit code 0", file="out")     # the override's command has finished (no front desk)
    say(df, "run: echo sudo rm -rf /var/lib/old"); wait_for(df, "Done. Output was: sudo rm", file="out")
    r = hob_("watch", "fixer", "--once")
    w = r.stdout
    check("[watch] one screen: the whole incident from one id, both banners, the holds",
          "incident " + gf["incident"] in w and " BREAK GLASS " in w and " SALVAGE " in w and "NO APPROVALS" in w
          and "acting as" in w and "#1 saver: dumping the orders db" in w, w + r.stderr)
    check("[watch] one feed: commands, holds, overrides; risky-looking commands flagged; totals",
          "saver" in w and "OVERRODE saver's hold #1" in w and "looks like: privileged, deletes" in w
          and "1 holds overridden" in w and "\x1b[" not in w, w)
    check("[watch] risky() guesses from the command line", hbk.risky("sudo systemctl restart nginx") == ["privileged", "service change"]
          and hbk.risky("aws s3 cp dump.sql s3://b/") == ["leaves the machine"] and hbk.risky("ls -la > /dev/null") == [])
    hob_("breakglass", "saver", "--off")
    for _ in polls(20, 0.05):
        if json.load(open(os.path.join(h, "_incidents", gf["incident"], "holds.json"))) == []: break
        time.sleep(0.05)
    check("[team] its holds are released when it's over",
          json.load(open(os.path.join(h, "_incidents", gf["incident"], "holds.json"))) == [])
    r = hob_("watch", "--once")
    check("[watch] with no one named: whoever is in break-glass mode", "fixer" in r.stdout and " SALVAGE " not in r.stdout, r.stdout)
    pf.send_signal(signal.SIGTERM); ps.send_signal(signal.SIGTERM); pf.wait(STOP_TIMEOUT); ps.wait(STOP_TIMEOUT)



@section("max-tokens")
def sec_max_tokens():
    # OpenAI style: max_tokens is sent only when the model's own entry sets max_output_tokens. Anthropic style
    # always sends it (the API requires it): the entry's, else 32000, capped at what the API says (the fake: 4096).
    # A top-level max_output_tokens isn't used, and says so. An Anthropic base_url ending in /v1 has it dropped.
    for api, port, extra, top, want in (("openai", 48702, {}, {}, None), ("openai", 48702, {"max_output_tokens": 3000}, {}, 3000),
                                        ("anthropic", 48701, {}, {}, 4096), ("anthropic", 48701, {"max_output_tokens": 3000}, {}, 3000),
                                        ("anthropic", 48701, {}, {"max_output_tokens": 3000}, 4096)):
        base = f"http://127.0.0.1:{port}" + ("/v1" if api == "openai" or not extra else "")
        h = home(f"maxtok-{api}-{bool(extra)}-{bool(top)}", {"api": api, "base_url": base, "model": "fake", "key_env": "TESTKEY", **extra},
                 {"idle_prompt": None, **top})
        p, aid, d = start(h)
        say(d, f"maxtok {aid}"); wait_for(d, f"echo: maxtok {aid}")
        body = [json.loads(l)["body"] for l in open(LOG) if f"maxtok {aid}" in l][-1]
        how = " with max_output_tokens in the model's entry" if extra else " with it only at the top level" if top else ""
        check(f"[max_tokens] {api}{how}: " + (f"sent as {want}" if want else "not sent"),
              body.get("max_tokens") == want
              and (not top or "max_output_tokens at the top level isn't used" in open(d + "/out").read()),
              {k: v for k, v in body.items() if k != "messages" and k != "tools" and k != "system"})
        p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("replies")
def sec_replies():
    # an empty reply is asked again, never shown as "(no reply)"
    h = home("replies", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None})
    p, aid, d = start(h)
    say(d, "empty-reply please"); wait_for(d, "echo: empty-reply please")
    out = open(d + "/out").read()
    check("[replies] an empty reply is asked again, quietly", "asking again (1 of 2)" in out and "asking again (2 of 2)" in out
          and "(no reply)" not in out and "(no reply)" not in open(d + "/context.jsonl").read(), out[-600:])
    say(d, "always-empty please"); wait_for(d, "three times running; waiting for a message")
    say(d, "and now?"); wait_for(d, "echo: always-empty please")
    check("[replies] three empty in a row: it waits, and the next message carries on (roles still alternate)",
          "INVALID" not in open(LOG).read())
    # a paste: lines that arrive together are one message, and it says so; a command leading the burst runs, one
    # among the pasted lines is just text
    before = open(d + "/out").read().count("command /status")
    say(d, "/status\npasted one\npasted two\n/status\npasted three"); wait_for(d, "echo: pasted one")
    out = open(d + "/out").read()
    check("[paste] several lines at once: one message, noted; a leading command runs, one among them is text",
          "(4 lines, sent as one message)" in out and out.count("command /status") == before + 1
          and out.count("echo: pasted one") == 1
          and any("pasted one" in json.dumps(m) and "pasted three" in json.dumps(m) and "/status" in json.dumps(m)
                  for m in ctx(d) if m["role"] == "user"), out[-800:])
    # commands work while the model thinks (the call runs in a thread), and chat shows a spinner meanwhile
    say(d, "slow:4 think hard"); wait_for(d, "operator> slow:4 think hard"); time.sleep(0.5)
    say(d, "/status"); wait_for(d, "echo: slow:4 think hard", 20)
    out = open(d + "/out").read()
    check("[commands] answered while the model is still thinking", out.index("command /status") < out.index("echo: slow:4 think hard"), out[-600:])
    import pty
    pid, fd = pty.fork()
    if pid == 0:
        os.environ.update({"HOBKIN_HOME": h, "TERM": "xterm"})
        os.execv(sys.executable, [sys.executable, HOB, "chat"])          # no name: the only one running
    buf = b""
    def pump(until, t=20):
        nonlocal buf
        end = time.time() + t
        while time.time() < end and not until(buf):
            if select.select([fd], [], [], 0.2)[0]:
                try: buf += os.read(fd, 4096)
                except OSError: break
        return buf
    pump(lambda b: b"chatting with" in b)
    os.write(fd, b"slow:3 spin for me\n")
    pump(lambda b: b"echo: slow:3 spin for me" in b)
    check("[chat] no name: the only running hobkin", f"chatting with {aid}".encode() in buf, buf[-300:])
    check("[chat] the plain chat says when it starts working", f"· {aid} is working".encode() in buf, buf[-600:])
    for ch in "hello wo":                                      # typing while a reply lands: what you typed is intact
        os.write(fd, ch.encode()); time.sleep(0.05)
    subprocess.Popen([sys.executable, HOB, "send", aid, "landing mid-typing"], env={**os.environ, "HOBKIN_HOME": h},
                     stdout=subprocess.DEVNULL)
    pump(lambda b: b"echo: landing mid-typing" in b); time.sleep(0.3)
    os.write(fd, b"rld\r")
    wait_for(d, "operator> hello world")
    check("[chat] a reply landing mid-line leaves what you typed intact", "operator> hello world" in open(d + "/out").read())
    os.write(fd, b"\x04"); os.waitpid(pid, 0)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("model-while-limited")
def sec_model_while_limited():
    # /model while rate limited: it switches now, instead of waiting the limit out first
    mock(48706, 100000)
    h = home("ratemodel", {"api": "anthropic", "base_url": "http://127.0.0.1:48706", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None, "models": {"m": {"api": "anthropic", "base_url": "http://127.0.0.1:48706", "model": "fake", "key_env": "TESTKEY"},
                                              "n": {"api": "openai", "base_url": "http://127.0.0.1:48702/v1", "model": "fake", "key_env": "TESTKEY"}}})
    p, aid, d = start(h)
    say(d, "ratelimit@48706:120:header now"); wait_for(d, "rate limited by the API")
    t0 = time.time(); say(d, "/model n"); wait_for(d, "echo: ratelimit@48706:120:header now", 20)
    check("[commands] /model during a rate-limit wait switches now", time.time() - t0 < 15
          and json.load(open(d + "/state.json"))["model"].startswith("n "), open(d + "/out").read()[-500:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("chat-several")
def sec_chat_several():
    # hobkin chat with several running: an idle one, and it says who else is running
    h = home("pick", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"}, {"idle_prompt": None})
    p1, a1, d1 = start(h, "alpha"); p2, a2, d2 = start(h, "beta")
    say(d1, "slow:6 busy"); wait_for(d1, "operator> slow:6 busy"); time.sleep(0.5)
    r = subprocess.run([sys.executable, HOB, "chat"], input="hi\n", env={**os.environ, "HOBKIN_HOME": h}, capture_output=True, text=True, timeout=30)
    check("[chat] no name, several running: an idle one, and the others named", "-- beta, of the 2 running (also: alpha" in r.stdout
          and "beta> echo: hi" in r.stdout, r.stdout + r.stderr)
    # purge: asks first, refuses anything that isn't only hobkin's, then stops agents and deletes the folder
    penv = {**os.environ, "HOBKIN_HOME": h}
    r = subprocess.run([sys.executable, HOB, "purge"], input="", env=penv, capture_output=True, text=True, timeout=30)
    check("[purge] not without --yes or a terminal to ask in", r.returncode != 0 and "without --yes" in r.stderr and os.path.isdir(h), r.stderr)
    open(h + "/my-notes.txt", "w").write("not hobkin's")
    r = subprocess.run([sys.executable, HOB, "purge", "--yes"], env=penv, capture_output=True, text=True, timeout=30)
    check("[purge] refuses a folder that holds anything else", r.returncode != 0 and "my-notes.txt" in r.stderr and os.path.isdir(h + "/alpha"), r.stderr)
    os.remove(h + "/my-notes.txt")
    r = subprocess.run([sys.executable, HOB, "purge", "--yes"], env=penv, capture_output=True, text=True, timeout=60)
    p1.wait(STOP_TIMEOUT); p2.wait(STOP_TIMEOUT)
    check("[purge] stops the running agents and deletes the folder", not os.path.exists(h) and "alpha: stopped" in r.stdout
          and "beta: stopped" in r.stdout and p1.returncode is not None and p2.returncode is not None, r.stdout + r.stderr)



@section("notify")
def sec_notify():
    # notify: a tool offered only when alert_command is set, rate-limited so it can't flood
    notify_log = os.path.join(BASE, "notify.txt")
    h = home("notify", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None, "alert_command": f'echo "$HOBKIN_ALERT" >> {notify_log}', "notify": {"min_gap": 0, "per_hour": 1}})
    p, aid, d = start(h)
    say(d, "hello"); wait_for(d, "echo: hello")
    body = [json.loads(l)["body"] for l in open(LOG) if '"path"' in l][-1]
    check("[notify] offered only when alert_command is set", "notify" in [t["name"] for t in body["tools"]])
    def notifies(): return read_or_empty(notify_log).count("hobkin ")
    say(d, 'call: notify {"message": "disk almost full on web-1"}')
    for _ in polls(10, 0.02):
        if notifies() >= 1: break
        time.sleep(0.02)
    check("[notify] goes through the alert channel, tagged with the agent",
          f"hobkin {aid}: disk almost full on web-1" in read_or_empty(notify_log))
    say(d, 'call: notify {"message": "over the cap"}'); wait_for(d, "the cap", 20, file="context.jsonl")
    time.sleep(1)
    check("[notify] the per-hour cap holds extra notifications back", notifies() == 1
          and "over the cap" not in read_or_empty(notify_log))
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    h2 = home("nonotify", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"}, {"idle_prompt": None})
    p2, a2, d2 = start(h2)
    say(d2, "hi"); wait_for(d2, "echo: hi")
    body2 = [json.loads(l)["body"] for l in open(LOG) if '"path"' in l and a2 in l][-1]
    check("[notify] no alert_command: no notify tool", "notify" not in [t["name"] for t in body2["tools"]])
    p2.send_signal(signal.SIGTERM); p2.wait(STOP_TIMEOUT)



@section("host")
def sec_host():
    # host: the agent works on another machine over ssh (a stand-in ssh here: another "home", none of our environment)
    remote_home = os.path.join(BASE, "remote-home")
    fake_ssh = f"{sys.executable} {os.path.join(HERE, 'fake_ssh.py')}"
    h = home("host", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None, "host": "web-1", "ssh": fake_ssh})
    os.makedirs(h + "/hoster/work/spells"); open(h + "/hoster/work/spells/hello.sh", "w").write("echo hello from $(hostname -s) $HOME\n")
    open(h + "/hoster/secrets.env", "w").write("DB_PASS=s3cret\n")
    p, aid, d = start(h, "hoster", FAKE_SSH_HOME=remote_home)
    rwork = os.path.join(remote_home, "hobkin-work", "hoster")
    check("[host] first contact: a workspace on the host, and the chore's spells copied there",
          "working on web-1: workspace " + rwork in open(d + "/out").read() and os.path.isfile(rwork + "/spells/hello.sh"),
          open(d + "/out").read()[-500:])
    say(d, "run: echo HOME=$HOME WORK=$HOBKIN_WORK DB=$DB_PASS TESTKEY=${TESTKEY:-unset} && pwd")
    wait_for(d, "Done. Output was: HOME=")
    res = json.dumps(last_results(d))
    check("[host] commands run there: its home, our workspace there, our secrets, never the model key",
          f"HOME={remote_home} WORK={rwork} DB=s3cret TESTKEY=unset" in res and "now in your workspace on web-1" in res
          and "__HOBKIN_CWD__" not in res, res[:600])
    say(d, "run: mkdir -p proj && cd proj && export FLAVOUR=mint"); wait_for(d, "now in proj/ in your workspace on web-1")
    say(d, "run: echo $FLAVOUR in $(pwd)"); wait_for(d, f"\n    mint in {rwork}/proj\n")
    check("[host] the shell keeps its folder and variables between commands, there; secrets never saved in its state",
          "s3cret" not in read_or_empty(rwork + "/.hobkin-shell/shell.sh") and "FLAVOUR" in read_or_empty(rwork + "/.hobkin-shell/shell.sh"))
    say(d, 'call: write_file {"path": "notes.txt", "content": "made on the host\\n"}'); wait_for(d, "Created " + rwork + "/proj/notes.txt", file="context.jsonl")
    say(d, 'call: edit_file {"path": "notes.txt", "old_text": "made", "new_text": "edited"}'); wait_for(d, "Edited " + rwork + "/proj/notes.txt", file="context.jsonl")
    say(d, 'call: read_file {"path": "notes.txt"}'); wait_for(d, "read_file> " + rwork + "/proj/notes.txt")
    check("[host] file tools act on the host, relative to the shell's folder there",
          open(rwork + "/proj/notes.txt").read() == "edited on the host\n" and not os.path.exists(d + "/work/proj/notes.txt"))
    say(d, 'call: write_file {"path": "$HOBKIN_MEMORY", "content": "- the host is web-1\\n"}'); wait_for(d, "Replaced " + d + "/MEMORY.md", file="context.jsonl")
    check("[host] the agent's own memory stays here", "web-1" in open(d + "/MEMORY.md").read()
          and not os.path.exists(os.path.join(remote_home, "MEMORY.md")))
    say(d, 'call: bash {"command": "sleep 1; echo job-done > ../job.txt", "background": true}')
    for _ in polls(10, 0.02):
        if os.path.exists(rwork + "/job.txt"): break
        time.sleep(0.02)
    check("[host] background jobs run there too", read_or_empty(rwork + "/job.txt") == "job-done\n")
    os.makedirs(rwork + "/tools/greet")
    json.dump({"description": "Say hi", "input_schema": {"type": "object", "properties": {"who": {"type": "string"}}}},
              open(rwork + "/tools/greet/tool.json", "w"))
    open(rwork + "/tools/greet/run", "w").write("#!/bin/sh\npython3 -c 'import json,sys; print(\"hi\", json.load(sys.stdin)[\"who\"])'\n")
    os.chmod(rwork + "/tools/greet/run", 0o755); time.sleep(11)          # past the listing's cache
    say(d, 'call: greet {"who": "web-1"}'); wait_for(d, "Done. Output was: hi web-1")
    check("[host] its own tools are found and run on the host", True)
    sysp = ctx(d)[0]["content"]
    check("[host] its instructions say where it works, and that memory stays here",
          "# Where you work: web-1" in sysp and rwork in sysp, sysp[-900:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    # a host that's down: the agent starts anyway, and its commands say why
    h2 = home("hostdown", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
              {"idle_prompt": None, "host": "down", "ssh": fake_ssh})
    p, aid, d = start(h2, FAKE_SSH_HOME=remote_home)
    say(d, "run: uptime"); wait_for(d, "=> (on down: ssh: connect to host down port 22: Connection refused)")
    check("[host] unreachable: it still starts, and each command says what ssh said", "can't reach down yet" in open(d + "/out").read())
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    # safe mode can't sandbox another machine: it won't start until the remote account is named as the limit
    h3 = home("hostsafe", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
              {"idle_prompt": None, "host": "web-1", "ssh": fake_ssh, "safe_mode": True})
    r = subprocess.run([sys.executable, HOB, "x"], env={**os.environ, "HOBKIN_HOME": h3, "TESTKEY": "test-key", "FAKE_SSH_HOME": remote_home},
                       capture_output=True, text=True, timeout=30)
    check("[host] safe mode alone won't start on a host", r.returncode != 0 and "remote_account" in r.stderr, r.stderr)
    cfgp = os.path.join(h3, "_shared", "config.json"); c = json.load(open(cfgp)); c["safe_mode"] = {"remote_account": True}; json.dump(c, open(cfgp, "w"))
    p, aid, d = start(h3, "y", FAKE_SSH_HOME=remote_home)
    check("[host] ...and does once its account is named as the limit", "that account's own permissions" in open(d + "/out").read())
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("sessions")
def sec_sessions():
    # sessions: an interactive program that stays running between calls (a REPL here; gdb works the same way)
    h = home("sess", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None})
    p, aid, d = start(h)
    open(d + "/secrets.env", "w").write("SESS_SECRET=pssst\n")
    def sess(args, marker):                       # one call: wait for its result, then for the agent to be idle again
        n = read_or_empty(d + "/context.jsonl").count('"tool_use_id"')
        say(d, "call: session " + json.dumps(args))
        for _ in polls(30, 0.02):
            if read_or_empty(d + "/context.jsonl").count('"tool_use_id"') > n \
                    and json.load(open(d + "/state.json")).get("status") == "idle": break
            time.sleep(0.02)
        return json.dumps(last_results(d))
    r = sess({"action": "start", "command": "python3 -q -i", "until": ">>> $"}, "Session #1 started")
    check("[session] start: it runs, its prompt comes back", ">>> " in r and "still running" in r, r[:300])
    sess({"action": "send", "id": 1, "input": "x = 6 * 7", "until": ">>> $"}, "session #1 still running")
    r = sess({"action": "send", "id": 1, "input": "print(x, __import__('os').environ.get('SESS_SECRET'))", "until": ">>> $"}, "42 pssst")
    check("[session] it keeps its state between calls, with our environment (no echo of what's sent)",
          "42 pssst" in r and "print(x" not in r, r[:300])
    sess({"action": "send", "id": 1, "input": "import time; time.sleep(30)", "wait": 1}, "nothing printed yet")
    r = sess({"action": "send", "id": 1, "ctrl": "c", "until": ">>> $"}, "KeyboardInterrupt")
    check("[session] Ctrl-C interrupts what it's doing, and it carries on", "KeyboardInterrupt" in r and "still running" in r, r[:300])
    r = sess({"action": "start", "command": "cat"}, "Session #2 started")
    r = sess({"action": "list"}, "#2: cat")
    check("[session] list shows them", "#1: python3 -q -i" in r and "#2: cat" in r, r[:300])
    r = sess({"action": "close", "id": 2}, "[session #2 closed]")
    r = sess({"action": "send", "id": 1, "input": "raise SystemExit(3)"}, "session #1 ended: exit code 3")
    check("[session] a program that exits says so, with its exit code", "ended: exit code 3" in r, r[:300])
    r = sess({"action": "send", "id": 1, "input": "x"}, "No session #1")
    check("[session] closed and ended ones are gone", "No session #1" in r)
    sess({"action": "start", "command": "sleep 300"}, "Session #1 started")
    pid = int(subprocess.run(["pgrep", "-f", "^sleep 300$"], capture_output=True, text=True).stdout.split()[0])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT); time.sleep(0.5)
    check("[session] sessions end when hobkin stops", not os.path.exists(f"/proc/{pid}") or
          open(f"/proc/{pid}/stat").read().split()[2] == "Z")
    # ...and on a host, over ssh with a terminal there; secrets reach it, never on a command line or in its output
    h = home("sesshost", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None, "host": "web-1", "ssh": f"{sys.executable} {os.path.join(HERE, 'fake_ssh.py')}"})
    os.makedirs(h + "/rem"); open(h + "/rem/secrets.env", "w").write("SESS_SECRET=pssst\n")
    p, aid, d = start(h, "rem", FAKE_SSH_HOME=os.path.join(BASE, "sess-remote"))
    r = sess({"action": "start", "command": "python3 -q -i", "until": ">>> $"}, "Session #1 started")
    r = sess({"action": "send", "id": 1, "input": "import os; print(os.environ['HOME'], os.environ.get('SESS_SECRET'))", "until": ">>> $"}, "pssst")
    rhome = os.path.join(BASE, "sess-remote")
    check("[session] on a host: it runs there, with our secrets, and leaves no env file behind",
          f"{rhome} pssst" in r and not [f for f in os.listdir(os.path.join(rhome, "hobkin-work", "rem", ".hobkin-shell")) if f.startswith("session-env")],
          r[:300])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("brownies")
def sec_brownies():
    # brownies: fully autonomous agents on the default model (not the spawner's own), reporting back as messages
    import hobkin as hbk
    h = home("brownie", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None, "models": {
                 "m": {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
                 "everyday": {"api": "openai", "base_url": "http://127.0.0.1:48702/v1", "model": "fake", "key_env": "TESTKEY"}},
              "model": "everyday"})                                     # the default for hobkins in general
    os.makedirs(h + "/boss"); json.dump({"model": "m"}, open(h + "/boss/config.json", "w"))   # this one runs on "m"
    p, aid, d = start(h, "boss")
    open(d + "/secrets.env", "w").write("HELP_SECRET=xyzzy\n")
    say(d, 'call: brownie {"task": "REPORT: the password is hunter2"}')
    wait_for(d, "is on it. Carry on", file="context.jsonl")
    wait_for(d, "a brownie you sent reports back", 60, file="context.jsonl")
    cd = os.path.join(d, "brownies", "boss-brownie-1")
    reported = [m for m in ctx(d) if "a brownie you sent reports back" in json.dumps(m)][-1]
    check("[brownie] it runs in the background, and its report arrives later as a message",
          "the password is hunter2" in json.dumps(reported) and "you're a brownie" not in json.dumps(reported), json.dumps(reported)[:400])
    check("[brownie] it runs on the default model for hobkins, not the spawning agent's own",
          json.load(open(cd + "/state.json"))["model"].startswith("everyday ") and json.load(open(d + "/state.json"))["model"].startswith("m "))
    check("[brownie] a fresh context (just the brief), stopped when done; our secrets; not one of your agents",
          [m["role"] for m in ctx(cd)][:2] == ["system", "user"] and not hbk.is_running(cd)
          and "HELP_SECRET=xyzzy" in open(os.path.join(d, "brownies", "_shared", "secrets.env")).read()
          and oct(os.stat(os.path.join(d, "brownies", "_shared", "secrets.env")).st_mode & 0o777) == "0o600"
          and "boss-brownie-1" not in subprocess.run([sys.executable, HOB, "list"], env={**os.environ, "HOBKIN_HOME": h},
                                                      capture_output=True, text=True).stdout)
    say(d, 'call: brownie {"task": "REPORT: waited for this one", "wait": true}')
    wait_for(d, "brownie> #2 done", 60)
    # the result lands just after the log line (wait for the result itself: the call's own task has the words too)
    until(lambda: "waited for this one" in json.dumps(last_results(d)), 20)
    check("[brownie] wait: true holds the step until its report", "waited for this one" in json.dumps(last_results(d)))
    # the agent picks its model for the job; the report lists the files it wrote or edited
    task = 'call: write_file {"path": "made.txt", "content": "hi"}'
    say(d, "call: brownie " + json.dumps({"task": task, "wait": True, "model": "m"}))
    wait_for(d, "brownie> #3 done", 60)
    until(lambda: "made.txt" in json.dumps(last_results(d)), 20)
    check("[brownie] the agent can pick its model; the report lists the files it wrote",
          json.load(open(os.path.join(d, "brownies", "boss-brownie-3", "state.json")))["model"].startswith("m ")
          and "made.txt (wrote)" in json.dumps(last_results(d)), json.dumps(last_results(d))[:500])
    # left to the default, a rate-limited everyday model gives way to the one with the most left
    old_shared, hbk.SHARED = hbk.SHARED, os.path.join(h, "_shared")
    os.environ["TESTKEY"] = "test-key"                        # the agents' key: limits are per API, model and key
    hbk.Model("everyday", {"api": "openai", "base_url": "http://127.0.0.1:48702/v1", "model": "fake",
                           "key_env": "TESTKEY"}).block(time.time() + 600)
    say(d, 'call: brownie {"task": "REPORT: dodged", "wait": true}')
    wait_for(d, "brownie> #4 done", 60)
    check("[brownie] a rate-limited default gives way to the model with the most left",
          json.load(open(os.path.join(d, "brownies", "boss-brownie-4", "state.json")))["model"].startswith("m "),
          json.load(open(os.path.join(d, "brownies", "boss-brownie-4", "state.json")))["model"])
    hbk.SHARED = old_shared
    os.environ.pop("TESTKEY", None)
    say(d, 'call: brownie {"task": "x", "model": "nope"}')
    until(lambda: "no model 'nope'" in json.dumps(last_results(d)), 20)
    check("[brownie] an unknown model lists the models and where their limits stand",
          all(w in json.dumps(last_results(d)) for w in ("everyday", "fake via", "limited until")), json.dumps(last_results(d))[:500])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("subgoals")
def sec_subgoals():
    # sub-goals: new work folds into the open goal instead of replacing it; revise reshapes it, keeping what's done
    h = home("subgoals", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None})
    p, aid, d = start(h)
    def goal(args, marker):
        n = read_or_empty(d + "/context.jsonl").count('"tool_use_id"')
        say(d, "call: goal " + json.dumps(args))
        for _ in polls(15, 0.02):
            if read_or_empty(d + "/context.jsonl").count('"tool_use_id"') > n \
                    and json.load(open(d + "/state.json")).get("status") == "idle": break
            time.sleep(0.02)
        r = json.dumps(last_results(d))
        assert marker in r, r[:500]
        return r
    goal({"goal": "Ship the report", "how_it_works": "x", "why_it_doesnt": "y", "what_would": "z",
          "steps": ["gather data", "write it", "send it"]}, "Goal set")
    goal({"done": [1]}, "Next: 2. write it")
    r = goal({"goal": "Fix the printer", "what_would": "z", "steps": ["a"]}, "already have an open goal")
    check("[goal] a new goal doesn't silently replace an open one", json.load(open(d + "/state.json"))["goal"]["goal"] == "Ship the report")
    goal({"subgoal": "Add the chart Frank asked for", "why": "Frank asked mid-task", "steps": ["make chart", "embed it"]}, "Sub-goal set, before step 2")
    sysp = ctx(d)[0]["content"]
    cl = goal({}, "Sub-goal (on it now)")              # called with nothing, it shows the goal
    check("[goal] a sub-goal sits before the next step, in the goal shown and the prompt; the goal is kept",
          cl.index("Sub-goal (on it now): Add the chart") < cl.index("2. write it") and "Ship the report" in cl
          and "You're on the sub-goal" in sysp, cl)
    goal({"done": [1]}, "Next: 2. embed it")                              # ticks the sub-goal's steps
    r = goal({"done": [2]}, "Sub-goal done. Back to your goal: Ship the report. Next: step 2. write it")
    check("[goal] when the sub-goal is done, it's back to the goal where it left off", True)
    r = goal({"revise": {"add": ["proofread it"], "after": 2, "drop": [3]}}, "Revised, keeping what's done")
    g = json.load(open(d + "/state.json"))["goal"]
    check("[goal] revise reshapes the steps, keeping what's done and the sub-goal's place",
          g["steps"] == ["gather data", "write it", "proofread it"] and g["done"] == [1] and g["subs"][0]["before"] == 2, g)
    r = goal({"revise": {"drop": [1]}}, "Done steps stay done")
    goal({"subgoal": "Check the numbers", "steps": ["add them up"]}, "Sub-goal set")
    r = goal({"subgoal": "Find the calculator", "steps": ["look in the drawer"]}, "Sub-goal set")
    check("[goal] a sub-goal opened on top of an open one says so, naming it",
          "sits on top of the sub-goal still open (Check the numbers): 2 are open" in r, r[:600])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("chores")
def sec_chores():
    # chores: a standing job from a folder (settings, config, CHORE.md, tools, spells); its watch wakes it only when needed
    import hobkin as hbk
    h = home("chores", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"})
    cenv = {**os.environ, "HOBKIN_HOME": h, "TESTKEY": "test-key"}
    chore = os.path.join(HERE, "chores", "demo")
    yard = os.path.join(BASE, "yard"); os.makedirs(yard)
    r = subprocess.run([sys.executable, HOB, "--chore", chore, "--id", "sw", "--no-service"], env=cenv, capture_output=True, text=True, timeout=60)
    check("[chore] a setting with no default must be given", r.returncode != 0 and "--set folder=... (the folder to keep swept)" in r.stderr, r.stderr)
    r = subprocess.run([sys.executable, HOB, "--chore", chore, "--set", "colour=red", "--id", "sw", "--no-service"], env=cenv,
                       capture_output=True, text=True, timeout=60)
    check("[chore] an unknown setting is refused, with the known ones", r.returncode != 0 and "settings are folder, pattern" in r.stderr, r.stderr)
    r = subprocess.run([sys.executable, HOB, "--chore", "nope", "--id", "sw", "--no-service"], env=cenv, capture_output=True, text=True, timeout=60)
    check("[chore] an unknown chore name says where they're looked for", r.returncode != 0 and "no chore 'nope'" in r.stderr
          and "chore_dirs" in r.stderr, r.stderr)
    r = subprocess.run([sys.executable, HOB, "--chore", chore, "--set", f"folder={yard}", "--id", "sw", "--no-service"], env=cenv,
                       capture_output=True, text=True, timeout=60)
    d = os.path.join(h, "sw")
    cfg = json.load(open(d + "/config.json"))
    check("[chore] set up: its config merged, its settings recorded, CHORE.md filled in, tools and spells in the workspace",
          r.returncode == 0 and f"sw: chore demo (folder={yard}, pattern=*.litter)" in r.stdout
          and cfg["wake"] == {"command": "spells/check.sh", "every": 10} and cfg["chores"]["demo"]["settings"] == {"folder": yard, "pattern": "*.litter"}
          and open(d + "/CHORE-demo.md").read().startswith(f"# Demo {yard}") and os.access(d + "/work/spells/check.sh", os.X_OK)
          and json.load(open(d + "/work/tools/count_litter/tool.json"))["description"] == f"Count the litter in {yard}.",
          r.stdout + r.stderr)
    wait_for(d, "you've been given a chore: demo", 20, file="context.jsonl")
    sysp = ctx(d)[0]["content"]
    check("[chore] its instructions: CHORE.md, the apprentice's rules, its settings (and their variables), its watch",
          f"# Demo {yard}" in sysp and "the sorcerer's apprentice" in sysp and f"folder = {yard} ($CHORE_FOLDER)" in sysp
          and "runs `spells/check.sh` for you every 10s" in sysp, sysp[-1500:])
    say(d, "run: echo folder=$CHORE_FOLDER pattern=$CHORE_PATTERN"); wait_for(d, f"Done. Output was: folder={yard} pattern=*.litter")
    say(d, 'call: count_litter {}'); wait_for(d, "Done. Output was: 0")
    check("[chore] its settings reach its commands and its tools", True)
    time.sleep(14)                                       # a watch round or two with nothing to say
    check("[chore] the watch stays quiet while all's well (no model calls)", "woken by" not in open(d + "/out").read())
    open(os.path.join(yard, "a.litter"), "w").write("x"); open(os.path.join(yard, "b.litter"), "w").write("x")
    wait_for(d, "woken by the watch", 30)
    wait_for(d, "pieces of litter in", 15, file="context.jsonl")   # (logged a moment before it's in the context)
    check("[chore] something to do: the watch wakes it with what it printed", f"2 pieces of litter in {yard}" in open(d + "/context.jsonl").read()
          and "woken by your watch (`spells/check.sh`)" in open(d + "/context.jsonl").read())
    # a second chore alongside, with a secret setting: in secrets.env, never in config or the model's sight
    c2 = os.path.join(BASE, "chores2", "vault"); os.makedirs(c2)
    json.dump({"name": "vault", "description": "a chore with a secret", "settings": {
        "bucket": {"about": "where"}, "key": {"about": "its access key", "secret": True, "env": "VAULT_KEY"}},
        "config": {"inbox": {"url": "http://x/inbox", "headers": {"Authorization": "Bearer {{key}}"}}}},
        open(c2 + "/chore.json", "w"))
    open(c2 + "/CHORE.md", "w").write("# Vault\n\nCopy to {{bucket}} with key {{key}}.\n")
    r = subprocess.run([sys.executable, HOB, "--chore", c2, "--set", "bucket=b1", "--set", "key=nope", "--id", "sw", "--no-service"],
                       env=cenv, capture_output=True, text=True, timeout=60)
    check("[chore] a secret given with --set is refused", r.returncode != 0 and "key is a secret: give it with --secret" in r.stderr, r.stderr)
    r = subprocess.run([sys.executable, HOB, "--chore", c2, "--set", "bucket=b1", "--secret", "key=TOPSECRET", "--id", "sw", "--no-service"],
                       env=cenv, capture_output=True, text=True, timeout=60)
    cfg = json.load(open(d + "/config.json"))
    check("[chore] a secret setting: in secrets.env (600) under its env name, nowhere else; ${NAME} where it's used",
          r.returncode == 0 and "VAULT_KEY=TOPSECRET" in read_or_empty(d + "/secrets.env")
          and oct(os.stat(d + "/secrets.env").st_mode & 0o777) == "0o600"
          and "TOPSECRET" not in open(d + "/config.json").read() + open(d + "/CHORE-vault.md").read()
          and cfg["inbox"]["headers"]["Authorization"] == "Bearer ${VAULT_KEY}" and "with key ${VAULT_KEY}" in open(d + "/CHORE-vault.md").read(),
          r.stdout + r.stderr)
    check("[chore] several chores side by side, each with its own instructions", set(cfg["chores"]) == {"demo", "vault"}
          and os.path.exists(d + "/CHORE-demo.md") and "key=(secret)" in r.stdout)
    # An expert pack: an installed package with a hobkin.packs entry point brings chores, each with its own skills
    site = os.path.join(BASE, "packsite")
    os.makedirs(site + "/fakepack-0.1.dist-info")
    open(site + "/fakepack-0.1.dist-info/METADATA", "w").write("Metadata-Version: 2.1\nName: fakepack\nVersion: 0.1\n")
    open(site + "/fakepack-0.1.dist-info/entry_points.txt", "w").write("[hobkin.packs]\nfake = fakepack:folder\n")
    pack = os.path.join(BASE, "packfolder")
    os.makedirs(pack + "/chores/expert/skills/expert-howto")
    json.dump({"name": "expert", "description": "an expert's job", "settings": {}}, open(pack + "/chores/expert/chore.json", "w"))
    open(pack + "/chores/expert/CHORE.md", "w").write("# Be the expert\n")
    open(pack + "/chores/expert/skills/expert-howto/SKILL.md", "w").write("---\nname: expert-howto\ndescription: how\n---\nSteps.\n")
    open(site + "/fakepack.py", "w").write(f"def folder():\n    return {pack!r}\n")
    open(site + "/brokenpack.py", "w").write("def folder():\n    raise RuntimeError('nope')\n")
    open(site + "/fakepack-0.1.dist-info/entry_points.txt", "a").write("broken = brokenpack:folder\n")
    r = subprocess.run([sys.executable, HOB, "--chore", "expert", "--id", "pk", "--no-service"],
                       env={**cenv, "PYTHONPATH": site + os.pathsep + os.environ.get("PYTHONPATH", "")},
                       capture_output=True, text=True, timeout=60)
    pk = os.path.join(h, "pk")
    check("[pack] a chore from an installed expert pack is found, and its skills are the agent's own",
          r.returncode == 0 and os.path.exists(pk + "/CHORE-expert.md")
          and os.path.exists(pk + "/skills/expert-howto/SKILL.md")
          and not os.path.exists(os.path.join(h, "_shared", "skills", "expert-howto")), r.stdout + r.stderr)
    check("[pack] a pack that fails to load is skipped, with a warning", "the broken pack didn't load" in r.stderr, r.stderr)
    subprocess.run([sys.executable, HOB, "send", "pk", "/stop"], env=cenv, timeout=30)
    subprocess.run([sys.executable, HOB, "send", "sw", "/stop"], env=cenv, timeout=30)
    for _ in polls(10, 0.05):
        if not hbk.is_running(d): break
        time.sleep(0.05)


@section("safe-mode-data")
def sec_safe_mode_data():
    # safe mode can let commands write in named data folders, and never in the home folder, a dot-folder or hobkin's own
    import hobkin as hbk; abi = hbk.landlock_abi()
    yard = os.path.join(BASE, "yard"); os.makedirs(yard, exist_ok=True)     # (chores' folder, swept)
    check("[safe] write folders: data folders only", hbk.safe_write_dirs([yard]) == ([os.path.realpath(yard)], None)
          and hbk.safe_write_dirs(["~"])[1] and hbk.safe_write_dirs(["~/.config"])[1] and hbk.safe_write_dirs(["/"])[1]
          and hbk.safe_write_dirs([hbk.HOME])[1] and hbk.safe_write_dirs([os.path.join(BASE, "nowhere")])[1])
    if abi:
        h = home("safewrite", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
                 {"idle_prompt": None, "safe_mode": {"write": [yard]}})
        p, aid, d = start(h)
        out_of_bounds = os.path.join(BASE, "not-the-yard.txt")
        say(d, f"run: echo hi > {yard}/swept.txt; echo hi > {out_of_bounds}; echo tried")
        wait_for(d, "Done. Output was")
        check("[safe] a write folder is writable, everywhere else still isn't", os.path.exists(os.path.join(yard, "swept.txt"))
              and not os.path.exists(out_of_bounds) and "Also writable: " + os.path.realpath(yard) in open(d + "/out").read(),
              open(d + "/out").read()[-600:])
        p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
        h = home("safebad", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake", "key_env": "TESTKEY"},
                 {"idle_prompt": None, "safe_mode": {"write": ["~/.config"]}})
        r = subprocess.run([sys.executable, HOB, "bad"], env={**os.environ, "HOBKIN_HOME": h, "TESTKEY": "test-key"},
                           capture_output=True, text=True, timeout=30)
        check("[safe] a write folder that's a way out (a dot-folder) stops the agent from starting", r.returncode != 0
              and "won't let commands write in ~/.config" in r.stderr, r.stderr)



@section("services")
def sec_services():
    # systemd user services (only where a user session exists; skipped on CI runners)
    if subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True).returncode == 0:
        h = home("svc", {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake",
                         "key_file": os.path.join(BASE, "svc-key")})
        open(os.path.join(BASE, "svc-key"), "w").write("test-key\n")
        env = {**os.environ, "HOBKIN_HOME": h}
        hob = lambda *a: subprocess.run([sys.executable, HOB, *a], env=env, capture_output=True, text=True, timeout=60)
        r = hob("service", "add", "svc1")
        unit_line = [l for l in r.stdout.splitlines() if "svc1: service" in l]
        template = [l.split("wrote ", 1)[1] for l in r.stdout.splitlines() if l.startswith("wrote ")]
        try:
            check("[service] add starts it", "svc1: service active" in r.stdout, r.stdout + r.stderr)
            check("[service] its own unit name for a non-default home", template and "/hobkin-" in template[0]
                  and f'HOBKIN_HOME={os.path.realpath(h)}' in open(template[0]).read(), template)
            unit = unit_line[0].split("(")[1].split(")")[0]
            d = os.path.join(h, "svc1")
            r = subprocess.run([sys.executable, HOB, "chat", "svc1"], input="hi service\n", env=env, capture_output=True, text=True, timeout=30)
            check("[service] the agent answers", "echo: hi service" in r.stdout, r.stdout + r.stderr)
            check("[service] list shows it", "service " in hob("list").stdout)
            say(d, "/stop"); time.sleep(2)
            state = subprocess.run(["systemctl", "--user", "is-active", unit], capture_output=True, text=True).stdout.strip()
            check("[service] /stop stops it and it stays stopped", state == "inactive", state)
            r = hob("service", "add", "svc1")
            check("[service] add again starts it again", "svc1: service active" in r.stdout, r.stdout + r.stderr)
            r = hob("service", "remove", "svc1")
            state = subprocess.run(["systemctl", "--user", "is-active", unit], capture_output=True, text=True).stdout.strip()
            wants = os.path.expanduser("~/.config/systemd/user/default.target.wants/" + unit)
            check("[service] remove stops it and takes it off boot", state == "inactive" and not os.path.lexists(wants), state)
            p, aid, d2 = start(h, "svc2")
            r = hob("service", "add", "svc2")
            check("[service] refuses an agent already running outside systemd", r.returncode != 0 and "already running outside systemd" in r.stderr, r.stderr)
            p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
        finally:
            hob("service", "remove", "svc1")
            for t in template:
                os.remove(t)
            subprocess.run(["systemctl", "--user", "daemon-reload"])
    else:
        print("SKIP [service] no systemd user session here")


@section("model-two-services")
def sec_model_two_services():
    # The same model on two services: /model NAME @SERVICE picks the service, and never mistakes one for the other
    h = home("services", {"api": "openai", "base_url": "http://127.0.0.1:48702/v1", "model": "fake", "key_env": "TESTKEY"},
             {"idle_prompt": None})
    cfg = json.load(open(h + "/_shared/config.json"))
    cfg["models"]["other"] = {"api": "openai", "base_url": "http://localhost:48702/v1", "model": "fake", "key_env": "TESTKEY"}
    json.dump(cfg, open(h + "/_shared/config.json", "w"))
    p, aid, d = start(h)
    acfg = lambda: json.load(open(d + "/config.json")) if os.path.exists(d + "/config.json") else {}
    say(d, "/model fake-costly @localhost"); wait_for(d, "switched from", 20)
    e1 = acfg().get("models", {}).get("fake-costly", {})
    say(d, "/model fake-costly @127.0.0.1"); wait_for(d, "to fake-costly@127.0.0.1", 20)
    e2 = acfg().get("models", {}).get("fake-costly@127.0.0.1", {})
    check("[model] /model NAME @SERVICE: the same model on another service gets its own entry, named for its host",
          e1.get("base_url") == "http://localhost:48702/v1" and e2.get("base_url") == "http://127.0.0.1:48702/v1"
          and acfg().get("model") == "fake-costly@127.0.0.1", acfg())
    say(d, "/model fake-costly@localhost")
    for _ in polls(20, 0.05):                                 # (the log already says this from the first switch)
        if acfg().get("model") == "fake-costly": break
        time.sleep(0.05)
    check("[model] NAME@SERVICE works too, and an entry on the same service is reused, not duplicated",
          acfg().get("model") == "fake-costly" and len([n for n in acfg()["models"] if n.startswith("fake-costly")]) == 2, acfg())
    say(d, "/model fake @nowhere"); wait_for(d, "no service matches 'nowhere'", 20)
    check("[model] a service that matches nothing says what there is", "localhost:48702" in open(d + "/out").read().split("no service matches")[-1])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("model-404")
def sec_model_404():
    # A model the OpenAI-style endpoint doesn't know (404): tried the Anthropic way on the same host, once
    h = home("style404", {"api": "openai", "base_url": "http://127.0.0.1:48702/v1", "model": "fake-messages-only", "key_env": "TESTKEY"},
             {"idle_prompt": None})
    p, aid, d = start(h)
    say(d, "hello by messages")
    ok = True
    try:
        wait_for(d, "echo: hello by messages", 30)
    except AssertionError:
        ok = False
    out = open(d + "/out").read()
    check("[model] a 404 from the OpenAI-style endpoint: the Anthropic style on the same host is tried, and used",
          ok and "doesn't know fake-messages-only (404), so trying the Anthropic style" in out
          and json.load(open(d + "/config.json"))["models"][json.load(open(d + "/config.json"))["model"]]["api"] == "anthropic", out[-800:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("drive")
def sec_drive():
    # A model that stops early (says what it'll do next, then stops): without drive it gets one "carry on"; /drive
    # pushes it on every time with a tool call required, until the goal's steps are all ticked, then turns off
    for api, port in (("anthropic", 48701), ("openai", 48702)):
        base = f"http://127.0.0.1:{port}" + ("/v1" if api == "openai" else "")
        h = home(f"drive-{api}", {"api": api, "base_url": base, "model": "fake", "key_env": "TESTKEY"}, {"idle_prompt": None})
        p, aid, d = start(h)
        say(d, "lazy-goal: 3")
        wait_for(d, "you stopped, but your goal isn't done: next is step 1", 20, file="context.jsonl")
        until(lambda: st_of(d).get("status") == "idle", 15)
        st, c = st_of(d), open(d + "/context.jsonl").read()
        check(f"[drive] {api}: without drive, a model that stops mid-goal gets one carry-on (not the wrap-up's 'all done?'), no more",
              st["goal"]["open"] and st["goal"]["done"] == [] and c.count("you stopped, but your goal isn't done") == 1, st.get("goal"))
        is_forced = lambda l: "lazy-goal" in l and ('"tool_choice": {"type": "any"}' in l or '"tool_choice": "required"' in l)
        before = sum(1 for l in open(LOG) if is_forced(l))
        say(d, "/drive on")
        ok = until(lambda: "drive: the goal's steps are all ticked (drive mode off)" in open(d + "/out").read())
        st = st_of(d)
        forced = sum(1 for l in open(LOG) if is_forced(l)) - before
        check(f"[drive] {api}: /drive on pushes it through every step, each push requiring a tool call, then turns itself off",
              ok and not st["goal"]["open"] and st["goal"]["done"] == [1, 2, 3] and st["drive"]["on"] is False and forced == 3,
              (forced, st.get("goal"), st.get("drive"), open(d + "/out").read()[-800:]))
        p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    # "drive": true on the model: no command needed; the cap stops a hopeless one, and says so
    base = "http://127.0.0.1:48701"
    h = home("drive-cap", {"api": "anthropic", "base_url": base, "model": "fake", "key_env": "TESTKEY", "drive": True},
             {"idle_prompt": None, "drive_max_pushes": 2})
    p, aid, d = start(h)
    say(d, "lazy-goal: 5")
    ok = until(lambda: "drive: pushed 2 times and the goal still isn't done" in open(d + "/out").read())
    check("[drive] a model with \"drive\": true in its config is driven with no command; the cap stops it, and says so",
          ok and st_of(d)["goal"]["done"] == [1, 2] and st_of(d)["goal"]["open"], (st_of(d).get("goal"), open(d + "/out").read()[-600:]))
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    # an API that won't take "a tool call is required": noticed once, remembered for that model, pushed on without it
    h = home("drive-noforce", {"api": "openai", "base_url": "http://127.0.0.1:48702/v1", "model": "fake-noforce",
                               "key_env": "TESTKEY", "drive": True}, {"idle_prompt": None, "drive_max_pushes": 3})
    p, aid, d = start(h)
    say(d, "lazy-goal: 4")
    ok = until(lambda: "drive: pushed 3 times" in open(d + "/out").read())
    out = open(d + "/out").read()
    check("[drive] an API that refuses a required tool call: said once, remembered, and drive pushes on without it",
          ok and out.count("refused a required tool call") == 1 and "fake-noforce" in (st_of(d).get("no_forced_tool") or ""),
          out[-700:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    # waiting: the agent says it's waiting on someone, and isn't pushed until a message comes in
    h = home("drive-wait", {"api": "anthropic", "base_url": base, "model": "fake", "key_env": "TESTKEY", "drive": True},
             {"idle_prompt": None, "drive_max_pushes": 1})
    p, aid, d = start(h)
    say(d, 'call: goal {"goal": "g", "how_it_works": "x", "why_it_doesnt": "y", "what_would": "z", "steps": ["a", "b"]}')
    until(lambda: "pushed 1 times" in open(d + "/out").read())
    say(d, 'call: goal {"waiting": "the human to run the staging check"}')
    until(lambda: st_of(d)["goal"].get("waiting") and st_of(d).get("status") == "idle")
    n_drive = open(d + "/context.jsonl").read().count("drive mode: keep working")
    time.sleep(1.5)
    check("[drive] waiting on someone (goal waiting): no pushing while it waits",
          st_of(d)["goal"]["waiting"]["for"] == "the human to run the staging check"
          and open(d + "/context.jsonl").read().count("drive mode: keep working") == n_drive, st_of(d).get("goal"))
    say(d, "nice weather today")                              # a chat, answered in words: still waiting
    until(lambda: st_of(d)["goal"]["waiting"].get("heard") and st_of(d).get("status") == "idle")
    time.sleep(1.5)
    check("[drive] a message only answered in words leaves it waiting: no push",
          st_of(d)["goal"].get("waiting") and open(d + "/context.jsonl").read().count("drive mode: keep working") == n_drive,
          st_of(d).get("goal"))
    say(d, 'call: shell {"command": "echo the check passed"}')   # a message that gets it working ends the wait
    ok = until(lambda: open(d + "/context.jsonl").read().count("drive mode: keep working") > n_drive)
    check("[drive] a message that gets it working ends the wait, and the pushing starts again",
          ok and "waiting" not in st_of(d)["goal"], st_of(d).get("goal"))
    r = subprocess.run([sys.executable, HOB, "chat", aid], input="/status\n", env={**os.environ, "HOBKIN_HOME": h},
                       capture_output=True, text=True, timeout=30)
    check("[drive] /status says whether it's driving, and why", "drive: on" in r.stdout and "the model's config" in r.stdout, r.stdout[-400:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)



@section("free-mode")
def sec_free_mode():
    # --- free mode (the default outside these tests): no rails, room made gently, forks, the guided switch, rate limits
    mock(48761, 16000); mock(48762, 100000); mock(48764, 100000); mock(48765, 100000)
    p, a, d = start(free_home("free"))
    say(d, 'noplan-call: write_file {"path": "x.txt", "content": "hi"}')
    until(lambda: "Done. Output was" in outt(d) or "echo:" in outt(d))
    time.sleep(0.5)
    sp = json.loads(open(d + "/context.jsonl").readline())["content"]
    check("[free] no routine, no plan-first block, no wrap-up check; the rails are offered in a line",
          os.path.exists(d + "/work/x.txt") and "Not run: say it out loud" not in ctxt(d) and "wrap-up check" not in ctxt(d)
          and "The routine for every task" not in sp and "/guided on" in sp and "Hot take first" in sp, ctxt(d)[-500:])
    say(d, "/guided on"); until(lambda: "guided mode on" in outt(d)); say(d, "hi"); until(lambda: "hi" in ctxt(d)); time.sleep(0.5)
    sp = json.loads(open(d + "/context.jsonl").readline())["content"]
    check("[free] /guided on brings the routine (and how to drop it), and lasts", "The routine for every task" in sp
          and "/guided off" in sp and json.load(open(d + "/state.json")).get("guided") is True)
    say(d, "/guided off"); until(lambda: "guided mode off" in outt(d))
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    p, a, d = start(free_home("lazy"))
    say(d, "lazy-goal: 6")
    for i in range(5):
        time.sleep(3); say(d, f"go on {i}")
    until(lambda: "If you'd work better with rails" in ctxt(d), 20)
    check("[free] signs of struggle bring a one-time offer of guided mode", ctxt(d).count("If you'd work better with rails") == 1)
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    p, a, d = start(free_home("shed", 48761))
    say(d, "keep this: the vault key is in the hollow oak"); until(lambda: "echo:" in outt(d))
    for i in range(14):
        if not until(lambda: st_of(d).get("status") == "idle", 20):
            raise AssertionError("shedding agent didn't become idle between commands")
        say(d, f"run: seq 1 {1500 + i}")
        until(lambda: f"{1500 + i}" in outt(d) or "made room" in outt(d), 20); time.sleep(0.3)
        if "made room" in outt(d):
            break
    if not until(lambda: st_of(d).get("status") == "idle", 20):
        raise AssertionError("shedding agent didn't become idle before the context check")
    check("[shed] a full context makes room by shedding old output, the conversation kept word for word",
          "made room" in outt(d) and "hollow oak" in ctxt(d) and "[output shed to make room" in ctxt(d)
          and "compacted; note" not in outt(d) and os.listdir(d + "/archive"), outt(d)[-500:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    p, a, d = start(free_home("fork"))
    say(d, 'call: brownie {"task": "try the other approach", "fork": true}')
    ok = until(lambda: "reports back" in ctxt(d), 60)
    fdir = next((os.path.join(d, "brownies", x) for x in os.listdir(d + "/brownies") if "brownie" in x), "") if os.path.isdir(d + "/brownies") else ""
    fc = read_or_empty(fdir + "/context.jsonl")
    check("[fork] a fork starts from the parent's conversation, works its task, and reports back",
          ok and "try the other approach" in fc and "you're a fork of" in fc and "its log is" in ctxt(d), outt(d)[-400:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    p, a, d = start(free_home("gap")); say(d, "hello"); until(lambda: "echo:" in outt(d))
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    st = json.load(open(d + "/state.json")); st["last_step"] = time.time() - 9 * 3600; json.dump(st, open(d + "/state.json", "w"))
    p, a, d = start(os.path.dirname(d), a)
    until(lambda: outt(d).count(" up: ") >= 2, 20); time.sleep(0.5)       # (the restarted one, listening)
    say(d, "morning!"); until(lambda: "morning" in ctxt(d)); time.sleep(1); say(d, "again"); until(lambda: "again" in ctxt(d)); time.sleep(1)
    check("[gap] after 8 hours away, the first message says to check open items; once",
          ctxt(d).count("Before you lean on the open items") == 1, ctxt(d)[-500:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("buckets")
def sec_buckets():
    # rate limits: buckets drain one model, then the next; no ping-pong home
    import hobkin as hb
    mock(48762, 100000); mock(48764, 100000); mock(48765, 100000)
    bucket = {"rate_limit": {"bucket": 30, "refill_per_minute": 60}}
    hk_ = os.path.join(BASE, "bk"); os.makedirs(hk_ + "/_shared", exist_ok=True)
    mm = lambda port: {"api": "anthropic", "base_url": f"http://127.0.0.1:{port}", "model": f"fake{port}", "key_env": "TESTKEY",
                       "max_output_tokens": 200, **bucket}
    json.dump({"model": "m", "models": {"m": mm(48764), "m2": mm(48765)}, "fallback_models": ["m2"], "field_lore": False},
              open(hk_ + "/_shared/config.json", "w"))
    p, a, d = start(hk_)
    say(d, "ratelimit@48764:15:none first")
    check("[bucket] a model that runs out switches at once, and says it stays", until(lambda: "Switched to m2" in outt(d), 20)
          and "stays there until that runs out too" in outt(d), outt(d)[-500:])
    until(lambda: "echo:" in outt(d)); time.sleep(4); say(d, "second"); until(lambda: outt(d).count("echo:") >= 2)
    check("[bucket] no switching home while the other has requests", outt(d).count("Switched to") == 1, outt(d)[-500:])
    time.sleep(3); say(d, "ratelimit@48765:15:none third")
    check("[bucket] when that one runs out, back to the first, refilled meanwhile",
          until(lambda: outt(d).count("Switched to") >= 2, 25), outt(d)[-600:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
    hb.SHARED = os.path.join(BASE, "live"); os.makedirs(hb.SHARED, exist_ok=True)
    lm = hb.Model("a", {"api": "anthropic", "base_url": "http://x", "model": "m1"})
    lm.note_live({"anthropic-ratelimit-requests-remaining": "212", "anthropic-ratelimit-requests-limit": "300"})
    cm = hb.Model("c", {"api": "openai", "base_url": "http://y", "model": "m2", "rate_limit": {"headers": {"remaining": "X-Left"}}})
    cm.note_live({"X-Left": "7"})
    check("[limits] the APIs' own rate-limit headers are the level (a custom API's names too)",
          lm.level() == 212 and lm.capacity() == 300 and cm.level() == 7
          and hb.Model("n", {"api": "openai", "base_url": "http://z", "model": "m3"}).level() is None)
    if shutil.which("tmux"):                               # the pane tool, in a tmux session of its own
        subprocess.run(["tmux", "new-session", "-d", "-s", "hobkin-test-pane", "-x", "200", "-y", "50"])
        pane = subprocess.run(["tmux", "display", "-p", "-t", "hobkin-test-pane:0.0", "#{pane_id}"], capture_output=True, text=True).stdout.strip()
        p, a, d = start(free_home("pane"))
        say(d, 'call: pane {"target": "%s", "command": "echo hi-$((40+2)); ls /nope-xyz"}' % pane)
        ok = until(lambda: "[exit code 2]" in ctxt(d), 30)
        seg = ctxt(d)[ctxt(d).rfind("[pane " + pane):]
        check("[pane] a command typed into a pane comes back as its output and exit code, with what the pane is",
              ok and "hi-42" in seg and "No such file" in seg and "__HOBKIN_DONE" not in seg.split("[exit code")[0], seg[:300])
        say(d, 'call: pane {"target": "%9999", "command": "true"}')
        check("[pane] a pane that isn't there is refused at once", until(lambda: "No pane '%9999'" in ctxt(d), 15))
        # shell_pane: the bash tool itself runs in the pane (its live shell), multi-line commands too, exit codes back
        p2, a2, d2 = start(free_home("shellpane", extra={"shell_pane": pane}))
        say(d2, "run: export HB_PANE_VAR=kept; echo first-$((20+1))")
        ok1 = until(lambda: "first-21" in ctxt(d2), 30)
        say(d2, 'call: bash {"command": "echo $HB_PANE_VAR\\nfalse"}')
        ok2 = until(lambda: "[exit code 1]" in ctxt(d2), 30)
        seg = ctxt(d2)[ctxt(d2).rfind("first-21"):]
        check("[pane] shell_pane: bash runs in the pane, its shell kept between commands, multi-line, exit codes back; the prompt says so",
              ok1 and ok2 and "kept" in seg and "__HOBKIN_DONE" not in seg.split("[exit code")[0]
              and f"Your bash runs in tmux pane {pane}" in ctx(d2)[0]["content"], seg[:300])
        p2.send_signal(signal.SIGTERM); p2.wait(STOP_TIMEOUT)
        # a program that isn't a shell (here python's REPL; sqlplus in life) gets what's sent typed as it is, no end
        # marker, lines and all, done when its prompt comes back; and a pane can be named
        subprocess.run(["tmux", "send-keys", "-t", pane, "python3 -q", "Enter"]); time.sleep(1.5)
        say(d, 'call: pane {"target": "%s", "command": "for i in range(2):\\n    print(6*7+i)\\n", "until": ">>> $", "title": "the repl"}' % pane)
        ok = until(lambda: "the repl)]" in ctxt(d), 30)
        seg = ctxt(d)[ctxt(d).rfind("[pane " + pane):]
        check("[pane] in a REPL it's typed raw (no marker), lines and all, done at its prompt, and the pane takes a title",
              ok and "42" in seg and "43" in seg and "__HOBKIN" not in seg and "(python3: the repl)" in seg, seg[:300])
        say(d, 'call: pane {"target": "%s", "command": "print(1+1)"}' % pane)
        after = lambda: ctxt(d)[ctxt(d).rfind('"command": "print(1+1)"'):]
        ok = until(lambda: '"command": "print(1+1)"' in ctxt(d) and "(python3: the repl)]" in after(), 30)
        seg = after()[after().find("[pane " + pane):]
        check("[pane] raw by itself in a pane not at a shell, done when it's quiet", ok and "2" in seg and "__HOBKIN" not in seg, seg[:300])
        view = "\n".join(hb.chat_view(read_or_empty(os.path.join(d, "out")).splitlines(), "\0", 0, {}))
        typed = f"pane> {pane}> print(1+1)"                    # (the operator's message, quoting it, is talk)
        check("[pane] chat leaves pane calls out until you ask for tools", typed not in view
              and typed in "\n".join(hb.chat_view(read_or_empty(os.path.join(d, "out")).splitlines(), "\0", 2, {})), "\n".join(hb.chat_view(read_or_empty(os.path.join(d, "out")).splitlines(), "\0", 3, {}))[-900:])
        p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)
        subprocess.run(["tmux", "kill-session", "-t", "hobkin-test-pane"])


@section("aliases")
def sec_aliases():
    # config's aliases: python3 is whichever python it names, for the agent's commands, without it remembering
    mock(48762, 100000)
    other = next((v for v in ("python3.9", "python3.12", "python3.14", "python3.11") if shutil.which(v)
                  and os.path.realpath(shutil.which(v)) != os.path.realpath(shutil.which("python3"))), None)
    if not other:
        print("SKIP [aliases] no second python here"); return
    p, a, d = start(free_home("aliases", extra={"aliases": {"python3": other, "hi": "echo hello there"}}))
    say(d, "run: python3 -c 'import sys; print(\"ver\", sys.executable)'; hi again")
    check("[aliases] an alias in config runs in its place (python3 is the python it names), with its own words first",
          until(lambda: "ver " in ctxt(d) and "hello there again" in ctxt(d), 30) and other in ctxt(d).split("ver ")[-1][:200],
          ctxt(d)[-400:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("friction")
def sec_friction():
    # friction found playing the model (0.8.3): hobkin's own messages aren't a person's, scripts run, idle /compact
    mock(48762, 100000)
    p, a, d = start(free_home("friction"), GIT_CONFIG_GLOBAL="/nonexistent")   # no identity of its own here
    with open(d + "/queue", "a") as f:
        f.write(json.dumps("[from hobkin: a chore for you: dust the shelves]") + "\n")
    check("[framing] hobkin's own message goes in as it is: no operator label, no hot take, no reply owed",
          until(lambda: "dust the shelves" in ctxt(d), 15) and "message from operator" not in
          [l for l in ctxt(d).splitlines() if "dust the shelves" in l][0], ctxt(d)[-400:])
    subprocess.run([sys.executable, HOB, "send", a, "how's it going?"], env={**os.environ, "HOBKIN_HOME": os.path.dirname(d),
                   "HOBKIN_ID": "bob"}, capture_output=True)
    check("[framing] another hobkin's message is from it, with how to answer it",
          until(lambda: "[message from bob" in ctxt(d), 15) and "send bob" in ctxt(d), ctxt(d)[-400:])
    say(d, 'call: write_file {"path": "tools/hi/run", "content": "#!/bin/sh\\necho hi\\n"}')
    check("[write_file] a file that starts with #! is made executable",
          until(lambda: os.path.exists(d + "/work/tools/hi/run") and os.access(d + "/work/tools/hi/run", os.X_OK), 15))
    say(d, 'run: git config user.name; git config user.email')
    check("[git] commands get a commit identity when none is set (a real one would win)",
          until(lambda: f"hobkin {a}" in ctxt(d), 15), ctxt(d)[-300:])
    n = len(ctx(d)); say(d, "/compact"); wait_for(d, "compacted; note")
    time.sleep(2)
    check("[compact] an idle /compact doesn't wake the model", ctx(d)[-1]["role"] == "user"
          and "nothing in progress" in json.dumps(ctx(d)[-1]), json.dumps(ctx(d)[-1])[:300])
    sysp = json.loads(open(d + "/context.jsonl").readline())["content"]
    check("[prompt] hobkin's tool guide is in the prompt once, from the code; the persona is built in (no _shared/AGENTS.md)",
          sysp.count("# Your tools, and what they're good for") == 1 and "# How you are" in sysp
          and "what they're good for" not in hk_default_agents() and not os.path.exists(os.path.dirname(d) + "/_shared/AGENTS.md"))
    say(d, "/status"); wait_for(d, "context:")
    check("[status] /status reads as words", "drive: off" in outt(d), outt(d)[-300:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("helpers")
def sec_helpers():
    # the optional helpers (/feature): checks after edits, /undo, skills learned into _shared, the mcp client
    mock(48762, 100000)
    h = free_home("helpers")
    sk = os.path.join(h, "_shared", "skills")
    for i in range(23):
        os.makedirs(f"{sk}/how-{i}", exist_ok=True)
        open(f"{sk}/how-{i}/SKILL.md", "w").write(f"---\nname: how-{i}\ndescription: chore number {i}\nlearned: true\n---\nsteps\n")
        os.utime(f"{sk}/how-{i}/SKILL.md", (1000 + i, 1000 + i))
    open(f"{sk}/how-3/SKILL.md", "w").write("---\nname: how-3\ndescription: deploy the staging box\nlearned: true\n---\nssh in\n")
    os.utime(f"{sk}/how-3/SKILL.md", (1003, 1003))
    cfg = json.load(open(h + "/_shared/config.json"))
    cfg["mcp_servers"] = {"hob": {"command": [sys.executable, HOB, "mcp", "kin"], "env": {"HOBKIN_HOME": os.path.join(h, "mcphome")},
                                  "about": "hobkin's own tools"}}
    os.makedirs(os.path.join(h, "mcphome", "kin"), exist_ok=True)
    json.dump({"status": "idle"}, open(os.path.join(h, "mcphome", "kin", "state.json"), "w"))
    json.dump(cfg, open(h + "/_shared/config.json", "w"))
    p, a, d = start(h)
    def do(msg, t=30):      # one message, and wait for its answer (two sent together would be one message)
        n = outt(d).count("Done. Output") + outt(d).count("echo:")
        say(d, msg); until(lambda: outt(d).count("Done. Output") + outt(d).count("echo:") > n, t)
    do('call: write_file {"path": "bad.py", "content": "def f(:\\n    pass\\n"}')
    check("[checks] a Python file that doesn't parse says so in the same result, with the line",
          until(lambda: "its check fails: Python" in ctxt(d), 15) and "def f(:" in ctxt(d), ctxt(d)[-400:])
    do('call: write_file {"path": "good.json", "content": "{\\"a\\": 1}"}'); until(lambda: "good.json" in outt(d) and "Done. Output" in outt(d).split("good.json")[-1], 15)
    check("[checks] a file that passes adds nothing", "check fails" not in [l for l in ctxt(d).splitlines() if "Created" in l and "good.json" in l][-1])
    do('call: write_file {"path": "s.sh", "content": "if true; then\\necho x\\n"}')
    check("[checks] a shell script goes through bash -n", until(lambda: "s.sh (2 lines)\\n[hobkin: the file's saved, but its check fails: bash" in ctxt(d), 15), ctxt(d)[-300:])
    do('call: write_file {"path": "keep.txt", "content": "one\\n"}'); until(lambda: os.path.exists(d + "/work/keep.txt"), 15)
    do('call: edit_file {"path": "keep.txt", "old_text": "one", "new_text": "two"}')
    until(lambda: open(d + "/work/keep.txt").read() == "two\n", 15)
    do('call: write_file {"path": "new.txt", "content": "fresh"}'); until(lambda: os.path.exists(d + "/work/new.txt"), 15)
    say(d, "/undo 2"); until(lambda: "/undo: put back" in outt(d), 15)
    check("[undo] /undo N puts files back as they were (a file it made is gone again), and the agent is told",
          open(d + "/work/keep.txt").read() == "one\n" and not os.path.exists(d + "/work/new.txt")
          and until(lambda: "/undo put back 2 change(s)" in ctxt(d), 15), outt(d)[-400:])
    until(lambda: "echo:" in outt(d).split("/undo: put back")[-1], 15)
    say(d, "/feature checks off"); until(lambda: "checks off for" in outt(d), 10)
    do('call: write_file {"path": "bad2.py", "content": "def g(:"}'); until(lambda: "bad2.py" in ctxt(d) and "Done. Output" in outt(d).split("bad2.py")[-1], 15)
    check("[feature] /feature checks off: no checks, and it's kept in state.json",
          "check fails" not in ctxt(d).split("bad2.py")[-1] and st_of(d)["features"]["checks"] is False)
    sp = json.loads(open(d + "/context.jsonl").readline())["content"]
    check("[learn] the prompt asks for learned skills in _shared/skills, lists the 20 newest learned ones and points at search",
          "# Skills you learn" in sp and "_shared/skills/NAME/SKILL.md" in sp and "**how-22**" in sp and "**how-0**" not in sp
          and "3 more learned skills" in sp and "You have no work system" in sp, sp[-1500:])
    check("[learn] doing the same steps a second time is a reason to write a skill, and mechanical steps go in a script",
          "the same steps twice" in sp and "a script beside it for mechanical steps" in sp, sp[-1500:])
    do('call: skill {"name": "deploy staging"}')
    check("[learn] the skill tool with words finds a learned skill that isn't listed",
          until(lambda: "these fit" in ctxt(d) and "deploy the staging box" in ctxt(d).split("these fit")[1], 15), ctxt(d)[-400:])
    do('call: mcp {"server": "hob"}')
    check("[mcp-client] mcp lists a server's tools (schemas only when asked)",
          until(lambda: "hob's tools" in ctxt(d), 30) and "**goal**(" in ctxt(d) and "**say**(text: string)" in ctxt(d)
          and "inputSchema" not in sp, ctxt(d)[-600:])
    do('call: mcp {"server": "hob", "tool": "say", "arguments": {"text": "hello over mcp"}}')
    check("[mcp-client] mcp calls a tool and gives back its result",
          until(lambda: "Said." in ctxt(d), 20) and "hello over mcp" in read_or_empty(os.path.join(h, "mcphome", "kin", "out")), ctxt(d)[-400:])
    do('call: mcp {"server": "hob", "tool": "say", "arguments": {}}')
    check("[mcp-client] a tool's error comes back as an error", until(lambda: ctxt(d).count('"is_error": true') >= 1 and "text" in ctxt(d).split("say")[-1], 20))
    say(d, "/feature learn off"); until(lambda: "learn off for" in outt(d), 10)
    say(d, "/feature"); until(lambda: "features (/feature NAME on|off)" in outt(d), 10)
    check("[feature] /feature lists the helpers and where each stands",
          re.search(r"checks\s+off", outt(d)) and re.search(r"learn\s+off", outt(d)) and re.search(r"mcp\s+on", outt(d)), outt(d)[-500:])
    p.send_signal(signal.SIGTERM); p.wait(STOP_TIMEOUT)


@section("mcp", apis=False)
def sec_mcp():
    # hobkin mcp: the goal and reminders for another harness's agent, and its pushes (Claude Code, say)
    h = os.path.join(BASE, "harness"); d = os.path.join(h, "kin"); os.makedirs(d)
    json.dump({"status": "idle", "session": "s1"}, open(d + "/state.json", "w"))
    mock(48701, 100000)                       # for its brownie
    os.makedirs(h + "/_shared", exist_ok=True)
    json.dump({"model": "m", "models": {"m": {"api": "anthropic", "base_url": "http://127.0.0.1:48701", "model": "fake",
               "key_env": "TESTKEY"}}, "field_lore": False}, open(h + "/_shared/config.json", "w"))
    mp = subprocess.Popen([sys.executable, HOB, "mcp", "kin"], env={**os.environ, "HOBKIN_HOME": h, "TESTKEY": "test-key"}, text=True,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE); procs.append(mp)
    def rpc(i, method, params=None):
        mp.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}) + "\n"); mp.stdin.flush()
        return json.loads(mp.stdout.readline())
    init = rpc(1, "initialize", {"protocolVersion": "2025-06-18"})["result"]
    names = [t["name"] for t in rpc(2, "tools/list")["result"]["tools"]]
    set_ = rpc(3, "tools/call", {"name": "goal", "arguments": {"goal": "G", "what_would": "w", "steps": ["a", "b"]}})["result"]
    st = json.load(open(d + "/state.json"))
    check("[mcp] the goal and reminder tools, served over MCP; the goal lands in state.json beside the harness's keys",
          init["serverInfo"]["name"] == "hobkin" and "goal" in init["instructions"] and names == ["remind", "reminders", "goal", "brownie", "say"]
          and not set_["isError"] and st["goal"]["steps"] == ["a", "b"] and st["session"] == "s1", (names, set_, st))
    json.dump({**st, "status": "working", "last_from": "operator"}, open(d + "/state.json", "w")); time.sleep(1.5)
    json.dump({**json.load(open(d + "/state.json")), "status": "idle"}, open(d + "/state.json", "w"))
    check("[mcp] a turn that ends with steps left gets hobkin's carry-on in the queue",
          until(lambda: "[from hobkin] [hobkin: you stopped" in read_or_empty(d + "/queue"), 10), read_or_empty(d + "/queue"))
    rpc(4, "tools/call", {"name": "remind", "arguments": {"message": "look again", "in": "1s"}})
    check("[mcp] a reminder that comes due goes into the queue",
          until(lambda: "[from reminder]" in read_or_empty(d + "/queue") and "look again" in read_or_empty(d + "/queue"), 10))
    done = rpc(5, "tools/call", {"name": "goal", "arguments": {"done": [1, 2]}})["result"]
    check("[mcp] ticking every step closes the goal", not json.load(open(d + "/state.json"))["goal"]["open"], done)
    said = rpc(6, "tools/call", {"name": "say", "arguments": {"text": "an answer mid-turn"}})["result"]
    persona = subprocess.run([sys.executable, HOB, "persona", "kin"], env={**os.environ, "HOBKIN_HOME": h},
                             capture_output=True, text=True).stdout
    check("[persona] hobkin persona: how a hobkin is, for another harness, without hobkin's own tool guide",
          "You're kin, a hobkin" in persona and "harness's rules stand" in persona and "# How you are" in persona
          and "what they're good for" not in persona, persona[:300])
    check("[mcp] say puts the agent's words in its log", not said["isError"] and "agent> an answer mid-turn" in read_or_empty(d + "/out"))
    wrong = rpc(7, "tools/call", {"name": "say", "arguments": {"message": "lost words"}})["result"]
    check("[mcp] a say without its text field is an error, not a silent 'Said.'",
          wrong["isError"] and "text" in wrong["content"][0]["text"] and "lost words" not in read_or_empty(d + "/out"), wrong)
    odd = rpc(8, "tools/call", {"name": "remind", "arguments": {"message": "x", "in": "1h", "colour": "soon"}})["result"]
    check("[mcp] any tool: a field it doesn't know is an error naming the fields it has, and nothing is done",
          odd["isError"] and "no field colour" in odd["content"][0]["text"] and "message (required)" in odd["content"][0]["text"]
          and "soon" not in read_or_empty(d + "/reminders.json"), odd)
    # remind when: a watch fires with the command's output the first time it succeeds; one that never does gives up,
    # waking it too (a watch never goes quiet)
    flag = os.path.join(d, "flag")
    setr = rpc(9, "tools/call", {"name": "remind", "arguments": {"message": "the flag is up", "when": f"test -f {flag} && echo flag says hi || {{ echo not yet; false; }}", "every": "10s", "in": "10m"}})["result"]
    rpc(10, "tools/call", {"name": "remind", "arguments": {"message": "never mind", "when": "echo still no; false", "every": "10s", "in": "1s"}})
    tooquick = rpc(11, "tools/call", {"name": "remind", "arguments": {"message": "x", "when": "true", "every": "2s", "in": "5m"}})["result"]
    nodeadline = rpc(12, "tools/call", {"name": "remind", "arguments": {"message": "x", "when": "true"}})["result"]
    open(flag, "w").close()
    q = lambda: read_or_empty(d + "/queue")
    check("[mcp] remind when: fires with the command's output once it succeeds; gives up on time with the last output; checks no faster than 10s",
          until(lambda: "flag says hi" in q() and "gave up" in q(), 30) and "the flag is up" in q() and "still no" in q()
          and tooquick["isError"] and "10s" in tooquick["content"][0]["text"], [q()[-600:], tooquick])
    check("[mcp] remind when: the check runs once as it's set, and the reply shows what it did",
          "Run once now: exit code 1, printed: not yet" in setr["content"][0]["text"], setr)
    check("[mcp] remind when: a watch must say when to give up (no default deadline)",
          nodeadline["isError"] and "`in` or `at`" in nodeadline["content"][0]["text"], nodeadline)
    sent = rpc(13, "tools/call", {"name": "brownie", "arguments": {"task": "count the shelves"}})["result"]
    check("[mcp] a background brownie's report reaches the harness's queue (its record survives the watcher)",
          not sent["isError"] and until(lambda: "a brownie you sent reports back" in q(), 60), [sent, q()[-400:]])
    mp.kill()


@section("invalid-requests", apis=False, final=True)
def sec_invalid_requests():
    check("no invalid requests at all", "INVALID" not in open(LOG).read(), [l for l in open(LOG) if "INVALID" in l][:3])


def cleanup():
    for p in procs:
        if p.poll() is None: p.kill()
    for pid in [x for x in os.listdir("/proc") if x.isdigit()]:     # agents and brownies started in the background
        try:
            env = open(f"/proc/{pid}/environ", "rb").read().split(b"\0")
            if any(e.startswith(b"HOBKIN_HOME=" + BASE.encode()) for e in env):
                os.kill(int(pid), signal.SIGKILL)
        except (OSError, ValueError):
            pass
    shutil.rmtree(BASE, ignore_errors=True)


ap = argparse.ArgumentParser(description="hobkin's end-to-end tests (see the docstring at the top)")
ap.add_argument("--only", action="append", default=[], metavar="WORD",
                help="run the sections whose name or check tags contain WORD (and what they need); repeat, or WORD,WORD")
ap.add_argument("--list", action="store_true", help="list the sections, their check tags and what they need, and exit")
ap.add_argument("--plan", action="store_true", help="print the selected sections and dependencies as JSON, and exit")
ap.add_argument("--jobs", type=int, default=int(os.environ.get("HOBKIN_TEST_JOBS", min(4, os.cpu_count() or 2))),
                help="parallel dependency components (1–16, default: up to 4; 1 is the original sequential runner)")
ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
ap.add_argument("--sections", help=argparse.SUPPRESS)       # exact comma-separated names from parallel_runner
args = ap.parse_args()
words = [w.strip().lower() for a in args.only for w in a.split(",") if w.strip()]
if args.list:
    for s in SECTIONS:
        print(f"{s.name:22} {' '.join(s.tags)}" + (f"   (needs {', '.join(s.needs)})" if s.needs else ""))
    shutil.rmtree(BASE, ignore_errors=True); sys.exit(0)
try:
    chosen = chosen_exact(args.sections.split(",")) if args.sections else chosen_sections(words)
except ValueError as e:
    print(str(e), file=sys.stderr)
    shutil.rmtree(BASE, ignore_errors=True); sys.exit(2)
if not chosen:
    print(f"no section matches {', '.join(words) or args.sections} (--list shows them)", file=sys.stderr)
    shutil.rmtree(BASE, ignore_errors=True); sys.exit(2)
if args.plan:
    print(json.dumps([{"name": s.name, "needs": s.needs, "tags": s.tags, "apis": s.apis, "final": s.final}
                      for s in chosen]))
    shutil.rmtree(BASE, ignore_errors=True); sys.exit(0)
if not 1 <= args.jobs <= 16:
    ap.error("--jobs must be between 1 and 16 (the port range supports 16 workers)")
if not args.worker and not args.sections and args.jobs > 1:
    from parallel_runner import run
    try:
        code = run(HERE, words, args.jobs)
    finally:
        cleanup()
    sys.exit(code)
try:
    run_sections(chosen, not (words or args.sections))
finally:
    cleanup()
print("FAILED" if failed else "ALL PASSED")
sys.exit(1 if failed else 0)
