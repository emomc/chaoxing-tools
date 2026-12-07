# Server Web Console

This directory contains the independent server website source. It no longer
shares edited files with the desktop or mobile application.

Build for the production Linux server:

```powershell
$env:GOOS = "linux"
$env:GOARCH = "amd64"
$env:CGO_ENABLED = "0"
go build -trimpath -o ..\.remote-deploy\xingguang-linux-vision-review ./cmd/xingguang
```

The service listens on loopback behind the existing authenticated reverse proxy.
Do not enable automatic browser opening in production.

For a single-user local console, pass `--no-login` to open the website directly.
This mode does not require `XINGGUANG_OWNER_PASSWORD`; website user management,
password and logout controls are hidden. Existing login data remains available
when starting again without this flag. Loopback binding, Host/Origin validation,
and the separate backend API token remain enforced.

## Mobile layout

`internal/server/static/mobile.css` is the phone/tablet layer; it loads after every other
stylesheet and touches nothing at >=901px. Two breakpoints:

- **<=900px (touch)** — a 12px floor for every secondary label (desktop deliberately runs
  9–11px for density), 13px body rows, >=42px controls, `--muted` darkened to `#55655c` so
  muted text clears WCAG AA on white and on the tinted state chips.
- **<=640px (phone)** — bottom quick nav (`#mobile-nav`: 总览 / 任务 / 账号 / 节奏 / 更多),
  account actions moved out of the crowded top bar into the drawer (`#sidebar-change-password`,
  `#sidebar-logout`), sticky task filter bar, two-column job action rows, 44px targets,
  16px inputs (no iOS zoom), and every `<dialog class="bank-dialog">` becomes a bottom sheet.
- **641–900px (tablet)** — two cards per row, 42px controls, same type floor.

Tablet/phone checks (both need `PLAYWRIGHT_MODULE`/`PLAYWRIGHT_CHROMIUM_EXECUTABLE`):

```powershell
node scripts/mobile-audit.mjs ..\.remote-deploy\mobile-audit   # layout metrics, fails on regression
node scripts/mobile-smoke.mjs ..\.remote-deploy\mobile-smoke   # nav, drawer, sheets, sticky filters
```

`mobile-audit.mjs` walks all 13 views at 320/360/390/414/768/900/1024/1440 and fails when a
touch width has horizontal overflow, elements outside the viewport, controls under 40px, text
under 11px, or contrast below WCAG AA. It writes `report.json`, `offenders.json` (grouped by
selector) and one screenshot per width. Fixtures for both scripts share
`scripts/mobile-fixtures.mjs`, which serves the real static files with a stubbed `/api`.

## Users and access control

The console requires an application login. The public gateway must not add a
shared HTTP Basic password; authentication is handled by the console session
cookie.

Set a private owner credential file before the first start:

```text
XINGGUANG_OWNER_USERNAME=emo
XINGGUANG_OWNER_PASSWORD=<private initial owner password>
```

The owner password is only used to seed the first account. Passwords are stored
as salted PBKDF2-SHA256 hashes; sessions store only token hashes.

- The owner creates all regular users and assigns backend learning accounts.
- Regular users see only their assigned accounts and jobs.
- AI windows, question bank, notes, resources, storage, and backend settings are
  owner-only.
- Course credits are deducted when a user creates a task and are not refunded
  after cancellation or deletion.
- A monthly plan grants unlimited tasks until expiry, with a per-task course
  limit; it takes precedence over credits while active.

## AI Browser Windows

The main console's AI Windows view reads the existing DeepSeek and Doubao worker
tabs independently. It is a read-only display; pausing a frame does not pause an
AI worker or a learning job.

Configure `XINGGUANG_AI_WINDOWS_URL` with the AI service's numeric loopback HTTP
address, and `XINGGUANG_AI_WINDOWS_TOKEN_FILE` with a private token file readable
only by the console service user. Equivalent command-line flags are
`-ai-windows-url` and `-ai-windows-token-file`. A systemd drop-in example is in
`scripts/ai-windows.service.conf`.

The proxy exposes only fixed display endpoints through the existing main-site
authentication. Do not publish the AI administration port or embed its token in
the page. Both the AI service and this console must include the display changes.

## AI Provider Settings and Conversation Log

The 连接设置 view includes an owner-only **AI 答题通道** panel that routes text and
image questions separately, and an **API 上游配置** panel that writes the
backend's answer-provider settings through the console.

### Text and image routing

Two independent channels, so text can go to the API while image questions go to the
local 网页 AI / 豆包 bridge (or the other way round):

| Row | Setting | Values |
| --- | --- | --- |
| 文本题 | `ai_channel` | `api` / `web` |
| 图片题 | `ai_vision_channel` | `api` / `web` / empty = 跟随文本 |
| 图片题自动处理 | `ai_vision_enabled` | `0` / `1` — off keeps image questions out of the AI entirely |

- `PUT /v1/ai/channel` with `{"channel": "web"|"api"|"auto", "kind": "text"|"vision"}`
  (`kind` defaults to `text`, `auto` only for `vision` and means 跟随文本).
- `PUT /v1/ai/vision` with `{"enabled": true|false}` toggles the global image-question
  switch; it ORs into every job's `experimental_vision`, including jobs created earlier.
- `GET /v1/ai/channel` and `/v1/health` report `vision_channel`,
  `vision_channel_explicit`, `vision_enabled`, `vision_fallback`, `vision_chain`.
- The broker keeps one client per channel *and route*, so a text request and an image
  request never close each other's connection. Image questions are answered by the
  bridge's image-capable worker (豆包 / `seed`), which `GET /v1/models` advertises with
  `image_policy`; if no such worker is online the answer fails as
  `AI_VISION_UNAVAILABLE` instead of silently falling back to a text model.

### A second API for image questions

The image route can use its own upstream, so text and images can be two different
services (different model, endpoint, protocol or key):

| Setting prefix | Purpose |
| --- | --- |
| `ai_api_*` | text route (the original 上游配置) |
| `ai_vision_api_*` | image route; every field left empty is inherited from `ai_api_*` |
| `ai_vision_fallback` | `1` (default) retries image questions on the other channel |
| `ai_vision_direct` | `1` (default) answers image questions on the API channel in one vision request |

- `GET/PUT /v1/ai/vision-provider` mirrors `/v1/ai/provider` (`status()` adds
  `inherited`), and `PUT` accepts `{"model": "…"}` alone because the endpoint and key
  are inherited. `{"clear_key": true}` drops the image-only key again.
- `GET /v1/ai/models?route=vision` lists the same upstream catalogue but every row now
  carries an `image` flag derived from `architecture.input_modalities` (OpenRouter
  publishes modalities instead of an `image_policy`), so the console can offer only
  models that really accept images.
- `POST /v1/ai/vision-bench` with `{"limit": 6, "mode": "direct"|"pipeline"}` replays
  the image questions that already have an accepted answer through the image route and
  returns `accuracy`, `graded`/`correct` and one verdict per question. `direct` sends a
  single vision request (`WebAIClient.complete_direct` + `vision_pipeline.direct_prompt`);
  `pipeline` runs the usual recognise → solve → cross-check stages.
- The broker tries `vision_chain` in order: the configured channel first, then the other
  one. A failed attempt logs `AI attempt failed, trying the next channel` and the answer
  records the attempt order in `diagnostics.channel_chain`; turning the switch off makes
  the first failure final.
- `PUT /v1/ai/vision-direct` with `{"enabled": true|false}` switches between the single
  request (`complete_direct`, stage `direct`) and the three-stage pipeline for the API
  channel. On the six accepted image questions of the production bank the single request
  scored 6/6 while the pipeline scored 5/5 plus one `AI_VISION_DISAGREEMENT`, and it was
  about three times faster (1.5–54 秒 vs 8.7–108 秒), so one-shot is the default; its
  answers are stored as `format_checked`, which the 图片题核对 view labels
  「仅格式检查 · 待核对」.

The **API 上游配置** panel writes the rest of the answer-provider settings:

- upstream protocol: `Chat Completions` (`POST /v1/chat/completions`) or
  `Responses API` (`POST /v1/responses`);
- endpoint (a base URL such as `https://host/v1`, `https://openrouter.ai/api/v1`
  or `https://ark.cn-beijing.volces.com/api/v3`; `/v1` is appended when the URL has
  no path, and a URL that already points at an operation such as
  `/chat/completions` is rejected), text model, optional vision model and fallback
  lists, per-request timeout;
- API key, which is sent once, stored encrypted by the backend, and never
  returned to the browser (the panel only shows whether a key exists, and offers
  a clear action);
- optional 代理地址 such as `http://127.0.0.1:7890`: only the API answer channel
  uses it (`requests` session proxies), so course, download and console traffic
  keep going out directly; leave it empty to connect directly;
- 拉取模型列表 reads `GET /v1/models` from the configured upstream and fills the
  model inputs, and 单题测试 sends one question through the current settings.

When an upstream is unreachable from the server (for example OpenRouter), run a
local Clash core and point the panel at it:

```bash
# /opt/mihomo/config.yaml holds the node list (640 root:mihomo); only AI domains
# match the proxy group, everything else stays MATCH,DIRECT.
systemctl status mihomo-ai.service          # mixed-port 127.0.0.1:7890
curl -x http://127.0.0.1:7890 -o /dev/null -w '%{http_code}\n' https://openrouter.ai/api/v1/models
```

The 工作台 → **AI 对话** view streams the backend's recent upstream exchanges
(time, channel, protocol, model, text/vision, stage, duration, status, prompt and
raw reply) and polls for new rows. It stores no image bytes.

Console proxy routes, all owner-only and all forwarded to the backend `/v1` API:

| Console route | Backend route |
| --- | --- |
| `GET/PUT /api/backend/ai/provider` | `GET/PUT /v1/ai/provider` |
| `GET /api/backend/ai/models?route=text\|vision` | `GET /v1/ai/models` |
| `POST /api/backend/ai/test` | `POST /v1/ai/test` |
| `GET /api/backend/ai/conversations?after=&limit=&job_id=` | `GET /v1/ai/conversations` |

These calls use a longer backend deadline than ordinary console requests because
provider probes and model listing can exceed the 15-second default. Query strings
are validated against a fixed allow-list before they are forwarded. A provider
test can take up to the configured upstream timeout; keep the reverse proxy
read timeout above it.

## Chapter-level selection

The task dialog lists the account's courses; **任务点** on a course row opens its
chapters, and each chapter has its own checkbox. Ticking a chapter means "this job
only studies these chapters" — the course checkbox is filled in automatically, and
the course meta line shows `只学 N 章`.

- Nothing ticked → the job studies the whole course, exactly as before.
- `全选未完成章节` ticks every unlocked chapter that still has tasks;
  `清空章节` drops the selection back to "whole course".
- Locked chapters and chapters with no task points cannot be ticked.
- A course the platform already reports as 已完成 can still be studied chapter by
  chapter: selecting a chapter makes it selectable even when `仅未完成` hides it.

The console sends `point_ids: {"<course_id>": ["<chapter_id>", ...]}` alongside
`course_ids`; courses without an entry keep the whole-course behaviour. The backend
validates the map (course must be in `course_ids`, numeric chapter IDs, no
duplicates, ≤2000 per course) and stores it as `spec.point_ids`. The worker passes
the list to `main.process_course`, which:

- filters the chapter queue to the named chapters, and fails the course if one of
  them no longer exists on the platform (rather than silently doing nothing);
- forces `recheck_completed` for those chapters, so a chapter the platform already
  marks finished is still re-checked instead of being skipped;
- reports `course_unconfirmed` when only the selected chapters are done, so a
  partial run never records the whole course in `course_completions`.

## Human-like pacing

The task dialog has a **拟人节奏** checkbox (checked by default) next to
自动提交测验 and 实验识图. It sends `human_pacing` with the job request, and the
backend turns it into `spec.human_pacing`, which the course worker reads to pace a
run like a person: random 1–15 s after each video before answering, random gaps
between questions, chapters and courses, a shuffled course order inside groups,
and lunch/dinner/night pauses. Unticking it runs the batch at full speed.

While a pause is in progress the job event stream carries `phase=pacing` records
("午饭时间，模拟休息，约 50 分钟"), so the task detail shows why a job is idle.
On the long breaks (group gaps, lunch, dinner, night) the worker also logs out of
Chaoxing and signs back in afterwards, so the account really looks offline instead
of sitting on a live session. Intervals, rest windows, logout thresholds and
`CHAOXING_PACING*` overrides are documented in
`chaoxing-3.1.4/deploy/service/README_CN.md`.

### 拟人节奏 page

工作台 → **拟人节奏** (`#pacing-tab`) renders the schedule the backend is running:

- a hero card with the pacing time zone clock, whether a rest window is open right
  now and when the next one starts;
- a 24-hour band chart (lunch / dinner / night, with the current minute marked and
  the night window split across midnight) plus one card per window with its odds
  and cap;
- 正在休息的任务: every running job that is currently paused, with its account,
  course, reason and a live countdown to the resume time;
- 随机间隔: the configured range for each pacing key, the group size, the
  micro-break chance and whether long breaks log out.

Data comes from `GET /api/backend/pacing` (console) → `GET /v1/pacing` (backend),
which returns `{"pacing": snapshot, "resting": [...]}`. The snapshot is read-only:
it applies the same environment overrides as the workers without replacing the
console process's pacer, and `resting` is derived from job progress, so the page
needs only this one endpoint.

Rest windows can be switched off without touching code: `CHAOXING_PACING_WINDOWS=lunch,dinner`
keeps only the listed windows (write `none` for all), and `CHAOXING_PACING_WINDOW_NIGHT=0`
turns off just the night rest (23:30–07:00). A disabled window still appears on the
page with `0%` odds, so "夜间休息已关" is visible rather than silently missing. Both
only affect the rest windows — the short random gaps stay. Changes need
`systemctl restart chaoxing-backend.service` because each worker reads them at start.

### 视频进度看护

平台在**服务端**把两次进度上报的 `playingTime` 增量除以两次请求的真实时间得到实际
倍速，再结合 `isdrag`、片尾确认等信号判断播放是否异常；判定的结果是**服务端清空或
回退观看进度**，客户端拿不到任何"你被标记了"的通知。所以这里能做的只有两件保守的事：
不做异常动作、发现回退立刻以平台为准。拟人节奏页底部新增 **视频进度看护** 卡片：

| 设置 | 默认 | 作用 |
| --- | --- | --- |
| 倍速上限 `video_max_speed` | 1.5 | 播放循环里的硬上限，控制台填 8 也只按 1.5 播；社区实测 >2 倍速最容易被清空。当前 worker 一律按 1 倍速跑，所以这条是**兜底**：任何来源的更大值（配置、命令行、后续改动）都会被夹到上限以内 |
| 夜间静默 `video_quiet_hours` | 开 | 00:00–06:00 不新开视频（正在播的照常播完），等待期间上报 `phase=video` + `video_state=waiting` |
| 回退后自动暂停 `video_rollback_pause` | 关 | 检测到平台进度回退时暂停 15–30 分钟再继续；关闭时只提醒并把这一轮降到 1 倍速 |
| 回读间隔 `video_rollback_recheck` | 8 | 每 N 次上报回读一次平台进度（`knowledge/cards` 里的 `playTime`），1–50 |

检测流程：播放循环记下本地已上报的最高位置，每 N 次上报回读平台记录并比较；平台值比
本地水位低超过 8 秒即判定回退，发一条 `video_rollback` 事件
（`rollback_from` / `rollback_to` / `rollback_dropped` / `rollback_count` /
`rollback_action`），随后**把播放位置对齐到平台值**继续播，避免一直按"超前"的位置
上报。同一视频连续回退超过 3 次就停止这个任务点并交回人工，不会无限重试。任务卡片在
回退后左侧变红并显示 `平台已回退 N 次`，详情里同时能看到回退前后的秒数。

设置走 `GET/PUT /api/backend/video/guard`（console）→ `GET/PUT /v1/video/guard`
（backend），读接口额外返回最近 7 天的回退记录；写入时后端会校验范围并立即影响下一次
启动的 worker。

同一账号的并发也被结构性限制住了：存储层只允许一个账号同时有一个活动任务
（`Another job is already active for this account`），因此同账号同课程不会出现两个
worker 同时上报；进程内再有一把 `(课程)` 级上报闸门（最小间隔 1 秒）防止同一 worker
在异常分支里连发。

诚实说明：这些措施只是降低被判定异常的概率，进度回退是服务端行为，没有任何客户端手段
能保证它不发生；所以看护默认"提醒 + 降速"而不是替你掩盖问题。

### 拟人等待 task category

The task view filters (`#job-filters`) are 全部 / 执行中 / **拟人等待** / 待处理 / 已结束.
A job is listed under 拟人等待 when it is still `running` but its progress phase is
`pacing` — i.e. the worker is sleeping through a random gap, a rest window or a
login cycle. 执行中 keeps only jobs doing real work, so the two lists never overlap,
全部 still shows everything, and the overview summary reads
`N 个运行或排队（K 个拟人等待） · M 个待处理`. The task card shows the wait reason
next to 当前阶段 (`拟人节奏等待中 · 午饭时间，模拟休息，约 50 分钟`), and an empty
category explains itself instead of looking broken.

## Verification

Offline checks for this console (no production access needed):

```powershell
cd server-web
$env:GOOS='windows'; $env:GOARCH='amd64'; $env:CGO_ENABLED='1'; go test ./...
node --test scripts/backend-ui.test.mjs scripts/insights-ui.test.mjs scripts/ai-provider-ui.test.mjs scripts/pacing-ui.test.mjs scripts/guard-ui.test.mjs
node scripts/ai-provider-browser-smoke.mjs ..\.remote-deploy\ai-provider-ui-check
node scripts/pacing-browser-smoke.mjs ..\.remote-deploy\pacing-ui-check
node scripts/guard-shot.mjs ..\.remote-deploy\guard-ui-check
node scripts/tasks-pacing-filter-smoke.mjs ..\.remote-deploy\tasks-pacing-filter-check
```

The browser smoke serves `internal/server/static/` with a stub `/api` layer, so it
exercises the provider panel and conversation list without touching a real backend.
Set `PLAYWRIGHT_MODULE`/`PLAYWRIGHT_CHROMIUM_EXECUTABLE` when `playwright-core` and
Edge/Chromium are not resolvable from the project tree. Build a deployable binary
with `GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -o <path> .\cmd\xingguang`.
