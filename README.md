# Relay · Dispatch

A FastAPI dispatch board for field service. The planner checks stock, explains why a visit can start or needs to wait and asks the dispatcher for approval. The server checks the latest records before allocating parts. Use the fictional jobs on a local computer. See [test results and limits](REPORT.md).

## Start a fresh desk

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
./launch.sh --temporary
```

Run in an interactive terminal. Open the printed http://127.0.0.1 URL. The synthetic email is `alex@relay.example`. Use the disposable passphrase printed only in that terminal. Leave the process running while reviewing. Stop just this instance with Control-C. Rerun the same command for a fresh URL, passphrase, cookie name and database. A normal shutdown removes the temporary directory. An abrupt host crash can leave private temporary data behind. No sign-in value is distributed in this directory.

Temporary mode always uses a single-process lock and deterministic planning, with Redis and OpenAI disabled. It uses a private SQLite file for the lifetime of this launch. It does not reuse older desks. The original persistent mode is retained for future development, separate from the review. Running without `--temporary` initializes a local data folder and writes a transient passphrase file. Never point it at another instance's data.

## Service areas and map provider

Customers have optional named service areas, independent of addresses. Search by district, use Filters, or select **Area map**. Markers identify approximate Portland neighborhoods. Select a marker to locate its group, then a visit to inspect the job. No geocoder, GPS, route optimization or dispatch messaging is connected.

The default is the standard [OpenStreetMap raster service](https://operations.osmfoundation.org/policies/tiles/), best effort with no SLA. The browser requests visible XYZ tiles over HTTPS after sign-in, using its normal user agent, origin-only Referer and browser HTTP cache. No bulk fetch, offline pack, credential, proxy, query token or cache bypass. The tile host sees the visitor's IP, loopback origin and generic map region. Attribution links to [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Keep the credit visible, including in captures. If tiles fail, the job and list still work. Retry manually when appropriate. For high traffic use an appropriately licensed provider with capacity guarantees.

- `RELAY_MAP_PROVIDER=off ./launch.sh --temporary` disables external imagery. This is the fully local option.
- `RELAY_MAP_PROVIDER=osm` selects the built-in standard tiles.
- `RELAY_MAP_PROVIDER=custom` loads a local `relay/raster-provider.json` at startup. Configure only a provider that allows this use with anonymous CORS, HTTPS XYZ PNG tiles of 256 pixels at zooms 12–16, normal browser caching, and a public attribution link. Supply three plain strings as shown below. This example uses a reserved domain and will not deliver tiles. No API keys or customer fields belong in this file. The server validates the format and grants image access to that origin only. Unrecognized configurations fail closed.

```json
{"template":"https://tiles.example/base/{z}/{x}/{y}.png","credit":"Provider attribution","copyright":"https://tiles.example/terms"}
```

## Optional OpenAI adapter

Live compatibility, model access, costs and quality remain unverified. No API key is needed for local planning. Temporary mode never activates OpenAI. For a separately authorized future test the inherited server adapter requires a server-side OpenAI project API key (`OPENAI_API_KEY`), explicit opt-in (`RELAY_OPENAI_ENABLED=1`) and access to an allowlisted model in [openai.py](relay/openai.py). Verify the chosen model and account terms first. No API secrets belong in a web UI, repository or command line. The adapter can incur charges. Never use real customer records.

### OpenAI boundary

- [The Python adapter](relay/openai.py) uses [OpenAI Responses](https://developers.openai.com/api/reference/typescript/resources/responses/methods/create) and [function calling](https://developers.openai.com/api/docs/guides/function-calling) over the built-in TLS client. It targets only `POST https://api.openai.com/v1/responses`. The runtime key goes only in the Authorization header. Every request specifies `store: false`, `service_tier: "default"`, reasoning effort `none`, a required function from a shrinking allowlist, strict schemas and `parallel_tool_calls: false`. Review [data controls](https://developers.openai.com/api/docs/guides/your-data) before use. Disabling storage does not guarantee zero retention.
- Only untouched version-one #1041 or #1044 and its original linked part are eligible. The server verifies the owner, private seed markers and exact facts. Edits disqualify the pair. Use a fresh directory exclusively for this copy. The only record fields sent are status, priority, quantity and stock, validated before use. Editable text, notes, contact details and record IDs remain local.
- The model requests `read_job()` and `read_part()` once each, in either order. A third and final `recommend` may advise dispatch or hold. Each completed response must have exactly one allowed function call with a fresh call ID and exact JSON arguments. A refusal, malformed call, unsupported response, repeated read, early recommendation, exhaustion or stock conflict fails closed. Only a validated dispatch recommendation backed by sufficient stock and unchanged source records can reach pending. The server derives all proposal fields and amounts from its own records. Only **Approve & apply** authorizes issuance and a status change.
- One attempt allows up to three sequential requests, 512 output tokens per turn, 64 KiB per request or response and 18 seconds for inference. The adapter allows one active loop and one transport worker per process. It does not follow redirects, retry on failure, switch providers or resume an interrupted call. Local SQLite contention and cleanup can add latency.
- [The controller](relay/runs.py) rechecks the current attempt, owner, job, linked stock and seed eligibility under a brief SQLite writer reservation through worker launch. It releases the reservation before waiting. An edit during the wait can invalidate the proposal and block later turns. Handoff to a worker cannot guarantee when bytes leave the machine. An already-dispatched request may still execute and consume quota after an edit or timeout. A delayed worker cannot run tools, send another turn or approve anything. A process interruption or storage failure may leave planning unfinished until startup recovery.
- The trace records preflight, worker handoff, elapsed time, validated calls and typed results, safe token counts if supplied, and the local decision. The next request receives only the reconstructed call and matching typed output alongside the static instructions and current allowlist. Raw errors, free-form provider output, reasoning and call IDs stay out of the trace. `live_inference` indicates at least one validated call from the real transport. The scripted path reports no live inference. A subsequent failure still fails the run.

### Installed dependencies

- Python 3.12.9, SQLite 3.55.0 via Python, FastAPI 0.165.1, Uvicorn 0.55.0, Pydantic 2.14.4 and cryptography 50.0.2. See [requirements.txt](requirements.txt) for the tested packages. The scripts use `RELAY_PYTHON` or `python3`, with bytecode writes disabled. Only the interpreter and installed packages are used. No project code, configuration or database is imported from there.
- The source copy is self-contained apart from installed runtimes. To use another compatible existing environment, set `RELAY_PYTHON` to its Python executable. The launcher uses POSIX file locking and permissions. Native Windows is untested.
- The browser needs no Node runtime. The browser **tests** use Node 26.13.0, [Playwright 1.62.1](package.json) and an existing Chromium headless shell. Run `npm install` and `npx playwright install chromium` for the browser tests. Override `NODE_PATH` and `RELAY_CHROMIUM` for other installed copies.
- Local SVG icons were extracted from the installed Lucide 1.8.0 package. See its [license](relay/static/LUCIDE-LICENSE.txt). The Relay mark and condenser illustration are local project artwork. No installs, account creation, service restarts, cloud provisioning or model downloads are required.

## A first run

1. Choose **Dispatch**. The first launch seeds 10 sites, 10 parts and 17 visits across three days. Use the date control and **All dates** if the calendar has moved on.
2. Select **AC compressor repair** at Juniper House, job **#1041**. The part starts with 12 available. Choose **Plan dispatch** and inspect **Tool trace**. The initial proposal has no effect on stock.
3. Close or reload. Open **Review plan** or **Planner runs**. Approve to issue one capacitor and move the job to **In progress**. Replaying this approval returns the same result.
4. Select **Thermostat replacement**, **#1044**. The first plan fails on empty stock. Choose **Edit stock**, set the stock to 3, save and **Retry planning**. Reject the revised plan to leave the 3 units untouched.
5. Try **New customer**, **New part** and **New job** to link your own synthetic examples. Select any row to inspect or edit it. A linked customer or part cannot be deleted until the reference has been removed. On a phone, open a job to see the details and swipe across the status tabs.

## What actually runs

| Area | Behavior |
| --- | --- |
| Records | SQLite in WAL mode. Strict typed input, field limits, owner-scoped queries, composite foreign keys and versions for stale edits. Status, priority and search parameters are supported by the API. The board filters the small fetched dataset by date, technician, priority, status and search text. |
| Authentication | A synthetic local identity, Argon2id with random 16-byte salts, 32 MiB, three passes and one lane. The server hashes 256-bit session tokens and enforces an eight-hour expiry. Login rotates the current session. Logout revokes it. Failed or in-flight attempts are limited to eight per source in 60 seconds. |
| Browser safeguards | The cookie is HTTP-only, SameSite Strict, scoped to `/api` and secure on HTTPS. The local server uses loopback HTTP. Mutations check a session-bound CSRF token and reject conflicting browser origins. Same-origin scripts and API, one optional tile image origin, host checks, no-store API responses, CSP, a 32 KiB API input cap and disabled public API docs. |
| Planning | Owner-scoped reads feed the selected planner. Simulation uses deterministic rules. OpenAI requests two reads and a recommendation. The server builds the exact change from database records. Only scheduled and on-hold jobs can start. A planner cannot select new targets, change quantity or execute writes. |
| Coordination | Local coordination uses an in-process lock. When separately configured, a namespaced Redis lease covers each part during planning and approval, or the job if it has no part. It uses `SET NX EX` with a random owner token, a 30-second expiry and a conditional Lua release. There is no lock during human review. A SQLite writer transaction rechecks state, attempt, versions, ownership, part linkage and stock at approval. |
| Audit and replay | SQLite stores the owner, request key, plan snapshot, attempts and ordered tool events with UTC times. One active plan per job. Retrying an accepted request returns its result. Changing job or mode under a key conflicts. OpenAI is single-attempt. Simulation retains up to three attempts per run. Stale approvals fail. Approval, issuance and status update commit with the audit events. Open plans survive reload. Only persistent data folders survive a restart. Interrupted planning is marked failed on the next startup. |

Design references include [OWASP password storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html), [OWASP session management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html), [OWASP CSRF prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) and the [Redis single-instance lock pattern](https://redis.io/docs/latest/develop/clients/patterns/distributed-locks/).

### API contract

`POST /api/login` accepts email and password. Login and `GET /api/me` return profile data and a CSRF value used as `X-CSRF-Token` for authenticated mutations, including `POST /api/logout`. All request bodies are JSON. Ownership comes from the session.

| Routes | Inputs |
| --- | --- |
| `GET/POST /api/{customers,parts,jobs}` | List or create. Lists accept `q`. Jobs also accept `status` and `priority`. |
| `GET/PUT/DELETE /api/{collection}/{id}` | PUT sends the full editable record and current `version`. DELETE takes `?version=…`. The schemas are in [records.py](relay/records.py). |
| `GET /api/map` | Authenticated tile configuration or an empty object if switched off. |
| `GET /api/runs/modes` | Authenticated availability flags only. |
| `POST /api/runs` | JSON `job_id` and a per-request UUID in `Idempotency-Key`. Default `mode` is `simulation`. `openai` requires `synthetic: true` and a server-enabled planner. |
| `GET /api/runs` and `GET /api/runs/{id}` | Owner's run history, plans and traces. |
| `POST /api/runs/{id}/{approve,reject,retry}` | JSON `attempt` must identify the reviewed attempt. A replay cannot issue stock twice. OpenAI retry is rejected. |

A recorded planning failure returns the run with HTTP 200 and `status=failed`. Read the status and error. Stale or busy approvals return 409. An unavailable coordinator during approval returns 503 and leaves the proposal pending. Refresh before deciding again. Missing session, CSRF, missing or foreign object, invalid input and throttling use 401, 403, 404, 422 and 429 respectively.

## Model and scope limits

Simulation runs entirely in process. The only alternate planning mode is OpenAI. No local model, model download or provider SDK is needed.

- Single workstation, one process and synthetic data only. The owner can approve their own proposal. There is no independent second reviewer, MFA, password recovery, public sign-up or managed identity lifecycle. Local administrators can read the runtime passphrase and change the database or history. Never share the `.local` directory.
- Markers show approximate neighborhoods. Multiple jobs can share an area. There is no GPS, route calculation, full technician availability check, invoicing, messaging or external dispatch. Times are wall times for one local desk. Stock represents a single store. Each job can require one part type. At most three available units counts as low stock.
- Manual edits are independent of planning. Changing a status directly does not issue inventory. Reopening a previously applied job and explicitly approving a new run can issue additional stock. A proposal reserves nothing. Use refresh after changes in another tab. Large datasets, paging, multiple writers across hosts and high availability are outside this local version.
- The Redis client implements just the required RESP2 commands on loopback. There is no Redis TLS, ACL credential, failover or lease renewal. Correctness also depends on SQLite version checks. No cloud deployment is included.

## Offline checks

```sh
./verify-offline.sh
```

This script runs the in-process ASGI suite with a clean environment, blocked Python network sockets, disposable SQLite databases, synthetic identities and fake transport. It excludes four live Redis integrations. [OpenAI regressions](tests/test_openai.py) cover both read orders, malformed and parallel calls, repeated IDs, refusal, timeout, redaction, model limits, early termination, races on independent SQLite connections, stock, approval and replay. The separate browser harness and live Redis tests are outside this offline verification. See [checks and limits](REPORT.md). The inherited AWS design is historical and has not been re-priced or deployed.
