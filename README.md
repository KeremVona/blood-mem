# blood-mem

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Blood 0.0.26](https://img.shields.io/badge/Blood-0.0.26-8b0000)
![MCP over stdio](https://img.shields.io/badge/MCP-stdio-444)
![Status: experimental](https://img.shields.io/badge/status-experimental-orange)

**Project memory for coding agents, in a sandbox the compiler checks.**

blood-mem is a 4.4 MB [MCP](https://modelcontextprotocol.io) server that remembers a project's decisions, bugs and conventions in a local SQLite file, so your agent does not start from zero every session. It is written in [Anomaly's Blood](https://github.com/anomalyco/blood), where code can only use the capabilities it declares: blood-mem has no network access, starts no processes, and opens no files but its own database.

- **Small and quick:** one binary that starts in 1 to 2 ms.
- **Read tools cannot write.** That is a compile error, not a convention.
- **Keeps secrets out:** saves containing well-known API keys, tokens, private keys or database passwords are refused or redacted.
- **Keeps history:** a new decision replaces an old one without losing it.
- **Stays in the project:** the database cannot be outside the folder the server starts in.

[Quick start](#quick-start) · [Connect a client](#connect-a-client) · [Tools](#tools) · [How the sandbox works](#capability-boundaries) · [Benchmarks](#measured) · [Trade-offs](#pre-alpha-notes-and-trade-offs)

> [!WARNING]
> Blood is pre-alpha, and so is its SQLite library. Keep a backup of anything you cannot afford to lose.

## What an agent sees

Shortened:

```text
memory_save    {"kind":"decision","key":"auth/jwt","title":"Rotate JWT keys","content":"Keys rotate weekly.","files":["src/auth/jwt.ts"]}
            -> {"id":"mem_1","created":true,"superseded":null,"redacted":[]}
memory_search  {"query":"rotation of jwt?"}
            -> {"count":1,"results":[{"id":"mem_1","key":"auth/jwt","title":"Rotate JWT keys","snippet":"Keys rotate weekly.",...}]}
memory_save    {"kind":"note","title":"deploy","content":"token ghp_..."}
            -> isError: content looks like it contains a secret (github_token). Nothing was saved. Remove it and try again.
```

## Quick start

You need Docker, not Blood: the image has the pinned compiler.

```sh
git clone https://github.com/KeremVona/blood-mem
cd blood-mem
docker build -t blood-mem-dev .
docker run --rm -v "${PWD}:/work" blood-mem-dev blood build bloodmem.main --opt z -o build/blood-mem
```

This writes `build/blood-mem`, a Linux x86-64 binary (glibc, x86-64-v3). On Windows it runs in WSL 2, including with the project on a Windows drive. macOS is not tested.

## Connect a client

Start the server **in your project folder**: the database is `./.blood-mem/memory.db`, and `--db` cannot point outside that folder. Add `.blood-mem/` to your `.gitignore`.

**Claude Code**, from the project folder:

```sh
claude mcp add blood-mem -- /path/to/blood-mem
# Windows: claude mcp add blood-mem -- wsl.exe -e /path/in/wsl/blood-mem
```

**OpenCode 1.x**, in `opencode.json` (2.x nests servers under `mcp.servers`):

```json
{ "mcp": { "blood-mem": { "type": "local", "command": ["/path/to/blood-mem"], "enabled": true } } }
```

**Cursor**, in `.cursor/mcp.json`. The `cd` makes sure the server starts in the project. Cursor's Agents Window [may not fill in `${workspaceFolder}` yet](https://forum.cursor.com/t/project-cursor-mcp-json-fails-to-expand-workspacefolder-when-molten-agents-window-is-enabled-windows/179785); if the server does not start, write the full path instead:

```json
{ "mcpServers": { "blood-mem": { "command": "sh", "args": ["-c", "cd \"$0\" && exec /path/to/blood-mem", "${workspaceFolder}"] } } }
```

These follow each client's documented format. The server is tested by script, not yet inside each client.

### Options

| Flag | Default | |
|---|---|---|
| `--db <PATH>` | `./.blood-mem/memory.db` | Database file, inside the current folder |
| `--read-only` | off | Refuse every write |
| `--secret-mode <reject\|redact>` | `reject` | Refuse a secret, or store `[REDACTED:<type>]` instead |
| `--max-bytes <N>` | 32768 | Largest memory content |
| `--verbose` | off | Log tool names to stderr, never content |

## Tools

| Tool | |
|---|---|
| `memory_save` | Create a memory, or update the one with the same `key`. `supersedes_id` replaces another memory and keeps it as history |
| `memory_search` | Ranked search with stemming and prefixes. Filter by kind, tag or file path |
| `memory_get` | Full text, with what it replaced and what replaced it |
| `memory_list` | Newest first, with the same filters |
| `memory_delete` | Hides a memory. `hard: true` erases it, and scrubs the old bytes from the file |
| `memory_stats` | Counts, top tags, size, settings, and what the sandbox allows |

## Capability boundaries

In Blood, a function lists the services it `needs`, and each package has a limit (`caps`) on what it may be granted.

```mermaid
flowchart TD
    main["<b>main</b><br/>flags and wiring<br/>Fs · Clock · Stdio · Env"]
    server["<b>server</b><br/>MCP tools<br/>Clock · Stdio"]
    store["<b>store</b><br/>SQLite behind ScopedFs<br/>Fs · Clock · Stdio"]
    domain["<b>domain</b><br/>rules, secret scanner, storage interfaces<br/>no capabilities"]
    main --> server
    main --> store
    server --> domain
    store --> domain
```

There is no arrow from `server` to `store`: the MCP tools have no `Fs` and never see SQLite.

```blood
pub fn read_tool(..)       needs { domain.ReadOnlyMemoryStore }
pub fn write_tool(..)      needs { domain.ReadWriteMemoryStore, std.sys.Clock }
pub fn serve_read_only(..) needs { std.sys.Stdio, domain.ReadOnlyMemoryStore }
```

- **Read tools cannot write.** Calling a write from `read_tool` or `serve_read_only` does not compile.
- **`--read-only` holds at three levels:** the write service is absent, SQLite is opened as a reader, and `ScopedFs` refuses writes to the database and its log. SQLite may still write its `-shm` lock file.
- **`ScopedFs` limits SQLite itself** to the database, its `-wal`, `-shm` and `-journal` files, and its own temporary files beside them.
- **No network, no processes.** No package is granted either. A system call trace of a save and a search showed no sockets, no child processes, and no files opened except the database and the C library.

`tests/check_capabilities.sh` checks what the compiler does not, such as that nothing in `domain` asks its caller for a capability.

**What this does not protect against:** the secret scanner finds well-known formats, not every secret. If a client sends an unknown tool *name*, the `mcp` library repeats it in the error. Another program running as you can read or replace the database, and could swap a folder for a symlink after the path check. Blood's own checker has known gaps.

## Measured

| | |
|---|---|
| Blood | 0.0.26 (`#9278c48e`) |
| Binary, `--opt z` | 4.36 MB |
| Cold start, new database | 1.0 ms median, 1.2 ms p95 (50 runs) |
| Cold start, 1,000 memories | 2.0 ms median, 2.6 ms p95 (50 runs) |
| Cold start, Python baseline | 10.8 ms median |
| Search, 1,000 memories | 2.2 ms median |
| Save | 5.8 ms median |
| Hard delete, 1,000 memories | 106 ms median |
| Peak memory, search session over 1,000 memories | 8.5 MB |
| `blood test`, 38 tests, including compiling them | 15.6 s |

Measured by `tests/bench.py` in the Docker image. Cold start is from spawning the process to reading its `initialize` reply. The Python line is a script that answers `initialize` and does nothing else, so it shows the cost of an interpreter, not of a comparable server.

## Tests

```sh
docker run --rm -v "${PWD}:/work" blood-mem-dev sh -c '
  blood check && blood test && sh tests/check_capabilities.sh &&
  python3 tests/e2e.py build/blood-mem && python3 tests/bench.py build/blood-mem'
```

- **Lifecycle model:** `verify` explores every order of saves, supersedes and deletes over three memories and two keys. Links never form a cycle and are never replaced. It runs the same functions as the real store.
- **Two stores, one answer:** random histories run on SQLite and on a plain list, and must match.
- **Failing disk:** the disk fails at each write in turn, and the save must be complete or absent.
- **Random input** for paths and secrets. This found a real bug: `./C:` was cleaned into the drive path `C:`.
- **Adversarial review:** a second model attacked the scanner, and each input that got past it is now a test.
- **Black box:** exact JSON replies, malformed frames, symlink escapes, a killed server, and two servers writing at once.

## Pre-alpha notes and trade-offs

Blood 0.0.26 is pre-alpha, and `package.lock` pins it.

- **`bsqlite`, not the C SQLite library.** It is written in Blood, so there is no foreign code to trust, but it is young. The end-to-end test checks its files with stock `sqlite3`. Keep backups of anything important.
- **Search runs one query per word.** `bsqlite` has no FTS5 `OR` or `snippet()`, so results are merged in SQL and snippets are built in Blood.
- **Hard delete rebuilds the search index.** FTS5 keeps deleted words, and `bsqlite` cannot rebuild an index in place. It takes about 0.1 s with 1,000 memories.
- **Write-ahead log.** Saves took about 26 ms with the default journal and about 6 ms with the log.
- **`caps: []` is not proof of purity.** Such a package can still ask its caller for access, hence the extra script.
- **Storage interfaces live in `domain`.** A package needs every capability of its dependencies, so handlers that depended on `store` would have needed `Fs`.
- **A hand-written secret scanner.** The `regex` package would have added about 0.7 MB.
- **MCP versions** 2025-06-18 and later. Older clients are offered 2025-11-25.
- **Ids are a sequence** (`mem_1`), so the server needs no random source. An id is never reused.

## License

[MIT](LICENSE)
