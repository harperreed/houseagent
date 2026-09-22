# Judgment and camera response tables

Doctor Biz requested dashboard tables for judgments and image-analysis responses.
The existing Flask/MQTT dashboard remains the application; no hosting migration,
image service, or stored photos are part of this task.

- Judgments: newest first, time, site/floor/zone, category, significance,
  confidence, narrate, inspect, and model. Narrate means eligibility, not delivery.
- Camera analysis: newest first, capture time, camera, location, and full analysis.
  Render metadata-only events without requiring an image. Preserve manual camera
  actions; page load and reconnect must not request snapshots.
- Use semantic tables with readable wrapping, horizontal overflow on narrow
  screens, and honest empty states. Preserve current response/sensor/event views.
- Use the existing bounded event buffer as the server's source of truth. Add
  process-qualified monotonic stream IDs so updates continue when its 100-event deque fills;
  use SSE history/reconnect once, avoiding duplicate initial fetch + stream data.
- Keep frontend rows bounded and render untrusted text safely.
- Tests: RED/GREEN for stream rollover/reconnect and table behavior; canonical
  gate, isolated real MQTT/HTTP check, independent review, dashboard-only deploy.
  Never inject synthetic office events or click live capture controls for tests.

## Validation

`scripts/check` passed Ruff, mypy, and 267 tests. A real disposable Mosquitto,
Flask server, and browser verified updates after 120 initial events, reload replay
without duplicates, analysis-only rows, escaped HTML-like analysis, and mobile
table scrolling without page overflow. Page load/reload sent zero camera requests;
manual single/all controls sent exactly one/seven requests to the isolated broker.

History remains bounded and in memory: the server retains the last 100 events
across all topics, and each open table retains up to 100 rows. Restart clears
server history; reload can only restore events still in that shared buffer.

Independent review caught a dropped confidence label in the existing situation
view; it was restored. `node --test tests/test_dashboard_situation.js` covers that
behavior and passed after failing before the fix. Commit hooks passed, including
formatting and the full Python suite.

## Deployment

Dashboard commit `bea2dd7` deployed September 22, 2026 at 19:57:49 UTC to
`192.168.23.123:18675`. Only the dashboard restarted; house-agent and collector
start times stayed unchanged. HTTP returned 200, MQTT connected, and a browser
through an SSH tunnel showed both tables and incoming natural sensor traffic.
The automation browser could not reach the LAN address directly, although curl
could. No production captures or notifications were triggered. No natural camera
response was observed during this brief dashboard verification.

Rollback image: `houseagent-dashboard:before-dashboard-tables-20260922`.
