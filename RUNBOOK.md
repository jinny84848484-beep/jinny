## 현재 생산 범위 (2026-11-13 변경)

매일 08:00 KST 뉴스 생산은 **오늘의 오지랖 한국어 2편만** 대상으로 한다. 동방/`korean` 영어 뉴스 조사·대본 생성·보정·검수·음성·영상·업로드는 중단했다. 과거 4편 기록과 채널 설정은 역사 검증용으로 보존하지만, 영어 작업이 들어 있는 기존 복구 배치는 자동 재개하지 않고 차단한다. 새 일일 대본은 오지랖 2개 이슈만 허용한다. 영어 OAuth secret은 삭제하지 않았으나 일일 workflow에는 전달하지 않는다. 기존 원장 보류와 재시도 방지 규칙은 유지하며 운영 재실행은 이번 변경에 포함되지 않는다.

코기 19:00 자동 제작·게시 경로는 아직 미활성이다. 최종 영상, 권리·품질 검수, 업로드 어댑터와 중복 방지 검증이 완료되기 전 자동 게시 성공으로 표시하지 않는다. 아래 옛 2채널/4편 설명은 역사적 운영 설명이며 현재 생산 범위를 넓히지 않는다.

# 두 채널 클라우드 운영 지침

목표는 한국시간 매일 오전 8시 GitHub Actions에서 총 4편(채널별 2편)을 제작·공개하는 것이다. 서로 다른 한국 이슈 2개를 선정해 각 이슈를 한국어 개인 논평과 외국인 대상 영어 설명으로 각색한다. 공통 사실 자료는 같고 대본·음성·영상 작업은 언어별로 구분한다. PC 전원은 클라우드 실행과 무관하다. 이전 로컬 제작 예약은 클라우드 전환 시 중지한다.

## 제작 기준

EDITORIAL.md를 따른다. 오늘의 오지랖은 자연스러운 한국어 개인 의견, 동방예의없국은 외국인이 바로 이해할 수 있는 영어로 한국인 한 사람의 시각을 전한다. 아나운서 말투, 기계적인 문장 나열, 과한 감탄을 피한다. 영어 제목과 첫 문장은 한국 배경지식 없이 이해되어야 한다.

Google Trends KR/US와 웹에서 YouTube 동향 및 원문 보도를 조사한다. TikTok·Reels는 발견 신호이며 사실 확인이나 영상 재사용 허가가 아니다. 두 독립 출처와 원문 근거를 교차 검토한다. 의견·예측·주장·확인된 사실을 구분한다.

실제 인물·정확한 제품·해당 사건을 직접 보여주는 재사용 가능한 Commons 사진을 검색하고, 이미지 입력을 포함한 검토를 통과해야 한다. 관련성이 불명확하거나 허용된 라이선스가 없으면 게시를 보류한다. 자료사진은 화면에 표시하며 원본·저작자·라이선스·가공 사실을 설명에 남긴다. 관련 없는 스톡 영상으로 분량을 채우지 않는다. 현재 자동 검색은 사진만 지원하며, 권리가 확인된 관련 영상 추가는 별도 검토가 필요하다.

대본은 이어지는 구어체로 한 번에 합성하고, 자막은 실제 음성 타이밍에 맞는 단일 레이어로 표시한다. 별도 상단 요약을 중복 표시하지 않는다. ElevenLabs v4와 기존 승인된 각 채널 음성을 사용한다. 네 편을 억지로 채우기보다 품질 검토 통과를 우선한다.

## 운영 및 장애 처리

preflight는 API 연결, 두 채널 ID, 음성, 잔여 문자, 렌더 환경을 확인하며 영상을 생성·업로드하지 않는다. produce는 저장소 변수 PUBLIC_UPLOADS_ENABLED=true일 때만 공개 제작을 실행한다. 인증 정보는 Actions Secrets에만 저장한다.

하루 한 배치, 동시 실행 한 건, 음성 최대 6,000자. state/ledger.json에 유료 생성·업로드 전 제출 상태를 기록한다. 중간 실패 후 research_submitted, tts_submitted, rendered, upload_submitted 상태면 자동 재전송하지 않는다. 외부 결과와 Actions artifact를 확인하고 실제 게시 여부를 대조한 뒤 복구한다. 완료한 날짜나 job_id를 재게시하지 않는다.

Google OAuth 앱은 Production 상태로 전환했으며 두 채널 인증을 새로 발급했다. 인증은 언제든 계정에서 철회될 수 있으므로 클라우드 오류를 확인한다. 일반 공개 서비스용 Google 검증을 받았다는 뜻은 아니다.

조회수·좋아요·댓글은 채널·분야·영상 나이와 함께 저장한다. CTR·넘김 비율·시청 지속·수익은 현재 연동하지 않았으므로 추측으로 보고하지 않는다. 같은 채널에서 비슷한 게시 후 경과시간끼리 비교한다. 제작 결과물은 GitHub artifact에 7일간 보관한다.


### 완료됐지만 사용할 수 없는 조사 응답

응답 상태가 completed여도 인식 가능한 웹 출처 근거가 없거나 조사 본문이 비어 있으면 `research_completed_unusable` 및 `retry_hold: true`로 기록한다. 이 상태는 성공이나 재시도 허가가 아니다. 조사와 최종 편집 검토 모두 같은 안전장치를 사용하며, 자격 확인·추가 생성·음성 합성·렌더·업로드 전에 보류를 검사한다. 출처가 본문에 URL 문자열로만 적혀 있는 경우에는 출처 증거로 승격하지 않는다.

진단에는 고정된 실패 사유, 단계, 시각, 응답 구조별 개수만 저장한다. 원문 응답·자격 증명·개인 데이터는 저장하지 않는다. 네트워크 실패나 미완료 응답은 결과가 불확실하므로 기존 `research_submitted` 상태를 유지한다. 보류 상태 저장 자체가 실패해도 이전 제출 표시가 남아 자동 재전송을 막는다.

복구 담당자는 실패 실행 로그와 원장을 다시 확인하고, 다른 진행 중인 실행이 없는지 확인한다. 완료된 조사 응답의 사용 실패와 전송 결과 불확실을 구분한다. 근거 없는 응답을 통과시키지 말고, 새 유료 조사와 공개 업로드에 필요한 승인을 받은 뒤에만 해당 날짜의 보류를 해제한다. 기존 실패 내역과 모든 게시 기록을 보존한다. 상태만 바꾸거나 보류 필드만 지우는 것은 재시도 절차가 아니다. 오래된 실패 실행을 재실행하면 이전 코드로 실행될 수 있으므로 승인된 재개 시에는 수정된 main을 사용한다.

2026-11-05 보류는 실행 41934741643의 `Research returned no source evidence` 오류와 당시 코드로 확인한 결과다. 응답은 completed였지만 인식된 출처가 없었다. 원본 응답은 보존되지 않았으므로 출처 자체의 부재인지 미지원 응답 구조인지, 최초 조사인지 최종 검토인지 단정할 수 없다. 보완 코드는 안전한 보류·진단을 개선하며 새 조사의 성공을 보장하지 않는다.


## 무비용 코드 검증

`Shorts offline guards`는 push/PR의 정확한 커밋에서 단위 검사를 실행한다. 생산 시크릿을 전달하지 않고 외부 네트워크 호출을 차단하며 실제 제작·게시를 실행하지 않는다. 기존 매일 08:00 KST 일정과 생산 동시실행·권한·비용한도는 변경하지 않는다. 완료 날짜는 기존 원장을 그대로 보존하며 재생성하지 않는다.

## 매일 영상 자체 그래픽 대체 (2026-11-16부터 켜짐)

`config.json`의 `"daily_graphics_fallback": true`. 관련 실사진(라이선스 확인된 스톡 포함)이 먼저이고, 쓸 수 있는 사진이 없을 때만 자체 카드로 대체한다. `false`로 바꾸면 사진 전용 동작으로 돌아간다.

켜면:
- 리서치는 정확한 재사용 사진이 없어도 사실·출처 요건을 채우면 준비 완료로 판정할 수 있다. 사실, 독립 출처, 1차 출처 요건은 그대로다.
- 사진 후보가 2장 미만인 이슈가 더는 배치 전체를 멈추지 않는다. 그 이슈의 검토자는 사진 없이, 장면마다 자체 텍스트 카드(`graphic-<job id>-<장면>`)를 쓴다는 안내를 받는다.
- 사진 이슈가 사진 관련 코드(`media_identity`, `media_relevance`, `media_license`, `archive_context`, `insufficient_media`)만으로 불합격하면 그 이슈만 자체 카드로 바꾼다. 사실·출처·언어·승인 문제가 하나라도 있으면 기존대로 보류한다. 바뀐 원래 판정은 `editorial-details.json`의 `replaced_media_decision`에 남는다.
- 카드(`daily_graphics.py`)에는 각 장면의 구분 라벨, 헤드라인, 본문, 인용 출처 도메인과 "자료를 바탕으로 구성한 그래픽 · 실제 사진 아님" 표시만 들어간다. 사진, 얼굴, 로고, 재연은 없다. 게시 단계는 없는 카드를 다시 만들고, 검토된 sha256과 바이트가 다르면 멈춘다.

### Pinned research recovery, 2026-11-14

`Daily Shorts` → `recover_research_manifest` is a single-use recovery for failed
run `43544491120`, artifact `14093348101`. It accepts only the exact research-only
hold record and archive hashes in `research_manifest_recovery.py`, on 2026-11-14
KST. It preserves both original provider checkpoints and the original diagnostic,
records the separately observed factual packet and source response hashes from
`records/recovery/2026-11-14-research.json`, and continues normal Ojirap-only
production. It does not mark editorial PASS or restore old draft/review files.
A changed journal, previous publication, uncertain provider state, dirty run
folder, changed evidence, or second invocation fails closed. No paid research
retry is made. Subsequent draft, narration correction, two editorial reviews,
photo license/relevance, duplicate, TTS budget and upload guards remain active.
If a later stage fails, inspect its new artifact and journal; do not rerun this
recovery or clear a hold. The schedule remains 23:00 UTC (08:00 KST).

`tests/run_offline.py` now executes in an isolated temporary checkout with real
network disabled and provider credentials removed. Production uses this runner
so fixture checkpoints cannot leak into the uploaded production artifact.

The first recovery run `43545735451` passed the first editorial review and stopped
on the second reviewer's invented blanket approval requirement for public
political/diplomatic schedules. `recheck_editorial_policy` is pinned to that exact
failed journal and artifact `14093473524`. It restores the unchanged draft and
actual reviews, keeps the original FAIL, and permits exactly one additional full
review of story two with the actual scope rule clarified. Serious allegations,
sensitive disclosures and all factual/media checks still require rejection.
Only real PASS decisions for both stories can release the hold. The original
first PASS is reused by exact input hash. Re-invocation cannot repeat paid work.

## 무승인 일일 자동화 (소유자 상시 지시, 2026-11-16)

매일 07:07 KST 실행, 10:37 KST 백업 실행(이미 끝난 날은 바로 종료). 하루 단위 사람 승인이나 수동 복구 없이 아래 순서로 스스로 판단한다. 사실·출처·승인범위·사진 라이선스 기준은 하나도 완화하지 않는다.

1. 리서치 → 1회 보완 → 그래도 2개가 안 되면 **빠진 칸만** 새 이슈 1회 추가 조사(`research_repair_2`). 세 결과 중 각 기준을 개별 통과한 이슈만 모은다(`salvage_ready_stories`). 앞 단계에서 미준비로 판정된 이슈는 다시 쓰지 않는다.
2. 검토에서 한 이슈만 불합격이면 그 이슈는 게시하지 않고 나머지 1편만 게시한다(`editorial_exclusions`, `publication_exclusions`의 `editorial_review_failed`). 두 이슈 모두 불합격이면 기존대로 보류.
3. 사진만 문제면 자체 그래픽 카드로 대체(위 절).
4. 보류(`retry_hold`)는 게시 가능한 이슈가 0개일 때만 생긴다. 다음 날 실행은 영향 없이 새로 진행한다.

끄는 법: `config.json`의 `auto_exclude_failed_story`, `daily_graphics_fallback`을 `false`로.

## 08:00 KST Ojirap publication

> **2026-12-27 (지니 결정 1안):** 오지랖 하루 2편은 아침 08:00·저녁 18:00 KST 두 칸이다. 예약 조회는 두 시각을 모두 정상 예약으로 센다. 두 칸이 차 있으면(수동·자동 무관) 새로 만들지 않고 `reserved_existing`으로 끝낸다. 자동 제작 시 저장된 배치의 첫 번째 편은 08:00, 두 번째 편은 18:00에 예약한다. 08:00·18:00이 아닌 시각의 예약, 외부 예약 1편만 있는 날은 지금처럼 멈추고 Studio 확인을 요구한다. 세계요리는 23:10 이후 늦게 시작된 실행도 기존 19:00 예약을 읽기 전용으로 확인해, 이미 예약된 날을 실패로 보고하지 않는다.

Regular Daily Shorts prepares the **following** Korea calendar day's two reviewed
stories during the prior afternoon/evening. The runner sends a private upload
with YouTube's 08:00 KST `publishAt` and verifies the exact channel, video and
schedule by reading it back. This is a reservation, not a public video. At 08:00
verify each stored `days[date].scheduled_uploads` ID separately on YouTube,
including actual visibility; the later runner adds independently confirmed
public results to `publications`. Record timeliness independently from the
day's total. Never publish a past reservation immediately. The manual workflow
mode `produce` remains a same-day recovery and cannot replace an already
scheduled batch; use `schedule_tomorrow` only to start the existing next-day
path under the same quality, concurrency, channel and spend controls.

### Date-pinned backup when a cron slot is missing or delayed

For either **Daily Shorts** (08:00 KST) or **World Kitchen daily**
(19:00 KST), use Actions → Run workflow on `main` with
`mode=recover_release_slot` and the exact `target_release_date`
(`YYYY-MM-DD`, Korean calendar). Run inside the prior-day 09:00–23:10
KST start window, allowing rendering time before midnight. This does
not replay the original cron, shift to a different date, or fall back
to same-day immediate publishing. The manual mode can also be called
by a separately approved dispatch scheduler; this change does not
install one. Never invoke to retry an unresolved billing or interrupted
operation. Check the target and existing reservations before triggering.

Both paths reuse the production lock, target-day journal, YouTube
duplicate checks and editorial criteria. Ojirap additionally requires the
same date/topic-scoped owner approval. An empty or incomplete run is
not a confirmed backup: read back both Ojirap reservations or the one
Kitchen reservation at its fixed slot. If a provider billing/usage block
persists, do not repeat paid requests or assume another secret/project
is authorized. Separately verified, fully reviewed media must use the
authorized native fallback instead.

### Prior-day production deadline and operator read-back
- Start on the release-minus-one KST date: Ojirap at 09:13, Kitchen at 09:23 on GitHub-hosted runners. The existing later slots remain backups. These are trigger times, not guaranteed GitHub start times.
- Start window 09:00–23:10 KST; do not open a fresh production run after that cutoff. Publish times remain the next day at 08:00/19:00. Before the next KST midnight, upload and verify each native reservation immediately after QA, without waiting for the end of the window. Stop if the intended date rolls over. Never advance a stale trigger to another day's slot.
- Read `shorts_result` from the actual production step, not offline test output. Only `reserved` and `reserved_existing` show native slot coverage; the latter is not proof of automatic creation. `prior_day_window_closed`, `before_window`, `slot_unidentified`, `owner_viewpoint_pending`, `draft_preview_only`, `held`, and `partial_or_no_reservation` are not completed reservations. Confirm the exact native reservations at 18:30 and 21:55, with the midnight deadline unchanged.
- Scheduled runs now write a reservation verdict to the Actions job summary; an otherwise successful but unverified production step exits 78. At or after KST midnight, do not certify a prior-day reservation on this run alone; leave native bookings unchanged and reconcile timestamps. Original nonzero exits (such as provider errors) remain unchanged. Exit 78 is not permission to rerun, publish, recharge, or bypass approval. If an Ojirap opinion packet is missing, request or verify both date-scoped approvals before recovery; never substitute a previous day's opinion. An encrypted unapproved preview, when configured, is still not a reservation.
- When diagnosing a missing trigger, use `shorts_schedule_watch.py` with a complete Actions snapshot. A row may include one sanitized `production_result` copied from its production step so a delayed run targeting another release date cannot be counted for today. Native Studio remains the separate cross-check. The code cannot make GitHub deliver a delayed cron on time; retain an independent read-only deadline check.
- World Kitchen `reserved_external_existing` means a complete bounded inventory proved exactly one unmarked and usable channel reservation at the requested time. It protects the slot without adopting or editing the video or treating it as automatically made. Multiple, off-time, failed, or unreadable same-day reservations stay blocked.
- GitHub cron can be delayed or missed. Extra early slots are scheduling margin, not a new independent scheduler or a guarantee; use the date-pinned route only when authorized and when duplication/uncertain submissions are ruled out.

### Production fallback routes (Ojirap and World Kitchen)
- Both jobs use GitHub-hosted Ubuntu. No local PC, browser cookie, or Power Automate desktop flow is needed. Keep GitHub as the only upload runner. Existing reservation inventory, KST release dates/cutoffs, Ojirap viewpoint approval, and spend guards still apply.
- Ojirap's RSS feeds are advisory. Empty feeds continue to the existing web-research stage and its primary/independent-source checks. In visual discovery the exact/source-provided, related subject, Commons category and curated stock routes are distinct; ordinary network failures in one discovery route do not stop the rest.
- Optional repository variable `OJIRAP_CURATED_STOCK_JSON`: a JSON array of operator-verified **public photo metadata only** (maximum 12 entries, 12 KB). Each Pixabay item needs `topic_key`, `rights_reviewed: true`, `source` (public /photos/ page), `url` (matching HTTPS Pixabay CDN JPG), `credit`, and lowercase file `sha256`. Check the original license and third-party rights and verify it is a real photograph, not AI. Do not use unverified SNS images, API keys, drafts or private links. These photos are always labeled illustrative, hashed at review/fetch, and must pass the normal visual review; do not register a generic/deceptive image. Empty variable means no Pixabay search or scraping. This route does not require an API account.
- World Kitchen uses SNS/video as recipe discovery leads; verify exact ingredients, source quantities, cookware and ordering on accessible recipe pages. A source rejection or unusable returned plan can spend the existing single replacement slot, not an unbounded retry or provider switch. AI cooking illustrations follow the reviewed stage and keep disclosure. Billing, authentication, interrupted uploads and ambiguous provider results are not reasons to perform additional paid retries or to re-upload. Never recharge or add a paid provider automatically.

### Independent pre-day start backup

Keep the normal 09:13 KST Ojirap / 09:23 KST World Kitchen schedules and their
existing fallback slots. An **independent** scheduler (not another GitHub
`schedule` job and not a wake dependent on the user's PC) can check at 10:35
KST. Pass the intended next KST release date explicitly, calculated for that
scheduled occurrence. Do not recalculate it for a late replay.

```sh
python3 shorts_start_backup.py --channel ojirap --release-date YYYY-MM-DD
python3 shorts_start_backup.py --channel kitchen --release-date YYYY-MM-DD
```

These commands only inspect Actions. To make the actual backup start, add
`--execute --state-dir /path/to/persistent-shorts-claims` on one independent
host, with a narrowly scoped GitHub repository credential (Actions write) in
the scheduler's secret store as `SHORTS_ACTIONS_BACKUP_TOKEN`. Do not commit
the value, claim directory, or run output. Never retry a POST with an
uncertain result; check Actions instead. A browser/approved orchestrator
can also submit `workflow_dispatch` on `main`, once per missing channel
with `mode=scheduled_backup` and exactly the same explicit date.

Each production workflow double-checks the same-day Actions inventory inside
its **existing concurrency group**. Unknown/incomplete evidence, an active or
possibly relevant previous run, an old or out-of-window target, or a workflow
rerun must not start production. Existing native YouTube reservation and
ledger checks still happen before paid content generation. Editorial holds,
auth and billing failures are not retried by the backup. Ojirap owner text
wins when approved; only genuinely absent/expired input uses the configured
channel-commentary path. Generic manual recovery is unchanged. Backup runs
are explicitly dispatched, not counted as native scheduled success.

Neither merging the code nor a successful POST proves the independent
scheduler is connected, or that videos are reserved. Verify the fresh
workflow_dispatch run, exact date, and native reservations separately.
