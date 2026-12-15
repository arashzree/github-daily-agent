# Decisions

- **Python** — owner's main language.
- **Separate agent repo** — reusable, portfolio piece.
- ~~GitHub Models~~ — dropped: fully retired 2026-07-30 (see
  `docs/API_NOTES.md`).
- **Local LLM via Ollama inside GitHub Actions** (now the fallback, see the
  Gemini decision below) — originally hosted LLM providers
  (Gemini, Groq, NVIDIA) were blocked for the owner's account/region. The
  model runs on the CPU runner via Ollama's native API
  (`POST http://localhost:11434/api/chat`). No API key and no cost. Slower, and
  output quality is capped by what fits a 16 GB CPU runner. Side benefits:
  $0 per run, repo activity is never sent to a third-party LLM vendor (only
  the finished tasks go to Todoist), and `ai.py` only depends on the
  provider interface in `providers/base.py`, so a hosted provider can be
  swapped in via `ai_provider`.
- **Model: `qwen3.5:9b`** (Q4_K_M) with `"think": false` and a JSON-schema
  `format`. In T1 it returned the correct Persian JSON in ~20 s on CPU and
  loads faster than `gemma4:e4b` (5 s vs 14 s).
- **No `actions/cache` for models** — pull from the Ollama registry on
  every run. In T1 the 14 GB cache restore took 2 min 46 s and then timed
  out, while a direct pull took 24 s for Qwen. Caching adds time and a
  failure mode but no speedup.
- **Todoist** — free API, good mobile app.
- **Pluggable providers** — swap to Claude API / Motion / Notion later via
  config, without rewriting orchestration.
- **Dedupe via marker in task description** — avoids needing a database.
- **Target switched to `owner/example-repo`** (2026-09-27, from dogfooding its own repo) for the T7 3-night live test.
- **English output by default** (`output_language`: `en` | `fa`) — the
  first Persian runs read awkwardly (technical terms were translated, e.g.
  "client" became "customer"). The prompt now keeps technical terms as-is
  and asks for short imperative titles.
- **Summary task due tomorrow** — like issue tasks, so the day's recap is
  on the list in the morning. Its title keeps the activity date.
- **Nightly at 20:17 UTC (23:47 Tehran)** — Iran has no DST since 2022, so
  a fixed UTC cron is stable. Scheduled runs write; manual runs default to
  dry-run. A concurrency group prevents overlapping runs creating
  duplicates. Moved from 20:00 to 20:17 (#16): the 2026-12-14 20:00 run never
  fired, and GitHub documents that top-of-hour scheduled runs may be delayed
  or dropped under load.
- **Failure alert via Todoist** — a failed run files "Daily agent failed —
  <run url>" due today, so failures show up where the owner already looks. Uses
  plain `curl` so it works even if Python setup failed; step-level
  timeouts make hangs count as failures (a job timeout would cancel the
  job and skip the alert).
- **Keepalive workflow** — GitHub disables schedules in public repos after
  60 days without repo activity. The agent only reads, so a monthly job
  re-enables `agent.yml` (and itself) via the API.
- **Gemini is the default AI provider** (2026-12-02) — Gemini turned out to
  work from the owner's account, so it replaces Ollama as the default.
  Reason: faster and better summaries and no Ollama install/pull in CI
  (~17 s total job vs. ~3 min with Ollama). Plain REST via `requests`, no SDK. Key from
  `GEMINI_API_KEY` (repo secret). Trade-off: repo activity (commit
  messages, issue titles/bodies) is now sent to Google, and on the free tier
  Google may use it to improve its products. Ollama stays selectable.
- **Model: `gemini-3.5-flash-lite`** — free of charge, no shutdown announced.
  `gemini-3.8-flash` is also free but doubles its paid price on 2027-01-01
  and has no `minimal` thinking level; `gemini-2.5-flash` shut down
  2026-12-01. Revisit if a stable Flash-Lite is retired.
- **Switching providers** — set both `ai_provider` and `ai_model` in
  `config.json` (e.g. `ollama` + `qwen3.5:9b`). `agent.yml` reads
  `ai_provider` and skips the Ollama install/pull/log steps unless it is
  `ollama`. There is no automatic fallback at run time.
- **Multiple repos via `repos` list** (#7) — `target_repo` is replaced by
  `repos` (no alias). Entries must be `owner/name`; duplicates are dropped
  (order kept); an empty list, a bad entry, or more than `max_repos`
  (default 10) fails at load time rather than being truncated silently.
  Repos run sequentially into one Todoist project ("Daily Agent"): no
  parallelism, so rate limits and the free-tier AI quota stay predictable.
- **Failure isolation per repo** — each repo's fetch → AI → plan → execute
  is wrapped separately; a failure is logged with the repo name, the rest
  continue, and the run exits 1 at the end so the failure-alert step fires.
  The plan is built before any write, so a repo that fails earlier writes
  nothing. A Todoist error mid-`execute` can still leave that repo partly
  written; the next run completes it (dedupe by marker).
- **Task titles prefixed `[repo-name]`** (name only) for new tasks. Dedupe
  markers already contain `owner/repo`, so issue #N in two repos never
  collides; existing unprefixed tasks keep their titles and still dedupe.
- **Quiet repos** — no commits and no open issues means no AI call and no
  summary task. Recently closed issues are still synced (their tasks get
  closed) using an empty summary, since that needs no AI.
- **Removed repos** — tasks of a repo dropped from `repos` are left
  untouched (not closed or deleted).
- **Redacted logs in Actions** (#9) — this repo is public, so its workflow
  logs are too, while the agent reads private repos. With
  `GITHUB_ACTIONS=true` the plan prints only `owner/repo`, issue numbers,
  counts and action types (create / roll / close), and exceptions log their
  type only (API errors can echo issue text). Local runs keep the detailed
  plan. Redaction is by construction (`format_plan(redact=True)` and
  `CIFormatter`) rather than by scrubbing. Not done, by choice: git history
  is not rewritten and old runs are not deleted; the owner decides on those.
