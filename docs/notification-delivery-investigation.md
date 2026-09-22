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
