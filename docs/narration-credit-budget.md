# Regular Shorts narration budget and partial fallback

Production uses ElevenLabs only: Ojirap uses the configured Eleven v4 voice and direction tag; Kitchen uses the configured model (Multilingual v2 by default), one request per scene. Neither production workflow calls Suno. See the [ElevenLabs pricing FAQ](https://elevenlabs.io/pricing); the code conservatively budgets one credit per UTF-16 unit of the exact submitted text, not the discounted price of any model. Script and approvals are never redacted, shortened or replaced after review.

1. Set the repository Actions variable `SHORTS_DAILY_TTS_CREDITS` to a positive integer in both workflows' shared configuration. The workflows default to **1800** regular TTS units per actual KST production day, not per release date, channel or run. The normal validity checks still run. Kitchen's explicitly dispatched paid `private_test` also uses the counter; historical and separately governed Ojirap additional workflows and manual ElevenLabs Studio usage are not tracked by it.
2. Once an episode is reviewed, atomically claim its entire speech budget using the blob SHA from `state/narration-budget.json`. This is a separate counter: only dates and total reserved units, never text, opinions, keys or video IDs. Do not reset it by hand. If the reservation cannot be proven, no speech is sent. Only a definite SHA conflict is retried, bounded to three CAS attempts. If after midnight, stop rather than charge the wrong day.
3. An Ojirap episode that does not fit is deferred; a separately reviewed second episode can still be rendered and reserved. A confirmed provider quota refusal or a midnight boundary stops the rest, rather than repeatedly hitting the provider. Kitchen defers the whole single episode before image generation or voice, without marking the recipe unfit or auto-regenerating the same date. Existing verified uploads can still be reconciled. Ojirap's hosted warning/exit 49 indicates an incomplete outcome, with safe counts/reason persisted when a reviewed batch gets that far. Kitchen records `narration_budget_deferred` and an allowlisted reason.
4. Enable neither automatic top-up nor billing fallback. Subscription balance is considered separately from the daily cap; already-spent tracked reservations may be conservatively counted twice when the account is low. The budget does not guarantee the balance against concurrent external/manual account use, so keep provider-side pay-per-use/overage off. A submitted/uncertain call is never refunded or replayed by this path. Do not retry around a missing budget-state write by hand.

Verification (no network, production credentials, or spending):

```sh
python tests/run_offline.py
SHORTS_STATE_DIR="$(mktemp -d)" python -m unittest tests.test_narration_budget tests.test_world_kitchen tests.test_world_kitchen_daily
git diff --check
```

The GitHub guard steps run the offline suite before any production entrypoint. Do not manually dispatch a paid production workflow merely to test the guard. To verify in operation after authorized merge, check a genuine next-day run for separate output counts, the ledger's fixed safe reason/count, and the intended YouTube reservations; neither the review nor the code proves that any reservation was created.
