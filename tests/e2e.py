#!/usr/bin/env python3
"""Black-box test of the built binary over stdio: python3 tests/e2e.py build/blood-mem"""
import json, os, re, shutil, signal, subprocess, sys, tempfile, threading

BIN = os.path.abspath(sys.argv[1])
TOKEN = "ghp_" + "a8Zk3Lm9Qw2Xc7Vb5Nt1Ry6Ui4Op0Sd8Fg3Hj"  # fake
TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


class Server:
    def __init__(self, cwd, *flags):
        self.p = subprocess.Popen([BIN, *flags], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.n = 0
        self.info = self.ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def raw(self, line):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()

    def send(self, message):
        self.raw(json.dumps(message))

    def read(self):
        return json.loads(self.p.stdout.readline())  # anything but a JSON frame fails here

    def ask(self, method, params=None):
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, **({"params": params} if params is not None else {})})
        reply = self.read()
        assert reply["jsonrpc"] == "2.0" and reply["id"] == self.n, reply
        return reply.get("result", reply.get("error"))

    def call(self, tool, **args):
        r = self.ask("tools/call", {"name": tool, "arguments": args})
        if r.get("isError"):
            return "error: " + r["content"][0]["text"]
        assert json.loads(r["content"][0]["text"]) == r["structuredContent"]
        return r["structuredContent"]

    def close(self):
        """Ends the session. Returns stderr; stdout must hold nothing more."""
        out, err = self.p.communicate(timeout=10)
        assert out == "" and self.p.returncode == 0, (out, err, self.p.returncode)
        return err


def fails(cwd, *flags):
    p = subprocess.run([BIN, *flags], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    assert p.returncode != 0 and p.stdout == "" and p.stderr, (flags, p)
    return p.stderr


def handshake_and_tools(d):
    s = Server(d)
    assert s.info == {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "blood-mem", "version": "0.1.0"}}
    assert s.ask("ping") == {}
    tools = {t["name"]: t for t in s.ask("tools/list")["tools"]}
    assert sorted(tools) == ["memory_delete", "memory_get", "memory_list", "memory_save", "memory_search", "memory_stats"]
    assert tools["memory_save"]["inputSchema"]["required"] == ["title", "content", "kind"]
    assert [n for n, t in tools.items() if t["annotations"]["readOnlyHint"]] == ["memory_search", "memory_get", "memory_list", "memory_stats"]

    saved = s.call("memory_save", kind="decision", title="Rotate JWT keys", content="Keys rotate weekly.", key="auth/jwt", tags=["Security"], files=["./src/auth/jwt.ts"])
    assert saved == {"id": "mem_1", "created": True, "superseded": None, "redacted": []}, saved
    found = s.call("memory_search", query="rotation of jwt?")
    assert TIME.fullmatch(found["results"][0].pop("updated_at"))
    assert found == {"count": 1, "results": [{
        "id": "mem_1", "key": "auth/jwt", "kind": "decision", "title": "Rotate JWT keys", "status": "active",
        "tags": ["security"], "files": ["src/auth/jwt.ts"], "snippet": "Keys rotate weekly."}]}, found
    stats = s.call("memory_stats")
    assert stats.pop("db_bytes") > 0 and "No network" in stats.pop("sandbox")
    assert stats == {
        "total": 1, "by_kind": [{"name": "decision", "count": 1}], "by_status": [{"name": "active", "count": 1}],
        "top_tags": [{"name": "security", "count": 1}], "db_path": os.path.join(d, ".blood-mem/memory.db"),
        "read_only": False, "secret_mode": "reject", "max_bytes": 32768}, stats
    assert s.close() == ""


def hostile_input(d):
    s = Server(d)
    for line, code in [("{oops", -32700), ("[1", -32700), ('{"jsonrpc":"2.0","id":1,"method":"nope"}', -32601),
                       ('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"rm","arguments":{}}}', -32602)]:
        s.raw(line)
        assert s.read()["error"]["code"] == code, line
    s.raw("x" * 5_000_000)
    assert "error" in s.read()
    for bad in [dict(content=TOKEN), dict(title="see " + TOKEN), dict(files=["../../etc/passwd"]), dict(files=["/etc/passwd"]),
                dict(kind="gossip"), dict(content="x" * 32769), dict(surprise=1), dict(supersedes_id="mem_9"), dict(key="No Spaces")]:
        r = s.call("memory_save", **{"kind": "note", "title": "t", "content": "c", **bad})
        assert r.startswith("error: ") and TOKEN not in r, r
    r = s.call("memory_save", kind="note", title="t", content="c", **{TOKEN: 1})
    assert r.startswith("error: ") and TOKEN not in r, r
    for q in ['" OR 1=1 --', "NEAR(a b)", "title: x*", "^a", "a AND"]:
        assert "count" in s.call("memory_search", query=q), q
    assert s.call("memory_search", query="'\"*").startswith("error: ")
    assert s.call("memory_list", include_history=True)["total"] == 0
    assert s.close() == ""
    for name in os.listdir(os.path.join(d, ".blood-mem")):
        assert TOKEN.encode() not in open(os.path.join(d, ".blood-mem", name), "rb").read()


def redact_mode(d):
    s = Server(d, "--secret-mode", "redact")
    assert s.call("memory_save", kind="note", title="t", content=f"token {TOKEN}!")["redacted"] == ["github_token"]
    assert s.call("memory_get", id="mem_1")["content"] == "token [REDACTED:github_token]!"
    s.close()


def read_only(d):
    assert "no database" in fails(d, "--read-only")
    assert not os.path.exists(os.path.join(d, ".blood-mem"))
    s = Server(d)
    s.call("memory_save", kind="note", title="kept", content="c")
    s.close()
    db = os.path.join(d, ".blood-mem/memory.db")
    before = open(db, "rb").read()
    s = Server(d, "--read-only")
    assert "--read-only" in s.call("memory_save", kind="note", title="x", content="y")
    assert "--read-only" in s.call("memory_delete", id="mem_1", hard=True)
    assert s.call("memory_search", query="kept")["count"] == 1
    assert s.call("memory_stats")["read_only"] is True
    s.close()
    assert open(db, "rb").read() == before


def path_scope(d):
    os.mkdir(os.path.join(d, "ws"))
    os.mkdir(os.path.join(d, "outside"))
    ws = os.path.join(d, "ws")
    os.symlink("../outside", os.path.join(ws, "link"))
    os.symlink("../outside/new.db", os.path.join(ws, "dangling.db"))
    for path in ["../x.db", os.path.join(d, "outside/x.db"), "link/x.db", "dangling.db", ".", ""]:
        assert "--db must be inside" in fails(ws, "--db", path), path
    assert os.listdir(os.path.join(d, "outside")) == []
    Server(ws, "--db", os.path.join(ws, "deep/er/m.db")).close()
    assert os.path.exists(os.path.join(ws, "deep/er/m.db"))
    fails(ws, "--secret-mode", "maybe")
    open(os.path.join(ws, "junk.db"), "w").write("not a database" * 100)
    assert "damaged" in fails(ws, "--db", "junk.db")


def crash_and_share(d):
    """A killed server loses nothing it confirmed, and several servers can share one database."""
    s = Server(d)
    s.call("memory_save", kind="note", title="before crash", content="c")
    s.p.send_signal(signal.SIGKILL)
    s.p.communicate()
    ro = Server(d, "--read-only")
    assert ro.call("memory_list")["total"] == 1
    a, b = Server(d), Server(d)

    def write(server, name):
        for i in range(20):
            r = server.call("memory_save", kind="note", title=f"{name} {i}", content="c")
            assert "id" in r, r

    threads = [threading.Thread(target=write, args=x) for x in [(a, "a"), (b, "b")]]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert ro.call("memory_list")["total"] == 41
    [x.close() for x in (a, b, ro)]
    if not shutil.which("sqlite3"):
        print("     (no sqlite3 here, so its integrity check was skipped)")
        return
    db = os.path.join(d, ".blood-mem/memory.db")
    check = subprocess.run(["sqlite3", db, "PRAGMA integrity_check; SELECT count(DISTINCT id) FROM memories; SELECT count(*) FROM memory_fts WHERE memory_fts MATCH 'crash'"], capture_output=True, text=True)
    assert check.stdout == "ok\n41\n1\n", check


def verbose_logs_to_stderr(d):
    s = Server(d, "--verbose")
    s.call("memory_save", kind="note", title="private title", content="c")
    err = s.close()
    assert "call memory_save" in err and "private" not in err


failed = 0
for test in [handshake_and_tools, hostile_input, redact_mode, read_only, path_scope, crash_and_share, verbose_logs_to_stderr]:
    with tempfile.TemporaryDirectory() as tmp:
        try:
            test(os.path.realpath(tmp))
            print("ok  ", test.__name__)
        except Exception as e:
            failed += 1
            print("FAIL", test.__name__, type(e).__name__, str(e)[:600])
sys.exit(failed != 0)
