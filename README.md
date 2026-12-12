# ClaimDesk

ClaimDesk is a small motor-insurance claims app with three local services. The
backend and ops service share one SQLite database:

| Service | Command | URL |
|---|---|---|
| Customer UI | `python customer_server.py` | http://127.0.0.1:3000 |
| Backend API | `python run.py` | http://127.0.0.1:8000 |
| Ops / claims-staff UI | `python ops_server.py` | http://127.0.0.1:3001 |

The customer UI is a static app served on `:3000`; it calls the API on `:8000`
with credentialed requests. The ops app is a separate Flask app on `:3001`.
Both write to the same database at `data/claimdesk.db`.

```mermaid
flowchart LR
  Customer["Customer browser"] -->|HTTP :3000| CustomerUI["Customer UI"]
  CustomerUI -->|credentialed JSON and uploads| API["Backend API :8000"]
  Staff["Claims staff browser"] -->|HTTP :3001| Ops["Ops UI and API"]
  API -->|shared SQLite connection| DB[("data/claimdesk.db")]
  Ops -->|shared SQLite connection| DB
  API --> Files[("data/uploads/")]
  Ops --> Files
```

The ops service uses the same database and shared Python helpers directly; it
does not proxy requests through port `8000`. Uploaded photos and repair
estimates are stored under `data/uploads/`.

## Runs on a laptop

No build step, no external services. A laptop with Python 3.9+ and a current
Chrome, Edge or Firefox is enough; the same three commands work on Windows,
macOS and Linux. The layout adapts from a 1366×768 laptop screen down to a
phone: the ops queue and claim detail become one column below 900 px, and the
customer wizard/tracking pages collapse their two-column sections. Uploaded
photos are stored on disk under `data/uploads/`, so they survive restarts too.

## Quick start

Install dependencies once:

```bash
pip install -r requirements.txt
```

First-time setup (creates the SQLite database, sample claims and a demo staff
login). The first seeding process prints a strong, randomly generated password
once; save it before closing that terminal:

```bash
python seed.py
```

Run each command in its own terminal, from the project root:

```bash
python run.py             # backend API on http://127.0.0.1:8000
python customer_server.py # customer UI on http://127.0.0.1:3000
python ops_server.py      # ops UI on http://127.0.0.1:3001
```

Then open:

- Customer app: http://127.0.0.1:3000
- Ops app: http://127.0.0.1:3001
- Backend health: http://127.0.0.1:8000/api/health

## Claims-staff account

Seeding creates one demo staff login so the ops app can be opened immediately:

| Email | Password |
|---|---|
| `admin@gmail.com` | Generated once during first-time setup |

The password is generated locally and shown only when the account is first
created. It is not stored in the repository or displayed again by seeding.
To set a new password for this account, run:

```bash
python ops_admin.py create --email admin@gmail.com --name "Admin"
```

Enter a strong password when prompted. Customer sign-up never creates an ops
account. Create additional staff accounts:

```bash
python ops_admin.py create --email you@example.com --name "Your Name"
```

To list existing staff accounts:

```bash
python ops_admin.py list
```

Sign in to the ops app at http://127.0.0.1:3001/login.

## Seed data and reset

The seeder loads policies, garages, a set of sample claims, and their status
events from `policies.json`, `garages.json` and `seed_claims.json`. It also
creates the demo staff login if it is missing. Existing accounts and passwords
are never overwritten by seeding.

Upsert the sample data without deleting anything:

```bash
python seed.py
```

Reset the seeded tables and reload them:

```bash
python seed.py --reset
```

`--reset` clears **policies, garages, all claims, all status events, the
notification outbox and policy links**, then reloads the sample data from the
JSON files. **User accounts and sessions are kept**, but claims filed through the
customer app are cleared too — reset is intended to return the demo to its
shipped sample state. Uploaded damage photos (`data/uploads/`) are deleted with
the claims. The demo staff login is recreated only if it is missing.

Stop the three services before running `--reset` so no request is mid-write.

## Level 2 automation

Every new claim is triaged the moment it is filed, using the playbook in the
buildathon brief. The engine is plain Python (`engine.py`) and never calls an
LLM.

- **Document check** lists exactly which documents the claim type still needs.
- **Payout** applies M-4 depreciation by part type and completed car age, the
  zero-dep add-on (first two approved claims in the policy year), the ₹1,000
  deductible, the IDV cap, and the theft rule (`IDV − ₹1,000`).
- **Flags** cover early claim, late intimation, duplicate suspicion, total-loss
  candidate, high value, zero-dep exhausted and the NCB advisory.
- **Triage** runs R1–R8 in order and stops at the first match:
  inactive policy, exclusion, missing documents, senior review (theft / total
  loss / high value), manual review (early, late, duplicate), NCB customer
  confirmation, network fast-track at ₹25,000 or less, then manual review.
- **Outbox** stores the ACK, DOCS_MISSING, APPROVED, NCB_ADVISORY, REMINDER,
  AUTO_CLOSED and SLA_BREACH messages. Rejections are never sent automatically;
  a human must confirm a rejection first.
- **SLA job** runs every five minutes in the backend and can be run on demand
  with an explicit IST `now`. It sends up to three 72-hour document reminders,
  auto-closes a DOCS_PENDING claim after 15 days and alerts the ops lead when a
  manual or senior review has waited more than 48 hours.

The ops queue also has an informational priority filter. It marks a review
urgent after the existing 48-hour SLA is breached, or a documents-pending claim
urgent as it approaches auto-close after its reminders are used. Senior review,
high-value, total-loss-candidate and suspected-duplicate claims are high;
other open claims are normal; approved or closed claims are low. Each item
includes a plain-language reason. The default order is priority first, then
longest waiting, with missing timestamps after known ones and claim ID as a
stable tie-break. Priority does not change claim status or the engine's
recommendation.

Ops see the winning rule, a plain reason, the flags, the payout breakdown and
the outbox on the claim detail. Customers see an understandable payout estimate,
the depreciation/deductible breakdown and, for an NCB advisory, the payout
compared with the bonus at stake. The demo has no direct customer yes/no or
withdraw action for that advisory; it asks the customer to confirm with the
claims team.

### Recommendation vs. operational status

The engine's recommendation is stored separately in `claims.engine_status`; it
never replaces the operational `claims.status`. A newly filed claim starts at
the recommendation, but every later adjuster action remains authoritative.

Startup and `seed.py` run an idempotent backfill for claims that have no stored
decision, or a decision written before the separate recommendation column
existed. It fills only engine-owned fields (flags, payout, rule, reason,
breakdown and `engine_status`). It never changes an operational status, approved
amount, status event, reminder, photo or outbox row, and re-running it is a
no-op. Ops show the current status and the engine recommendation side by side,
with a note when they differ.

### Two-phase repair estimate

Customers describe the damage, upload photos and pick a garage; they are never
asked to price parts. In wizard step 4 they choose what they know:

| Choice | Stored state | Immediate result |
|---|---|---|
| Upload the garage's written estimate (PDF/JPG/PNG/WebP, max 8 MB) | `uploaded` | `DOCS_PENDING` while staff verify the file |
| Enter only the total repair amount | `total_only` | No payout; high-value/total-loss totals go to senior review, the rest to manual review |
| No estimate yet | `none` | `DOCS_PENDING` with a clear "upload the written estimate" next action |

A single total cannot be split by part type, so the engine never guesses a
blanket depreciation for it. The itemised form is an ops/garage tool: staff open
the uploaded file, enter the garage's lines and verify. The engine then re-runs
the same R1–R8 pipeline with per-line depreciation, the deductible, zero-dep and
the IDV cap. The operational status moves only while the claim is still waiting
on the engine (`SUBMITTED` or `DOCS_PENDING`); an adjuster's later status is
kept, and the refreshed result is stored as the recommendation. Theft remains
IDV-based and needs no repair estimate. `/api/claims` is unchanged for the
judges and still accepts itemised practice claims.

### API contract

All timestamps are IST with no timezone suffix. The backend is
`http://127.0.0.1:8000`.

| Method | Path | Request | Response |
|---|---|---|---|
| `POST` | `/api/admin/reset` | `{}` | Resets claims, events, outbox and reference data to `seed_claims.json` (users/sessions kept). |
| `POST` | `/api/claims` | One claim object in the shape of `data/practice_claims.json` | `{"claim_id", "status", "flags", "estimated_payable_inr", "missing_documents", "notifications"}` plus the rule and reason. |
| `POST` | `/api/admin/run-sla` | `{"now": "2026-12-12T18:00:00"}` | `{"actions": [{"claim_id", "action": "REMINDER_SENT" \| "AUTO_CLOSED" \| "SLA_BREACH"}]}` |
| `POST` | `/api/customer/claims/<claim_id>/estimate` | Multipart `estimate` file; customer session | `201` with the uploaded estimate state and an auth-protected file URL. |
| `GET` | `/api/customer/claims/<claim_id>/estimate/<file_id>` | Customer session | The written estimate file. |
| `POST` | `/api/ops/claims/<claim_id>/estimate` | `{"items": [{"item", "part_type", "amount_inr"}], "note"}`; ops session | Updated claim detail plus `status_changed` and `new_recommendation`. |
| `GET` | `/api/ops/claims/<claim_id>/estimate/<file_id>` | Ops session | The customer's written estimate file. |

Example:

```bash
curl -s -X POST http://127.0.0.1:8000/api/claims \
  -H "Content-Type: application/json" \
  -d '{"claim_id":"PC-1","policy_no":"MP-1006","claim_type":"accident","incident_date":"2026-12-01","reported_at":"2026-12-01T20:00:00","garage_id":"G-01","declarations":{"driver_had_valid_licence":true,"alcohol_involved":false,"commercial_use":false,"cause":"collision"},"documents_submitted":["RC","DRIVING_LICENCE","REPAIR_ESTIMATE","PHOTOS"],"estimate":[{"item":"Rear bumper","part_type":"plastic","amount_inr":7000},{"item":"Paint","part_type":"paint","amount_inr":3000},{"item":"Labour","part_type":"labour","amount_inr":2000}]}'
```

Run the practice checker against the backend (it resets before each claim and
prints one line per practice claim):

```bash
python check_practice.py http://127.0.0.1:8000
```

**Warning:** this checker resets claims and reference data on the target
backend. Do not point it at the live demo database; use a scratch database and
an isolated backend process.

The expected result is **7/7**. The checker ends with a reset and a run of the
SLA job at `2026-12-12T18:00:00`; check those actions against the SLA rules.

### Complete API reference

The customer API is served by `http://127.0.0.1:8000`. Customer routes marked
**session** require the HttpOnly customer cookie set by register/login. The ops
API is served by `http://127.0.0.1:3001`; protected ops routes require the
separate HttpOnly staff cookie set by ops login. JSON requests use
`Content-Type: application/json`; upload requests use `multipart/form-data`.
Responses below show representative success shapes. Errors use JSON with an
`error` field. The Level 2 judge endpoints above are intentionally
unauthenticated.

#### Customer API

| Method and path | Request example | Success response / example |
|---|---|---|
| `GET /api/health` | None | `{"ok":true,"service":"claimdesk-api"}` |
| `POST /api/customer/register` | `{"name":"Asha","email":"asha@example.com","password":"..."}` | `201 {"user":{"id":1,"name":"Asha","email":"asha@example.com"}}`; sets customer cookie |
| `POST /api/customer/login` | `{"email":"asha@example.com","password":"..."}` | `{"user":{"id":1,"name":"Asha","email":"asha@example.com"}}`; sets customer cookie |
| `POST /api/customer/logout` | None | `{"ok":true}`; clears customer cookie |
| `GET /api/customer/me` (**session**) | None | `{"user":{"id":1,"name":"Asha","email":"asha@example.com"}}` |
| `GET /api/customer/protected-check` (**session**) | None | `{"ok":true,"user_id":1}` |
| `POST /api/customer/verify-policy` (**session**) | `{"policy_no":"MP-1001","reg_no":"KA-01-AB-1234"}` | `{"policy":{"policy_no":"MP-1001","vehicle":"...","reg_no":"...","city":"...","start_date":"...","end_date":"..."}}` |
| `GET /api/customer/dashboard` (**session**) | None | `{"user":{...},"policies":[...],"active_claims":[...],"history":[...],"summary":{...}}` |
| `GET /api/customer/claim-options` (**session**) | None | `{"policies":[...],"claim_types":[...],"documents":[...],"required_documents":{...},"part_types":[...],"causes":[...],"garages":[...],"today":"YYYY-MM-DD"}` |
| `POST /api/customer/claims` (**session**) | `{"policy_no":"MP-1001","reg_no":"KA-01-AB-1234","claim_type":"accident","incident_date":"2026-12-01","garage_id":"G-01","description":"Rear bumper damaged in a collision.","declarations":{"driver_had_valid_licence":true,"alcohol_involved":false,"commercial_use":false,"cause":"collision"},"documents_submitted":["RC"],"estimate_mode":"none"}` | `201 {"claim":{"claim_id":"CL-0001","status":"DOCS_PENDING","triage_rule":"R3",...}}` |
| `GET /api/customer/claims/<claim_id>` (**session**) | None | `{"claim":{...},"status_summary":"...","policy":{...},"documents":[...],"estimate":[...],"photos":[...],"timeline":[...],"guidance":[...]}` |
| `POST /api/customer/claims/<claim_id>/photos` (**session**) | Multipart `photos=<jpg/png/webp>`; repeat up to six | `201 {"photos":[...],"count":1,"limit":6}` |
| `GET /api/customer/claims/<claim_id>/photos/<photo_id>` (**session**) | None | Image bytes with the validated image content type |
| `POST /api/customer/claims/<claim_id>/estimate` (**session**) | Multipart `estimate=<pdf/jpg/png/webp>` | `201 {"estimate_status":"uploaded","estimate_status_label":"...","estimate_file":{...}}` |
| `GET /api/customer/claims/<claim_id>/estimate/<file_id>` (**session**) | None | Estimate file bytes with the validated content type |

#### Ops API

| Method and path | Request example | Success response / example |
|---|---|---|
| `GET /api/ops/health` | None | `{"ok":true,"service":"claimdesk-ops"}` |
| `POST /api/ops/login` | `{"email":"admin@gmail.com","password":"..."}` | `{"user":{"id":1,"name":"Admin","email":"admin@gmail.com"}}`; sets ops cookie |
| `POST /api/ops/logout` | None | `{"ok":true}`; clears ops cookie |
| `GET /api/ops/me` (**ops session**) | None | `{"user":{"id":1,"name":"Admin","email":"admin@gmail.com","role":"ops"}}` |
| `GET /api/ops/queue` (**ops session**) | None | `{"claims":[{"claim_id":"CL-0001","priority":"urgent","priority_reason":"..."}],"counts":{"all":1,"needs_action":1,"approved":0,"closed":0}}` |
| `GET /api/ops/claims/<claim_id>` (**ops session**) | None | Claim detail including policy, documents, recommendation, payout, photos, timeline and outbox |
| `GET /api/ops/claims/<claim_id>/photos/<photo_id>` (**ops session**) | None | Image bytes with the validated image content type |
| `GET /api/ops/claims/<claim_id>/estimate/<file_id>` (**ops session**) | None | Estimate file bytes with the validated content type |
| `POST /api/ops/claims/<claim_id>/estimate` (**ops session**) | `{"items":[{"item":"Rear bumper","part_type":"plastic","amount_inr":7000}],"note":"Verified against garage estimate."}` | Updated claim detail with `{"ok":true,"status_changed":false,"new_recommendation":"..."}` |
| `POST /api/ops/claims/<claim_id>/status` (**ops session**) | `{"status":"FAST_TRACK_APPROVED","note":"Estimate verified.","approved_amount_inr":6000}`; amount required for approval | Updated claim detail with `{"ok":true,...}` |

Customer and ops sessions are separate. This buildathon demo's customer
dashboard uses the shared seeded claim set; it is not multi-tenant customer
isolation and must not be used as a production insurance system.

The backfill and estimate regression suites use their own scratch database and
upload folder, so they never touch the demo data. Run each module in its own
process because the database path is chosen at import time:

```bash
python -m unittest tests.test_backfill -v
python -m unittest tests.test_estimates -v
```

To change the scheduled SLA interval, set `SLA_INTERVAL_SECONDS` (default
`300`) before starting the backend.

## End-to-end demo

1. Open the customer app, sign up, and file a claim. In step 3 you can attach up
   to six JPG/PNG/WebP damage photos (5 MB each); they upload with the claim.
   Ready-made dummy documents (RC, driving licence, repair estimate and two
   damage photos) are in [`sample_docs/`](sample_docs/README.md). In step 4
   choose **Upload my garage's written estimate**, **I only know the total**, or
   **I don't have it yet** — you are never asked to price parts. On submit, the
   engine documents and triages the claim immediately; the success screen shows
   the status, and the payout appears only once an itemised estimate is verified.
2. Sign in to the ops app with a staff account; the claim appears in the queue
   with its rule chip, status and photo count.
3. Open the claim. The **Automated triage** panel shows the winning rule (for
   example `R7: payout ₹6,750 ≤ ₹25,000 and the garage is in the network`), the
   flags, the payout breakdown and the outbox. The **Damage photos** panel shows
   the uploaded images; the documents list marks Photos as received. If the
   customer uploaded a written estimate, it appears under **Repair estimate**
   with a link to the file and the **Verify & itemise estimate** form.
4. Verify an uploaded or total-only estimate: enter the garage's lines, keep the
   plain-language note and choose **Verify & recalculate**. The reductions apply
   and the recommendation refreshes; a claim still in `DOCS_PENDING` moves to
   the new status, while an adjuster's later status is left alone.
5. Move the claim to a new status with a note. To approve, pick **Approve claim**,
   confirm the approved payout amount (prefilled when the estimate is verified)
   and send; the customer sees the approval and the amount immediately.
6. Return to the customer's tracking view: the new status, note and timestamp
   are shown in the timeline, along with the estimated payout breakdown and any
   NCB advisory. The photos are still there, and customers can add more.
7. Each new staff event also records which adjuster made the change.

## Buildathon status

- [x] **Level 1** — customer filing/tracking, ops queue/actions and shared
  persistence are implemented.
- [x] **Level 2** — deterministic rules, SLA and explainable outcomes are
  implemented; the isolated practice-check run previously passed **7/7**.
- [ ] **Level 3** — not started. No 3A/3B option is selected, and the brief's
  product-owner go-ahead has not been recorded.

The product and decision notes are drafts reconstructed from the current
implementation: [`product-note.md`](product-note.md) and
[`decision-log.md`](decision-log.md). The decision log explicitly distinguishes
recording time from the original decision times, which were not available.


## Level 3B: claims reviewer copilot

The ops workspace includes an optional AI reviewer for claims currently in
`MANUAL_REVIEW` or `SENIOR_REVIEW`. It creates an evidence-linked advisory
review for the human handler; it never records a decision, changes claim data,
or sends a customer message.

Configure the ACKO-provided OpenAI-compatible gateway in the server environment:

```bash
# Set these in the environment used to launch ops_server.py
ACKO_API_KEY=your_buildathon_key
ACKO_REVIEW_MODEL=vultr/qwen3.8-flash-next
# Optional; this is the buildathon gateway default
ACKO_API_BASE_URL=https://lpu-hack.ackodev.com/openai
```

Install dependencies with `pip install -r requirements.txt`, then restart
`ops_server.py`. Open an eligible claim in the ops workspace and select
**Generate review**. The endpoint is
`POST /api/ops/claims/<claim_id>/review` (ops session required; empty JSON
body). It returns JSON with eligibility, assessment, one advisory
recommendation, evidence-linked reasons, missing information, conflicts,
handler next steps and an optional unsent customer-message draft.

The copilot is a bounded tool-using agent, not a single-call model-only
summary. It starts with a compact server-built claim snapshot and may select
two read-only tools as it investigates:

- `get_claim_history()` reads up to eight other claims on the current policy
  and up to five status events per related claim. It opens SQLite in read-only
  mode and excludes customer contact details.
- `get_playbook_rules(rule_ids)` returns the exact requested M-1 to M-9 policy
  clauses or R1-R8/B1-B5 playbook rules from the checked-in buildathon rules.

The model can inspect a tool result and decide whether another lookup is needed,
with a hard maximum of eight tool calls per review. The ops UI's **Investigation
log** shows the actual tool name, arguments, execution status and result
summary; each call is also written to the ops server log. The model cannot issue
arbitrary SQL or call any write/notification/status endpoint. Response JSON,
recommendations and evidence references are validated server-side; clause IDs
are accepted only when that clause was actually returned by the playbook tool.
The deterministic Level 2 engine's flags, winning rule and payout remain
authoritative. A human handler remains responsible for the decision.

The API fails closed if the model is not configured, the claim is not in an
eligible status, the provider fails, or the response is invalid. No reviewer
result is persisted. Do not use this local demo as a production insurance
decision system.


Run the isolated reviewer regression suite from the repository root:

```bash
python -m unittest tests.test_claims_reviewer -v
```

## Level 1 manual checklist

Use sample policy `MP-1001` / registration `KA-01-AB-1234` when filing, or any
other policy shown on the customer dashboard.

- [ ] **Both apps and the backend run on their own ports.** Start the three
      commands above and open `:3000`, `:3001` and `:8000/api/health`. All three
      respond.
- [ ] **A customer files a claim and it appears in the ops queue.** Sign up at
      `:3000`, file a claim, then refresh the ops queue at `:3001`. The new
      `CL-xxxx` claim is listed.
- [ ] **A customer uploads damage photos and ops sees them.** Add photos in
      wizard step 3 (or later from the tracking page). Open the claim in ops and
      check the **Damage photos** panel thumbnails and the queue photo count.
- [ ] **Ops acts on a claim and the customer sees the update.** In ops, choose a
      new status, add a note and send — or pick **Approve claim** and confirm the
      payout amount. Reopen the claim in the customer app; the status, note and
      (after approval) the approved amount are shown.
- [ ] **Data survives a restart.** Stop all three services, start them again, and
      sign back in. Claims, status changes and photos are still present.
- [ ] **A reset restores the seed data.** Stop the services, run
      `python seed.py --reset`, then start them again. The 13 sample claims and
      their seeded status events are back, with no uploaded photos. (The
      scheduled SLA job may then act on the older document-pending claims; that
      is expected.)
- [ ] **The README runs it in three commands or fewer.** The three service
      commands above are the only commands needed after `pip install` and the
      one-time `python seed.py`.

## Level 2 manual checklist

- [ ] **The practice claims match.** Run
      `python check_practice.py http://127.0.0.1:8000`; it prints `PRACTICE: 7/7`
      and then one or more SLA actions.
- [ ] **Documents are checked by claim type.** File an accident claim with
      **I don't have it yet**. Ops shows **Documents needed**, and the customer's
      documents list names the repair estimate as still needed. The tracking page
      says no payout can be calculated yet.
- [ ] **An uploaded estimate waits for verification.** File a claim choosing
      **Upload my garage's written estimate** and attach a PDF or photo. The
      customer sees **Verification pending** and no payout. In ops, open the
      file, enter the garage's lines and choose **Verify & recalculate**; the
      depreciation, deductible and payout appear and the customer sees them.
- [ ] **A total-only estimate is not split automatically.** File a claim with
      **I only know the total**. The claim goes to manual review with no payout;
      ops itemises it before reductions apply.
- [ ] **The payout is explainable.** Open a new claim in ops. The **Automated
      triage** panel shows the rule, reason, flags, per-line depreciation, the
      ₹1,000 deductible and the estimated payout. The customer tracking page
      shows the same estimate in plain language.
- [ ] **A small network claim fast-tracks.** File a small accident claim at a
      garage marked `(network)`; the status is **Approved** with rule `R7`.
- [ ] **An exclusion only recommends rejection.** File a claim whose cause is
      mechanical breakdown. Ops sees **Decision pending** with rule `R2` and flag
      `EXCLUSION`; no rejection message is in the outbox.
- [ ] **The SLA job works on demand.** After a reset, run
      `curl -s -X POST http://127.0.0.1:8000/api/admin/run-sla -H "Content-Type: application/json" -d '{"now":"2026-12-12T18:00:00"}'`.
      It returns actions for the seeded DOCS_PENDING and review claims; running
      it again at the same `now` does not repeat the reminder or breach.
