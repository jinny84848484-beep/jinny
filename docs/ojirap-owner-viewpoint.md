# Ojirap owner viewpoint approval

- Continue to use `directives/ojirap/YYYY-MM-DD.json` for **topic priority**, not publication assent.
- After the owner directly supplies or explicitly approves the Korean wording and the exact topic, an authorized operator records it in the protected workflow checkout as `directives/ojirap/viewpoints/YYYY-MM-DD.json`. Use the KST **release date**, not the date of the previous-day job. Do not populate this file from model output, a web page, a topic angle, or another person's assertion. `approved_by` identifies operator-attested approval; it is not a cryptographic signature. Repository write and review controls remain the trust boundary.
- This is a schema example only; do not install it as a live approval:

```json
{"day":"2026-12-06","approved_by":"CEO","viewpoints":[{"topic_key":"verified-topic-slug","narration":"사장님이 이 소재에 대해 직접 확정한 정확한 문장."}]}
```

The owner-approved path requires one exact opinion narration scene per unfinished clip, separate from the fact and visual checks. The draft flow can verify research first and save the verified public-source packet once. A missing approval is logged as `owner_viewpoint_missing` with no new paid draft, voice or upload. A changed or absent opinion in reviewed narration also blocks rendering/upload; an existing uploaded clip is never duplicated. Private labeled fixture tests do not represent publication approval. Manual fixes need fresh factual/visual editorial validation and exact opinion wording; never unhold by changing the ledger directly.

## Hosted jobs on a public repository

The hosted workflow reads `OJIRAP_VIEWPOINT_PACKET` from GitHub Actions
secrets, never from a dispatch input or a hosted checkout file. A complete
packet for the exact KST release date pins both topics and both approved
lines. For manually dispatched production and explicit dated recovery, this
approval is required; do not use the scheduled channel fallback for those
routes.

For a native GitHub schedule with no current packet, an unset
`OJIRAP_MISSING_VIEWPOINT_MODE` defaults to `channel_commentary`. A complete,
valid older packet is expired and ignored; its text is never used again.
Malformed, partial, and future-dated packets stop before paid generation,
even in preview mode. Explicit `hold` or `auto_draft` still applies when no
current packet exists. The latter is an encrypted factual preview, not a
publication path.

The channel fallback uses a distinct, explicitly labeled editorial note
rather than attributing an opinion to the owner or public. It uses the same
native reservation and prior-day guards, factual and real-photo checks,
independent review, duplicate protection, and credit limits. If an owner
opinion is desired, provide it through a protected secret-entry method
before the prior-day window. The code does not provision or populate secrets.

The workflow publishes only fixed run messages and the journal's allow-listed
status, hashes, scheduling times and video identities. No `runs/` artifact
is published by Daily Shorts. Unpublished content ends with the ephemeral
runner. If a private run is interrupted, verify submitted work and YouTube
receipts before an explicit recovery; the public history cannot reconstruct
the draft and must not be used to justify paying for it again.

Verification target: two synthetic opinion strings for a concrete release
date, public journal leak checks, and a validation-mode run with no real
provider calls. Kitchen is independent of this approval packet.
