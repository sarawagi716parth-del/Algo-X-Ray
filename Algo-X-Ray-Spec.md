# Algo X-Ray — Round 2 implementation specification

**Delta Exchange India × IIT Bombay Techfest · Algo Trading Innovation Challenge · 17–18 December 2026**  
**Audience** Claude Code implementing the prototype, the team running it on a laptop, and Antigravity handling GitHub later.  
**Product question** “If I add this strategy and the market crashes, how much could all my strategies lose together? Would I cross my ₹ limit even with stops?”

## 0. Paste this into Claude Code

> Read this entire file, Algo-X-Ray-Spec.md, in the project root. Implement the working app in this folder now. Continue through integration, automated tests, browser checks, a local launch and the handoff files. Use the priority order in section 16. Start without any API keys. Access public Delta India data immediately where network access allows. Never ask for secrets in chat. I will enter the read-only key locally later. Keep all exchange interactions read-only and enforce the order gate in the backend. Do not publish, start a public tunnel, commit, push, deploy or change any Git remote. I will handle GitHub separately. Do not stop after a plan or scaffolding. If an external service is blocked, finish independent work, give me a local retry command, and report the exact unverified step. Preserve existing work. Finish with a working local URL, exact Windows PowerShell commands, passed and failed checks, and what remains before judging.

This file is self-contained. No PDF parser, paid model, separate database, GitHub token or chat history should be needed. Work in the actual repository and obey its existing safety instructions. If the directory contains an unrelated app, use an isolated child directory. The team can give you the source PDFs for inspection if desired. Keep them out of the published repository.

### Reader map

| If you need to… | Read |
| --- | --- |
| Start coding | Sections 1–4 and 16, then follow each referenced section |
| Implement the risk calculations | Sections 5–7 and the independent examples in 11 |
| Build the entry guard and interface | Sections 8–10 |
| Add keys or open the laptop tunnel | Section 13 |
| Prepare judging and submit | Sections 12, 14, 15 and 17 |

## 1. What the organisers require

The prototype guide, page 1, explicitly says “Pick the most important user journey from your Round 1 submission and make it actually run.” Preserve the idea and that journey. Slide 4 calls its examples illustrative and requires freshly computed numbers. Slide 5 explicitly proposes five reference strategies on Delta history, a web dashboard and live testnet checks. This is the basis for the scope below.

**Definition of the finished journey**

1. Priya opens a link without signing in. She chooses two reference subscriptions and considers adding a third. She enters capital, the amount she can tolerate losing and individual stops.
2. Algo X-Ray inspects proposed positions using live Delta India prices. It detects that differently described strategies share a vulnerability to the same market move.
3. She replays a real historical move against those positions. At one timestamp she sees each strategy's contribution, their combined rupee loss, the modelled effect of stops and how much the candidate adds.
4. She compares a different mix with the same allocated capital. She can also resize the candidate or remove it and see how much money remains idle.
5. She approves a rule to pause new reference entries that exceed her risk limit. She attempts an actual, fully specified **paper order**. The server applies the rule before the order can reach the local queue. The screen shows what happened, why, and the queue and audit record. No live funds are used.

| Official criterion | Points | Visible proof |
| --- | ---: | --- |
| Working demo | 25 | Real API connection, complete journey, recalculation on unseen inputs and prevented order evidenced server-side |
| Value for Delta | 25 | Before/after losses, marginal risk, allocation retained, unused cash and a measurable pilot hypothesis |
| AI quality | 15 | Live exposures, explainable repricing and fingerprint logic, model evidence and abstention |
| Trader experience | 15 | One clear question at a time, ₹ first, direct edits, reversible comparisons, no trading expertise required |
| Could Delta ship it? | 10 | Small typed backend, read-only adapter, tests, explicit integration boundary and known limitations |
| Presentation and Q&A | 10 | A timed walkthrough and responses grounded in the app's actual evidence |

All six must-haves apply even during shortlisting. Before submission verify the team's own key, live market input, functioning model and order block, interactive journey, numerical Delta value case, code and backup. Deliver a working public URL, accessible code repository URL and **two-page README**. Judges shortlist the top 10 from 50 on 17 December. The 18 December format is seven minutes live plus three minutes of questions.

### Three completion states

- **Built locally** means the application and tests work without secrets. Public prices and history should still be real wherever available. A fixture-only test pass is insufficient for live readiness.
- **Ready for rehearsal** requires a recent successful authenticated India read, fresh public quotes, actual historical data, testnet connectivity checked separately, a reproducible model run and an armed block verified in the browser. Show missing checks individually. These are project readiness checks selected for this build. The organiser’s six must-haves remain authoritative.
- **Submission verified** additionally requires an external device test through the tunnel, working repository access, correct PDF page count and a clean backup. Human verification stays pending until performed. Never label the project officially qualified.

**Confirm with the Delta point of contact early.** Ask “Our own read-only India key authenticates the backend. Real Delta prices drive our model. We stop a fully specified paper order on our server before routing and show the audit log. Does this satisfy the order-block requirement, and do you expect any specific testnet proof?” The guide allows blocking and does not require real-money trading. It does not explicitly adjudicate a local paper queue. Build this path now. If organisers request additional testnet execution, record the request and obtain separate team instructions before adding any exchange writes.

## 2. Round 1 traceability and boundaries

| Deck | Implement here | What to disclose |
| --- | --- | --- |
| 1 · Algo Marketplace + Trade Data | A Marketplace-style selector, proposed reference orders, real India market history, optional local Trade History import | Standalone prototype. No access to a subscriber's actual Marketplace accounts |
| 2 · Hidden risk | Compare isolated stops to the same shock across positions. Reveal short-option exposure | No claim that every option seller fails or that an actual Delta stop missed |
| 3 · Fingerprint | Position and Greek features, mechanical exposure classification, optional validated boosted classifier | A tag never supplies a risk estimate |
| 3 · Crash replay | Known rule configurations, historical path replay, synthetic jumps, transparent exit assumptions | The price path is historical. Trades, IV shocks and fills are simulated unless separately evidenced |
| 3 · Overlap | Simultaneous loss counts, timestamped contributions, stress overlap and effective count where supported | No Marketplace-wide frequency or universal correlation claim |
| 3 · Riskometer | Five levels relative to the personal budget, evidence drawer and plain-language numeric explanation | “Not enough evidence” is a separate state. No guarantee, buy signal or financial advice |
| 4 · Priya | Defaults below, same-capital swap, alternate reduced allocation, approved pause of new entries | No hard-coded win rates, loss amounts, stop fills, independence counts or time of alert |
| 5 · Technical approach | Five references, live Delta adapter, historical data, Black-76, rules, live testnet check. Prioritise the running risk engine | Learned cloning, real book reconstruction and production routing require additional evidence or access |
| 6 · Impact | Measured scenario changes, timed journey, experiment plan | Original adoption, retention and loss improvements are hypotheses |

Preserve the name **Algo X-Ray** and the line **See the crash before you subscribe**. No generic trading terminal, return leaderboard, strategy builder, forecasting chatbot, subscription execution, marketing homepage, user registration, real order entry or admin console. No paid services in the critical path.

## 3. Technical architecture

Use one laptop and one Python 3.11 or 3.12 process. Prefer FastAPI, Uvicorn, Pydantic, httpx, NumPy, SciPy, websockets, SQLite if persistence is useful, pytest and Playwright. Use a lightweight TypeScript/Vite UI with local bundled dependencies served by FastAPI at the same origin. React is fine. If Node is unavailable, use accessible vanilla JS modules with SVG charts. Avoid any CDN dependency. Pin compatible versions, provide lockfiles and verify from a clean environment. No Docker dependency.

```text
backend/
  app.py                  lifespan, same-origin routes and static dist
  settings.py             environment parsing and secret redaction
  delta/                  public feed, signed read, testnet probe, history, validation
  engine/                 references, pricing, replay, stops, overlap, rating, sizing
  services/               snapshot store, analysis, approvals, paper queue, audit
frontend/                 source, local assets, components and chart tests
scripts/                  dev/start, doctor, data warmup, README render, backup
tests/                    unit, integration, fixture data and browser journeys
docs/                     demo, handoff, evidence, limitations and verification report
.env.example  .gitignore  README.md  README.pdf
```

Use a single shared market collector. Browser requests read a validated cache and never spawn private calls. Hold per-session plans, approvals and order traces separately. Run exactly one Uvicorn worker with reload off for judging. Use immutable snapshot IDs, short-lived session state and a per-session lock or SQLite transaction for order decisions. On restart all approvals expire. No restart should silently arm a rule. Cache only public market data on disk, with provenance. Keep secrets, private responses, visitor data and raw logs out of the cache.

### Configuration and launch contract

Provide these exact environment names in an empty-secret example. Read secrets from the process or an ignored project-root .env file. Environment variables override the file. A missing file must be supported.

```dotenv
DELTA_INDIA_API_KEY=
DELTA_INDIA_API_SECRET=
DELTA_TESTNET_API_KEY=
DELTA_TESTNET_API_SECRET=
XRAY_INR_PER_USD=85
XRAY_HOST=127.0.0.1
XRAY_PORT=8000
XRAY_PUBLIC_ORIGIN=
XRAY_SESSION_SECRET=
```

Generate a random session secret per process if unset. Never create a real-trading switch. Ignore .env and all secret variants except sanitized .env.example, local caches, build outputs, browser traces, uploaded PDFs, SQLite files, raw downloads, screenshots containing account data, .venv and node_modules. Serve only the compiled public directory. Make /docs, /openapi.json, development tools, directory listings and debugging traces unavailable over the public tunnel.

## 4. Delta integration — build without keys first

### 4.1 Public market feed

Use the [official API reference](https://docs.delta.exchange/) as the contract. Verify actual response fields and units with small calls before freezing typed adapters. Capture only public, sanitized metadata in a local diagnostics report.

| Purpose | Source | Behaviour |
| --- | --- | --- |
| India production | https://api.india.delta.exchange | Only production source for the primary analysis |
| Instruments | GET /v2/products | Follow pagination. Keep live, tradable BTC/ETH linear perpetuals and calls/puts. Resolve product IDs, expiry UTC, multiplier and units dynamically |
| Spot proxy and marks | GET /v2/tickers/{symbol} | Start with BTCUSD and ETHUSD perpetual mark prices. Label them perpetual marks. Resolve options from the chain |
| Option chain | GET /v2/tickers?contract_types=call_options,put_options&underlying_asset_symbols=BTC | Repeat for ETH. Match tickers with product metadata. Validate strike, mark, expiry and unit conventions |
| Historical data | GET /v2/history/candles | Query resolution, symbol, start and end in Unix seconds. Prefer MARK:BTCUSD and MARK:ETHUSD for consistent mark paths |
| Public live stream | wss://public-socket.india.delta.exchange | Implement the documented current public ticker or mark_price schema, with reconnect and REST failover. Avoid legacy v2/ticker examples |
| India testnet | https://cdn-ind.testnet.deltaex.org | Isolated read-only probe. Show symbol, observed price if available, environment, check time and status. Never merge its quotes with production |

First implement reliable REST refresh every five seconds, then the public socket and heartbeat/reconnect. Re-check docs at build time. If a socket schema fails, label the actual REST source and continue. Browser may poll the local server every 3–5 seconds. Avoid SSE for the tunnel. Use a descriptive User-Agent, TLS verification, bounded timeouts, backoff with jitter and rate-limit handling. Cache products longer than quotes. Batch only within documented limits. Refresh at contract rollover. Invalid JSON, HTML, malformed payloads, success=false and empty arrays are failures even on HTTP 200.

Normalize timestamp units only with documented schema and plausibility checks. Keep exchange time and local retrieval time separate. Reject clock anomalies, nonpositive marks, unsupported inverse contracts, expired instruments, duplicate mismatches, missing multipliers and stale selected legs. Default maximum quote age 20 s and maximum cross-leg collection skew 10 s. If no exchange quote timestamp exists, label receipt time and require a recent successful refresh. If exchange data is frozen despite new receipts, flag it when detectable. Show feed state, as-of time in IST, snapshot ID, data age and source details. A stale snapshot may remain visible for inspection with an obvious banner. It cannot pass a new order check.

### 4.2 The team's own API key

Use a dedicated **Read Data** key with trading permission disabled. Team creates it later in [Manage API Keys](https://www.delta.exchange/app/account/manageapikeys). Use only a team-authorised account. Never ask judges to connect accounts. Frontend fields for credentials are forbidden.

- If both secrets are blank, start the complete public-data app with “Public data · team key pending”. A half-configured pair reports a setup error. Allow isolated paper testing in this mode, marked “Development”. No readiness pass.
- On startup and periodically, for example every 120 seconds, the server makes a signed **GET /v2/wallet/balances** to the fixed India production host. Validate success and response shape in memory. Immediately discard the private payload. Retain only success, environment, last verification time and sanitized error category. No balances, IDs, API keys, secret fragments or raw private responses may reach UI, logs or files.
- For this GET use integer Unix seconds as a string, exact method GET, path /v2/wallet/balances and empty query and body. Sign UTF-8 bytes of method + timestamp + path + query including its leading question mark if present + body via HMAC-SHA256 with the secret, hex digest. Send api-key, signature, timestamp, Accept and User-Agent. Never follow redirects for private requests. Keep laptop clock synced. Delta documents a five-second signature validity window. Re-sign on a bounded retry.
- A successful signed response within five minutes is required for the team-key status. On failed verification with configured credentials, suspend armed entries and explain how to recover. Never silently downgrade an authenticated session to development. The authenticated check participates in gate readiness. Prices still come from public APIs.
- Resolve permission, clock, network and allowlist errors without suggesting broader permissions. If an IP allowlist is required, use the laptop network's actual outgoing public IP. A tunnel changes incoming access. A hotspot swap can change outgoing IP.
- Separately run a live **testnet** public read and evaluate a small supported testnet-only reference entry through the same local gate using its own snapshot. If separate demo read credentials are provided, verify them only against their documented testnet host. Show “Testnet public check” and “Testnet authenticated” separately. Missing testnet credentials must never be replaced with production credentials. Avoid implying exchange execution.
- Limit outbound Delta requests in code to a fixed allowlist of the above GET routes and the public market stream. The app's own local POST endpoints never proxy arbitrary paths, URLs, symbols, authentication headers or orders. No trading connector or exchange write methods.

### 4.3 Public evidence and research hygiene

Check [Delta's Marketplace guide](https://www.delta.exchange/support/solutions?articleId=80001185498), [India USD–INR convention](https://guides.delta.exchange/delta-exchange-india-user-guide/account-setup/usd-inr-rate) and [AlgoHub Trade History](https://www.delta.exchange/app/trade_history). Use the documented platform conversion of ₹85 per USD unless current contract documentation has changed. Display the rate and convert each USD cash flow once. Keep it separate from market FX.

No public per-strategy intraday mark-to-market history was established by the supplied research. Do not scrape, reverse engineer private endpoints, automate a login, substitute Global data, or attribute reference losses to named creators. Support a **local** data import command where the team provides authorised historical data. Validate venue, instrument, timezone, price type, timestamps, price, optional size and source filename/hash. Match real CSV headers explicitly and reject ambiguous mappings. If raw trades are aggregated into bars, label them trade prices. They cannot establish historical option IV, bid/ask, depth or actual fills. Do not expose a public upload route.

## 5. Model the five reference strategies

Use original, transparent configurations chosen to test the Round 1 story. These are implementation choices. The deck never prescribed five exact instruments. All cards must say **Reference strategy**. Their positions are newly proposed paper entries. Existing allocations in this example are hypothetical current positions initialized at today's marks with zero prior P&L. Do not invent past returns, subscriber counts, Sharpe ratios or trade histories.

| ID and card | Rule at the snapshot | Initial exposure budget per leg | Why it is here |
| --- | --- | --- | --- |
| A · BTC Premium | Sell BTC call and put at a common strike nearest the perpetual mark | 2× allocation per leg | Short straddle. Both large directions hurt |
| B · ETH Range | Sell ETH put nearest 97% of mark and call nearest 103% | 2× per leg | Different asset, same short-volatility exposure |
| C · Hybrid | Sell BTC put nearest 96% and call nearest 104%. Add a small long BTC perpetual of 0.25× allocation | 2× per option, 0.25× future | A mixed label can hide short convexity. Show all legs |
| D · BTC Trend | Take long BTC perpetual exposure when the mean of the last 12 complete hourly closes is at least the 48-hour mean. Otherwise take short exposure | 1× | A transparent trend rule can lose or gain in the selected shock |
| E · ETH Downside | Buy an ETH put nearest 98% of mark | 1× | Positive convexity. Show premium and time decay. It can still lose money |

At entry, all options for the same asset use the closest common tradable expiry with 2–14 days remaining and enough life for the whole scenario. Prefer 2–7 days. Use actual listed strikes, ensure the strangle put is below and call above the underlying, resolve ties consistently, verify the selected expiries and display all chosen terms. Use same-expiry option forward if available or disclose perpetual mark as forward proxy. Hold legs constant through the short replay until modelled exit. No look-ahead, hidden rebalancing or claim of recreating an unknown bot. A reference instrument chooser may fall back to the next eligible expiry with an explicit reason.

For each leg, target underlying units = allocation INR × exposure factor / (INR_per_USD × current underlying USD). Convert to integer lots using its validated base units per lot and round down to permitted size steps. Use configured conversion, never hard-code lot sizes. Enforce minimum order sizes. If any required leg rounds to zero, show minimum workable allocation and disable that plan. Exclude zero allocation strategies before resolving legs. Expose actual rounded notional and premium. The exposure presets are scenario assumptions, not claims about actual leverage or available margin. Never scale exposures to make a predetermined breach. Do not imply the exchange could clear this order without a margin check.

If genuine option marks or contract specifications are missing, retry another eligible instrument. For development only allow a clearly separated theoretical contract sandbox with explicit volatility, strike, term and multiplier assumptions over real underlying data. Do not silently substitute it, rate it as live or arm the real-instrument queue with it. Keep supported real legs usable and expose the missing-coverage reason.

### Fingerprint and the AI requirement

The mandatory live model has an auditable path from current market inputs through full repricing, a risk classification and an action. Implement it before optional ML. Do not use a chat response or hard-coded mapping from card names. The guide explicitly accepts real model logic.

- Calculate signed delta, gamma and vega by asset. Convert sensitivities to interpretable amounts, e.g. INR change for +1 volatility point. For each strategy run parallel upward and downward 5% price moves with IV flat, plus +10 volatility points at fixed forwards. Use the same valuation engine as replay.
- Detect short volatility when a higher-IV reprice loses money and the average of the up/down P&Ls is negative beyond a small documented tolerance. Positive curvature and positive vega indicate long volatility. Near-linear common price exposure is directional. For mixed portfolios show multiple exposures where appropriate. A small threshold such as 0.01% of allocation suppresses floating noise. Display actual numeric evidence. Unknown or flat exposure gets an explanation.
- Compare computed features to descriptive tags. “Hybrid also loses when volatility rises” is justified only when the actual IV bump shows it. Never turn one snapshot into a percentage of past trades. Changing just a name must leave all results unchanged.
- If implementing slide 5's boosted classifier, train a small fixed-seed gradient-boosted model on varied, rule-labelled reference positions instantiated across real historical market states. Record assumptions about IV, unobserved contracts and simulated labels. Use normalized sensitivities and bump losses only. Exclude names, IDs, dates, rule tags and future outcomes from the features. Split by time and hold out entire parameter families. Compare against the deterministic exposure rules. Record support, confusion matrix, macro F1, failure cases and held-out dates. Suppress weak or out-of-domain labels. Never claim this validates crash prediction on real Marketplace strategies. An experimental classifier cannot change the stop gate. If training data is insufficient, ship the deterministic model and state exactly what was omitted.

## 6. Obtain and replay actual shocks

### 6.1 Historical paths

1. Request **10 October 2025, 20:00–22:00 UTC** inclusive at one-minute spacing for both BTCUSD and ETHUSD. This is a fixed analysis window around the Round 1 event. Display **11 October 2025, 01:30–03:30 IST** alongside the UTC label. Never force a 52-minute result. Check exact expected coverage of 121 aligned timestamps including the starting observation. Label whether times are candle starts or ends. Respect inclusive/exclusive API bounds by padding requests then slicing locally.
2. Prefer synchronized marks. If marks are unavailable, use both traded-close series explicitly labelled as such. Do not combine an ETH low at one minute with a BTC low at another. Sort, deduplicate, reject conflicting duplicates, filter unfinished bars, check OHLC consistency and detect gaps. Request at most 2,000 candles per call. Page through longer spans with a cursor that must advance. Save a manifest with endpoint, parameters, source, UTC bounds, interval, coverage, fetch time, row count and checksum.
3. Also fetch up to 90 complete UTC days of hourly paired data for context and trend calculations. For each full day select the worst aligned two-hour BTC return, ties earliest. Use the identical ETH window. Rank days by that BTC move before looking at any strategy outcome. Use the worst 10 distinct complete days if available for the overlap panel. For interactive replay of an alternate day, fetch that two-hour interval at one-minute resolution. Clearly label this deliberate stress sample and its selection bias. It cannot estimate crash probability.
4. If the October series fails, try the team's verified export, then the worst available real two-hour window in step 3. Name the actual date, show the original event as unavailable with a reason and retain the successful dataset for rehearsal. If necessary use five-minute bars for the entire selected path and disclose coarser stop timing. No interpolation over missing crash intervals. If no real history is available disable historical conclusions, leave live sensitivity and custom scenarios working, and report the blocker.
5. Prewarm these data before judging. Persist validated public history locally with its hash for repeatable analysis. A cached historical path remains history when the current feed is live. Cached current prices after disconnection never count as live.

### 6.2 What the replay means

The replay asks **“What would this past market move do to today's reference positions?”** For each asset a and historical timestamp t use the historical close ratio H[a,t] / H[a,0]. Set the shifted forward F[a,t] = today's F[a,0] × that ratio. Subtract elapsed historical time from today's option life. One common clock governs every strategy. Hold today's strikes, entry marks, lot counts and reference rules fixed. This is a historical shock applied to a present exposure. It is not a historical execution record.

Give users three paths: the verified historical event, another verified stress interval and a custom simultaneous jump. For custom paths provide independent BTC/ETH signed price shocks from −50% to +50%, a nonnegative IV increase from 0 to 100 percentage points and a jump or gradual two-hour path. A jump moves at the first step and holds. A gradual path is linear from the initial observation. Label synthetic inputs prominently. For historical replay default to a clearly disclosed **+20 percentage point IV stress at a 10% absolute move**, scaled as min(1, absolute cumulative asset return / 0.10). Let the user vary the maximum, including zero. For custom IV use the chosen jump or ramp independently of price. These are editable scenarios, not measured historical volatility surfaces.

### 6.3 Repricing and units

Use floats for the numeric model and exact paise at the decision boundary with consistent rounding. Internal returns and volatility use decimal fractions. UTC times, seconds per year = 365 × 86400. Use r = 0 as a declared short-horizon approximation. Support only validated linear payoff conventions.

```text
T = remaining seconds / seconds per year
d1 = [ln(F/K) + 0.5 × sigma² × T] / (sigma × sqrt(T))
d2 = d1 − sigma × sqrt(T)
call = F × N(d1) − K × N(d2)
put  = K × N(−d2) − F × N(−d1)
signed_units = side_sign × integer_lots × base_units_per_lot
option_PnL_INR(t) = signed_units × [option_value(t) − option_value(0)] × INR_per_USD
future_PnL_INR(t) = signed_units × [F(t) − F(0)] × INR_per_USD
```

N is the standard normal CDF. Use intrinsic at expiry and the zero-volatility limit. Compute Greeks analytically or by stable central differences and document units. Initial IV comes from a validated market IV with confirmed units, or solve against a valid observed option mark using a bounded root solver. Verify it reprices within tick/rounding tolerance. Reject arbitrage-inconsistent or unsolvable marks. Avoid treating a reported 65% as 65. Anchor both values consistently so the initial P&L is zero. Do not double count premium, subtract allocations from P&L, apply leverage twice or mix quote units and contract prices.

Show the modelling limitations together. This is mark-to-model exposure with no full liquidation, margin, funding, fee, depth or intra-bar simulation unless independently implemented and tested. Default outputs are gross of unmodelled costs. If simulated loss reaches a sleeve's capital, flag possible earlier liquidation, retain uncapped diagnostic exposure, withhold a normal rating and prevent a pass. Never cap loss silently at a stop or invent a liquidation fill.

### 6.4 Compare three stop outcomes

Use a positive percentage p per active sleeve, slider 5–95%, default 20%. The public guide supports the slider. The exact Marketplace peak convention, trigger, timing and fills are unverified. Title this control **Modelled stop behaviour**.

- **No stop.** Sum signed mark-to-model P&L across legs at every time.
- **Ideal execution.** Set initial equity A to sleeve allocation and running peak P to max(A, highest pre-exit equity observed so far). Default trigger equity is P × (1 − p). Alternative initial-capital basis is A × (1 − p), clearly described as fixed. On first equity at or below trigger, assume exit exactly at trigger. Freeze P&L at trigger minus A thereafter.
- **Stressed execution.** Use the same first trigger. Mark at the trigger bar for zero delay or after the selected delay of 1 or 2 bars. Hold observed mark P&L until exit. At exit deduct d × A once as extra execution drag then freeze. Default d = 0.02. Offer 0, 2, 3 and 5 percentage points of allocated capital. This deliberately simple sensitivity represents a cost assumption, not an observed spread. The observed gap to trigger is already in the price. Never deduct it twice. A rebound may improve the exit. If the required next bar is unavailable, label exit unresolved, keep the final open exposure visible and disallow a clean pass.

Apply stops independently, then sum on the shared timeline including frozen legs. Show trigger time, trigger equity, exit assumption, signed gap, drag, final exit P&L and quantity per sleeve. Label delay in minutes using the actual bar interval. Distinguish loss at the worst point from loss at path end.

## 7. Portfolio outputs, comparison and decision

### 7.1 One loss definition throughout

For each plan, path and stop mode compute portfolio P&L V(t) as the sum of signed sleeve P&Ls at **the same t**. Cash contributes zero. Scenario loss L = max(0, −min V(t)). Choose earliest ties. This is worst loss from starting capital over the selected window. Do not call it a guaranteed maximum, a forecast, or peak-to-trough drawdown. Report ending P&L separately. Include starting time to ensure zero loss for a wholly profitable path.

Use stressed execution as the default decision series. Set B to the positive user loss budget. Signed headroom is B − L. Compare at paise precision. Breach means L > B. Display the difference and state when exactly on the limit. The gate is explicitly bound to the user-approved path and stress settings. Do not let switching a chart tab silently change its scope.

**Always compute together using the same snapshot, path and assumptions**

- Existing A + B strategies before adding the candidate, candidate alone, combined plan and current alternative. Use meaningful labels rather than the ID letters in the UI.
- Marginal loss = L(combined) − L(existing). Can be negative. It usually differs from standalone loss. Also show signed contributions at the combined worst timestamp with gains offsetting losses.
- Simple baseline = sum(allocation × stop fraction). Label “If every stop hit its starting threshold together”. It is a sanity check, neither a risk estimate nor a bound.
- Show each plan's allocated amount, idle cash, budget, nominal stop sum, no-stop loss, ideal loss, stressed loss, headroom, number losing together, worst time and decision. Show both peak-loss difference across plans and same-time contribution. Avoid treating different worst timestamps as one.
- Recalculate all scenarios from server-owned inputs. Numeric claims in displayed sentences come from named result fields. Use a plain-language template explaining the two largest drivers and the limit difference. A paid LLM is unnecessary. If added later, validate every number and use the template on any failure.

### 7.2 Overlap

At the selected stressed portfolio trough show “n of m losing together” using signed P&L < 0. Separate strategies already frozen by an exit. Let the judge scrub to another timestamp. Add a per-strategy timeline with a shared vertical cursor, clear minus signs and a table equivalent.

For the sample of stressed days in 6.1, calculate synchronized no-stop endpoint returns r[i,d] = P&L[i,d,end] / allocation[i]. Report the number of paired days both strategies lost at least 2% and the denominator. Offer a 5% threshold. If only hourly points are available these are endpoint observations, never minute-level stop evidence.

For the Round 1 effective count compute a transparent **stress overlap estimate**. Define loss vectors x[i,d] = max(0, −r[i,d]). Pairwise O[i,j] = dot(x_i,x_j) / (norm(x_i) × norm(x_j)). Weight each active strategy by its share of allocated capital w_i. Effective count = 1 / (w transpose × O × w). For equal weights it is one for identical loss vectors and m for mutually disjoint, nonzero loss vectors. Describe this as a heuristic equivalent count under the sampled shocks. It does not prove statistical independence. Do not fabricate the deck's 1.2 value. Require at least eight complete distinct stress days, at least two nonzero loss observations per included strategy and nonzero norms. Otherwise withhold the count and give the reason. For this cross-day comparison reprice today’s positions under each paired historical move using the same elapsed-time and IV transformation as section 6.2. This measures today’s structural overlap. It is not a history of actual strategy returns. A single strategy needs no pairwise panel. Missing overlap alone does not invalidate a fully observed single-event calculation.

### 7.3 Riskometer, uncertainty and alternatives

Five levels refer to **this plan versus this trader's budget under the selected scenario**. These are design cutoffs, not calibrated probabilities. Compute q = L / B. Use Low below 0.25, Moderate from 0.25 to below 0.50, Elevated from 0.50 to below 0.80, High from 0.80 through 1.00, Very high above 1.00. Always pair with the loss figure and the text “Actual losses can exceed these scenarios.” Show individual ratings against the same B only when there is a valid defined allocation. Do not auto-label a low score “safe”.

Use **Not enough evidence** with the precise missing input for unsupported instruments, unknown rules or positions, missing path coverage, unreliable IV, incomplete exits or possible earlier liquidation. A stale result retains its timestamp but cannot authorize an entry. When different drag assumptions straddle the limit show “Depends on execution” with both outcomes. Keep the selected-case breach visible and require the user to approve explicit assumptions. No automated pass on an unresolved case.

Comparison controls must include the following.

1. **Swap at equal capital.** Hold the other strategies, total allocation and candidate stop fixed. Evaluate other eligible candidates using the same path and snapshot. Show every result including worse outcomes. Let the user select one. Never force a trend strategy to help.
2. **Resize candidate.** Search the admissible range through the requested amount on a labelled ₹1,000 grid, also including zero and the exact request. Re-evaluate actual rounded legs and stops for each. Use cached per-lot paths and vectorization. Do not assume monotonicity. Return the largest tested amount within budget, with tested step, released cash and remaining headroom. If only zero works say so. If no amount works, show existing exposure as a separate issue. A zero candidate amount represents the existing-only plan, with no order intent and no entry button. Distinguish holding cash from diversification.
3. **Priya's second plan.** Optional shortcut to ₹70,000 in one seller plus ₹60,000 in Trend out of ₹2,00,000. State that ₹70,000 remains idle. Evaluate normally. Preserve original inputs and offer Undo.

### 7.4 Additional slide 5 depth after the working journey

Where time permits, add one **synthetic jump distribution** view. Resample paired contiguous two-hour market blocks from the verified hourly history using the same sampled indices for BTC and ETH. Superimpose a user-declared common jump size and occurrence assumption. Fix and show the seed. Generate 2,000 or more paths, value the full positions with the same stop logic at that resolution, and report the average of the worst 1% of modelled losses. Record the number of distinct underlying blocks, bar interval and model assumptions. State that resampling does not create new independent crash evidence. Keep ES99 separate from the selected historical decision. Do not present it as an empirical 1% probability. If there is inadequate history, omit this extension. Never fill empty space with invented values.

## 8. Order control that actually blocks

The unit of action is a **new entry batch** for the candidate's fully specified legs. Each leg contains the real resolved product ID, symbol, side, integer lots, reference mark and timestamp. Treat the existing hypothetical sleeves as already present. Never send to an exchange, close positions, cancel existing orders or claim to pause Delta's own Marketplace.

1. Start in **Preview only** with no action. Show what the rule would do and precisely what it covers. The user must click **Approve entry guard** after reading the amount, candidate, plan, selected event, stop assumptions, budget and expiry. Record approval server-side with session, versioned plan hash and time. A checkbox by itself does nothing.
2. Arm the specific candidate for 15 minutes or until revoked, session reset, material input change, product rollover or restart. Keep the approved instrument IDs, direction and quantities stable while repricing on fresh marks. If the reference rule changes direction or required contracts change, require a fresh preview and approval. Recompute as quotes arrive. Re-anchor entry marks and forwards to the latest coherent market snapshot for the pinned contracts and quantities. Retain the approved starting capital and assumption set. Never substitute new strikes without consent. Show watch status, time of last evaluation and why the status changed.
3. While armed, an observed breach pauses that candidate's new entries and adds an audit event and visible alert. Latch the pause until a fresh within-limit result and explicit user re-arm. No cross-session effects. A stale or incomplete snapshot suspends approval pending verification and explicit re-arm. If the selected instrument becomes unavailable, never fabricate a replacement order. The history drawer must show automatic state changes as well as attempts. Do not invent a 2 AM market event.
4. **Try paper entry** creates a real order intent. Under one lock validate session, approval, payload hash, idempotency key and fresh data. Recompute from a server-owned snapshot. If the breached rule is armed, block the whole batch before queue insertion. For stale data, insufficient evidence, missing consent, a lapsed approval or an expired contract, refuse with its own reason. A breach detected during the final check must block even if the previous preview passed.
5. For an initial preview that already exceeds the limit, allow guard approval and immediately set it to paused so the user can verify a rejected attempt. Never enqueue while paused. Only if eligible and within limit may the server append exactly one batch to an isolated **paper queue**. One approval permits at most one accepted entry. To repeat, reset or re-arm a fresh hypothetical plan. A queued intent is a receipt only. No order was executed or routed. Avoid accumulating phantom simulated holdings.
6. Each decision records a UUID, UTC time, event type, rule ID, reason code, plan hash, snapshot ID, data mode, symbols, lots, model version, limit, estimated loss, before/after queue counts and “Exchange orders sent = 0”. Make this evidence expandable. Return the same receipt on idempotent retries. Never accept a client-provided loss, selected rating, feed status or pass flag.
7. **Revoke** disables further automated decisions. **Reset demo** clears only this visitor's state and loads Priya's editable inputs. A change to an approved plan always invalidates approval. Do not lower a threshold behind the user's back or arm control on page load.

## 9. Frontend blueprint

Design a small, polished risk-review workspace. One page with a detail drawer and stage navigation is enough. Use deep navy text, warm white surfaces, restrained amber for uncertainty, red for breaches, blue for interactive elements, tabular numbers and an accessible sans-serif system font. Use visible keyboard focus, chart labels and text in addition to colour. No stock illustrations, fake live ticker, profit confetti, excessive animations or rows of empty KPI cards.

**First screen at 1366 × 768.** A compact header contains Algo X-Ray, feed age, team-key status, an evidence link and Reset. Under it show “What happens if these strategies lose together?” and a visible “Reference strategies · Paper entries only” label. Put an editable plan at left and the primary answer at right. The user can see the rupee limit, scenario loss, difference and main action without scrolling. On mobile stack inputs and result, with a compact sticky recalculation action. Support 360 px and 390 px without horizontal page overflow.

**Flow**

- **Build plan.** Defaults ₹2,00,000 capital, ₹30,000 budget, A and B existing at ₹66,000 each, C candidate at ₹66,000, 20% stops, ₹2,000 idle. All are editable. Add/remove and replace strategies. Support an empty existing portfolio plus a single candidate. Disable duplicates and explain errors inline. Provide a second preset of three ₹45,000 allocations at the same stops and budget. Presets set inputs only.
- **Run X-Ray.** Show the actual scenario title, historical versus assumed inputs, five-level rating, no-stop and stressed loss, headroom or excess and before/after change. Put the largest driver into one readable sentence. A “Why?” link opens fingerprint calculations, contracts, source times and model limitations. Show live underlying marks and current strategy terms.
- **Replay this crash.** An interactive chart compares combined P&L without stops, ideal stops and stressed exits against a horizontal line at negative budget. Add a play/pause control or accessible slider, a cursor at the actual trough, timestamp, sleeve breakdown, stop markers, loss count and drag sensitivity. The worst-loss summary stays clearly distinct from the cursor value. Every visual must have an equivalent numeric table.
- **Compare plans.** Show current and alternative side by side with allocated capital and idle cash on the first row. Include “Swap at same amount”, “Find a smaller amount”, “Apply” and “Undo”. A candidate may add little marginal loss even when individually risky. Show that outcome honestly.
- **Entry guard.** Show preview, explicit scope, approval and expiry, live status, Try paper entry, reason, receipt and queue counts. Keep “No exchange order sent” near the receipt.
- **Evidence drawer.** Tabs for feed and API verification, event provenance, leg and Greek details, formulas, stop assumptions, overlap sample, order audit and Delta value. Keep technical vocabulary here. Explain short volatility in simple English such as “Both strategies can lose when prices move sharply in either direction.”

Format rupees using Indian grouping. Preserve signs and avoid “−₹0”. Reveal paise in evidence. Fields have real labels, keyboard controls and understandable errors. No double-counting when sliders move. Debounce input 250–400 ms, cancel stale requests and discard late responses by revision. Pin a snapshot while comparing plans. Show “New prices available” and Refresh. Armed checks always use fresh data. On pending analysis mark the old answer outdated and disable approval. Provide distinct loading, offline, stale feed, unsupported and retry states. Never display example output on network failure.

## 10. Local API and state contract

Use typed, versioned request/response schemas. The following paths are the contract between browser and Python. A different internal layout is fine if tests and documentation agree. Use a local-only CLI for diagnostics, imports and PDF generation. Do not expose these operations as browser endpoints.

| Local endpoint | Purpose |
| --- | --- |
| GET /api/status | Public health, individual feed ages, key status and testnet status. No credentials or private account information |
| GET /api/bootstrap | Create/recover session, CSRF token, catalogue, available events, input limits and presets |
| POST /api/analyze | Validate and save the plan revision, resolve legs and compute baseline, portfolio, replay, rating, fingerprint, overlap and evidence |
| POST /api/compare | Reuse immutable analysis snapshot and evaluate swaps or a size grid. Never compare two snapshots silently |
| POST /api/guard/approve | Accept current analysis ID and explicit consent. Validate and return policy ID, scope and expiry |
| GET /api/guard | Current rule, alert and session-only audit and paper queue summary |
| POST /api/guard/revoke | Revoke this session's policy |
| POST /api/paper/attempt | Approved plan ID, policy ID and idempotency key only. Return actual decision receipt |
| POST /api/reset | Clear this session and issue new defaults. Leave shared data and other visitors untouched |

Example **input only** for the normal journey. Resolve the preferred event to an available manifest ID at bootstrap. Never hard-code any response.

```json
{
  "revision": 1,
  "capital_inr": 200000,
  "budget_inr": 30000,
  "existing": [
    {"id": "A", "allocation_inr": 66000, "stop_pct": 20},
    {"id": "B", "allocation_inr": 66000, "stop_pct": 20}
  ],
  "candidate": {"id": "C", "allocation_inr": 66000, "stop_pct": 20},
  "scenario": {
    "kind": "historical",
    "event_id": "india-2025-10-10-2000utc",
    "iv_add_points": 20,
    "stop_basis": "peak",
    "exit_delay_bars": 0,
    "extra_drag_pct_of_capital": 2
  }
}
```

Analysis result must contain analysis_id, revision, plan_hash, snapshot_id, as_of_utc, model_version, source_manifest, market_mode, evidence_status, reasons[], assumptions[], instrument_legs[], fingerprints[], paths[], per_sleeve[], before, candidate_alone, combined, marginal_loss_paise, stop_baseline_paise, overlap, risk_level, decision_preview and explanation_facts. Every time series has the same ordered UTC axis. Encode money outputs as integer paise. Do not expose NaN or Infinity. All missing values require a reason.

Use 422 for malformed inputs, 409 for expired or superseded revisions, 429 for limits and meaningful availability messages for incomplete upstream data. A legitimate risk block is a successful decision with a BLOCKED receipt. Enforce integer INR inputs, positive capital up to ₹1 crore for demo responsiveness, 0 < budget ≤ capital, total allocations ≤ capital, unique fixed strategy IDs, valid stop bounds and finite scenario settings. Refuse arbitrary URLs, paths or user-generated executable rules. Offer a clear inaccessible state for below-minimum lots.

Secure cookie sessions with HttpOnly, SameSite and Secure over HTTPS. Enforce same-origin and CSRF checks on writes, including the actual tunnel origin. Trust forwarding headers only from the local tunnel peer as configured. No wildcard cross-origin writes. Limit request sizes, frequency, active sessions and simultaneous expensive calculations. Keep status data minimal. Sanitize errors. Set clear cache headers and a restrictive content security policy. Throttle repeated inputs and expire inactive sessions. Use no third-party trackers. Target warm analysis within 1 second and comparison within 3 seconds on the team laptop. Report measured latency and failures.

## 11. Concrete tests the coding agent must run

Use independent small fixtures for tests. Fixtures are never the default app backend. Run network tests separately and label skipped checks. Provide one test command plus an optional real-data doctor.

| Test | Expected evidence |
| --- | --- |
| Priya arithmetic | 3 × ₹66,000 = ₹1,98,000 allocated, ₹2,000 idle. Nominal stop sum ₹39,600 exceeds ₹30,000 by ₹9,600. This does not determine real replay loss |
| Matched nominal case | 3 × ₹45,000 × 20% = ₹27,000. If all hit exact thresholds together and each incurs 3 extra percentage points, loss is ₹31,050. This is a unit fixture only |
| Shared clock | Sleeve P&Ls [0, −10, +3] and [0, +4, −9] give combined loss 6, not 19. Verify the earliest tied trough |
| Marginal risk | Existing [0, −100, 0] plus candidate [0, +40, −20] gives combined loss 60 and marginal loss −40 |
| Stop gap | A = ₹10,000, equity [10000, 11000, 8400, 9500], 20% peak stop. Trigger ₹8,800, ideal loss ₹1,200, zero-delay stressed exit ₹8,200 at 2% drag and loss ₹1,800. Fixed initial basis never triggers on this path |
| Pricing | Equal call/put expiry and strike satisfy call − put = F − K at zero rate. Check expiry, round-trip IV, short vs long sign, increasing IV, no-shock t=0, lot rounding and missing IV |
| Conversion | One long lot of 0.001 underlying with +100 USD move earns ₹8.50 at the platform rate. Negative side reverses it |
| Overlap | Identical nonzero losses give effective count 1. Equal disjoint vectors give m when evidence minimums pass. All-zero vectors abstain |
| Thresholds | Check every level edge, equality within budget, one paise over blocked, invalid budget rejected. Changing only budget leaves raw loss unchanged |
| Live dependency | Feed two controlled snapshots with materially different prices or IV. Assert updated model features, leg values and results. Ensure no preset-specific decision code |
| Historical quality | Out-of-order and duplicate candles handled, wrong venue rejected, gap detected, incomplete bar excluded, missing October correctly renamed, UTC/IST rollover correct |
| Safety | Missing approval prevents enqueue. Breach keeps queue count unchanged. Re-arm on a qualifying plan allows exactly one local intent. Retries, concurrent attempts and changed prices cannot bypass the guard |
| Failure | Missing and partial keys, wrong environment, clock drift, 429, offline, stale quotes, reset, expired policy, lost testnet and disconnected socket all produce truthful status |
| Isolation | Two browsers have different plans and approvals. One visitor cannot view, approve or reset another session. No account fields appear anywhere |
| Transport | HTTP recording asserts zero exchange writes. Dummy-key HMAC test against independently calculated fixed digest. Redirects refused. Scan generated assets, logs and backup for dummy secrets |

Browser-test the entire flow on desktop and mobile. Edit an allocation to a non-preset value, change a stop, choose another event, trigger a budget-based decision change, compare equal-capital plans, approve, attempt, verify queue counts, revoke and reset. Use observed model results to choose two budgets that straddle the result where feasible. If current loss is zero, choose a visibly labelled adverse custom scenario. Never fake market data to force a dramatic result. Check the browser console, no clipped charts, keyboard support and a mobile screenshot.

## 12. Value for Delta and evidence limits

The product opportunity is the decision immediately before adding a strategy. An exchange could integrate the check beside Subscribe using authorised strategy configurations and position feeds. Position margin checks and strategy backtests answer adjacent questions. Avoid “world first”, “all bots crash together”, claims of confirmed local complaints or a made-up subscriber base.

Calculate and display, for this session only, the change in modelled loss, change in budget excess, capital still allocated, cash released and whether a riskier order was blocked. For example, measure reduction in excess as max(0, L_before − B) − max(0, L_after − B). It can be negative. Use the original proposed combined plan versus the edited combined plan here. Explain the denominator wherever percentages appear. At equal allocation show whether the mix reduced risk while leaving the same amount invested. Label the elapsed time from first edit to reviewed decision as a session measurement. Never present reruns as independent users, prevented loss as realized savings, or allocation as trading volume.

**Pilot proposal for the README or Q&A.** Randomize normal strategy cards versus cards plus X-Ray in a no-money task with correlated and diversifying candidates. Hold total capital, nominal stops and starting information constant. Track modeled budget breaches and how much remains allocated to the lower-overlap alternative. Include one question checking whether users understand that the scenario is no guarantee. A small student pilot tests comprehension. A Delta pilot would need deduplicated users, an agreed risk definition and follow-up for actual loss, conversion and retention. Slide 6's −50%, −40%, +10% and +15% are proposed targets only. Do not display them as achieved results.

**Research validation beyond the demo.** For predictive claims compare allocation × stop, historical drawdown, ordinary correlation, deterministic stress and any ML extension at equal capital, fees, stops and timing. Split chronologically, exclude overlapping label windows, test unseen independent stress episodes and compare missed breaches at matched false-alarm rates. The protocol PDFs contain proposed tests. No supplied report establishes that ML beats the simpler model. Do not fit and evaluate on the same event.

## 13. Laptop runbook and public link

The team will run the app on a laptop and enter the keys **after** building. Implement and test the following command interface. The first command creates a virtual environment, installs pinned dependencies and builds the UI. Support spaces in paths and PowerShell on Windows. Provide a documented equivalent for macOS/Linux. No global PowerShell security-policy changes.

```powershell
py -3.11 scripts/bootstrap.py
.\.venv\Scripts\python.exe scripts/doctor.py --public
.\.venv\Scripts\python.exe scripts/warm_history.py
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts/start.py
```

Use py -3.12 instead if that is the installed supported version. Visit http://127.0.0.1:8000 locally. Run the browser suite and report its actual command. Include a .cmd launcher where useful. doctor must print a redacted table per dependency, auth state, feed timestamp, eligible instruments, historical coverage, chosen fallback, clock check, testnet check and action to resolve each failure. Do not require keys to install dependencies, warm public data or start development.

**When the team has the key**

1. Create a read-only Delta India key in the team's own account. Keep trading disabled. In the project root copy .env.example to .env **only if absent**. Use a local text editor to fill in the India key and secret. Keep demo credentials in the separate testnet fields only if obtained. Never put keys in shell commands, prompts, screenshots or Git.
2. Restart the app. Run `.\.venv\Scripts\python.exe scripts/doctor.py --live`. It must actually test authentication, quote freshness and history. A failed required check exits nonzero. Check browser status separately. No code edit is required.
3. With the app still running and the team ready to share it, the **team** starts a separate terminal. Install cloudflared from [Cloudflare's official instructions](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/) if needed. Start a temporary tunnel using the command below.

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
```

4. Copy the assigned HTTPS origin exactly, without path or trailing slash, into XRAY_PUBLIC_ORIGIN in .env. Leave cloudflared running and restart only the app if required for origin validation. Recheck approved origins and secure cookies. Never enable unrestricted CORS. Check the public link using a different phone on mobile data in a private browser window. Open the app, change an amount, run the guard and confirm a separate session.
5. Keep both terminals running, laptop powered and awake, internet stable and device time synchronized. A Quick Tunnel address is temporary and may change on restart. If a stable URL must cover both days, set up a named tunnel with an existing controlled hostname if available, or keep the session alive and verify the submitted link again. Have the team update the portal or inform the organiser if the link changes. A GitHub repo alone cannot host the Python backend.
6. Rehearse on the venue network. Bring a hotspot and recheck key allowlisting if switching networks. Keep validated historical cache and local backup. During an outage label degraded data, suspend entry approval, retry live connectivity and show the last verified analysis only as a backup. Close the tunnel when judging ends. Revoke any temporary keys when no longer needed.

## 14. Deliverables and stage rehearsal

Create the following in the project directory before finishing. Do not claim a live URL or repository exists until verified.

- Working full source, local build commands, pinned dependencies, empty-secret example, safe ignore rules and automated tests.
- **README.md and README.pdf**, same concise content. Produce exactly two printable A4 pages with readable type. Render from one source with controlled page breaks. Check actual PDF page count, visually inspect both pages and ensure no clipping or unexplained blank areas. Page 1 covers problem, Round 1 journey, five strategies, measured same-capital comparison from an actual verified run if available, and Delta value. Page 2 covers setup with and without keys, commands, APIs, model, order boundary, tests and limitations. Use clearly marked pending fields if a live result is unavailable. Provide a regeneration command after key setup and GitHub handoff. No secrets or made-up URLs.
- **docs/DEMO.md** with the timing below, fallback path and Q&A. **docs/VERIFICATION.md** with actual commands, dates, outcomes, data provenance, failures, runtime and outstanding manual checks. **docs/HANDOFF.md** with the exact app directory, launcher, tunnel instructions, repository checklist, any missing live verification and how to regenerate the PDF.
- A local **source backup ZIP** via an allowlist script. Include source, lockfiles, public documentation, tests and sanitized examples. Exclude .git, .env, keys, model caches, private responses, raw datasets, PDFs supplied by the user, node_modules and virtual environments. Reopen the ZIP, check its manifest, verify the README is included and scan for secrets. Include instructions for rewarming data. Keep backups outside the repository.

### Seven-minute live story

| Time | Live demonstration |
| --- | --- |
| 0:00–0:40 | Priya's question, team-key verification and real Delta feed timestamp |
| 0:40–1:35 | Two existing strategies plus Hybrid, ₹30,000 budget. Show the simple ₹39,600 stop calculation upfront |
| 1:35–2:35 | Reveal the option legs, common vulnerability and actual model inputs |
| 2:35–3:45 | Replay the verified crash. Scrub to the combined trough. Contrast no stop, ideal stop and stressed exit |
| 3:45–4:55 | Try the ₹45,000-each case. Swap strategies with equal allocation. Ask a judge to change an amount or stress assumption. Let the actual result stand |
| 4:55–6:10 | Choose a budget below an observed nonzero scenario loss. Approve the guard, try the entry and show the blocked audit receipt. Revoke and test an eligible alternative when available |
| 6:10–7:00 | Quantify changed budget excess, capital retained and key limitations. Explain the Delta integration and next pilot |

Prepare for three minutes of questions. Answer “Why not just add the stops?” using the equal-capital comparison. Answer “Are these real Marketplace bots?” by showing reference rules and the missing authorised position feed. Answer “Are those actual fills?” by opening the evidence panel. Answer “What is the AI?” with the live model, calculated features, decision logic, measured validation and truthful ML status. Answer “What did you block?” by showing the pre-queue check and absence of exchange writes.

## 15. Research decision log

Fourteen uploaded research PDFs were considered alongside the deck and guidelines. Two evaluation-protocol exports have identical extracted content. Treat the reports as research leads and proposed tests, with public-documentation limitations. Their recommendations do not override the organiser guide.

| Source titles | Decision carried into the build |
| --- | --- |
| Delta India Algo Marketplace Audit · Algo X-Ray Competitive Benchmarking | Focus on incremental shared crash loss before subscribing. Avoid broad novelty claims |
| Delta India Strategy History Access · Replicating Unknown Strategies in Crashes | Use known configurations and leg-level valuation. Withhold unsupported claims about hidden strategies |
| Algo Marketplace Trader Pain Evidence · Delta India Concurrent Strategy Subscribers | Support one strategy as well as multiple. Treat prevalence and demand as open questions |
| Detecting Shared Strategy Vulnerability · Simultaneous Automated Strategy Losses | Match timestamps, reprice nonlinear exposures, show co-loss denominators, allow gains to offset losses |
| Delta India Crash Data Audit · Delta India Marketplace Stop Mechanics | Check actual India coverage. Separate price paths, IV assumptions and exit drag. Never quote 35% as an observed stop fill |
| Monetary Loss Warnings and Allocations (1) · Loss Warnings and Allocation Decisions | Compare rupee outcomes interactively. Offer resizing, identify idle cash and test selective understanding |
| Algo X-Ray Evaluation Protocol · Algo X-Ray Evaluation Protocol (1) | Show the simple baseline and matched-capital comparison. Reserve model performance claims for out-of-sample evidence |

Source of scope: **Algo_X-Ray_Round1.pdf**, slides 1–6, and **Prototype Guidelines - Delta Exchange x Techfest Hackathon.pdf**, pages 1–5. Verify current integration details against official documentation linked above. When blocked by platform data availability consult [Delta API Copilot](https://www.delta.exchange/copilot) or the on-site point of contact. No specific third-party historical subscription is assumed.

## 16. Build sequence and completion report

Work in this order. Get a vertical slice running first. Preserve a runnable app after every stage.

1. **Prove inputs.** Create the app, local launcher, diagnostics, no-key path, redacted signed-read adapter, testnet probe and history warmup. Probe contracts early. If the network fails, continue with isolated tests and precise live retry instructions.
2. **Prove one decision.** Implement the five reference constructors, actual marks, Black-76, fingerprint sensitivities, historical path and stop engine. Test units, signed results, aligned losses, simple baseline and evidence failures.
3. **Prove the action.** Build the editable browser journey, candidate comparison, threshold, explicit approval, real paper queue and audit log. Run a complete browser walkthrough before visual refinements.
4. **Complete the Round 1 experience.** Add overlap sample, five levels, alternate event, custom jumps, resizing, detailed evidence, live watch, approved pause, testnet demonstration and REST recovery. Finish the socket integration where supported. Confirm that changing inputs cannot leave stale decisions.
5. **Prepare to submit.** Execute tests, clean-room setup, local rehearsal, mobile review, source backup, two-page README and handoff. Fix failures. Leave external checks pending only where genuinely unavailable.
6. **Extensions with remaining time.** Validated boosted exposure classifier, Monte Carlo ES99, verified trade-tape import improvements, richer execution data and an optional constrained narrator. Skip any extension that would impair stability or require unsupported data. Never add empty tabs for deferred work.

If time is short, protect the signed connection path, real data, end-to-end user journey, live model, functional order block, honest labels, interactive comparisons and submission artifacts. Do not spend the build window on a complex trading system or overnight ML training. Document any deviation from the five-reference design or testnet demonstration prominently.

**Claude's final response to the team** must give actual project path, launch URL, working commands, keys still needed, test results including skips, verified live data, testnet status, any missing evidence, exact README and backup paths, what remains for the tunnel, and a clear statement that no GitHub upload or exchange trade occurred. Never claim an external check passed by inference.

## 17. Paste into Antigravity only after the local build is reviewed

> I am ready to upload the completed Algo X-Ray project to my GitHub. Use the current project directory and read docs/HANDOFF.md first. Inspect existing Git status, remotes, intended owner, repository and branch. Preserve unrelated changes and history. If destination or visibility is ambiguous, ask me before publishing. Do not make an existing private repository public without explicit approval. Check ignore rules, staged content and relevant history for secrets or account data. Exclude all .env files except a verified empty-secret .env.example, keys, personal PDFs, downloaded exchange data, caches, debug dumps, recordings, ZIP backups and dependencies. Stop and flag exposed credentials without printing them. Run the documented tests and verify the two-page README. Stage only reviewed project files. Commit and push normally to the confirmed destination, without force-push or history rewriting. Verify the resulting commit and repository access for judges. Return the repository URL, branch, commit hash, verification status and anything remaining. Leave the laptop app and tunnel alone. Do not execute trades or change credentials.

### Team submission tick list

- [ ] Local launch and separate phone test through HTTPS both complete the interactive journey.
- [ ] Team's signed production read is verified. Current India prices and a real historical window are visible.
- [ ] Testnet proof and its scope are recorded. Order-block interpretation checked with the organiser if available.
- [ ] Before/after comparison and new-entry block work with inputs the team did not script.
- [ ] Repository link opens for the intended judges. No secrets in tracked files, history or backup.
- [ ] Two-page README rendered, reviewed and consistent with the submitted revision.
- [ ] Public URL, accessible repository URL and two-page README submitted through the required channel.
- [ ] Laptop, charger, network fallback, tunnel, local source backup and demo rehearsal ready.

