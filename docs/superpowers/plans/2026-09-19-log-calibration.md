# Calibration from live office logs

Doctor Biz requested calibration against the live agent on `192.168.23.123` and
chose occasional highlights: a few useful or funny lines per hour. No deployment
or production MQTT publication is part of this work.

## Evidence and method

- Captured bounded, read-only Docker logs for `house-agent` and `sensor-collector`.
- 978 input batches, 4,724 events, spanning September 16–19 UTC.
- Keep raw office data and detailed model results in ignored local scratch files.
- Preserve receipt/event clocks and run the real normalizer/reducer over all data.
- Compare real Jev judgments on a stratified September 17 sample, then hold out
  September 18 until the candidate criteria and thresholds are fixed.
- Generate actual Terra drafts and use Jev for grounding, repetition, and value.
- Keep grounding strict; verify fabricated claims and ordinary telemetry remain
  suppressed. Report sample limits rather than claiming measured probability accuracy.

## Work

- [x] Locate the live service and capture logs without changing it.
- [x] Reproduce and fix rejected string attributes and unknown-area sentinels.
  Baseline 105/4,724 events normalized; fix recovers 4,661. The 63 remaining
  music-change events use an unsupported event format, tracked separately.
- [x] Input-fix tests: six RED failures, 33 focused GREEN, 198 full tests; lint,
  type checking and independent spec/quality review pass.
- [ ] Calibrate Jev criteria, separate subjective value from factual grounding,
  and test the narrator on training data.
- [ ] Evaluate the frozen candidate on held-out data and negative controls.
- [ ] Validate full pipeline on real broker/APIs using captured events.
- [ ] Document results, review, commit, and leave production unchanged.

Compaction count: 0.
