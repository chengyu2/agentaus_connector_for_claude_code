# Doc Hub: the big picture without the context cost

In multi-agent work every agent starts blind. The main loop, each `Agent` helper and each
ultracode graph agent reads the same files again to learn how the codebase fits together. A
helper's report is gone from the main loop once it compacts, and a later helper cannot see
what an earlier one found. Reading more is not the fix, because every file read stays in the
reader's context.

Agentaus Doc Hub is a managed retrieval store on the same server as the model. The bridge
keeps three kinds of dataset there and offers one tool that searches them. The code is
`agentaus_bridge/doc_hub.py`.

## What is indexed

| Dataset | What goes in | When |
| --- | --- | --- |
| `bridge-code-<repo>-<hash>` | Every file `git ls-files` names, as `.txt`: a first line naming its repo-relative path, then each line as `N\| text` | At install, for the projects chosen (see "Front-loaded at install"); else the first Agentaus request that names the working directory. Then at most every `AGENTAUS_DOC_HUB_RESYNC_MINUTES` |
| `bridge-pages` | The `.md` page captures under `<AGENTAUS_DOC_HUB_DIR>/pages/` (another agent writes them) | Same schedule |
| `bridge-reports-<repo>-<hash>` | The `<result>` of each `<task-notification>` in a main loop's newest message, with the helper's description and session in its first lines | When it arrives, once per content hash |

The line numbers are why code is uploaded as text rather than as the file itself: retrieval
returns chunks, and a chunk without its path and line numbers cannot be cited or opened.

What is never uploaded: anything `tools._is_secret` refuses (`.env`, keys, `credentials.json`,
`.ssh/...`), binaries (`tools.looks_binary` and a list of binary suffixes), files over
`AGENTAUS_DOC_HUB_MAX_FILE_KB`, and anything outside the session's read roots
(`tools._allowed_root`, the same check every bridge read passes). A repository past 4,000
files is indexed up to that count.

A session inside a linked worktree, such as a helper's `.claude/worktrees/agent-...`, maps to
its main checkout's dataset and starts no sync. Otherwise each helper's worktree would upload
the whole repository again.

## Front-loaded at install

The first ingest is the slow part (20-40 minutes once); after it a search takes seconds. So the
installer starts it, instead of the first session:

- `scripts/install.sh` / `install.ps1` hand over to `agentaus-bridge setup`, whose last step
  ("Agentaus Doc Hub") runs `agentaus-bridge doc-hub prime DIR ...`. The default project is
  the folder the installer was started from, when it is a git repository; `--doc-hub DIRS`
  or `--doc-hub none` choose. With no project it still makes the pages dataset.
- `doc_hub.prime` finds or makes `bridge-pages` and, for each project, its code and reports
  datasets, records every id in `state.json`, and uploads the code (four uploads at a time).
  It does not wait for the ingest.
- When the bridge is running, `doc-hub prime` asks it (`POST /doc-hub/prime`, JSON only and
  refused with an `Origin` header), so one process owns the state, and the bridge follows the
  ingest at once. Otherwise it runs in a process of its own (`python -m agentaus_bridge
  --doc-hub-prime DIR ...`), and the bridge's `resume` follows the ingest when it starts: on
  its first request it watches every dataset the state shows unfinished.
- `agentaus-bridge doc-hub status` (or `GET /doc-hub/status`) lists every recorded dataset, its
  id, and how many files are ready, ingesting, or being replaced.

Run `agentaus-bridge doc-hub prime DIR` any time to front-load another project.

## Updated, never deleted and rebuilt

A dataset is made once. Every later run reuses its recorded id, and no code path deletes a
dataset. Each sync is an update:

- Only files whose SHA-256 changed are uploaded. Unchanged files cost nothing.
- Doc Hub cannot replace a file's content in place (`PATCH` accepts only `external_id`). So a
  changed file is uploaded as a new instance, and its old instance is recorded in `replaces`.
  The old one is deleted only once the new one has finished ingesting, or failed. The file
  stays searchable, in its old form, the whole time.
- A file that is gone is deleted at once.
- Each upload's `external_id` is `<path>#<12 hex of its hash>`. When the state is lost (a
  reinstall that removed `~/.agentaus-bridge`, or another machine with the same path), the
  dataset is found by name. Each instance whose path and hash still match a file is adopted,
  not uploaded again. Only what changed goes up, and only instances matching nothing are
  deleted.

## Sync by hash, never blocking a request

`doc_hub.observe` runs at the start of every Agentaus request. It only schedules background
tasks and returns at once. It never raises, and a Doc Hub outage only logs a warning. The
sync follows govbot's `doc_hub.rs`:

- Doc Hub has no replace. A changed file is uploaded again, and its old copy is deleted once
  the new one has ingested (see above). So only files whose SHA-256 changed cost anything.
- A delete that fails waits in `pending_delete` and is retried on the next sync.
- A dataset deleted on the server is found again by name, or made anew.
- An instance the state does not know about is adopted when its `external_id` matches a
  current file. Otherwise it is deleted: it is an upload whose state save was lost, or a file
  since changed.
- A file whose ingest failed is not uploaded again until its content changes.

The state is `<AGENTAUS_DOC_HUB_DIR>/state.json`: per dataset, its id, its server, each file's
`{hash, instance, status, replaces}`, `pending_delete`, a sync generation and the cached overview.
Doc Hub REST calls share four slots.

**Readiness comes from each instance's `status`, never from the stats.** Measured on
17 Dec 2026: uploads sat in `pending` for 12-14 minutes, until a batch picked them up, then
moved to `processing`. Three small probe files took 19, 35 and 36 minutes from upload to
`completed`. Meanwhile `GET /datasets/{id}/stats` and the dataset's `total_instances` stayed
at 0. So the bridge polls the instance list every two minutes until every upload has
finished or failed, or `AGENTAUS_DOC_HUB_INGEST_TIMEOUT_MINUTES` (default 120) has passed.
It always reads the statuses at least once, so after a restart a dataset uploaded hours ago is
seen to be ready.

## The tool: `agentaus_doc_hub`

The tool takes a `question` and a `scope` (`code`, `pages`, `reports` or `all`). It searches
only the datasets with at least one completed instance. When none is ready, it answers in one
line and points to `agentaus_search` and `Read`.

A search is one completion call that carries the `agentaus_dataset_search` tool and **no
other tool**. Measured in govbot (9 Dec 2026): next to a function tool, the server skips
retrieval. The system prompt is Markdown. It asks for a short answer with `path:line`
citations from the retrieved text only, and it says there is no API or token limit. The call
goes through `gate.hold` and the app client, so it queues behind the same adaptive upstream
limit as every other Agentaus call. Measured once the probe files had completed: a
search-only call answered correctly, with the exact selectors, in 6.4-9.9 s at ~13k prompt
tokens (govbot measured ~25k on larger datasets). The answer is
cut at 4,000 characters, behind a line that says what was searched and how much is still
ingesting.

The tool is offered to the main loop and to helpers with the other bridge tools. Graph agents
get no bridge tools, because one `agentaus_search` fans out into dozens of model calls. This
tool is the exception: it is one call. Think-only graph agents do not get it, since they must
answer in a single call. The parallel-helpers guidance tells the main loop that a helper's
brief can point the helper at this tool.

## The overview for graph agents

Once a code dataset has finished ingesting a sync generation and has completed instances,
one background call (at background priority) asks for an overview of at most 3,000
characters: architecture, main modules and conventions. The result is cached in the state for
that generation. `graph.prepare` adds the cached overview as `args.overview`. It never calls
Doc Hub, because `prepare` runs inside the request handler. `graphs/dynamic.js` puts the
overview in every role's prompt under `## Codebase overview (Doc Hub)`.

## The report check at the end of a compacted turn

`report_check.py` is the one stop check that asks Doc Hub. After Claude Code compacts a
conversation, the helpers' reports from before the compaction are gone from it. Before the
main loop ends a turn, it searches the reports dataset for open items about the latest
request. A judge then keeps the ones the reply neither handles nor mentions, and the turn
goes back once if any are left.

The other stop checks do not use Doc Hub, on purpose. They judge what the turn just did,
and the index lags that by up to an hour. Asked about fresh edits, it would call finished
work unfinished.

## Limits

- **It lags.** The first ingest of a codebase takes 20-40 minutes or more. Edits since the last
  re-sync (up to 30 minutes by default), and edits still ingesting, are not in the answers.
  The tool says so, and asks the agent to `Read` the cited lines before relying on them.
- **The main checkout only.** Helpers in linked worktrees search the main checkout's index, so
  they do not see their own branch's changes.
- **Failover.** When `AGENTAUS_FALLBACK_BASE_URL` is set and a session fails over, its search
  goes to a server that does not hold the datasets, and finds nothing.
- **Cost.** Each search costs ~13-25k prompt tokens. The Agentaus API has no usage limit, so this
  is a latency cost, not a budget cost.
- **Off by default in tests and scripts.** The server turns Doc Hub on at start-up
  (`doc_hub.arm`). Code that only imports the bridge never syncs and never reads the state.
  `AGENTAUS_DOC_HUB=false` turns everything off.
