# Notification delivery, September 22, 2026

Doctor Biz reported rare notifications despite active sensors. The earlier
September 20 occupancy finding explained that quiet interval, not the ongoing
low output. Check occupied-period traffic before drawing a general conclusion.

Read-only production inspection found:

- Home Assistant's last recorded MQTT notification run started September 21 at
  23:55:01 UTC. Occupancy and AI Talking conditions passed. Speech, Slack, and
  the two downstream MQTT actions finished without reported errors. This proves
  service execution, not that someone heard the speaker.
- Both conditions were on during the September 22 investigation.
- A 60-second passive sample saw four activity judgments with `narrate=true`
  and `inspect=true`, but no narrative or text notification. Activity judgments
  are eligibility decisions; they do not prove draft acceptance or delivery.
- Two hours of agent logs contained 58 image-analysis HTTP 500 failures, 58
  camera publish attempts, and 58 unexpected disconnects. Broker logs identify
  the disconnect cause as an oversized packet. Recent JPEGs were about 1.8 MB
  before base64 encoding. Camera publication logs do not confirm delivery.
- Final narrative rejection and empty drafts have no diagnostic record. The
  precise reason each historic eligible event stayed silent is therefore unknown.

Doctor Biz requested disabling the final Jev review for now. The scoped change
adds `NARRATIVE_REVIEW_ENABLED`, defaulting to true, and sets it false in
production. Initial Jev assessment, cooldown, draft generation, and acknowledged
notification delivery remain in place. This is an explicit behavior change,
not proof that the review caused every missing notification.

Verification plan: regression tests for both settings, canonical checks,
isolated real broker/API validation, independent review, then production
configuration and agent-only deployment. Observe natural events after deployment;
do not inject office events, notifications, or camera requests. Camera transport
and vision API failures remain separate unresolved defects.

Follow-up: the [Home Assistant camera migration](ha-camera-analysis.md) replaces
that failed image transport and uses a verified vision request format.

## Deployment and verification

- Regression RED: two expected failures (disabled review still ran; invalid
  setting accepted). GREEN: 22 pipeline tests; canonical Ruff, mypy, and all
  239 tests passed. Independent review found no blocking issues. Commit hooks
  formatted two files; checks and hooks passed after formatting.
- Isolated real broker/API check passed with review disabled. Its initial Jev
  decisions were false, so that run alone did not verify narrative delivery.
- Deployed commit `386b4af` on branch `fix/optional-narrative-review` to
  `/home/harper/docker/houseagent`. Rebuilt and recreated only `house-agent`.
  Startup at 19:21:58 UTC confirmed final review disabled and MQTT connected.
- Natural door activity produced a narrative at 19:22:32 UTC. A passive
  subscriber received text on `houseevents/ai/publish`, then downstream
  `wallfacer` and `stolenmac`. Home Assistant automation trace
  `351398c87373b3e813fe4b80bc17bf2c` and broadcast script trace
  `ae60d52a02bfd04e2f825c7ae38ef2ec` finished without errors, including speech
  and Slack actions. No synthetic office event or camera request was injected.
- Previous image retained as `houseagent-house-agent:before-review-switch-20260922`;
  prior environment saved as `.env.before-review-switch-20260922`.
  To restore final review, set `NARRATIVE_REVIEW_ENABLED=true` and restart the
  agent. The production cooldown remains 60 seconds.

Disabling final review removes its grounding, repetition, and value checks.
Initial Jev eligibility and writer instructions still apply. Delivery is now
observed, but the exact cause of historical silent drafts remains unrecorded.
