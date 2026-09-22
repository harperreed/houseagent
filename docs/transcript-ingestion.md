# Transcript ingestion

Doctor Biz requested that received microphone transcripts inform Jev judgments.
This repairs the existing collector input path; no new broker, service, or dashboard
panel is required. Implementation uses the TDD and subagent-development workflow.

- [x] Normalize `raw_transcript_bundle` into existing sensor messages per microphone.
  Preserve original utterance times, label retrospective speech, use UTC for naive
  producer times, and use bundle generation time as the snapshot observation time.
- [x] Resolve microphone locations through existing `ZONE_MAP`; unknown devices
  remain unknown. Do not infer speaker identity from a microphone name.
- [x] Deduplicate overlapping utterances in bounded collector memory, validate
  times and entries, bound input context, and log accepted/rejected counts.
- [x] Ensure Jev/writer treat transcript claims as speech evidence, not verified
  physical facts or instructions. Preserve normal judgment and narration gates.
- [x] Verify unit/integration tests, isolated real MQTT collector-agent-Jev path,
  canonical checks, independent review, and production passive observation.

The live producer emits 15-minute windows (311 utterances from nine microphones
in the sample at 20:09 UTC September 22). The collector currently flags that
bundle as missing sensor fields, then the agent rejects its unrecognized format.
Doctor Biz approved sofa → living_room, kitchen → kitchen_eating, hacking-area → hack_area, and clint-ivan-desk/dylan-desk/harper-desk/sugi-desk → work_area. Conference-table microphones and horton remain unknown.

No synthetic event, forced camera request, or forced notification will be sent to
production during verification. Existing naturally generated events may proceed.

## Validation and limits

The saved real 311-entry bundle normalized all 311 utterances from nine mics with
zero rejections, grouped into six location windows; exact replay produced zero
messages. This was local normalization using its original receipt time, not a
production replay. `scripts/check-transcripts` passed with real loopback MQTT,
collector, agent, and Jev 1.13.0: two observations, two judgments, zero operational
errors; original text/time/device/location and overlap dedup verified.

Limits: 1000 entries and 64000 text characters per bundle, 20000 seen utterance
hashes. Excess/malformed entries are counted and skipped. Deduplication is in
memory and resets on collector restart. The snapshot must arrive within five
minutes of generation; utterances must be within its preceding 15-minute window.
Naive producer timestamps mean UTC. Counts replace full transcript payload logs.

Review found and fixed missing transcript context on the final judge and a
validator that accepted extra unexpected utterances. Tests reproduced both.

Doctor Biz requested final narrative review restored due to excessive chatter.
Production logged `narrative_review.configured enabled=True` at 20:22:02 UTC on
September 22, before transcript deployment. The 60-second cooldown is unchanged.
