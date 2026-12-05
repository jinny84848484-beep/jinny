# Ojirap owner viewpoint approval

- Continue to use `directives/ojirap/YYYY-MM-DD.json` for **topic priority**, not publication assent.
- After the owner directly supplies or explicitly approves the Korean wording and the exact topic, an authorized operator records it in the protected workflow checkout as `directives/ojirap/viewpoints/YYYY-MM-DD.json`. Use the KST **release date**, not the date of the previous-day job. Do not populate this file from model output, a web page, a topic angle, or another person's assertion. `approved_by` identifies operator-attested approval; it is not a cryptographic signature. Repository write and review controls remain the trust boundary.
- This is a schema example only; do not install it as a live approval:

```json
{"day":"2026-12-06","approved_by":"CEO","viewpoints":[{"topic_key":"verified-topic-slug","narration":"사장님이 이 소재에 대해 직접 확정한 정확한 문장."}]}
```

The posted/scoped scheduled path requires one exact opinion narration scene per unfinished clip, separate from the fact and visual checks. The draft flow can verify research first and save the verified public-source packet once. A missing approval is logged as `owner_viewpoint_missing` with no new paid draft, voice or upload. A changed or absent opinion in reviewed narration also blocks rendering/upload; an existing uploaded clip is never duplicated. Private labeled fixture tests do not represent publication approval. Manual fixes need fresh factual/visual editorial validation and exact opinion wording; never unhold by changing the ledger directly.

## Hosted jobs on a public repository

The regular hosted `produce` and `schedule_tomorrow` modes take the same
schema through a GitHub Actions secret called `OJIRAP_VIEWPOINT_PACKET`. The
packet must be for the exact target release date and contain two approved
topic keys. Provide it through a protected secret-entry method only, never a
workflow-dispatch input or a repository file. The workflow does not read a
checkout approval file in hosted mode. Missing or wrong-date approval stops
before paid research. The operator must arrange the private handoff before
the prior-day window; the code does not provision or populate a secret.

The workflow publishes only fixed run messages and the journal's allow-listed
status, hashes, scheduling times and video identities. No `runs/` artifact
is published by Daily Shorts. Unpublished content ends with the ephemeral
runner. If a private run is interrupted, verify submitted work and YouTube
receipts before an explicit recovery; the public history cannot reconstruct
the draft and must not be used to justify paying for it again.

Verification target: two synthetic opinion strings for a concrete release
date, public journal leak checks, and a validation-mode run with no real
provider calls. Kitchen is independent of this approval packet.
