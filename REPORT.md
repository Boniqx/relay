# Relay · Local review


## Verified locally

- `./verify-offline.sh` passed 102 tests. Four live Redis tests were deliberately deselected. Disposable SQLite covered authentication, expiry, CSRF, ownership, CRUD, area validation, stale edits, transaction rollback, replay, contention and retry. Provider responses for OpenAI were scripted.
- `./check-browser.sh` passed in Chromium 149 on desktop and emulated phone, including layout checks at 11 widths from 320 to 1440 px. Tested rejected login, logout, linked records, search, new queues, technician time collision and inventory warnings, district save and filter, approval across reload, duplicate and stale decisions, retry after restock and rejection. Approval and trace.
- `./check-map.sh` blocked external tiles and verified visible fallback, attribution, manual retry and job access at both sizes. A simulated disabled configuration made no tile requests. Provider switching and bad configurations were tested in Python. Mobile failure.
- `./check-map.sh --live` loaded three visible tiles at zoom 14 on the desktop. `./check-map.sh --live-mobile` loaded six tiles at zoom 12 on the 390 px overview. The ten area markers included Buckman, whose selection highlighted Fieldstone Books. Each test observed one successful anonymous GET per visible 256 × 256 image from `https://tile.openstreetmap.org/{z}/{x}/{y}.png`, a Referer containing only the loopback origin, no Cookie or Authorization and no cache-bypass headers. Browser caching stayed enabled. No requests for hidden phone details or before sign-in. Visible [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright) attribution. [Usage policy](https://operations.osmfoundation.org/policies/tiles/).

## Limits

OSM is best effort with no SLA. A successful check cannot guarantee future availability. Long-term cache expiry and an alternate external provider were not tested. Locations use broad sample neighborhoods, never real addresses. No route, messaging, geocoding or location service is connected. Time warnings check identical start times only. This is a single-user local desk with manual approval, no public deployment or production security sign-off. Browser coverage used Chromium emulation, without physical phones. No live Redis or remote inference was used in this review. The planner runs deterministic rules. Only future optional OpenAI use requires an OpenAI project API key and eligible model access. No token is required for the default map.
