# Structure of HandNavigate

Four programs grew here one after another. They share ideas, not a running process.

| Folder | What it is | State |
|---|---|---|
| `windows-agent/` | The Python collector: daily jobs, browser, checks, picture library, a local page | **In use**, on the Linux server too |
| `service/` | A Node worker with an address of its own that takes collection requests, plus Flickr, Openverse and Imgflip | Works; for a container |
| `desktop/` | The Windows app (Electron) for recording and running a workflow by hand | Released, 0.9.3 |
| `handnavigate/`, `ui/`, `recipes/`, `profiles/`, `examples/` | The first Python version and its transfer engine | Kept; `windows-agent` still uses a few of its files |

## The collector (`windows-agent/`)
| Path | What it does |
|---|---|
| `agent.py` | The commands: `serve`, `doctor`, `plan`, `run`, `login` |
| `core/collections.py` | Topics, jobs, the daily schedule, storing pictures |
| `core/sources.py` | The sites: allowed addresses, how a picture is recognised, what a sign-in wall looks like |
| `core/browser.py`, `media.py` | The browser itself; GIF and MP4 checks |
| `core/runtime.py`, `storage.py` | Runs one job at a time and remembers it across restarts |
| `core/models.py`, `policy.py`, `llm.py` | Shape and limits of a plan; a local model that can write one |
| `core/server.py`, `ui/` | The local page, `127.0.0.1:47841` |
| `tools/` | One-off collecting and checking, and `remote_login.py` for signing in on the server |
| `migrations/` | Its own tables: `collection_topics`, `collection_jobs`, `collection_runs`, `collected_images` |

**A run:** the schedule finds a job that is due → open the search page → take the pictures shown, one address each → fetch the largest original → check and
compare fingerprints → store the file and its row → report `VERIFIED`, or stop with the reason.

## The worker (`service/`)
`server.cjs` (address, `127.0.0.1:47832`) → `collections.cjs` (jobs and limits) → `browser.cjs`, `flickr.cjs`, `openverse.cjs`, `imgflip.cjs` → `bridge.cjs`
and `stickerdock.cjs` (hand over to the receiver). `registry.cjs` turns an approved workflow into a source, `lock.cjs` keeps it to one worker.

## Settings
- **Collector**, in `windows-agent/.env`: `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, `SUPABASE_DB_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_NAME`.
  `HANDNAVIGATE_REMOTE_RUNNER=1` marks the server.
- **Worker**, in its environment: `STICKERDOCK_BASE_URL` and `STICKERDOCK_INGEST_TOKEN`.

## Where it runs
| Folder | For |
|---|---|
| `deploy/free-vm/` | The Linux server: `bootstrap-browser.sh`, the service file `handnavigate-browser.service`, the schedule driver |
| `deploy/railway/` | The worker as a daily container |
| `deploy/vm/` | A private server with a visible browser |

GitHub builds and tests a part when that part changes (`windows-agent.yml`, `service.yml`, `desktop.yml`, `qualification.yml`, and one per image in `deploy/`).
Nothing is put on a server from GitHub.

## More to read
`windows-agent/README.md` and `VALIDATION.md` (what was really tried), `API.md` (the worker's address), `CUSTOM_SOURCES.md` (adding a site),
`COLLECTION_WORKSPACE.md` (operating it), `research/` (dated notes). Files named after a version are history.
