# MFL Fantasy Football Assistant

A private web app for managing MyFantasyLeague teams. It supports multiple
leagues, lineup changes, automatic lineup suggestions, add/drop reviews, live
matchups, league standings, trades, the trade block, and league-scored weekly
projections. League HQ adds a transaction feed, waiver trends and FAAB balances,
power rankings, an expected-wins luck index, playoff outlooks, score-driven weekly
recaps, current-season manager profiles, and a private session-only prop tracker.
League HQ also shows the most recent completed MFL matchups. Player views include
MFL YTD, average, a bounded recent-game median, and league-scored opponent strength.

Every connected league also has an operations layer: **My Transactions** combines
local review/submit receipts with authoritative MFL activity; a private session
watchlist feeds a three-player comparison screen; Notifications gathers lineup,
injury, transaction, and uncertain-write alerts; and the League area includes the
full MFL schedule and a readable rules/scoring reference. A Data Status page shows
which reports are cached and permits a CSRF-protected refresh of read-only league
data without replaying any transaction. New browsers receive a dismissible quick
start tour, with the same guide always available from Settings. On first sign-in,
the browser asks whether player lists should lead with ESPN PPR consensus, ESPN
Standard consensus, MFL league-scored projections, or a Combined positional rank.
Combined converts MFL points, ESPN PPR order, and StatHead ML points into separate
position ranks and averages the available ranks equally; it requires at least two
covered sources and never averages incompatible point totals. The non-secret
preference is remembered on that device and remains editable from Settings.

Player detail cards include the selected week's MFL projection and actual score,
up to six weekly MFL point totals, YTD and season averages, a recent average and
high, official overall and position ranks, the actual saved-list projection rank,
and a labeled recent-versus-prior trend. History reads reuse the same bounded weekly
caches as the player market; missing weeks stay visibly unavailable.

Appearance includes six device-local themes: Maize & Blue, the light Detroit
Lions palette, Midnight Aurora, Detroit Tigers navy-and-orange, Detroit Red Wings
red-and-white, and Detroit Pistons blue-and-red. Every theme uses the same responsive
layout and accessible state labels.

Lineup Studio opens an eligible-player picker directly from each empty slot.
QB, DEF and dedicated TE choices stay position-specific; RB, WR and FLEX choices
support legal skill-position reassignments while retaining other starters.
Eight-starter leagues with compatible rules use a preferred QB / 2 RB / 2 WR /
2 FLEX / DEF layout. Optional RB/WR rows remain flexible under MFL's actual limits
and relabel when another legal combination is selected. Mobile bench position
filters work locally; no provider request is made when choosing or filtering.
On phones, Settings includes an All leagues / Command Center shortcut. The
Command Center uses a compact heading and responsive summary cards, and separates
injury player names from position/status details for easier scanning.

The Rosters tab shows every member's official MFL roster in expandable team cards.
Its League Leaders board ranks all non-IDP scorers by official MFL YTD and position
rank, identifies their fantasy team or free-agent status, and keeps the selected
weekly projection rank separate. Free Agents and Trades remain grouped beside it as roster tools. The player market
combines MFL free agents, waiver players, and every league
roster. It can filter by name, position, NFL team, availability, fantasy team,
and projection coverage, with multiple sort choices. Team defenses remain in
the market while individual defensive players are intentionally hidden. Only
claimable free agents can enter the add/drop builder; rostered players are
clearly labeled for trade research. FCFS, priority-waiver, and blind-bid FAAB
moves retain round, bid, append/replace, review, and kickoff-lock safeguards.

## Run locally

Python 3.11 or newer is required.

```powershell
cd C:\WeeklyProjectionsML
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m uvicorn weekly_projections.web.app:app --app-dir src --host 127.0.0.1 --port 8765 --no-access-log
```

Open `http://127.0.0.1:8765`. Sign into MFL inside the app. If “Stay signed in”
is checked, the app remembers only an encrypted MFL session for up to 30 days.
The password is discarded immediately after MFL sign-in. Local encryption keys
live outside the repository in your user profile.

## Deploy on Railway

Connect a private GitHub repository to Railway and use:

Build command:

```text
pip install -r requirements.txt
```

Start command:

```text
python -m uvicorn weekly_projections.web.app:app --app-dir src --host 0.0.0.0 --port $PORT --workers 1 --no-access-log
```

Add a Railway volume mounted at `/data`, then configure:

```text
WP_SECURE_COOKIES=1
WP_SESSION_DB=/data/sessions.sqlite3
WP_SESSION_SECRET=<your generated Fernet key>
```

### OpenAI assistant (optional)

Fantasy HQ includes a session-only help chatbot powered by OpenAI. Create an API
key in the OpenAI dashboard and store it only as a server environment variable:

```text
OPENAI_API_KEY=<your OpenAI project API key>
WP_OPENAI_MODEL=gpt-6-luna
```

In Railway, add these under **Variables**. In Azure App Service, add them under
**Settings → Environment variables**, save, and restart the app. The model setting
is optional; `gpt-6-luna` is the cost-conscious default. Never paste the key into
Fantasy HQ, GitHub, chat, a browser-visible setting, logs, or an environment file.

The key stays on the server. Each request uses the OpenAI Responses API with
response storage disabled and explicit timeouts. The bottom-right assistant makes no
background request: only after the user presses **Send** does it transmit the question,
up to 12 recent chat messages, and at most 12,000 characters of visible plain text from
the current page. That visible context can include league names, players, scores,
projections, and other information already shown on screen. HTML, form/input values,
query strings, MFL cookies, credentials, CSRF tokens, API keys, and raw MFL responses
are excluded. Chat history lives only in the active in-memory browser session and
clears on disconnect, expiration, restart, redeploy, or the **Clear this chat** button.
The assistant is advisory and cannot submit an MFL lineup, waiver claim, trade, or
message. A six-request-per-minute session limit, 2,000-character input limit, and
bounded answer size help control cost.

## Supabase PostgreSQL on Azure App Service

The application can use the free Supabase PostgreSQL project instead of the
SQLite remembered-session file. The database must contain schema migrations 1–11 in
the private `fantasy_hq` schema. When `WP_DATABASE_URL` is absent, local and
existing Railway deployments continue to use SQLite without any behavior change.

In Supabase, open **Connect**, choose the **Session pooler** connection string,
and keep TLS enabled. The session pooler is preferable to the direct endpoint for
Azure App Service because it supports IPv4. Store the complete connection string
only in Azure App Service **Environment variables**:

```text
WP_DATABASE_URL=postgresql://.../postgres?sslmode=require
WP_SESSION_SECRET=<the existing stable Fernet key>
WP_SECURE_COOKIES=1
WP_ALLOWED_HOSTS=<app-name>.azurewebsites.net
```

`WP_DATABASE_URL` is a secret: never put it in GitHub, `.env`, diagnostics, or a
browser-visible setting. Keep `WP_SESSION_SECRET` stable so remembered MFL session
ciphertext remains decryptable. `WP_SESSION_DB` is ignored when
`WP_DATABASE_URL` is configured. Restart the App Service after saving variables.

The first PostgreSQL phase stores only:

- a one-way owner fingerprint and connected-league metadata;
- cross-device theme, ranking source, default league, selected week, and onboarding choices;
- an opaque remember-token digest and authenticated encrypted MFL session.

MFL passwords, CSRF state, pending lineup/add-drop/trade drafts, side bets, API
keys, request bodies, and raw browser tokens are never stored. Existing SQLite
remember tokens are not copied to Supabase; users sign in once after the switch.
The application validates the installed schema version before using PostgreSQL
and falls back to normal signed-in operation if optional persistence is temporarily
unavailable.

Apply [`supabase/migrations/002_mfl_cross_device_preferences.sql`](supabase/migrations/002_mfl_cross_device_preferences.sql)
in the Supabase SQL Editor before deploying code that requires migration 2. MFL
login is the account identity: a normalized login is converted to a one-way
application fingerprint, so the same MFL user receives the same preferences on
every device without storing the MFL username or password.

Apply [`supabase/migrations/003_mfl_historical_archive.sql`](supabase/migrations/003_mfl_historical_archive.sql)
to add the private historical archive. After migration 3 is installed, sign in,
open **Data status → Historical archive**, and import one season or all seasons
linked by MFL. The import reads only MFL league metadata, final standings, and
weekly matchup results. Each season is replaced transactionally, so rerunning an
import refreshes corrected MFL data without duplicating rows. The archive tables
stay in the private `fantasy_hq` schema, have RLS enabled as defense in depth, and
grant no browser Data API access to `anon` or `authenticated` roles.

MFL includes the active season in its linked-season count, so a report of 11
seasons from 2016–2026 means there are 10 completed seasons (2016–2025) to archive;
2026 remains the live current season. If MFL rate-limits a batch, wait for the
cooldown and run the all-seasons import again. It resumes with a missing season
instead of repeatedly refreshing one already stored.

Apply [`supabase/migrations/004_per_league_themes.sql`](supabase/migrations/004_per_league_themes.sql)
to add private per-league theme overrides. In the theme control, choose **All
leagues** to keep one account theme or **This league only** to let each league use
its own theme. The overrides follow the same MFL login across devices and remain
server-only; the browser never receives database credentials.

When the Supabase Data API is disabled, apply
[`supabase/migrations/005_quiet_disabled_data_api.sql`](supabase/migrations/005_quiet_disabled_data_api.sql).
It implements Supabase's documented empty-schema workaround so the still-running
PostgREST service stops logging `pg_pgrst_no_exposed_schemas` failures. The schema
is intentionally empty and does not expose `fantasy_hq`. If the Data API is later
re-enabled, reset the manual override first with
`alter role authenticator reset pgrst.db_schemas;` and reload PostgREST with
`notify pgrst, 'reload config';` so the dashboard can manage exposed schemas again.

Apply [`supabase/migrations/006_player_market_snapshot.sql`](supabase/migrations/006_player_market_snapshot.sql)
to add the private player-market snapshot. It is keyed by the authenticated MFL
account, season, and league. The Players page can render this last-known pool
immediately after an Azure restart. A fast follow-up request verifies ownership,
availability, and kickoff locks and enables eligible moves without waiting for
projection providers. A second background request then fills projected points,
YTD/average/median scoring, ESPN/MFL/FantasyPros/CBS ranks, matchup context, and
recommendations. Cached rows are browse-only until verification succeeds, and the
normal live submission checks still run before every transaction.

Apply [`supabase/migrations/007_league_report_snapshots.sql`](supabase/migrations/007_league_report_snapshots.sql)
to activate the existing private `provider_cache` table as persistent read-through
caching for league details, standings,
the fantasy schedule, franchise names, all-team rosters, lineup settings, MFL
weekly projections, and official player scoring summaries. Fresh snapshots are
served immediately after an Azure restart. An expired snapshot is used only as
a bounded fallback when MFL is unavailable or rate-limited; successful MFL reads
replace it atomically. These reports are display-only and never bypass the live
ownership, availability, lineup-lock, kickoff-lock, pending-action, or submission
checks required for an MFL write.

Apply [`supabase/migrations/008_provider_cache_maintenance.sql`](supabase/migrations/008_provider_cache_maintenance.sql)
after migration 007. It adds the `stale_until` index used by the bounded cleanup
job. The web process removes at most 500 long-expired snapshots once every six
hours, keeping the free Supabase project small without a separate worker or cron
service.

Defense streaming and the **Conditional claim plan / Waiver queue optimizer**
reuse a saved weekly result instead of recomputing on every market-page load.
The web process checks the Tuesday **2:00 a.m. America/New_York** boundary once a
minute (including daylight-saving changes) and catches up after a restart.
It uses the existing private `provider_cache` from migration 007; no new migration,
paid scheduler, or additional service is required. Keep the web service running
with the existing single-worker/single-replica deployment. If the host sleeps,
the job catches up when the process resumes; it cannot run while the host is off.

Opening a league's player market initializes its weekly plan. First setup and a
new MFL scoring week each receive one initial calculation; later visits reuse it
and capture updated, read-only inputs for Tuesday. On the scheduled run, valid
in-memory MFL sessions can refresh registered leagues (at most 20 per pass), using
MFL projections without extra reference-ranking or scoring-history downloads.
If the login has expired, the worker uses saved inputs up to eight days old and
does not restore credentials. The saved plan remains tied to that input's scoring
week; opening the market after MFL rolls to a new week initializes that new week's
plan. Plan, roster/projection, and budget/history timestamps are shown separately.
Suggested bids are frozen budget estimates, not current balances or pending
claims. Page rendering filters newly ineligible players/drops without re-running
the solver. All existing live MFL review/submission checks still apply.

After Week 3, **only streamer defense strength** switches from the preseason grade
to season-to-date nflverse completed-game statistics: equal-weight average ranks
of rushing yards allowed/game, net passing yards allowed/game (passing yards less
sack yards), and total scoreboard points allowed/game. Ties share average ranks;
byes do not count as games. A minimum of three games for every team and complete
published weeks is required. The component ranks, averages, sample size, and last
complete week appear on each defense card. Scoreboard points include opponent
return scores; this is a descriptive team-performance rating, not MFL fantasy
points, personnel scouting, or a schedule-adjusted rating. Opponent offense keeps
its separately labeled preseason grade. General player rankings are unchanged.
Cards also compare the last three completed games with season averages and show
a separate recent-strength rank using the same method across all 32 teams. Rank
movement labels stronger/weaker recent form relative to season rank; it does not
change the streaming fit formula. After six appearances, non-overlapping last-three
and previous-three averages show signed run/pass/points changes (negative means
fewer allowed). Byes and unavailable games never count as zero appearances.
Recent form shares the Tuesday calculation and source downloads. Existing cached
plans get one format-upgrade calculation so the new trend appears before next Tuesday.
NFL stats are fetched once per season/week/Tuesday cycle and shared across leagues;
if publication is delayed, the last complete available week is labeled honestly.
Missing season stats never silently fall back to preseason defense grades after
Week 3. Logs use `weekly_advisory_cycle`, `weekly_advisory_*_failed`, and
`defense_talent_unavailable`. Without `WP_DATABASE_URL`, only process-memory
caching is available and no offline scheduled plan is promised.

Apply [`supabase/migrations/009_web_push_subscriptions.sql`](supabase/migrations/009_web_push_subscriptions.sql)
to enable opt-in background Web Push. The full browser subscription (including its
capability-bearing endpoint) is encrypted with `WP_SESSION_SECRET`; PostgreSQL
indexes only a SHA-256 digest. The table is private, has RLS enabled as defense in
depth, and grants no browser Data API access. Push payloads contain generic alert
copy only. Player names, scores, injuries, league IDs, MFL cookies, and credentials
remain on the server and appear only after the user opens the authenticated app.

Generate one VAPID key pair with a trusted Web Push key generator (for example,
`npx web-push generate-vapid-keys`) and store the results only in Azure App Service
environment variables:

```text
WP_VAPID_PUBLIC_KEY=<public application server key>
WP_VAPID_PRIVATE_KEY=<private VAPID key>
WP_VAPID_SUBJECT=mailto:<your contact email>
WP_PUSH_POLL_SECONDS=60
```

The worker heartbeat is bounded to 30–60 seconds so it can enter a five-minute
pregame window reliably. Provider reads remain separately deduplicated and are not
made on every heartbeat. It runs only while that single-worker app process retains
an active MFL session. Azure Free/Student plans may suspend an idle app; no web
process can scan or send while the host is asleep. The Settings panel includes a
real background test button so deployment can be verified without exposing league
content.

Apply [`supabase/migrations/010_emergency_lineup_guard.sql`](supabase/migrations/010_emergency_lineup_guard.sql)
to enable the optional per-league emergency lineup safeguard. It is off by default.
The worker checks injury designations at 60, 30, and 5 minutes before each kickoff;
the first two windows only send an opted-in generic Web Push alert. At five minutes,
an explicitly enabled league may replace a saved, unlocked starter who is still
listed Out or Inactive with the highest-projected legal MFL bench player. Every
other saved starter is required to remain unchanged. Roster ownership, saved
status, injury designation, kickoff locks, projections, and lineup legality are
read again immediately before the write. The MFL POST is attempted once and never
retried. A private idempotency row is claimed first, so an uncertain response or
app restart cannot repeat the transaction; a safe readback may verify the saved
starters. Player identities are not stored in that audit row. This safeguard also
requires the host to be awake and the authenticated MFL session to still be active.

Apply [`supabase/migrations/011_emergency_lineup_choices.sql`](supabase/migrations/011_emergency_lineup_choices.sql)
to add the one-time per-league yes/no prompt and replacement strategy. Before the
owner answers, the question appears near the top of the Lineup page. After either
answer it moves to the bottom as an editable setting. Owners may choose the highest
MFL-projected legal replacement or maintain a private ordered bench list. A locked,
injured, ineligible, or position-illegal preference is skipped; players not present
in an older saved list fall back to projection order. The ordered player IDs stay in
the private `fantasy_hq` schema and are not exposed to browser Data API roles.

The same private cache also stores two league-independent public feeds: the
detailed MFL player catalog and each week's NFL kickoff/opponent schedule. Those
rows use a fixed application scope rather than an MFL account scope, so the first
connected user refreshes them and every league can reuse the result. No roster,
standings, scoring, preference, credential, or transaction data crosses account
or league boundaries. The player catalog is refreshed daily; the stable schedule
is refreshed weekly, while live-scoring game-state checks remain separate.
Third-party reference-ranking blends are cached for 12 hours inside their owning
account and league because they incorporate that league's MFL-scored projection.

League HQ's deterministic intelligence is also precomputed into a versioned
private snapshot: last-week results, power/luck rankings, the weekly recap, and
the locally projected playoff bracket. Its cache key is a hash of the official
standings, fantasy schedule, division setup, team metadata, and current scoring
week. A changed input therefore creates a new result automatically instead of
serving an older calculation. Transaction trends, league chat, and message-board
posts retain their shorter refresh windows and are not folded into this daily
snapshot.

Azure uses a small application-side PostgreSQL pool on top of Supabase's shared
session pooler so repeated cache reads do not create a new TLS connection each
time. The default maximum is four connections, suitable for the required single
Uvicorn worker. `WP_DATABASE_POOL_SIZE` may be set from `1` through `8`, but the
default should be retained unless Supabase connection metrics show a reason to
change it. The PostgreSQL dependency includes the `binary` and `pool` extras in
`requirements.txt`.

When a persisted display report has expired but remains inside its safe fallback
window, the page returns that snapshot immediately and refreshes it on one bounded
background executor. Identical refreshes are coalesced and the queue is capped,
so a busy page cannot fan out into duplicate MFL requests. Live transaction
validation, score polling, lineup locks, and every MFL write remain outside this
path. **Data status → Cache performance** shows per-process hit, latency,
background-refresh, and cleanup counters. Azure Log stream receives the same
privacy-bounded summaries as `cache_status`, `cache_background_refresh`, and
`cache_maintenance` events; counters reset when the app restarts or redeploys.

Database connection failures are written to standard output as the structured
event `database_status_unavailable`. In Azure, enable **Monitoring → App Service
logs → Application logging (File System)**, then open **Monitoring → Log stream**.
Open the website's **Data status** page once and search the stream for that event
or the reference displayed on the database card. The record identifies store
initialization versus the schema health check and includes a redacted exception
chain; it never includes the connection URL, database password, or session data.

Free weekly consensus rankings are loaded from ESPN Fantasy's unauthenticated
read feed. CBS Sports' public PPR projections are converted to within-position
ranks. FantasyPros uses its full Half-PPR ranking pages rather than the limited
prototype API response. The optional settings belong in Azure App Service
**Environment variables** (or a private local environment):

```text
WP_ESPN_RANKING_FORMAT=PPR
WP_FANTASYPROS_SESSION_COOKIE=<the Cookie request-header value from your signed-in FantasyPros session>
```

`WP_ESPN_RANKING_FORMAT` accepts `PPR` or `STANDARD` and supplies the default only
until the user makes a device-level ranking choice. The normal default is `PPR`.
Rankings are cached for 12 hours, are shown as a separate reference, and fail
softly if ESPN changes or temporarily disables the feed. ESPN access never uses
your ESPN account, cookies, or credentials. This does not add ESPN league login
or management; MFL remains the application's only league provider. The player
market defaults to ESPN's weekly consensus order, with MFL league projections,
season performance, matchup strength, and recommendation order still available.

The primary-ranking setting also offers three history-aware choices. **Best tracked
point projection** selects MFL or scaled StatHead ML by the lowest average point
miss over up to three completed weeks. **Best tracked weekly ranker** selects the
highest top-half hit rate among the available MFL, StatHead, ESPN PPR, ESPN
Standard, FantasyPros, CBS, and combined position ranks. **Top tracked ranker
consensus** averages up to the three best independent rankers, requiring at least
two sources for each player. Adaptive choices require at least four completed
comparisons and fall back to the labeled MFL or equal-weight combined rank when
history is insufficient. MFL scoring and transaction rules remain authoritative.

`WP_FANTASYPROS_SESSION_COOKIE` is optional and is sent only from the server to
FantasyPros. Treat it like a password: mark the Azure setting as deployment-slot
specific, never paste it into Git or chat, and rotate/remove it after signing out
or if it is exposed. The application never logs or returns this value. FantasyPros
and CBS results are cached for 12 hours and fail softly if a source is unavailable.

The Players page also includes a free **Defense streaming** panel comparing your
defense with up to six claimable targets. An explainable 0–100 fit score uses
ESPN Mike Clay's [2026 unit talent grades](https://g.espncdn.com/s/ffldraftkit/26/NFLDK2026_CS_ClayProjections2026.pdf)
(September 9, page 63): 50% defensive talent and 50% opposing offense weakness.
When existing MFL DEF points-allowed matchup ranks are present, weights become
45/45/10. These are dated analyst talent ranks, not live offensive results,
injury-adjusted ratings, fantasy points, or probabilities. MFL projected points
remain separate and league-scored. Talent cards require no paid key or extra
runtime provider calls. Waiver targets also show advisory whole-unit FAAB bids
using the owner's MFL balance and the median single-defense BBID awards in the
last 14 days (bounded to 200 transactions, sharing League HQ's 90-second cache).
Fit adjusts the median and a conservative 10%-of-remaining-budget ceiling applies.
Without history, an explicitly labeled 2%-of-remaining-budget heuristic is used;
missing balances produce no bid. Recent defense prices are shown alongside the
estimate. Suggestions are not winning-bid predictions or pending-claim reservations.
The opt-in button only fills the blind-bid draft; normal review remains required.
Missing ranks/schedules and games already started receive no fit
score; the 2026 snapshot is never reused for another season. Selecting a target
uses the normal add/drop builder and still requires review and confirmation.

League HQ includes authenticated MFL message-board summaries and league chat.
Threads load on demand, board/chat summaries use short session caches, and private
chat rows are shown only to the sender or recipient. New threads, replies, public
chat, and direct chat messages use a review/confirm step with CSRF validation.
Writes are sent exactly once and uncertain chat/message results cannot be retried
from the same draft. Content is escaped in the browser; credentials never enter
message URLs, markup, logs, or persistent storage.

Live scoring has separate **Matchup** and **All scores** views. The league-wide
scoreboard reuses the already-loaded MFL live-scoring response and follows the
same NFL-game-aware refresh gate, so it does not add per-matchup polling.

The signed-in home page now opens with a personalized weekly briefing. The full
Roster Intelligence page combines the saved MFL lineup and official MFL injury
designations with current nflverse depth-chart roles and Open-Meteo stadium
forecasts. External reference feeds have bounded timeouts and caches and fail
independently; an unavailable depth chart or forecast never hides the MFL lineup.
MFL player-news links remain the source of full news stories because MFL does not
publish those articles through its API.

The plain-language projection tracker evaluates at most the previous three completed weeks. MFL
league-scored projections and position-scaled StatHead ML projections are measured
against official MFL player scores by position. The resulting inverse-error weights
and heuristic 80% ranges are displayed only as a labeled reference and never replace
MFL totals, recommendations, or submitted lineups. Its scoreboard names the current
points leader, explains average miss in plain language, and keeps RMSE/bias in an
expandable advanced section. ESPN weekly ranks are evaluated separately as a top-half
ranking hit rate because ranks are not point projections.

Mobile Timeline scoring replaces the floating Ask AI control with a compact score
dock for the displayed matchup. Tap to expand a translucent score strip above the
bottom navigation; X/Escape collapses it. Team-page logos reuse the weekly league
details cache, with validated MFL artwork and monogram fallbacks. The needle uses
the same win estimate as the main scoreboard (or an honest unavailable/tied state),
and scores update through the existing game-aware refresh without extra polling.
Only the per-tab expanded/collapsed preference survives a score-page reload.

The site is installable as a PWA on supported browsers. Its service worker caches
only the public offline shell and static icon assets; authenticated league HTML,
MFL responses, credentials, CSRF state, and transactions are never cached offline.
The Settings menu includes installation guidance, device-local alert preferences,
app-badge support, and opt-in background Web Push when migration 009 and the VAPID
variables are configured. Push endpoints are encrypted server-side and outbound
notifications contain generic copy only; no push service receives MFL credentials
or private league details. The signed-in notification center contains the actual
player, status, lineup, and weather details. Each alert has a stable version ID and
session-only Acknowledge/Clear controls; either choice suppresses that exact version,
while a materially changed player status becomes a new alert. In-page alerts continue
to work without Web Push, and the browser no longer creates a second foreground copy.
The installed app exposes a direct Team Score shortcut where the host platform
supports manifest shortcuts. A true iPhone Home Screen widget is not a web/PWA
feature; that would require a separately shipped native iOS app and WidgetKit
extension. The signed-in Home screen remains the private, one-tap score surface.

The default lineup editor places the bench beside legal starter slots on desktop.
Starting players appear only on the right; swaps immediately update both panes.
Review & submit beside the projected total opens the same review as the bottom control.
On mobile, Starters and Bench tabs share a full-width replacement picker. Legal
FLEX reassignment keeps existing healthy starters selected, and review stays at
the bottom. The previous editor remains available under Classic editor
(`view=classic`). All changes are drafts until reviewed and confirmed.

Scores defaults to the Timeline view; Classic matchup remains an explicit option.
Week changes and refreshes preserve the selected scoring view.

Optional lineup usage context loads after the roster without rereading MFL. Public
nflverse weekly player stats and PFR snap counts compare the last available game
before the selected week with up to three prior appearances. Snap-share changes
use percentage points; targets/carries use per-game count differences. Byes and
missing data are never treated as zero. The Last 3 column averages verified
appearances only when their official MFL score reports are already cached;
it preserves genuine zero and negative scores. Exact name, NFL team, and position matching
rejects ambiguous identities; traded players may have partial history. Each source
is bounded to 32 MiB/100,000 rows, with connect/read timeouts and a 20-second stream
budget. Successful season feeds are process-cached for six hours; failures cool
down for 30 minutes. The feeds never receive MFL cookies. MFL lineup validation,
locks, review, and confirmation remain authoritative.

The multi-week roster planner reads the current MFL roster and lineup rules, then
uses one cached nflverse schedule download to show upcoming byes, likely open
starter slots, Weeks 15–17 opponents, available-player upgrades, and depth-chart
RB handcuffs. Missing or partial schedules never create a fake bye. Future-week
point projections are not fabricated; the displayed projection remains the current
MFL league-scored value and every suggestion is advisory.

League HQ's playoff race uses the owner-confirmed 2026 ADFL/TMFL format:
three division winners and five wild cards, with winning percentage and
total-points tiebreakers. If cached MFL settings are absent or differ, the owner's
approved record/points assumptions are labeled and used. The high-points exception
is interpreted as the overall regular-season scoring leader replacing the last
wildcard if otherwise outside the field; division winners remain protected.
Standings show z (division clinched), x (berth clinched), e (eliminated), and p
(points route only). Under the owner's analysis cutoff, only the current top
three cumulative season Points For ranks retain the scoring route, including
ties at third. A record-out team outside that group is eliminated under the
current snapshot; labels update when the standings change. Tied final scoring
leaders remain unresolved.
Playoff chances use 2,000 deterministic simulations combining league power-rating
game odds with resampled completed league score pairs. Unsupported historical
outcomes are excluded and weights renormalized. At least three scores
per team and consistent completed-game/Points For totals are required. This is
an uncalibrated historical-score estimate, with no future lineup/injury model.
Unresolved qualification ties produce percentage ranges; insufficient data leaves
the estimate unavailable. Exact clinches show 100% and cutoff eliminations 0%.
The engine reconciles official records against the completed
schedule before declaring a clinch or elimination. With eight or fewer regular
season games remaining it checks every win/loss/tie combination and displays
sufficient clinching paths; earlier it uses conservative record bounds.
Future points ties can go either way until the regular season ends. Missing
qualification formats, mismatched reports, byes, and doubleheaders show an unavailable state
instead of guessed clinches. Calculations reuse cached league reports, make no
additional provider requests, and require no migration. Other leagues and seasons
need their qualification format confirmed before scenarios are enabled.

The Players page also builds a conditional waiver queue from positive projected
roster upgrades. It orders up to six claims, excludes locked drop players, compares
recent same-position winning bids, and caps the combined suggested FAAB at the
franchise's displayed remaining balance. Each row only fills the existing add/drop
builder: the user still chooses the league's current waiver mode and reviews and
confirms every MFL request separately. Existing claims are never silently replaced.

Depth-chart data is provided by
[nflverse](https://github.com/nflverse/nflverse-data) and is subject to its source
attribution and licensing terms. Forecast data is provided by
[Open-Meteo](https://open-meteo.com/). Both are clearly separated from authoritative
MFL scoring and roster state in the interface.

Generate the secret once with:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Put that output only in Railway Variables and keep it stable across deployments.
Keep one replica, generate a domain under Networking, and set the health check to
`/health`. Railway's generated domain is allowed automatically; for a custom domain,
set `WP_ALLOWED_HOSTS` to that hostname (comma-separate multiple hostnames). Never
commit `.env`, the key, or MFL login details.

## Behavior and safety

- The last selected league is remembered locally and, when Supabase is configured,
  as a non-secret account preference. Themes can be shared across all leagues or
  saved per league and restored on other devices for the same MFL login.
- Active sessions last eight hours; an opted-in encrypted session can restore a
  fresh active session after restart for up to 30 days.
- Remembered sessions never contain the MFL password, API key, CSRF token, caches,
  pending lineup/add-drop/trade actions, or side bets.
- Web API-key login is disabled because MFL requires the key in GET URLs; password
  login exchanges the password for an MFL session cookie and discards the password.
- Lineup and transaction changes always have a review step before submission.
- Ownership, free-agent availability, administrative locks, and kickoff locks are
  checked again before player-move submissions.
- With migration 6 installed, the player market first renders its private saved
  player pool without waiting on MFL. The saved rows are browse-only until a
  fast same-page request verifies ownership, availability, and locks. Eligible
  moves are enabled at that point; projections, source-specific ranking columns,
  season totals, matchup context, waiver optimization, and defense streaming load
  afterward without blocking the verified player pool. Without a usable snapshot,
  the page falls back to a live MFL pool read. Drop controls remain disabled until
  the background lock check completes.
- Live scoring automatically polls only while an NFL game is in progress.
- Current-week scores refresh every 30 seconds only while an NFL game clock is
  active. Between games, the last score is retained until the next kickoff; after
  the final game, it is retained until the next daily refresh. Historical weeks
  are treated as final and cached for 30 days.
- MFL scores remain authoritative when detailed stat feeds differ.
- ESPN weekly consensus ranks and StatHead ML projections are separately labeled
  references; neither silently replaces or changes MFL's league-scored projection.
- Opponent strength comes from MFL's league-scored points-allowed report. A player's
  recent median uses at most the five latest completed weeks, cached for seven days.
- Incomplete rosters keep visible open rows for every unfilled legal starter slot.
- MFL display reads are shared within a signed-in session, temporarily fall back to
  recent data during provider trouble, and stop retrying during an MFL 429 cooldown.
- Standings and completed fantasy-schedule results refresh on the first view after
  midnight Eastern, then use an account-scoped in-process cache for the day. Set
  `WP_TIME_ZONE` to another IANA time-zone name only if midnight should mean a
  different league time zone. Home loads its two visible cards first and defers
  lower widgets until they approach the viewport.
- League scoring rules are refreshed at most once every seven days because they are
  season configuration, while live scores use a separate short-lived snapshot.
- The playoff bracket is projected locally: three division leaders receive seeds
  1–3, then the best remaining records fill seeds 4–8.
- Side bets are notes only: they have no payment handling and clear with the session.
- Detailed diagnostic records rotate under `logs/errors.log` and are also sent
  to standard output for Railway Deploy Logs. They include the complete
  exception chain, stack frames, HTTP status, canonical client IP, safe endpoint
  details, and rate-limit headers. On Railway, only Railway's `X-Real-IP` header
  is trusted; local/direct requests use the connection address. Credentials,
  cookies, authorization values, and request bodies are redacted or excluded.
- Every non-static request also writes a structured `access_request` record to
  stdout so Railway Deploy Logs show the client IP, safe route template, method,
  status, and error reference. Access records never appear in the website and do
  not contain raw URLs, query values, cookies, or request bodies.

## Tests

Install the development extras and run the website test suite:

```powershell
python -m pip install -e ".[dev]"
python -m pytest
```
