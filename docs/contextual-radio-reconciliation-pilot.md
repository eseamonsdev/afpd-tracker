# Contextual radio reconciliation: blind verified pilot

This experimental workflow is isolated from production transcription, publication,
and database writes. It uses private `utah-county-radio` R2 only for its inputs
and outputs. Neither raw texts nor gold answers are printed to Actions logs or
uploaded as public artifacts.

## Frozen reference sources

- Staging D1 is authoritative. Before preparing this pilot, take a read-only,
  dated snapshot of verified clips (ID, date, talkgroup, reviewer, text, audio
  identity) and association evidence (radio, officer, recorded status, date,
  talkgroup, reviewed flag, short recorded name/callsign and evidence membership).
  The current snapshot is named in the request. Refresh it explicitly for a new
  evaluation; do not represent the old snapshot as live.
- The checked-out commit's `transcription-helpers/reference-catalog.json`,
  `name-phonetics.json`, `training-examples.json`, and `evaluation-cases.json`
  are read and hashed. The catalog and phonetic lookup supply only relevant
  candidates, not quoted verified transcripts. Existing calibration examples
  inform the system rules; their actual clip text is not passed to the model.
  The curated training file is currently empty; use verified, identity-matched
  examples selected from entirely different dates instead. No unverified
  training answers are generated.
- Canonical `calls.json` provides clip identities, raw radio IDs and chronology.
  D1 verified wording is the answer key, not prompt input.
- Three original ASR passes come from matching Git checkpoint files, including
  recoverable checkpoint history. If complete matching passes are missing,
  that clip is excluded; no reconstructed raw text and no retranscription.
  Surrounding context includes raw ASR only, limited to nearby transmissions.

The selector requires the named human reviewer, verified flag and audio hash,
at least 15 words, no uncertainty markers and no needs-review flag. It
round-robins dates and prefers varied reference categories. Dated evidence with
a held-out clip or its neighbors as evidence members is excluded. Association
candidates are not confirmations of the current speaker.

## Run phases

The initial request is `prepare_only`: tests and a real eligibility inventory
run without calling OpenAI. The output is a frozen blind set (target 100, up
to 5 lanes) and a separate scoring answer key. All output is under
`contextual-reconciliation/pilots/RUN-ATTEMPT/` in private R2.
If fewer eligible examples exist, the plan reports the actual count.

For a paid pilot, configure the repository Actions secret `OPENAI_API_KEY`
with an authorized OpenAI API project. Review model, costs and privacy before
changing `mode` to `benchmark` and setting the model to a supported structured
output model. A 100-clip run makes 200 model requests (plus limited retries).
The workflow is capped at five parallel lanes, 200 test clips, and a per-response
output-token cap. The API is called with `store:false`, not a claim of zero
retention; data handling depends on the API account and its settings. The
model receives raw ASR text and selective reference data, not audio, credentials,
the holdout answer key, or a copy of the whole database.

Each clip receives:
1. The existing conservative comparison (baseline).
2. AI with the target's passes and the same neighboring raw-ASR context.
3. AI with those inputs plus relevant catalog terms, date-limited associations,
   and two segregated verified demonstrations.

The separate scoring job reports word-error rate, exact-match count, review
flag count, and matched/extra mentions among retrieved reference candidates.
That mention metric is intentionally not an exhaustive name-recognition test;
inspect per-case outputs before interpreting an apparent improvement. Raw
passes, alternative readings, prompt hashes, model ID and usage are preserved.
No output is human-verified merely because a model produced it.
No existing verified transcript or database row is overwritten.

Only after evaluation and approval should a separate production reconciliation
workflow be built to consume the much larger November/other cross-talkgroup queue.
