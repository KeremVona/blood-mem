#!/usr/bin/env python3
"""Measures size, cold start, latency and memory: python3 tests/bench.py build/blood-mem

Cold start is the time from spawning the process to reading its `initialize` reply. The baseline is a Python script that
answers the same request and does nothing else, so it shows the cost of starting an interpreter, not of a full server.
"""
import json, os, statistics, subprocess, sys, tempfile, time

BIN = os.path.abspath(sys.argv[1])
RUNS, ENTRIES, SEARCHES = 50, 1000, 200
INIT = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "b", "version": "1"}}})
BASELINE = "import sys,json\nfor l in sys.stdin:\n    r=json.loads(l); print(json.dumps({'jsonrpc':'2.0','id':r['id'],'result':{}}),flush=True)"


def start(cmd, cwd):
    p = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    ask(p, INIT)
    return p


def ask(p, line):
    p.stdin.write(line.encode() + b"\n")
    p.stdin.flush()
    return p.stdout.readline()


def call(p, tool, **args):
    t = time.perf_counter()
    reply = ask(p, json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool, "arguments": args}}))
    ms = (time.perf_counter() - t) * 1000
    assert b'"isError":true' not in reply and b'"error"' not in reply, reply
    return ms


def cold(cmd, cwd):
    times = []
    for _ in range(RUNS + 3):
        t = time.perf_counter()
        p = start(cmd, cwd)
        times.append((time.perf_counter() - t) * 1000)
        p.communicate()
    return times[3:]


def row(name, ms):
    ms = sorted(ms)
    print(f"{name:<34}{statistics.median(ms):8.2f} ms median {ms[int(len(ms) * 0.95)]:8.2f} ms p95")


def peak_mb(p):
    return next(int(l.split()[1]) for l in open(f"/proc/{p.pid}/status") if l.startswith("VmHWM")) / 1024


with tempfile.TemporaryDirectory() as d:
    print(f"{'binary':<34}{os.path.getsize(BIN) / 1e6:8.2f} MB")
    row("cold start, new database", cold([BIN, "--db", "small.db"], d))
    row("cold start, python3 baseline", cold([sys.executable, "-c", BASELINE], d))
    p = start([BIN], d)
    words = "auth cache deploy index login queue retry schema token worker".split()
    saves = [call(p, "memory_save", kind="note", title=f"{words[i % 10]} note {i}", tags=[words[i % 7]], files=[f"src/{words[i % 10]}/{i}.ts"],
                  content=f"The {words[i % 10]} service talks to {words[(i * 3 + 1) % 10]}. " * 8) for i in range(ENTRIES)]
    row(f"save, over {ENTRIES} entries", saves)
    p.communicate()
    p = start([BIN], d)
    row(f"search, {ENTRIES} entries", [call(p, "memory_search", query=f"{words[i % 10]} {words[(i + 3) % 10]}") for i in range(SEARCHES)])
    print(f"{'peak memory, search session':<34}{peak_mb(p):8.1f} MB")
    row("hard delete", [call(p, "memory_delete", id=f"mem_{i}", hard=True) for i in range(1, 6)])
    p.communicate()
    row(f"cold start, {ENTRIES} entries", cold([BIN], d))
