# github-daily-agent

A nightly agent that turns a GitHub repo's activity into a Todoist to-do list.
Every night a GitHub Actions job reads the day's commits and issues from one
or more repos, and an LLM turns them into short task titles and a daily
recap. The LLM is Gemini by default; Ollama (running *inside* the Actions
runner) is an optional fallback. The agent then syncs the results into
Todoist: one task per open issue, a "Done on <date>" summary per repo, and
closed issues checked off. It runs for $0 on the free tiers, needs no server
or database, and running it twice changes nothing.

## Architecture

```mermaid
flowchart LR
    GH[("GitHub REST API<br/>commits · issues<br/>one or more repos")]
    TD[("Todoist API v1")]

    subgraph runner["GitHub Actions runner · nightly 20:17 UTC"]
        direction LR
        GC["github_client<br/>fetch + cap, per repo"]
        AI["ai.py<br/>validate + reconcile"]
        OL["LLM provider<br/>Gemini (default) or Ollama<br/>JSON-schema output"]
        TC["todoist_client<br/>build_plan → execute"]
        GC -->|activity| AI
        AI <-->|prompt / JSON| OL
        AI -->|summary| TC
    end

    GH --> GC
    TD -->|open + completed tasks| TC
    TC -->|create · update · close| TD
```

`main.py` only wires these together. `--dry-run` stops after printing the
plan.

## How sync works

Every task the agent creates carries a marker in its description, e.g.
`[gh-agent:owner/repo#12]` for issue #12 or
`[gh-agent:owner/repo:summary:2026-09-27]` for a day's recap. The markers
are the only state; there is no database. Each run:

1. **New open issue** → creates a task, due tomorrow.
2. **Issue still open, task still open** → leaves it alone. If the task is
   overdue, moves it to tomorrow so it stays on your list.
3. **Issue closed** → completes its task.
4. **You completed the task, but the issue is still open** → respects that
   and does *not* recreate it.
5. **Something got done today** → creates one "Done on <date>" task
   listing it, due tomorrow morning. Once per day.

Deciding what to do is a pure function (`build_plan`) over GitHub activity
and current Todoist state; a separate executor applies the plan. That makes
the rules unit-testable, makes `--dry-run` trivial, and guarantees a second
run plans **0 actions**.

The LLM only writes text (task titles, recap lines). It never produces
markers or IDs, and its output is schema-validated: unknown issue numbers
are dropped, skipped issues fall back to their GitHub title, and invalid
output is retried once and then fails the run, so nothing is written.

## Key decisions

Full reasoning is in [docs/DECISIONS.md](docs/DECISIONS.md); verified API
behavior is in [docs/API_NOTES.md](docs/API_NOTES.md).

- **Gemini by default, Ollama as an option.** Gemini's free tier costs $0
  and a run takes seconds. The trade-off: with Gemini, commit messages
  (first line), issue titles and issue bodies (truncated to
  `issue_body_chars`) are sent to Google's API, and on the free tier Google
  may use prompts to improve its products. For sensitive repos set
  `ai_provider` to `ollama`, which runs on the Actions runner and sends
  nothing to a third-party LLM vendor. Both sit behind a small provider
  interface (`providers/base.py`). See
  [docs/DECISIONS.md](docs/DECISIONS.md).
- **Thinking off + JSON-schema output (Ollama).** `think: false` made
  Ollama inference about 10× faster; the `format` schema made output shape
  reliable. Gemini uses minimal thinking and a response schema.
- **Markers instead of a database.** Todoist itself is the state.
- **Plan, then execute.** Pure planning plus a thin executor; dry-run for free.
- **Keepalive workflow.** GitHub disables schedules in public repos after
  60 days without activity; a monthly job re-enables them.

## Setup

1. **Fork** this repo, then enable workflows in your fork's **Actions** tab
   (forks start with them disabled).
2. **Edit `config.json`**. At minimum, set `repos`:

   | Field | Default | Meaning |
   |---|---|---|
   | `repos` | — | List of `owner/name` repos to watch, e.g. `["me/api", "me/web"]`. Duplicates are dropped; an empty list is an error |
   | `max_repos` | `10` | Cap on `repos`; a longer list is an error |
   | `timezone` | — | IANA zone used for "today" / "tomorrow", e.g. `Asia/Tehran` |
   | `ai_provider` | — | `gemini` (what this repo's `config.json` uses) or `ollama`; required |
   | `ai_model` | — | Gemini model ID (e.g. `gemini-3.5-flash-lite`) or Ollama tag (e.g. `qwen3.5:9b`) |
   | `output_language` | `en` | `en` or `fa` for task titles and recap |
   | `task_sink` | — | `todoist` (only sink so far) |
   | `todoist_project` | — | Project name; created on first write if missing |
   | `lookback_hours` | `24` | Window for commits and recently closed issues |
   | `max_commits` | `50` | Cap, to keep the prompt small |
   | `max_issues` | `30` | Cap on open and on recently closed issues |
   | `issue_body_chars` | `300` | Issue bodies are truncated to this |

   Example:

   ```json
   {
     "repos": ["arashzree/github-daily-agent", "owner/example-repo"],
     "todoist_project": "Daily Agent"
   }
   ```

   Repos are processed one after another into the same Todoist project; new
   task titles are prefixed `[repo-name]`. If one repo fails (404, no PAT
   access, bad AI output) the others still run and the run exits non-zero.
   Removing a repo from the list leaves its existing tasks alone.

3. **Create a fine-grained GitHub PAT**
   (Settings → Developer settings → Fine-grained tokens):
   - Repository access: **Only select repositories** → every repo in `repos`
   - Repository permissions: **Contents: Read-only**, **Issues: Read-only**
     (Metadata: Read-only is added automatically)

   A PAT is used instead of `GITHUB_TOKEN` so the target can be any repo,
   including a private one. Note its expiry date.
4. **Get your Todoist API token**: Todoist → Settings → Integrations →
   Developer.
5. **Add both as repo secrets**:

   ```bash
   gh secret set GH_PAT
   gh secret set TODOIST_API_TOKEN
   gh secret set GEMINI_API_KEY   # only needed when ai_provider is gemini
   ```

6. **Try it**: Actions → **agent** → Run workflow. `dry_run` is checked by
   default, so it only prints the plan. Uncheck it for a real run. The
   nightly scheduled run always writes to Todoist.

If a run fails, you get a Todoist task "Daily agent failed — <run url>"
due today.

## Local development

Requires Python 3.12+. [Ollama](https://ollama.com) is only needed when
`ai_provider` is `ollama`; the default Gemini provider needs `GEMINI_API_KEY`.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt -e .
cp .env.example .env          # fill in GH_PAT, TODOIST_API_TOKEN and GEMINI_API_KEY

python -m agent.github_client  # what the agent sees from GitHub
ollama pull qwen3.5:9b         # only if ai_provider is ollama; keep `ollama serve` running
python -m agent.main --dry-run # full pipeline, prints the plan only

pytest -q                      # unit tests, no network
ruff check .
```

## What is logged

Workflow logs of a public repo are public, and the agent may read private
repos. So when `GITHUB_ACTIONS=true` the log contains only `owner/repo`,
issue numbers, counts and action types (`create`, `close`, `roll`) and
never issue titles or bodies, commit messages, task titles or summary
text. Errors show the exception type only, since API error bodies can echo
content. Local runs print the full plan. See `src/agent/redaction.py`.

## Limitations

- **Run time depends on the provider.** Gemini: about 17 s for the whole
  job (measured). Ollama: about 3 minutes, mostly model download and CPU
  inference; quality is capped by what fits a free 16 GB runner.
- **Wording varies between runs**, even at temperature 0. Harmless:
  dedupe keys on markers, not titles. Titles are set once, at creation.
- **Caps.** Busy repos are truncated to the newest 50 commits and 30
  issues so the prompt fits the model's context.
- **Memory of completed tasks is ~3 months** (Todoist API limit). A task
  you *delete*, rather than complete, is recreated on the next run.
- **One sink.** Only Todoist is supported. GitHub may also start scheduled
  runs late at busy times.

## Roadmap

- [x] Multiple repos per run
- [x] Optional hosted LLM provider (Gemini)
- [ ] Notion as a second task sink (via `providers/`)
- [ ] End-to-end test ([#5](https://github.com/arashzree/github-daily-agent/issues/5))
- [ ] Repo management via PR ([#12](https://github.com/arashzree/github-daily-agent/issues/12))
- [ ] Prompt-injection tests and threat model ([#13](https://github.com/arashzree/github-daily-agent/issues/13))
- [ ] Eval harness, Gemini vs Ollama ([#14](https://github.com/arashzree/github-daily-agent/issues/14))

Task status lives in [docs/PLAN.md](docs/PLAN.md).
