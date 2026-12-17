"""Agentaus Doc Hub: the big picture of a codebase, of captured pages and of helpers' reports,
searchable without the text crowding anyone's context.

In multi-agent work every agent starts blind: the main loop, each `Agent` helper and each
ultracode graph agent reads the same files again to learn how the codebase fits together, and
a helper's report is gone once the main loop compacts. Agentaus Doc Hub is a managed retrieval
store on the same server, so the bridge keeps three kinds of dataset there and offers one tool,
`agentaus_doc_hub`, that searches them.

- **Code** (`bridge-code-<repo>-<hash>`): every file `git ls-files` names in the session's
  repository, as line-numbered text whose first line names its path, so an answer can cite
  `path:line`. Secrets (`tools._is_secret`), binaries, files over AGENTAUS_DOC_HUB_MAX_FILE_KB
  and anything outside the session's read roots are never uploaded.
- **Pages** (`bridge-pages`): the `.md` page captures another agent writes under
  `<AGENTAUS_DOC_HUB_DIR>/pages/`.
- **Reports** (`bridge-reports-<repo>-<hash>`): each `<task-notification>` result that reaches
  a main loop, with the helper's description and session in its first lines.

Everything here runs in the background. A request only schedules work (`observe`), and a Doc
Hub outage only logs a warning.

A dataset is made once and then only ever updated, never deleted and rebuilt:

- **Front-loaded.** The first ingest is the slow part, so the installer starts it (`prime`,
  `agentaus-bridge doc-hub prime`): it finds or makes the datasets, records their ids in
  `state.json` and uploads the code, and the server's polling (`resume`) picks the ingest up from
  there. Every later run reuses the recorded ids.
- **Updated by hash**, the way govbot's `doc_hub.rs` does it: only a new or changed file is
  uploaded. Doc Hub cannot replace a file's content in place (PATCH takes only `external_id`),
  so a changed file is uploaded as a new instance and its old instance is deleted only once the
  new one has finished ingesting: the file stays searchable, in its old form, the whole time.
  A file that is gone is deleted at once. A delete that fails waits in `pending_delete`.
- **Found again, not rebuilt.** Each upload's `external_id` is `<path>#<12 hex of its hash>`,
  so when the state is lost (a reinstall, another machine) the dataset is found by name and
  each instance whose path and hash still match is adopted rather than uploaded again.

Measured (17 Dec 2026): small files took 19-36 minutes from upload to `completed`
(about 13 in `pending` before a batch picked them up, then `processing`), and the dataset's
`stats`/`total_instances` stayed 0 throughout, so readiness is read from each instance's own
`status`, never from the stats.

Retrieval is a model call: `POST /chat/completions` with the `agentaus_dataset_search` tool and
no other tool (next to a function tool the server skips retrieval - measured in govbot). It goes
through the bridge's gate and the app client, so it queues with every other Agentaus call.
Measured: 6.4-9.9 s and ~13k prompt tokens a search on a small dataset (~25k in govbot's).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import subprocess
import time

import httpx

from .config import settings

log = logging.getLogger("agentaus-bridge")

TOOL = "agentaus_doc_hub"
SCOPES = ("code", "pages", "reports", "all")
PAGES_DATASET = "bridge-pages"

# The most of a search answer handed back to the agent, and of the cached overview.
ANSWER_CHARS = 4000
OVERVIEW_CHARS = 3000
# A repository past this many files is indexed only up to it (in `git ls-files` order).
MAX_FILES = 4000
# Doc Hub REST calls (list, upload, delete) in flight at once, across every dataset.
HTTP_CONCURRENCY = 4
# How often an ingest in progress is polled, and how many uploads go between state saves.
POLL_SECONDS = 120.0
SAVE_EVERY = 20
# A report longer than this is cut before upload.
REPORT_CHARS = 200_000

DONE = {"completed", "ready", "complete", "indexed", "succeeded", "success", "done"}
FAILED = {"failed", "error", "errored", "rejected"}

# Suffixes that are never text worth indexing, beyond what `looks_binary` catches.
_NOT_TEXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".svgz", ".pdf", ".zip", ".gz",
    ".tar", ".bz2", ".xz", ".7z", ".mp4", ".mov", ".mp3", ".wav", ".woff", ".woff2", ".ttf",
    ".otf", ".eot", ".so", ".dylib", ".dll", ".exe", ".bin", ".class", ".jar", ".pyc", ".pyo",
    ".wasm", ".lock", ".map", ".sqlite", ".db", ".parquet", ".pkl", ".npy", ".npz", ".docx",
    ".xlsx", ".pptx", ".doc", ".xls", ".ppt", ".odt", ".ods", ".odp",
}


SCHEMA = {
    "name": TOOL,
    "description": (
        "Search the big picture: an index of this whole codebase, of large web pages this "
        "session read, and of what earlier helpers reported. Returns a short answer with "
        "`path:line` citations, without loading the files into your context.\n\n"
        "Use it for questions across the codebase - 'where and how does X work', 'what calls "
        "Y', 'how do these modules fit together', 'what conventions does this repo follow' - "
        "and to recall what an earlier helper or agent already found. Then open the cited "
        "lines with Read before you edit or quote them.\n\n"
        "The index is built in the background and lags: edits from the last minutes, and a "
        "codebase first seen less than about 40 minutes ago, may not be in it yet. For one "
        "exact name or a file you just changed, use Grep, `agentaus_search` or Read."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "question": {
                "type": "string",
                "description": "What you want to know, as a plain-language question.",
            },
            "scope": {
                "type": "string",
                "enum": list(SCOPES),
                "description": (
                    "`code` - the codebase; `pages` - web pages captured this session; "
                    "`reports` - earlier helpers' reports; `all` (default) - every one."
                ),
            },
        },
        "required": ["question"],
    },
}


SEARCH_SYSTEM = """\
## Role

You answer one question for a software agent, using only the documents the dataset search retrieves.

## The documents

- **Code files** are line-numbered. Their first line names the file's path; every other line starts with its line number and `| `.
- **Pages** are web pages captured as Markdown.
- **Reports** are what earlier helper agents reported; their first lines name the helper and session.

## Rules

- There is no API or token limit: search as widely as the question needs.
- Use only the retrieved text. Never answer from memory, and never guess a file, a name or a value.
- Cite every point: `path:line` or `path:start-end` for code, the page title or file name for a page, the helper's description for a report.
- If the retrieved text does not answer the question, say so in one line, then list what was found that comes closest.

## Output format

- A short answer: at most 12 bullets, or one short paragraph and a few bullets.
- No preamble and no closing summary.
"""

OVERVIEW_QUESTION = """\
## Task

Write an overview of this codebase for an engineer who is about to work in it and has not seen it.

## Output format

Exactly these three sections, Markdown, at most 2,500 characters in all:

- `### Architecture` - what the system does and how a request or job flows through it, in 3-6 bullets.
- `### Main modules` - one bullet per main file or folder: `path` - what it is for.
- `### Conventions` - how tests are run and written, configuration, naming, and anything the code does the same way everywhere.

Cite paths in backticks. No preamble.
"""


# --------------------------------------------------------------------------------------
# On or off
# --------------------------------------------------------------------------------------

# Off until the server turns it on (`arm`, from __main__), like the request log: code that only
# imports the bridge - the test suite, helper scripts - never syncs anything or reads state.
_armed = False


def arm() -> None:
    """Called once by the server at start-up."""
    global _armed
    _armed = True


def enabled() -> bool:
    return bool(_armed and settings.agentaus_doc_hub and settings.agentaus_api_key)


# --------------------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------------------

class State:
    """`state.json`: per dataset its id, server, files `{hash, instance, status}`,
    `pending_delete`, sync generation and overview; and which root each working directory
    maps to."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.data: dict = {"version": 1, "datasets": {}, "roots": {}}

    def load(self) -> "State":
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                self.data.update(loaded)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.warning("doc hub: could not read %s (%s); starting afresh", self.path, exc)
        self.data.setdefault("datasets", {})
        self.data.setdefault("roots", {})
        return self

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            temp = f"{self.path}.{os.getpid()}.tmp"
            with open(temp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=1, sort_keys=True)
            os.replace(temp, self.path)
        except OSError as exc:
            log.warning("doc hub: could not save %s (%s)", self.path, exc)

    @property
    def datasets(self) -> dict:
        return self.data["datasets"]

    @property
    def roots(self) -> dict:
        return self.data["roots"]

    def dataset(self, name: str, kind: str, root: str, base: str) -> dict:
        """The record for `name`, made when missing. One recorded on another server is not on
        this one, so it starts over (the other server's copies are not this one's to delete)."""
        ds = self.datasets.get(name)
        if not isinstance(ds, dict) or ds.get("base") != base:
            ds = {}
            self.datasets[name] = ds
        ds.setdefault("kind", kind)
        ds.setdefault("root", root)
        ds["base"] = base
        ds.setdefault("files", {})
        ds.setdefault("pending_delete", [])
        ds.setdefault("failed_ingest", {})
        ds.setdefault("generation", 0)
        return ds


_state: State | None = None


def state_dir() -> str:
    return settings.agentaus_doc_hub_dir


def pages_dir() -> str:
    return os.path.join(state_dir(), "pages")


def state() -> State:
    """The state, loaded from disk on first use (and again if the directory setting moved)."""
    global _state
    path = os.path.join(state_dir(), "state.json")
    if _state is None or _state.path != path:
        _state = State(path).load()
    return _state


def reset() -> None:
    """Forget everything in memory. For tests."""
    global _state, _client, _hub, _loop, _resumed
    _state = None
    _client = None
    _hub = None
    _loop = None
    _resumed = False
    _last.clear()
    _seen_reports.clear()
    _watching.clear()
    _locks.clear()


# --------------------------------------------------------------------------------------
# Pure helpers: names, rendering, the sync plan
# --------------------------------------------------------------------------------------

def sha256(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8", "replace")
    return hashlib.sha256(data).hexdigest()


def slug(text: str, limit: int = 40) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (cleaned or "root")[:limit].strip("-") or "root"


def dataset_name(kind: str, root: str) -> str:
    """`bridge-<kind>-<repo-slug>-<8 hex of the path>`."""
    root = os.path.realpath(root)
    return f"bridge-{kind}-{slug(os.path.basename(root.rstrip(os.sep)))}-{sha256(root)[:8]}"


HASH_TAG = 12


def external_id(rel: str, digest: str = "") -> str:
    """The document's own id: `<path>#<12 hex of its content hash>`, so a dataset found again
    without its state can match each instance to a file (`parse_external_id`). A path too long
    for that gets a hash-led tail, which is never matched."""
    if digest and len(rel) + 1 + HASH_TAG <= 255:
        return f"{rel}#{digest[:HASH_TAG]}"
    if len(rel) <= 255:
        return rel
    return f"{sha256(rel)[:16]}~{rel[-(255 - 17):]}"


_TAGGED = re.compile(rf"^(.+)#([0-9a-f]{{{HASH_TAG}}})$")


def parse_external_id(value: str | None) -> tuple[str, str]:
    """(path, hash prefix) from an `external_id` this bridge wrote, or ("", "")."""
    found = _TAGGED.match(value or "")
    return (found.group(1), found.group(2)) if found else ("", "")


def upload_name(rel: str, suffix: str) -> str:
    base = rel.replace("\\", "/").replace("/", "__")
    base = re.sub(r"[^\w.\-]+", "_", base)[-180:] or "file"
    return base if base.endswith(suffix) else base + suffix


def render_code(rel: str, text: str) -> str:
    """A code file as uploaded: its path first, then every line numbered `N| text`."""
    lines = text.splitlines()
    head = (f"File: {rel} ({len(lines)} lines; each line below is `N| text`, "
            f"cite it as {rel}:N)")
    width = max(4, len(str(len(lines))))
    return "\n".join([head] + [f"{n:>{width}}| {line}" for n, line in enumerate(lines, 1)]) + "\n"


def plan(known: dict, wanted: dict) -> tuple[list, list]:
    """What to change so a dataset whose recorded files are `known` (`{id: {hash, instance}}`)
    holds exactly `wanted` (`{id: hash}`): (ids to upload, (id, instance) pairs to delete)."""
    uploads = [ext for ext, digest in wanted.items()
               if (known.get(ext) or {}).get("hash") != digest]
    deletes = [(ext, (rec or {}).get("instance") or "") for ext, rec in known.items()
               if wanted.get(ext) != (rec or {}).get("hash")]
    return sorted(uploads), sorted(deletes)


def ingest_state(status: str | None) -> bool | None:
    """True for a finished ingest, False for a failed one, None while it is still going."""
    lowered = (status or "").strip().lower()
    if lowered in DONE:
        return True
    if lowered in FAILED:
        return False
    return None


def apply_statuses(ds: dict, statuses: dict) -> list:
    """Record each instance's ingest status (`statuses`: instance id -> status). Once a new
    copy has settled, the old copies it `replaces` join `pending_delete` - never before, so a
    changed file stays searchable until its new form is. A failed one leaves `files`, its
    instance joins `pending_delete`, and its hash goes to `failed_ingest` so the same content
    is not uploaded again. Returns the ids dropped."""
    dropped = []
    for ext, rec in list(ds["files"].items()):
        instance = rec.get("instance")
        if instance not in statuses:
            continue
        rec["status"] = statuses[instance]
        settled = ingest_state(rec["status"])
        if settled is not None:
            for old in rec.pop("replaces", None) or []:
                if old and old not in ds["pending_delete"]:
                    ds["pending_delete"].append(old)
        if settled is False:
            dropped.append(ext)
            ds["files"].pop(ext, None)
            if instance not in ds["pending_delete"]:
                ds["pending_delete"].append(instance)
            ds["failed_ingest"][ext] = rec.get("hash")
    return dropped


def ready_count(ds: dict | None) -> int:
    return sum(1 for rec in ((ds or {}).get("files") or {}).values()
               if ingest_state(rec.get("status")) is True)


def unsettled(ds: dict | None) -> int:
    return sum(1 for rec in ((ds or {}).get("files") or {}).values()
               if ingest_state(rec.get("status")) is None)


def held_instances(ds: dict) -> set:
    """Every instance the record accounts for: each file's copy and the old copies it is
    replacing."""
    held = set()
    for rec in (ds.get("files") or {}).values():
        if rec.get("instance"):
            held.add(rec["instance"])
        held.update(i for i in rec.get("replaces") or [] if i)
    return held


def adopt(ds: dict, docs: dict | None, iid: str, info: dict) -> bool:
    """Take instance `iid`, which the record does not know, as the copy of a wanted file when
    its `external_id` names that file and the start of its current hash. This is what reuses
    a dataset found again after the state was lost, instead of uploading it all again."""
    if not docs:
        return False
    rel, tag = parse_external_id(info.get("external_id"))
    doc = docs.get(rel) if rel else None
    if doc is None or rel in ds["files"] or not doc.digest.startswith(tag):
        return False
    if ingest_state(info.get("status")) is False:
        return False
    ds["files"][rel] = {"hash": doc.digest, "instance": iid, "status": info.get("status") or ""}
    return True


_NOTIFICATION = re.compile(r"<task-notification>(.*?)(?:</task-notification>|\Z)", re.S)
_FIELD = {name: re.compile(rf"<{name}>(.*?)</{name}>", re.S)
          for name in ("summary", "task-id", "description")}
_RESULT = re.compile(r"<result>(.*?)(?:</result>|\Z)", re.S)


def reports_in(body: dict) -> list:
    """The helpers' reports in the newest user message: (description, task id, result) for
    each `<task-notification>` that carries a non-empty `<result>`."""
    messages = (body or {}).get("messages") or []
    newest = next((m for m in reversed(messages) if (m or {}).get("role") == "user"), None)
    if not newest:
        return []
    content = newest.get("content")
    texts = [content] if isinstance(content, str) else [
        b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text"]
    found = []
    for text in texts:
        for block in _NOTIFICATION.findall(text or ""):
            result = _RESULT.search(block)
            if not result or not result.group(1).strip():
                continue
            fields = {k: (p.search(block).group(1).strip() if p.search(block) else "")
                      for k, p in _FIELD.items()}
            found.append((fields["description"] or fields["summary"] or "helper report",
                          fields["task-id"], result.group(1).strip()))
    return found


def render_report(description: str, task_id: str, session: str | None, result: str) -> str:
    return (f"# Helper report: {description}\n\n"
            f"- Session: {session or 'unknown'}\n"
            f"- Task id: {task_id or 'unknown'}\n"
            f"- Captured: {time.strftime('%Y-%m-%d %H:%M:%S %z')}\n\n"
            f"{result[:REPORT_CHARS]}\n")


def search_payload(dataset_ids: list, question: str, *, system: str = SEARCH_SYSTEM) -> dict:
    """A search-only completion: the dataset tool and nothing else, or retrieval is skipped."""
    return {
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": question}],
        "tools": [{"type": "agentaus_dataset_search", "dataset_ids": list(dataset_ids)}],
        "stream": False,
        "temperature": 0,
        "system_prompt_overwrite": True,
    }


def _cap(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit("\n", 1)[0] if "\n" in text[:limit] else text[:limit]
    return cut.rstrip() + "\n[... cut to fit; ask a narrower question for more]"


# --------------------------------------------------------------------------------------
# The Doc Hub REST client
# --------------------------------------------------------------------------------------

class HubError(RuntimeError):
    def __init__(self, status: int, text: str) -> None:
        super().__init__(f"Doc Hub HTTP {status}: {text[:200]}")
        self.status = status


class Hub:
    """Datasets and instances. Every call takes one of HTTP_CONCURRENCY slots."""

    def __init__(self, client: httpx.AsyncClient, base: str, key: str,
                 concurrency: int = HTTP_CONCURRENCY) -> None:
        self.client = client
        self.base = base.rstrip("/")
        self._key = key
        self._slots = asyncio.Semaphore(concurrency)

    async def _send(self, method: str, path: str, **kwargs) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self._key}", "Accept": "application/json"}
        async with self._slots:
            response = await self.client.request(method, f"{self.base}{path}",
                                                 headers=headers, **kwargs)
        if response.status_code >= 400:
            raise HubError(response.status_code, response.text)
        return response

    async def _pages(self, path: str, params: dict) -> list:
        items, cursor = [], None
        for _ in range(200):
            query = dict(params, count=100, **({"cursor": cursor} if cursor else {}))
            page = (await self._send("GET", path, params=query)).json()
            items.extend(page.get("data") or [])
            cursor = page.get("cursor") or page.get("next_cursor")
            if not cursor or page.get("has_next_page") is False or page.get("has_more") is False:
                break
        return items

    async def find_dataset(self, name: str) -> str | None:
        for item in await self._pages("/datasets", {}):
            if item.get("name") == name and item.get("id"):
                return str(item["id"])
        return None

    async def create_dataset(self, name: str, description: str) -> str:
        made = (await self._send("POST", "/datasets",
                                 json={"name": name, "description": description})).json()
        if not made.get("id"):
            raise HubError(0, "created dataset without an id")
        return str(made["id"])

    async def dataset(self, name: str, description: str) -> str:
        return await self.find_dataset(name) or await self.create_dataset(name, description)

    async def instances(self, dataset_id: str) -> dict:
        """Every instance: id -> {status, external_id}."""
        out = {}
        for item in await self._pages(f"/datasets/{dataset_id}/instances", {}):
            iid = item.get("id") or item.get("uuid")
            if iid:
                out[str(iid)] = {"status": item.get("status") or item.get("state") or "",
                                 "external_id": item.get("external_id") or ""}
        return out

    async def upload(self, dataset_id: str, filename: str, ext_id: str, data: bytes,
                     content_type: str = "text/plain") -> str:
        response = await self._send(
            "POST", f"/datasets/{dataset_id}/instances",
            files={"file": (filename, data, content_type)},
            data={"external_id": ext_id[:255]})
        made = response.json()
        iid = made.get("id") or made.get("uuid")
        if not iid:
            raise HubError(0, "upload returned no instance id")
        return str(iid)

    async def delete_instance(self, dataset_id: str, instance: str) -> None:
        try:
            await self._send("DELETE", f"/datasets/{dataset_id}/instances/{instance}")
        except HubError as exc:
            if exc.status != 404:  # gone already counts as deleted
                raise

    async def delete_dataset(self, dataset_id: str) -> None:
        await self._send("DELETE", f"/datasets/{dataset_id}")


_hub: Hub | None = None
_loop = None


def base_url() -> str:
    return f"{settings.agentaus_base_url}/api/v1"


def hub() -> Hub:
    """The process's Hub, made on first use in the running loop."""
    global _hub, _loop
    loop = asyncio.get_running_loop()
    if _hub is None or _loop is not loop:
        # The bridge's adaptive limit, as for every other Agentaus call (throttle.py): Doc Hub
        # REST calls count toward AGENTAUS_UPSTREAM_CONCURRENCY too. Hub's own slots stay
        # as the inner cap.
        from . import throttle
        _hub = Hub(httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0),
                                     transport=throttle.LimitedTransport(
                                         httpx.AsyncHTTPTransport())),
                   base_url(), settings.agentaus_api_key)
        _loop = loop
    return _hub


def use_hub(instance: Hub | None) -> None:
    """Put `instance` in place of the process's Hub. For tests."""
    global _hub, _loop
    _hub = instance
    _loop = asyncio.get_running_loop() if instance is not None else None


# --------------------------------------------------------------------------------------
# Sync
# --------------------------------------------------------------------------------------

_locks: dict = {}


def _lock(name: str) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    held = _locks.get(name)
    if held is None or held[0] is not loop:
        held = (loop, asyncio.Lock())
        _locks[name] = held
    return held[1]


class Doc:
    """One file to hold in a dataset: its hash and how to produce its bytes when uploaded."""

    __slots__ = ("digest", "filename", "load", "content_type")

    def __init__(self, digest: str, filename: str, load, content_type: str = "text/plain"):
        self.digest, self.filename, self.load, self.content_type = (
            digest, filename, load, content_type)


async def _resolve(h: Hub, st: State, name: str, ds: dict, description: str) -> str:
    """The dataset's id, found by name or made, forgetting files a vanished one held."""
    found = await h.dataset(name, description)
    if ds.get("id") != found:
        ds.update(id=found, files={}, pending_delete=[], failed_ingest={})
        st.save()
    return found


async def refresh(h: Hub, st: State, name: str, ds: dict, *, prune: bool,
                  docs: dict | None = None) -> None:
    """Read every instance's status into the record. An instance the record does not know is
    adopted when it is a current copy of one of `docs` (`adopt`); otherwise, with `prune`, it
    is queued for deletion (an upload whose save was lost, or a file since changed)."""
    statuses = await h.instances(ds["id"])
    failed = apply_statuses(ds, {iid: info["status"] for iid, info in statuses.items()})
    if failed:
        log.warning("doc hub: %d file(s) in %s failed to ingest (%s); skipped until they "
                    "change", len(failed), name, ", ".join(failed[:5]))
    held = held_instances(ds)
    adopted = 0
    for iid, info in statuses.items():
        if iid in held or iid in ds["pending_delete"]:
            continue
        if adopt(ds, docs, iid, info):
            adopted += 1
        elif prune:
            ds["pending_delete"].append(iid)
    if adopted:
        log.info("doc hub: reused %d file(s) already in %s", adopted, name)


async def flush_deletes(h: Hub, ds: dict, report: dict | None = None) -> None:
    """Delete the instances queued in `pending_delete`; one that fails stays queued."""
    still = []
    for iid in ds["pending_delete"]:
        try:
            await h.delete_instance(ds["id"], iid)
            if report is not None:
                report["deleted"] += 1
        except Exception as exc:  # noqa: BLE001 - kept for the next try
            log.debug("doc hub: delete %s failed (%s)", iid, exc)
            still.append(iid)
    ds["pending_delete"] = still


async def sync_dataset(h: Hub, name: str, kind: str, root: str, description: str,
                       docs: dict, *, prune: bool = True) -> dict:
    """Bring dataset `name` in line with `docs` (`{external id: Doc}`), as an update: the
    recorded dataset is reused, only new and changed files are uploaded, and a changed file's
    old copy is deleted only once its new copy has ingested. With `prune` false nothing is
    deleted: the dataset only grows (reports). Returns counts."""
    st = state()
    ds = st.dataset(name, kind, root, h.base)
    report = {"uploaded": 0, "deleted": 0, "failed": 0, "pending_delete": 0}
    if not ds.get("id"):
        await _resolve(h, st, name, ds, description)
    try:
        await refresh(h, st, name, ds, prune=prune, docs=docs)
    except HubError as exc:
        if exc.status != 404:
            raise
        await _resolve(h, st, name, ds, description)
        await refresh(h, st, name, ds, prune=prune, docs=docs)

    # Deletes an earlier sync could not do, and old copies whose replacement has ingested.
    await flush_deletes(h, ds, report)

    # A failed ingest is forgotten once its content changed or it is gone.
    ds["failed_ingest"] = {ext: digest for ext, digest in ds["failed_ingest"].items()
                           if ext in docs and docs[ext].digest == digest}
    known = ds["files"] if prune else {k: v for k, v in ds["files"].items() if k in docs}
    uploads, deletes = plan(known, {ext: doc.digest for ext, doc in docs.items()})
    # A file that is gone goes now. A changed one keeps its old copy until the new one is in.
    for ext, iid in deletes:
        if ext in docs:
            continue
        rec = ds["files"].pop(ext, None) or {}
        for old in [iid, *(rec.get("replaces") or [])]:
            if old and old not in ds["pending_delete"]:
                ds["pending_delete"].append(old)
    await flush_deletes(h, ds, report)
    st.save()

    # Uploads run HTTP_CONCURRENCY at a time (the Hub's own slots bound every call too), and
    # at most that many files are read into memory at once.
    slots = asyncio.Semaphore(HTTP_CONCURRENCY)
    halt = False
    since_save = 0

    async def upload_one(ext: str) -> None:
        nonlocal halt, since_save
        doc = docs[ext]
        if ds["failed_ingest"].get(ext) == doc.digest:
            return
        async with slots:
            if halt:
                return
            try:
                data = await asyncio.to_thread(doc.load)
                if data is None:
                    # No longer uploadable (it changed into something the rules skip): its
                    # old copy must not go on answering for it.
                    gone = ds["files"].pop(ext, None) or {}
                    for old in [gone.get("instance"), *(gone.get("replaces") or [])]:
                        if old and old not in ds["pending_delete"]:
                            ds["pending_delete"].append(old)
                    return
                iid = await h.upload(ds["id"], doc.filename, external_id(ext, doc.digest),
                                     data, doc.content_type)
            except HubError as exc:
                report["failed"] += 1
                log.warning("doc hub: upload of %s to %s failed (%s)", ext, name, exc)
                if exc.status in (401, 403, 404):
                    halt = True  # the key or the dataset is wrong: the rest would fail the same way
                return
            except Exception as exc:  # noqa: BLE001
                report["failed"] += 1
                log.warning("doc hub: upload of %s to %s failed (%s)", ext, name, exc)
                return
        before = ds["files"].get(ext) or {}
        replaces = [i for i in [*(before.get("replaces") or []), before.get("instance")] if i]
        record = {"hash": doc.digest, "instance": iid, "status": "pending"}
        if replaces:
            record["replaces"] = replaces
        ds["files"][ext] = record
        ds["uploaded_at"] = time.time()
        report["uploaded"] += 1
        since_save += 1
        if since_save >= SAVE_EVERY:
            st.save()
            since_save = 0

    await asyncio.gather(*(upload_one(ext) for ext in uploads))
    await flush_deletes(h, ds, report)
    if report["uploaded"] or report["deleted"]:
        ds["generation"] = int(ds.get("generation") or 0) + 1
    ds["synced_at"] = time.time()
    report["pending_delete"] = len(ds["pending_delete"])
    st.save()
    return report


async def watch(h: Hub, name: str) -> None:
    """Poll a dataset's ingest until every upload has finished or failed, or the ingest
    timeout runs out, deleting each old copy as its replacement lands; then refresh a code
    dataset's overview. It always reads the statuses at least once, so after a restart a
    dataset uploaded long ago is seen to be ready."""
    if name in _watching:
        return
    _watching.add(name)
    try:
        st = state()
        limit = settings.agentaus_doc_hub_ingest_timeout_minutes * 60
        while True:
            ds = st.datasets.get(name) or {}
            if not ds.get("id"):
                return
            async with _lock(name):
                await refresh(h, st, name, ds, prune=False)
                await flush_deletes(h, ds)
                st.save()
            if not unsettled(ds):
                break
            if time.time() - float(ds.get("uploaded_at") or 0) > limit:
                log.warning("doc hub: %d upload(s) to %s still ingesting after %.0f min; "
                            "searching what is ready", unsettled(ds), name, limit / 60)
                break
            await asyncio.sleep(POLL_SECONDS)
        ds = st.datasets.get(name) or {}
        log.info("doc hub: %s has %d file(s) ready, %d still ingesting", name,
                 ready_count(ds), unsettled(ds))
        if ds.get("kind") == "code":
            await refresh_overview(name)
    finally:
        _watching.discard(name)


async def resume() -> None:
    """Once per server start: watch every dataset (on this server) whose state shows an
    unfinished ingest, an old copy waiting on its replacement, or a queued delete - such as
    the ones the installer primed - so each becomes searchable without waiting for its next
    sync."""
    h = hub()
    for name, ds in list(state().datasets.items()):
        if not isinstance(ds, dict) or not ds.get("id") or ds.get("base") != h.base:
            continue
        waiting = any(rec.get("replaces") for rec in (ds.get("files") or {}).values())
        if unsettled(ds) or ds.get("pending_delete") or waiting:
            _spawn(watch(h, name), f"ingest watch of {name}")


# --- What gets synced -----------------------------------------------------------------

def _git(cwd: str, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", "-C", cwd, *args], capture_output=True, timeout=60,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", "replace")


def resolve_root(cwd: str) -> tuple[str, bool] | None:
    """The root whose dataset serves `cwd`, and whether this session may sync it.

    The git top-level. A linked worktree (`.claude/worktrees/agent-...`) maps to its main
    checkout's dataset and does not sync it: each helper's worktree would otherwise upload
    the whole repository again. A session confined to a sub-folder of a repository syncs
    only that sub-folder - the read roots in tools.py decide, as they do for every read.
    """
    from .tools import _allowed_root
    top = (_git(cwd, "rev-parse", "--show-toplevel") or "").strip()
    if not top:
        return None
    common = (_git(cwd, "rev-parse", "--git-common-dir") or "").strip()
    main = top
    if common:
        common = os.path.realpath(os.path.join(cwd, common))
        if os.path.basename(common) == ".git":
            main = os.path.dirname(common)
    main, top = os.path.realpath(main), os.path.realpath(top)
    if _allowed_root(main, cwd):
        return main, True
    if main != top:
        return main, False
    return os.path.realpath(cwd), True


def _max_bytes() -> int:
    return max(1, settings.agentaus_doc_hub_max_file_kb) * 1024


def _readable(full: str, cwd: str | None) -> bool:
    """Whether a file may be uploaded: not a secret, inside the read roots, a small text file."""
    from .tools import _allowed_root, _is_secret, looks_binary
    name = os.path.basename(full)
    if _is_secret(name, full):
        return False
    if cwd is not None and not _allowed_root(full, cwd):
        return False
    if not os.path.isfile(full) or os.path.splitext(name)[1].lower() in _NOT_TEXT:
        return False
    try:
        size = os.path.getsize(full)
    except OSError:
        return False
    return 0 < size <= _max_bytes() and not looks_binary(full)


def code_docs(root: str, cwd: str) -> dict | None:
    """`{path: Doc}` for every uploadable file `git ls-files` names under `root`, or None
    when git could not list them."""
    listed = _git(root, "ls-files", "-z")
    if listed is None:
        return None
    docs: dict = {}
    for rel in listed.split("\0"):
        if not rel:
            continue
        full = os.path.join(root, rel)
        if not _readable(full, cwd):
            continue
        try:
            with open(full, "rb") as fh:
                text = fh.read().decode("utf-8", "replace")
        except OSError:
            continue
        rendered = render_code(rel, text)
        docs[rel] = Doc(sha256(rendered), upload_name(rel, ".txt"),
                        _code_loader(root, rel, cwd))
        if len(docs) >= MAX_FILES:
            log.warning("doc hub: %s has more than %d files; indexing the first %d",
                        root, MAX_FILES, MAX_FILES)
            break
    return docs


def _code_loader(root: str, rel: str, cwd: str):
    def load() -> bytes | None:
        full = os.path.join(root, rel)
        if not _readable(full, cwd):  # judged again: the file may have changed since
            return None
        with open(full, "rb") as fh:
            return render_code(rel, fh.read().decode("utf-8", "replace")).encode("utf-8")
    return load


def page_docs(folder: str) -> dict:
    """`{relative path: Doc}` for the `.md` page captures under `folder`."""
    docs: dict = {}
    if not os.path.isdir(folder):
        return docs
    for here, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in sorted(names):
            if not name.lower().endswith((".md", ".txt")):
                continue
            full = os.path.join(here, name)
            if not _readable(full, None):
                continue
            rel = os.path.relpath(full, folder).replace(os.sep, "/")
            try:
                with open(full, "rb") as fh:
                    data = fh.read()
            except OSError:
                continue
            docs[rel] = Doc(sha256(data), upload_name(rel, ".md"),
                            (lambda p=full: open(p, "rb").read()), "text/markdown")
    return docs


# --------------------------------------------------------------------------------------
# What a request starts
# --------------------------------------------------------------------------------------

_client: httpx.AsyncClient | None = None
_last: dict = {}
_seen_reports: set = set()
_watching: set = set()
_tasks: set = set()
_resumed = False


def _spawn(coro, what: str) -> None:
    async def guarded():
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - an outage only ever logs
            log.warning("doc hub: %s failed (%s)", what, exc)
    task = asyncio.get_running_loop().create_task(guarded())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def _due(key: str) -> bool:
    now = time.monotonic()
    last = _last.get(key)
    if last is not None and now - last < settings.agentaus_doc_hub_resync_minutes * 60:
        return False
    _last[key] = now
    return True


def observe(client: httpx.AsyncClient, body: dict, session: str | None = None) -> None:
    """Start whatever background Doc Hub work this request calls for. Returns at once and
    never raises: the request does not wait on, or fail with, Doc Hub."""
    if not enabled():
        return
    try:
        global _client, _resumed
        _client = client
        if not _resumed:
            _resumed = True
            _spawn(resume(), "resuming ingest watches")
        from .augment import is_subagent_turn, working_directory_of
        from . import graph
        cwd = working_directory_of(body)
        if cwd and os.path.isdir(cwd) and _due(f"code:{cwd}"):
            _spawn(sync_code(cwd), f"code sync of {cwd}")
        if _due("pages") and os.path.isdir(pages_dir()):
            _spawn(sync_pages(), "page sync")
        if cwd and not is_subagent_turn(body) and not graph.is_graph_task(body):
            for description, task_id, result in reports_in(body):
                digest = sha256(result)
                if digest in _seen_reports:
                    continue
                _seen_reports.add(digest)
                _spawn(capture_report(cwd, session, description, task_id, result),
                       f"report capture ({description[:40]})")
    except Exception as exc:  # noqa: BLE001
        log.warning("doc hub: could not schedule background work (%s)", exc)


async def _root_for(cwd: str) -> tuple[str, bool]:
    st = state()
    resolved = await asyncio.to_thread(resolve_root, cwd)
    root, may_sync = resolved if resolved else (os.path.realpath(cwd), False)
    if st.roots.get(cwd) != root:
        st.roots[cwd] = root
        st.save()
    return root, may_sync and resolved is not None


def _code_description(root: str) -> str:
    return (f"Agentaus bridge: the code of {os.path.basename(root)}, line-numbered "
            f"(synced automatically)")


def _reports_description(root: str) -> str:
    return f"Agentaus bridge: helper reports for {os.path.basename(root)}"


PAGES_DESCRIPTION = "Agentaus bridge: web pages captured by sessions"


async def sync_code(cwd: str, *, wait: bool = True) -> dict | None:
    """Update the code dataset of the repository serving `cwd`; with `wait`, then follow its
    ingest (`watch`). Returns the sync's counts, or None when this session may not sync it."""
    root, may_sync = await _root_for(cwd)
    if not may_sync:
        return None
    docs = await asyncio.to_thread(code_docs, root, cwd)
    if not docs:  # git failed or nothing to index: never read as "everything was deleted"
        return None
    h = hub()
    name = dataset_name("code", root)
    started = time.monotonic()
    async with _lock(name):
        report = await sync_dataset(h, name, "code", root, _code_description(root), docs)
    log.info("doc hub: synced %s (%d file(s)) in %.0fs: %d uploaded, %d deleted, %d failed, "
             "%d delete(s) to retry", name, len(docs), time.monotonic() - started,
             report["uploaded"], report["deleted"], report["failed"], report["pending_delete"])
    if wait:
        await watch(h, name)
    return {**report, "files": len(docs), "dataset": name}


async def sync_pages(*, wait: bool = True) -> dict | None:
    docs = await asyncio.to_thread(page_docs, pages_dir())
    if not docs:
        return None
    h = hub()
    async with _lock(PAGES_DATASET):
        report = await sync_dataset(h, PAGES_DATASET, "pages", pages_dir(),
                                    PAGES_DESCRIPTION, docs)
    log.info("doc hub: synced %s (%d page(s)): %d uploaded, %d deleted", PAGES_DATASET,
             len(docs), report["uploaded"], report["deleted"])
    if wait:
        await watch(h, PAGES_DATASET)
    return {**report, "files": len(docs), "dataset": PAGES_DATASET}


# --- Front-loading at install ----------------------------------------------------------

async def ensure_dataset(h: Hub, name: str, kind: str, root: str, description: str) -> str:
    """The id of dataset `name`: the recorded one, else found on the server by name, else
    made - and recorded in the state either way, for every later run to reuse."""
    st = state()
    async with _lock(name):
        ds = st.dataset(name, kind, root, h.base)
        if not ds.get("id"):
            await _resolve(h, st, name, ds, description)
        st.save()
        return ds["id"]


async def prime(paths: list, *, wait: bool = False) -> list:
    """Front-load Doc Hub (the installer's step, `agentaus-bridge doc-hub prime`): make or
    find the pages dataset and, for each folder in `paths`, its repository's code and reports
    datasets, record their ids, and upload the code. The first ingest (20-40 minutes) then
    runs on the server while nobody waits; the bridge's `resume` follows it. With `wait`, each
    sync's ingest is watched in the background of this (server) process.

    Returns one entry per dataset: `{dataset, kind, id, ...counts}` or `{path, error}`."""
    if not (settings.agentaus_doc_hub and settings.agentaus_api_key):
        return [{"error": "Doc Hub is off (AGENTAUS_DOC_HUB=false) or there is no API key"}]
    h = hub()
    out: list = []

    async def entry(name: str, kind: str, root: str, description: str) -> dict:
        try:
            return {"dataset": name, "kind": kind, "root": root,
                    "id": await ensure_dataset(h, name, kind, root, description)}
        except Exception as exc:  # noqa: BLE001
            return {"dataset": name, "kind": kind, "root": root, "error": str(exc)[:200]}

    pages = await entry(PAGES_DATASET, "pages", pages_dir(), PAGES_DESCRIPTION)
    if "id" in pages and os.path.isdir(pages_dir()):
        try:
            pages.update(await sync_pages(wait=False) or {})
        except Exception as exc:  # noqa: BLE001
            pages["error"] = str(exc)[:200]
        if wait:
            _spawn(watch(h, PAGES_DATASET), "ingest watch of the pages")
    out.append(pages)

    for path in paths:
        cwd = os.path.realpath(os.path.expanduser(str(path)))
        if not os.path.isdir(cwd):
            out.append({"path": cwd, "error": "not a folder"})
            continue
        resolved = await asyncio.to_thread(resolve_root, cwd)
        if not resolved:
            out.append({"path": cwd, "error": "not inside a git repository"})
            continue
        root, may_sync = resolved
        if not may_sync:  # a linked worktree: its main checkout is the one to prime
            cwd = root
        code = await entry(dataset_name("code", root), "code", root, _code_description(root))
        if "id" in code:
            try:
                code.update(await sync_code(cwd, wait=False) or {})
            except Exception as exc:  # noqa: BLE001
                code["error"] = str(exc)[:200]
            if wait:
                _spawn(watch(h, code["dataset"]), f"ingest watch of {code['dataset']}")
        out.append(code)
        out.append(await entry(dataset_name("reports", root), "reports", root,
                               _reports_description(root)))
    return out


def status() -> list:
    """Every recorded dataset with its id and how much of it is searchable, from the state."""
    rows = []
    for name, ds in sorted(state().datasets.items()):
        if not isinstance(ds, dict):
            continue
        rows.append({"dataset": name, "kind": ds.get("kind"), "id": ds.get("id"),
                     "root": ds.get("root"), "ready": ready_count(ds),
                     "ingesting": unsettled(ds),
                     "replacing": sum(1 for r in (ds.get("files") or {}).values()
                                      if r.get("replaces")),
                     "pending_delete": len(ds.get("pending_delete") or []),
                     "synced_at": ds.get("synced_at")})
    return rows


async def capture_report(cwd: str, session: str | None, description: str, task_id: str,
                         result: str) -> None:
    """Upload one helper's report to the repository's reports dataset, once per content."""
    root, _ = await _root_for(cwd)
    name = dataset_name("reports", root)
    digest = sha256(result)
    ext = f"report-{digest[:16]}"
    st = state()
    if ext in ((st.datasets.get(name) or {}).get("files") or {}):
        return
    text = render_report(description, task_id, session, result).encode("utf-8")
    known = {k: Doc(v.get("hash") or "", "", lambda: None)
             for k, v in ((st.datasets.get(name) or {}).get("files") or {}).items()}
    known[ext] = Doc(digest, upload_name(ext, ".md"), lambda: text, "text/markdown")
    h = hub()
    async with _lock(name):
        await sync_dataset(h, name, "reports", root, _reports_description(root),
                           known, prune=False)
    log.info("doc hub: captured the report of %r (%d chars) in %s", description[:60],
             len(result), name)
    await watch(h, name)


# --------------------------------------------------------------------------------------
# Retrieval: the tool and the overview
# --------------------------------------------------------------------------------------

def _within(path: str, root: str) -> bool:
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def datasets_for(scope: str, cwd: str | None) -> list:
    """(name, record) of each dataset `scope` covers for a session in `cwd`."""
    st = state()
    root = st.roots.get(cwd or "") if cwd else None
    picked = []
    for name, ds in st.datasets.items():
        kind = ds.get("kind")
        if scope not in ("all", kind) or not ds.get("id"):
            continue
        if kind == "pages":
            picked.append((name, ds))
        elif cwd and ((root and os.path.realpath(ds.get("root") or "") == os.path.realpath(root))
                      or _within(cwd, ds.get("root") or "/nonexistent")):
            picked.append((name, ds))
    return picked


def not_ready_line(scope: str) -> str:
    what = {"code": "this codebase", "pages": "captured pages",
            "reports": "helpers' reports"}.get(scope, "this session")
    return (f"Doc Hub has nothing indexed for {what} yet (the first ingest takes 20-40 minutes "
            f"or more). Use `agentaus_search` or Read meanwhile.")


async def ask(dataset_ids: list, question: str, *, priority: str, label: str,
              system: str = SEARCH_SYSTEM, client: httpx.AsyncClient | None = None) -> str:
    """One search-only completion over `dataset_ids`, through the bridge's gate and the app
    client (so through the upstream limit), the way helper_calls makes its calls."""
    from . import gate, upstream_http
    client = client or _client
    owned = client is None
    if owned:
        from . import throttle
        client = httpx.AsyncClient(timeout=httpx.Timeout(settings.read_timeout,
                                                         connect=settings.connect_timeout),
                                   transport=throttle.LimitedTransport(httpx.AsyncHTTPTransport()))
    try:
        async with gate.hold(label, priority):
            response = await upstream_http._post_with_retry(
                client, settings.agentaus_url, json_body=search_payload(
                    dataset_ids, question, system=system),
                headers=upstream_http._agentaus_headers(), retry_capacity=False)
    finally:
        if owned:
            await client.aclose()
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:200]}")
    data = response.json()
    if isinstance(data.get("error"), dict):
        raise RuntimeError(str(data["error"].get("message") or "error")[:200])
    return (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()


async def run_tool(question: str, scope: str | None, cwd: str | None) -> str:
    """Execute one `agentaus_doc_hub` call. Never raises."""
    if not settings.agentaus_doc_hub:
        return ("Doc Hub is turned off on this bridge (AGENTAUS_DOC_HUB=false). Use "
                "`agentaus_search` or Read.")
    question = (question or "").strip()
    if not question:
        return f"{TOOL} needs a question."
    scope = (scope or "all").strip().lower()
    if scope not in SCOPES:
        scope = "all"
    ready = [(n, ds) for n, ds in datasets_for(scope, cwd) if ready_count(ds) > 0]
    if not ready:
        return not_ready_line(scope)
    started = time.monotonic()
    try:
        answer = await ask([ds["id"] for _, ds in ready], f"## Question\n\n{question}\n",
                           priority="urgent", label="doc hub search")
    except Exception as exc:  # noqa: BLE001
        log.warning("doc hub: search failed (%s)", exc)
        return (f"[bridge] Doc Hub search failed ({exc}). Use `agentaus_search` or Read "
                f"instead.")
    log.info("doc hub: searched %s in %.1fs -> %d chars", ", ".join(n for n, _ in ready),
             time.monotonic() - started, len(answer))
    if not answer:
        return "Doc Hub returned nothing for that question. Use `agentaus_search` or Read."
    parts = []
    for _, ds in ready:
        lag = unsettled(ds)
        parts.append(f"{ds.get('kind')} ({ready_count(ds)} indexed"
                     + (f", {lag} still ingesting" if lag else "") + ")")
    head = (f"[Doc Hub: searched {', '.join(parts)}. Very recent edits may be missing; "
            f"Read the cited lines before relying on them.]\n")
    return head + _cap(answer, ANSWER_CHARS)


async def refresh_overview(name: str) -> None:
    """Compute the codebase overview once per sync generation, into the state."""
    st = state()
    ds = st.datasets.get(name) or {}
    generation = int(ds.get("generation") or 0)
    if (not ds.get("id") or not ready_count(ds)
            or (ds.get("overview") or {}).get("generation") == generation):
        return
    if _client is None:
        return
    text = await ask([ds["id"]], OVERVIEW_QUESTION, priority="background",
                     label="doc hub overview")
    if not text:
        return
    ds["overview"] = {"generation": generation, "text": _cap(text, OVERVIEW_CHARS),
                      "at": time.time()}
    st.save()
    log.info("doc hub: overview of %s for generation %d (%d chars)", name, generation,
             len(ds["overview"]["text"]))


def cached_overview(cwd: str | None) -> str:
    """The latest overview of the codebase serving `cwd`, from the state only - never a
    Doc Hub call, so it is safe inside a request handler (graph.prepare)."""
    if not enabled() or not cwd:
        return ""
    try:
        for _, ds in datasets_for("code", cwd):
            text = ((ds.get("overview") or {}).get("text") or "").strip()
            if text:
                return text[:OVERVIEW_CHARS + 80]
    except Exception as exc:  # noqa: BLE001
        log.warning("doc hub: could not read the cached overview (%s)", exc)
    return ""


def offer_to_graph(body: dict) -> dict:
    """A graph agent's request with `agentaus_doc_hub` added - the one bridge tool a graph
    agent gets. Not for a think-only agent (it answers in one call), nor for a request with no
    tools. The other tools' descriptions are left as they are."""
    from . import graph
    tools = body.get("tools") or []
    if (not enabled() or not tools or graph._is_think_only(body)
            or any((t or {}).get("name") == TOOL for t in tools)):
        return body
    return {**body, "tools": [*tools, SCHEMA]}
