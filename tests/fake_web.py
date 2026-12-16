"""A small web for the tests: pages, a long page, JSON, an image, a meta refresh, a SAML-style SSO
login (redirect, auto-submitting form, cookie), DuckDuckGo-like results and its bot check, and an
HTTPS host that requires a client certificate.

    fake_web.py HTTP_PORT HTTPS_PORT CERT_DIR      (CERT_DIR holds ca.pem, server.pem, server.key)
"""
import json, os, ssl, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d4944415478da63fccf00000301010018dd8db40000000049454e44ae426082")
PAGE = """<html><head><title>Team Wiki: Deploys</title><style>.x{}</style></head><body>
<nav><a href="/">Home</a></nav><h1>Deploys</h1><p>Run <b>make deploy</b> after reading <a href="/runbook">the runbook</a>.</p>
<script>alert("no")</script><ul><li>check the dashboard</li><li>tell the channel</li></ul></body></html>"""
DDG = """<html><body>
<div class="result results_links"><h2 class="result__title"><a rel="nofollow" class="result__a"
 href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2Flibrary%2Fhtml.parser.html&amp;rut=abc">html.parser &mdash; Simple HTML and XHTML parser</a></h2>
<a class="result__snippet" href="//duckduckgo.com/l/?uddg=x">This module defines a class <b>HTMLParser</b> which serves as the basis for parsing.</a></div>
<div class="result result--ad"><a class="result__a" href="https://duckduckgo.com/y.js?ad_domain=ads.example">Buy parsers</a></div>
<div class="result results_links"><h2 class="result__title"><a rel="nofollow" class="result__a"
 href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fparsing&amp;rut=def">Parsing HTML in Python</a></h2>
<a class="result__snippet" href="x">A gentle guide to <b>parsing</b>.</a></div></body></html>"""


POSTED = []      # replies posted to the board's chat
# A second board, for chat delivered like a terminal's and the live feed: its chat (held requests), what's posted
CHAT2 = [{"id": 5, "thread": 7, "thread_name": "frank", "from": "frank",
          "text": "is the build done? (token tok-live-123456)", "needs_reply": True},
         {"id": 6, "thread": 8, "thread_name": "builds", "from": "bot-2", "text": "fyi: nightly is green", "needs_reply": False}]
POSTED2, READ2, LIVE2, INBOX2 = [], [], [], []
WAITS = []       # the board's /api/wait requests, as asked (path and query)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, code, body, ctype="text/html; charset=utf-8", headers=None):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("content-type", ctype)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        path, _, query = self.path.partition("?")
        q = urllib.parse.parse_qs(query)
        if getattr(self.server, "tls", False):        # the client-certificate host
            cert = self.connection.getpeercert() or {}
            cn = dict(x[0] for x in cert.get("subject", ())).get("commonName", "?")
            return self.send(200, f"<html><body><p>Internal page, read with the certificate of {cn}.</p></body></html>")
        if path == "/page":
            return self.send(200, PAGE)
        if path == "/long":
            return self.send(200, "".join(f"line {i}\n" for i in range(1, 1001)), "text/plain")
        if path == "/data.json":
            return self.send(200, json.dumps({"team": "blue", "deploys": [1, 2]}), "application/json")
        if path == "/api/issues":                            # a tracker's API: clutter round what matters
            return self.send(200, json.dumps({"expand": "names,schema", "self": "http://t/rest/search", "total": 2, "issues": [
                {"key": "OPS-1", "self": "http://t/rest/issue/1", "fields": {"summary": "Rotate the certs", "assignee": None,
                 "labels": [], "status": {"name": "In Progress", "iconUrl": "http://t/i.png"}, "description": "First line\nsecond line"}},
                {"key": "OPS-2", "self": "http://t/rest/issue/2", "fields": {"summary": "Patch the hosts", "assignee": None,
                 "labels": ["urgent"], "status": {"name": "To Do", "iconUrl": "http://t/i.png"}}}]}), "application/json")
        if path == "/wiki/long-page":                        # a wiki page: menus all round, the article in #main-content
            nav = "".join(f'<li><a href="/space/{i}">Space {i}</a></li>' for i in range(40))
            return self.send(200, f"""<html><head><title>Runbook</title></head><body><nav id="sidebar"><ul>{nav}</ul></nav>
<div id="main-content" class="wiki-content"><h1>Runbook</h1><p>Intro, see <a href="/policy">the policy</a>.</p>
<h2>Deploying</h2><p>Run <a href="/deploy">deploy</a> on a Tuesday.</p><h3>Rollback</h3><p>Undo it.</p>
<h2>Monitoring</h2><p>Watch the graphs.</p></div><footer>Footer stuff</footer></body></html>""")
        if path == "/img.png":
            return self.send(200, PNG, "image/png")
        if path == "/refresh":
            return self.send(200, '<html><head><meta http-equiv="refresh" content="0; url=/page"></head><body>Moving...</body></html>')
        if path == "/wiki/secret":
            if "session=ok" in (self.headers.get("cookie") or ""):
                return self.send(200, "<html><body><h1>Secret</h1><p>The deploy password is in the vault.</p></body></html>")
            return self.send(302, "", headers={"Location": "/sso/login?return=/wiki/secret"})
        if path == "/sso/login":
            back = q.get("return", ["/"])[0]
            return self.send(200, f"""<html><body onload="document.forms[0].submit()"><noscript>JavaScript is off: press Continue.</noscript>
<form method="post" action="/sso/acs"><input type="hidden" name="SAMLResponse" value="signed-assertion">
<input type="hidden" name="RelayState" value="{back}"><input type="submit" value="Continue"></form></body></html>""")
        if path == "/board/api/chat/inbox":                  # its chat: one message from a person, until answered
            mine = self.headers.get("authorization") == "Bearer tok-9"     # (only for the front desk's test agent)
            msgs = [] if POSTED or not mine else [{"id": 5, "thread": 7, "thread_name": "frank", "from": "frank",
                                                   "text": "is the build done?", "needs_reply": True}]
            return self.send(200, json.dumps({"messages": msgs}), "application/json")
        if path == "/board/api/wait":                         # a worker set to some projects gets a ticket in one
            WAITS.append(self.path)
            wanted = [p for p in q.get("project", [""])[0].split(",") if p]
            if wanted:
                return self.send(200, json.dumps({"reason": "ready", "tickets": [
                    {"id": "amber-otter", "title": "File the records", "status": "ready", "project": wanted[0]}]}),
                    "application/json")
            time.sleep(1)
            return self.send(200, json.dumps({"reason": "timeout", "tickets": []}), "application/json")
        if path == "/hb2/api/chat/inbox":                    # held until there's something newer than `after`
            INBOX2.append(self.path)
            after, wait = int(q.get("after", ["0"])[0]), float(q.get("wait", ["0"])[0])
            end = time.time() + min(wait, 2)
            while True:
                msgs = [m for m in CHAT2 if m["id"] > after]
                if msgs or time.time() >= end:
                    break
                time.sleep(0.1)
            return self.send(200, json.dumps({"messages": msgs}), "application/json")
        if path == "/hb2/seen":
            return self.send(200, json.dumps({"posted": POSTED2, "read": READ2, "live": LIVE2, "inbox": INBOX2}),
                             "application/json")
        if path == "/board/waits":
            return self.send(200, json.dumps(WAITS), "application/json")
        if path == "/board/posted":
            return self.send(200, json.dumps(POSTED), "application/json")
        if path in ("/board/api/me", "/board/api/skill"):     # a hearthboard, for hobkin --hearthboard
            if self.headers.get("authorization") != "Bearer hb-good":
                return self.send(401, json.dumps({"error": "bad token"}), "application/json")
            if path.endswith("/me"):
                return self.send(200, json.dumps({"username": "worker.7", "kind": "agent", "guidance": ""}), "application/json")
            return self.send(200, "---\nname: hearthboard\ndescription: Work with the board\n---\n# Board skill\n", "text/markdown")
        if path == "/ddg":
            return self.send(200, DDG)
        if path == "/ddg-blocked":
            return self.send(200, '<html><body><form id="challenge-form" action="//duckduckgo.com/anomaly.js?cc=botnet">'
                                  '<div class="anomaly-modal__title">Unfortunately, bots use DuckDuckGo too.</div></form></body></html>')
        self.send(404, "<html><body>Not found</body></html>")

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
        if self.path == "/board/api/live":                    # the board workers' live feeds: taken, not checked
            return self.send(200, '{"seq": 1}', "application/json")
        if self.path == "/hb2/api/live":
            LIVE2.append({"body": json.loads(raw), "auth": self.headers.get("authorization")})
            return self.send(200, '{"seq": 1}', "application/json")
        if self.path == "/hb2/inject":                        # the test sends a new chat message
            CHAT2.append(json.loads(raw))
            return self.send(200, "{}", "application/json")
        if self.path.startswith("/hb2/api/chat/") and self.path.endswith("/read"):
            READ2.append(self.path)
            return self.send(200, "{}", "application/json")
        if self.path.startswith("/hb2/api/chat/"):
            POSTED2.append({"path": self.path, "body": raw, "auth": self.headers.get("authorization")})
            return self.send(201, "{}", "application/json")
        if self.path.startswith("/board/api/chat/"):
            POSTED.append({"path": self.path, "type": self.headers.get("content-type"), "body": raw,
                           "auth": self.headers.get("authorization")})
            return self.send(201, "{}", "application/json")
        data = urllib.parse.parse_qs(raw)
        if self.path == "/sso/acs" and data.get("SAMLResponse") == ["signed-assertion"]:
            return self.send(302, "", headers={"Location": data.get("RelayState", ["/"])[0], "Set-Cookie": "session=ok; Path=/"})
        self.send(403, "<html><body>Bad login</body></html>")


if __name__ == "__main__":
    http_port, https_port, certs = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
    plain = ThreadingHTTPServer(("127.0.0.1", http_port), H)
    secure = ThreadingHTTPServer(("127.0.0.1", https_port), H)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(os.path.join(certs, "server.pem"), os.path.join(certs, "server.key"))
    ctx.load_verify_locations(os.path.join(certs, "ca.pem"))
    ctx.verify_mode = ssl.CERT_REQUIRED                 # no client certificate, no page
    secure.socket = ctx.wrap_socket(secure.socket, server_side=True)
    secure.tls = True
    threading.Thread(target=secure.serve_forever, daemon=True).start()
    plain.serve_forever()
