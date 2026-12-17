"""Configuration for the Agentaus <-> Claude Code bridge.

Every setting is an environment variable so the bridge can be driven from a
.env file, a shell profile, or a systemd/launchd unit without code changes.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

# The context window the bridge works to, in tokens (prompt plus reply). THE ONE PLACE
# this number is written: the bridge enforces it, /healthz reports it as `context_limit`,
# and scripts/claude-agentaus.sh and .ps1 read it from there to tell Claude Code. Docs
# name the setting, not the number. Change it here (or per machine with
# AGENTAUS_MAX_INPUT_TOKENS) and everything follows.
#
# Agentaus itself accepts 1,048,576 (measured 2 Dec 2026: "This model's maximum context
# length is 1048576 tokens"). 900,000 keeps ~148k of headroom for the token estimate
# being off and for the reply.
AGENTAUS_CONTEXT_WINDOW = 900_000

# The size, in tokens, at which the bridge compacts a conversation: summarises its older
# part so the request fits again. Below the window, so one large tool result arriving at
# the edge does not tip a turn over. THE ONE PLACE this number is written; /healthz
# reports it as `compact_at`. Per machine: AGENTAUS_COMPACT_AT.
AGENTAUS_COMPACT_AT = 820_000


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "").strip())
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "").strip())
    except (TypeError, ValueError):
        return default


# AGENTAUS_PROMPT_DIET: a shorter, sharper prompt for Agentaus. Read once, here, because
# it changes the defaults of the settings below that add prompt weight (each can still be
# set explicitly). See diet.py.
# On by default: measured head-to-head on ten Claude Code tasks, two runs each, with
# temperature 0.2 it cut the first request from 13.5k to 7.4k tokens (8.7k since the core
# tools keep their full descriptions), upstream calls per run from 27 to 18 and wall time
# by 19%, at no cost in score.
_DIET = _bool("AGENTAUS_PROMPT_DIET", True)


def _csv(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return [part.strip().lower() for part in raw.split(",") if part.strip()]


@dataclass
class Settings:
    # --- where the bridge listens -------------------------------------------------
    host: str = field(default_factory=lambda: os.environ.get("BRIDGE_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _int("BRIDGE_PORT", 8787))

    # --- Agentaus upstream --------------------------------------------------------
    agentaus_base_url: str = field(
        default_factory=lambda: os.environ.get(
            "AGENTAUS_BASE_URL", "https://agentaus.com.au"
        ).rstrip("/")
    )
    agentaus_path: str = field(
        default_factory=lambda: os.environ.get(
            "AGENTAUS_PATH", "/api/v1/chat/completions"
        )
    )
    agentaus_api_key: str = field(
        default_factory=lambda: os.environ.get("AGENTAUS_API_KEY", "")
    )
    # Agentaus injects its own "I am Agentaus" persona unless we overwrite it.
    # Claude Code's system prompt IS the agent, so overwriting is the default.
    system_prompt_overwrite: bool = field(
        default_factory=lambda: _bool("AGENTAUS_SYSTEM_PROMPT_OVERWRITE", True)
    )
    # Ask Agentaus to stream - for every call, whether or not the client asked for a stream:
    # a buffered client turn is assembled from the upstream stream. Measured (d13/d14 slumps):
    # buffered calls got 524 about 76 times in 109, streamed ones 7 in 38 over the same
    # windows, and d12 streamed successes ran up to 263 s - so the stream is not one buffered
    # chunk, whatever it once was.
    upstream_stream: bool = field(
        default_factory=lambda: _bool("AGENTAUS_UPSTREAM_STREAM", True)
    )
    # The longest an Agentaus stream may go without sending a byte, once its headers have
    # arrived, before the call is treated as a dead connection (a retryable read timeout) and
    # its slot freed. Streaming helpers were turned off once because a stalled stream held its
    # socket for the whole read timeout; this is the bound that makes streaming them safe.
    agentaus_stream_idle_seconds: float = field(
        default_factory=lambda: _float("AGENTAUS_STREAM_IDLE_S", 120.0)
    )

    # --- Anthropic passthrough ----------------------------------------------------
    anthropic_base_url: str = field(
        default_factory=lambda: os.environ.get(
            "ANTHROPIC_UPSTREAM_BASE_URL", "https://api.anthropic.com"
        ).rstrip("/")
    )
    # When true, a model the bridge does not recognise as Agentaus is forwarded
    # untouched to Anthropic. Turn off to run Agentaus-only.
    passthrough_enabled: bool = field(
        default_factory=lambda: _bool("BRIDGE_PASSTHROUGH", True)
    )

    # --- routing ------------------------------------------------------------------
    # Any model id containing one of these substrings routes to Agentaus.
    agentaus_model_markers: list[str] = field(
        default_factory=lambda: _csv("AGENTAUS_MODEL_MARKERS", ["agentaus"])
    )
    # Send *everything* to Agentaus, ignoring the model id entirely.
    force_all_to_agentaus: bool = field(
        default_factory=lambda: _bool("AGENTAUS_FORCE_ALL", False)
    )

    # --- stream shaping -----------------------------------------------------------
    # Claude Code aborts a stream that emits no bytes for 300s. Agentaus is silent
    # until the whole answer is ready, so the bridge emits its own ping events.
    ping_interval_seconds: float = field(
        default_factory=lambda: float(_int("BRIDGE_PING_INTERVAL", 10))
    )
    # Pings are not enough past 600 s: Claude Code cuts a stream that has carried only
    # message_start and pings for 600 s and re-sends the turn without streaming. Measured: of
    # 17 d14 disconnects 13 were at 600-640 s, each followed by ~10 buffered copies; a probe
    # with pings only fell back at 601.7 s, one with a thinking delta every 60 s completed a
    # 650 s turn. So every this many seconds of silence the bridge sends a thinking delta. 0
    # sends pings only.
    heartbeat_seconds: float = field(
        default_factory=lambda: _float("BRIDGE_HEARTBEAT_SECONDS", 60.0)
    )
    # Re-chunk buffered text so the terminal renders progressively. 0 disables.
    chunk_chars: int = field(default_factory=lambda: _int("BRIDGE_CHUNK_CHARS", 60))

    # How the bridge lays out the prompts it writes for Agentaus: "markdown" (headings,
    # lists, fenced blocks) or "xml" (the tagged layout it used before). See
    # prompt_style.py. Claude turns are never touched either way.
    agentaus_prompt_style: str = field(
        default_factory=lambda: os.environ.get("AGENTAUS_PROMPT_STYLE", "markdown").strip().lower()
    )

    # Stream Agentaus' tokens to the client as they arrive, in a thinking block, while
    # the bridge holds the answer back for its checks. Without it the client's token
    # counter sits still for the whole generation and the checked answer lands at once.
    agentaus_live_draft: bool = field(
        default_factory=lambda: _bool("AGENTAUS_LIVE_DRAFT", True)
    )

    # Hold back Claude Code's non-coding harness tools (Artifact, Cron, DesignSync...)
    # unless named or already used - 26 tools, ~30k tokens, in Claude Code 2.1.278.
    # A deny-list: custom and MCP tools are never hidden. See augment.HELD_BACK_TOOLS.
    agentaus_tool_focus: bool = field(
        default_factory=lambda: _bool("AGENTAUS_TOOL_FOCUS", True)
    )

    # --- timeouts -----------------------------------------------------------------
    connect_timeout: float = field(default_factory=lambda: float(_int("BRIDGE_CONNECT_TIMEOUT", 30)))
    # 1800 was half an hour of silence. A dead upstream connection - observed live,
    # while the upstream itself was healthy and answering in under a second - held a
    # benchmark run for 26 minutes without a single log line, because nothing times out
    # and nothing reports waiting. This is a per-read budget, not a per-turn one:
    # streaming resets it on every token, and a buffered call that has produced nothing
    # for five minutes is not slow, it is broken.
    read_timeout: float = field(default_factory=lambda: float(_int("BRIDGE_READ_TIMEOUT", 300)))

    # How long an upstream call may run before the log says it is still waiting. A stall
    # that is merely slow and a stall that will never end look identical until something
    # says how long it has been.
    stall_warning_seconds: float = field(
        default_factory=lambda: float(_int("BRIDGE_STALL_WARNING", 45))
    )

    # Wall-clock ceiling on one whole Agentaus turn, streamed. Keepalive pings stop
    # Claude Code's own idle timeout from ever firing, so without this a turn wedged in
    # the bridge shows a spinner forever. Real turns measured p99 220s, max 277s. When it
    # fires the client receives an error event and the user can retry. 0 disables.
    # Counted only while Agentaus can serve (see throttle.Health): a turn that waits out an
    # outage is not wedged.
    turn_timeout_seconds: float = field(
        default_factory=lambda: _float("BRIDGE_TURN_TIMEOUT", 900.0)
    )
    # How long a non-streaming client is kept waiting before it is told to retry. Claude
    # Code's buffered requests time out and are re-sent about every 300 s (d14: ten copies of
    # one body, 300 s apart), so the answer has to come before that; the turn itself keeps
    # running, and the re-send joins it (see flight.py). Measured p99 for a whole turn: 220 s.
    nonstream_deadline_seconds: float = field(
        default_factory=lambda: _float("BRIDGE_NONSTREAM_DEADLINE", 280.0)
    )
    # How long a turn keeps running after its last client left, for a retry to join it.
    # Measured (d14): a non-streaming fallback arrives the moment a stream is cut, and its own
    # re-sends follow at once after each failure. A stopped run's turns end this long after.
    flight_grace_seconds: float = field(
        default_factory=lambda: _float("BRIDGE_FLIGHT_GRACE", 120.0)
    )
    # How long a turn that finished after its client had left is kept for a late re-send.
    flight_keep_done_seconds: float = field(
        default_factory=lambda: _float("BRIDGE_FLIGHT_KEEP_DONE", 600.0)
    )

    # --- retries ------------------------------------------------------------------
    # Transient upstream failures (DNS blips, connection resets, 502/503/504 from a
    # gateway) otherwise surface in Claude Code as a hard "API Error 502" that kills
    # the turn. Retrying is only safe before any content has been emitted, which the
    # streaming path enforces.
    #
    # By default a transient failure is retried until Agentaus answers: an outage costs the
    # user time, never the turn. The wait doubles from BRIDGE_RETRY_BACKOFF up to
    # BRIDGE_RETRY_MAX_DELAY, with jitter, so a night-long outage is tried a few times an hour
    # rather than hammered. It is safe to wait that long: the streaming heartbeat keeps Claude
    # Code from dropping the turn, an abandoned request is cancelled, and a graph agent past its
    # time limit is answered by the bridge instead of retried. Measured (d8-d15): Agentaus
    # slumped for hours on most nights and every turn that gave up after four tries was lost.
    # BRIDGE_MAX_RETRIES caps it again for anyone who wants a fast error.
    max_retries: int = field(default_factory=lambda: _int("BRIDGE_MAX_RETRIES", 1_000_000))
    retry_backoff_seconds: float = field(
        default_factory=lambda: _float("BRIDGE_RETRY_BACKOFF", 1.0)
    )
    retry_max_delay_seconds: float = field(
        default_factory=lambda: _float("BRIDGE_RETRY_MAX_DELAY", 300.0)
    )
    # A 429 is a rate window, not an outage: Agentaus limits per tenant, and the window
    # reopens within seconds. The outage backoff above grew to ~256 s per attempt under
    # it, which turned a few seconds of throttling into turns that timed out. Measured
    # (six concurrent Claude Code sessions on one key): every timeout in the baseline
    # came from that backoff, not from the model. The adaptive concurrency limit in
    # throttle.py still narrows the bridge's own width on 429, so this does not hammer.
    rate_limit_max_delay_seconds: float = field(
        default_factory=lambda: _float("BRIDGE_RATE_LIMIT_MAX_DELAY", 20.0)
    )
    # The Anthropic passthrough hands a 429 back to Claude Code - which has its own backoff -
    # after this many retries, or once the waits would pass BRIDGE_PASSTHROUGH_429_BUDGET
    # seconds. Its waits follow the upstream's `retry-after`. Measured 8 Dec 2026: one
    # passthrough request was retried 67 times over 17 minutes, ~15 s apart, spending the
    # Claude rate limit every other session shares.
    passthrough_429_retries: int = field(
        default_factory=lambda: _int("BRIDGE_PASSTHROUGH_429_RETRIES", 5)
    )
    passthrough_429_budget_seconds: float = field(
        default_factory=lambda: _float("BRIDGE_PASSTHROUGH_429_BUDGET", 180.0)
    )

    # --- Agentaus context window ---------------------------------------------------
    # Agentaus rejects anything over its window with:
    #   "The engine prompt length N exceeds the max_model_len M", or
    #   "This model's maximum context length is M tokens. ..."
    # and - when streaming - reports it as HTTP 200 with the error inside the SSE
    # body, which is easy to mistake for an empty reply.
    #
    # The default is AGENTAUS_CONTEXT_WINDOW above, in CODE rather than .env on purpose:
    # it is a property of the Agentaus model rather than a user preference, so a fresh
    # clone with no .env (or an .env someone trimmed) still gets the correct limit. The
    # env var is an escape hatch for one machine.
    agentaus_max_input_tokens: int = field(
        default_factory=lambda: _int("AGENTAUS_MAX_INPUT_TOKENS", AGENTAUS_CONTEXT_WINDOW)
    )
    # Whether the operator set the window explicitly. If they did, a value the bridge
    # later learns from an Agentaus error must not silently override their choice.
    max_input_tokens_is_explicit: bool = field(
        default_factory=lambda: bool(os.environ.get("AGENTAUS_MAX_INPUT_TOKENS", "").strip())
    )
    # When a conversation exceeds the window, drop the oldest messages so the turn
    # still succeeds instead of dying. This is what /compact does in effect, and it
    # is the only automatic recovery available to the bridge: Claude Code's model
    # picker and /compact are client-side and cannot be driven from here.
    #
    # On by default because the alternative is a hard failure with no way forward on
    # Agentaus - /compact cannot rescue it either, since compaction must itself fit
    # in the window. Set false to get the error instead of silent trimming.
    agentaus_auto_trim: bool = field(
        default_factory=lambda: _bool("AGENTAUS_AUTO_TRIM", True)
    )
    # Compact at this many tokens rather than waiting for the window to be full. Running
    # a turn at 99% leaves no headroom: one large tool result tips it over and the user
    # sees a failure. Read through compact_fraction(), never directly.
    agentaus_compact_at: int = field(
        default_factory=lambda: _int("AGENTAUS_COMPACT_AT", AGENTAUS_COMPACT_AT)
    )
    # The older form: a fraction of the window. Still honoured when set, so an existing
    # .env keeps its behaviour, and then it wins over AGENTAUS_COMPACT_AT.
    agentaus_compact_threshold: float = field(
        default_factory=lambda: _float(
            "AGENTAUS_COMPACT_THRESHOLD", AGENTAUS_COMPACT_AT / AGENTAUS_CONTEXT_WINDOW
        )
    )
    compact_threshold_is_explicit: bool = field(
        default_factory=lambda: bool(os.environ.get("AGENTAUS_COMPACT_THRESHOLD", "").strip())
    )
    # How much of the budget stays verbatim. The rest becomes the summarised head.
    agentaus_keep_fraction: float = field(
        default_factory=lambda: _float("AGENTAUS_KEEP_FRACTION", 0.5)
    )
    # Snap the compaction boundary to a multiple of this many messages. Unquantised,
    # the boundary advances every turn, the summary cache never hits, and every single
    # turn re-summarises the whole history - 173 seconds per turn on a real session.
    agentaus_compact_block: int = field(
        default_factory=lambda: _int("AGENTAUS_COMPACT_BLOCK", 20)
    )
    # The longest a turn waits for a compaction summary. The summary keeps running past
    # it, cached chunk by chunk, and the next turn picks it up; this turn trims instead.
    # Unbounded, a cold compaction of a long session outran the 900 s turn limit every
    # time and was thrown away (measured 14 Dec 2026: 17 of 17 cancelled, a 6k-token chunk
    # taking ~200 s for its two passes under load). 0 waits however long it takes.
    agentaus_compact_timeout_s: float = field(
        default_factory=lambda: _float("AGENTAUS_COMPACT_TIMEOUT", 180.0)
    )
    # While the conversation still fits the window whole - it is past the compaction
    # point but not the window - the turn waits only this long for the summary and then
    # goes on uncompacted. Long enough for a cached or incremental summary to land.
    agentaus_compact_grace_s: float = field(
        default_factory=lambda: _float("AGENTAUS_COMPACT_GRACE", 20.0)
    )
    # Re-read the source after summarising to recover specifics the first pass missed.
    # Costs an extra call per chunk and is the largest single fidelity gain.
    agentaus_verify_summary: bool = field(
        default_factory=lambda: _bool("AGENTAUS_VERIFY_SUMMARY", True)
    )
    # Deprecated in favour of AGENTAUS_MAX_CONCURRENCY below, which caps every
    # bridge-initiated call rather than only summarisation. Still read when set, so an
    # existing .env keeps working. See gate.max_concurrency().
    agentaus_summary_concurrency: int = field(
        default_factory=lambda: _int("AGENTAUS_SUMMARY_CONCURRENCY", 8)
    )
    summary_concurrency_is_explicit: bool = field(
        default_factory=lambda: bool(
            os.environ.get("AGENTAUS_SUMMARY_CONCURRENCY", "").strip()
        )
    )
    # Tokens of conversation per summarisation call. Smaller means more calls, but
    # each returns faster and is far less likely to hit an origin timeout - a 32k
    # chunk took long enough that Cloudflare answered 524. Smaller chunks also raise
    # fidelity: a fact is a larger share of its chunk, so it is less likely to be
    # judged unimportant and dropped.
    agentaus_summary_chunk_tokens: int = field(
        default_factory=lambda: _int("AGENTAUS_SUMMARY_CHUNK_TOKENS", 6000)
    )

    # --- Bridge-initiated concurrency ------------------------------------------------
    # One global cap on every Agentaus call the bridge makes on its own initiative:
    # summarising, gap-checking, merging, self-review, query expansion and chunk search.
    # Global rather than per-component, because two components each capped at 6 permit
    # 12, and the number that matters is how hard the bridge hits one upstream.
    #
    # The user's own turn is deliberately NOT gated - see gate.py.
    # Stream the bridge's own helper calls instead of buffering them. A buffered call
    # holds a connection while the server composes the whole reply; a fan-out of those
    # is what saturates Agentaus. Streaming drains sooner and shows progress.
    # Off by default. Streaming a helper reply is sound in principle and returns first
    # bytes sooner, but an unattended fan-out found the failure mode: a stalled stream
    # holds its socket with nothing flowing, and the read timeout is sized for a main
    # turn, so the call sat for as long as the timeout allowed. Six of those and a batch
    # run stops making any upstream calls at all while looking perfectly healthy.
    # Enable it once the timeout below has been exercised under load.
    # On by default now that every Agentaus stream has an idle bound
    # (AGENTAUS_STREAM_IDLE_S): a silent socket is freed after 120 s instead of the read
    # timeout, and buffered calls were the ones that drew 524s (see upstream_stream).
    agentaus_stream_helpers: bool = field(
        default_factory=lambda: _bool("AGENTAUS_STREAM_HELPERS", True)
    )
    # Hard ceiling on ONE bridge-initiated call, streamed or buffered. Generous on
    # purpose: a slow call is not a failed one, and abandoning work that was still
    # coming wastes the whole call. It exists to bound a socket that will never speak
    # again, not to give up on a busy upstream - 6 abandoned calls in one run were all
    # of the second kind.
    agentaus_helper_timeout_seconds: float = field(
        default_factory=lambda: _float("AGENTAUS_HELPER_TIMEOUT", 900.0)
    )
    agentaus_max_concurrency: int = field(
        default_factory=lambda: _int("AGENTAUS_MAX_CONCURRENCY", 8)
    )
    # One adaptive limit on EVERY call to Agentaus - user turns, graph agents and the
    # bridge's own helpers alike - see throttle.py. It drops to one call at a time on a
    # 5xx, 429 or transport failure and climbs back one step at a time, never above this.
    agentaus_upstream_concurrency: int = field(
        default_factory=lambda: _int("AGENTAUS_UPSTREAM_CONCURRENCY", 10)
    )
    # The least time between two steps up, so a lucky burst does not undo a failure.
    agentaus_upstream_ramp_seconds: float = field(
        default_factory=lambda: _float("AGENTAUS_UPSTREAM_RAMP_SECONDS", 20.0)
    )
    # The adaptive limit never goes below this. A failure halves it rather than dropping it to
    # one: at one call at a time a single doomed request held the only slot for 125 s per
    # 524, and the d14 collapse fed on that.
    agentaus_upstream_floor: int = field(
        default_factory=lambda: _int("AGENTAUS_UPSTREAM_FLOOR", 2)
    )
    # Slots the bridge's own background calls (distillation, quality passes) leave to the
    # turns clients wait on, whatever the adaptive limit has narrowed to. See throttle.py.
    agentaus_upstream_foreground_reserve: int = field(
        default_factory=lambda: _int("AGENTAUS_UPSTREAM_FOREGROUND_RESERVE", 2)
    )
    # A second Agentaus server (for example rnd-02) to fail over to, with its own key and its
    # own adaptive limit - see upstreams.py. Off unless both the URL and the key are set.
    agentaus_fallback_base_url: str = field(
        default_factory=lambda: os.environ.get("AGENTAUS_FALLBACK_BASE_URL", "").strip().rstrip("/")
    )
    agentaus_fallback_path: str = field(
        default_factory=lambda: os.environ.get("AGENTAUS_FALLBACK_PATH", "").strip()
    )
    agentaus_fallback_api_key: str = field(
        default_factory=lambda: os.environ.get("AGENTAUS_FALLBACK_API_KEY", "").strip()
    )
    # The fallback server's own ceiling: a smaller server gets fewer calls at once.
    agentaus_fallback_concurrency: int = field(
        default_factory=lambda: _int("AGENTAUS_FALLBACK_CONCURRENCY", 4)
    )
    max_concurrency_is_explicit: bool = field(
        default_factory=lambda: bool(
            os.environ.get("AGENTAUS_MAX_CONCURRENCY", "").strip()
        )
    )

    # --- Office documents -----------------------------------------------------------
    # Word documents and spreadsheets are zip archives, so the bridge used to skip them
    # as binary - which meant search and zoom could not see a tender response or a
    # requirements matrix, which is where that material actually lives. LibreOffice
    # converts them with their tables intact.
    #
    # On by default: reading a .docx as noise is never the behaviour anyone wanted. Set
    # false to go back to skipping them.
    agentaus_office_extract: bool = field(
        default_factory=lambda: _bool("AGENTAUS_OFFICE_EXTRACT", True)
    )
    # Path to `soffice`. Empty means look in the usual places, then $PATH.
    soffice_path: str = field(
        default_factory=lambda: os.environ.get("AGENTAUS_SOFFICE_PATH", "").strip()
    )
    # A conversion that hangs must not hang the turn that touched the file.
    agentaus_office_timeout_seconds: float = field(
        default_factory=lambda: _float("AGENTAUS_OFFICE_TIMEOUT", 120.0)
    )

    # PDFs get their own ladder rather than going through LibreOffice, whose PDF
    # importer returns a stylesheet and a pile of GIFs where the text should be.
    agentaus_pdf_extract: bool = field(
        default_factory=lambda: _bool("AGENTAUS_PDF_EXTRACT", True)
    )
    agentaus_pdf_ocr: bool = field(
        default_factory=lambda: _bool("AGENTAUS_PDF_OCR", True)
    )
    # Below this a page is treated as having no text layer and is sent to OCR. Set from
    # the corpus: real text pages run 500+ characters, cover pages run tens.
    agentaus_pdf_min_chars_per_page: int = field(
        default_factory=lambda: _int("AGENTAUS_PDF_MIN_CHARS_PER_PAGE", 80)
    )
    # OCR costs about half a second a page. A 93-page scan is a minute, which is worth
    # it once and not worth it by accident, so it is capped and the cap is logged.
    agentaus_pdf_ocr_max_pages: int = field(
        default_factory=lambda: _int("AGENTAUS_PDF_OCR_MAX_PAGES", 40)
    )
    agentaus_pdf_dpi: int = field(
        default_factory=lambda: _int("AGENTAUS_PDF_DPI", 200)
    )
    agentaus_pdf_timeout_seconds: float = field(
        default_factory=lambda: _float("AGENTAUS_PDF_TIMEOUT", 120.0)
    )

    # --- Bridge-executed search -----------------------------------------------------
    # Agentaus is handed Grep - a regex tool - as its way of finding things, and a
    # smaller model writes a regex against a guess about what the code looks like. This
    # replaces that with a search that reads by meaning: shortlist, chunk, read every
    # chunk with a real model call, merge the hits.
    agentaus_search: bool = field(default_factory=lambda: _bool("AGENTAUS_SEARCH", True))
    # Expose Agentaus' own web search as a tool. Claude Code's WebSearch is an Anthropic
    # server-side stub with no input_schema, so it is dropped in translation and an
    # Agentaus turn otherwise has no way to search the web at all.
    # Kept on under the prompt diet: without it an Agentaus turn cannot reach the web at
    # all, and the tool costs one short schema.
    agentaus_web_search: bool = field(
        default_factory=lambda: _bool("AGENTAUS_WEB_SEARCH", True)
    )
    # Multi-angle investigation: three independent searches, and only what two of them
    # agreed on is reported as established. Slower than one search, so it is offered as
    # a separate tool rather than made the default.
    agentaus_investigate: bool = field(
        default_factory=lambda: _bool("AGENTAUS_INVESTIGATE", not _DIET)
    )
    # Zoom: read a cited passage in context. A search quotes enough to prove a fact is
    # there, not enough to paraphrase it accurately - so a model working from search
    # output alone writes "(evidence: lines 3585-3586)" where a substantive clause was
    # wanted. Observed on a real tender. Kept on under the prompt diet: it is one short
    # schema, and agentaus_search output points at it.
    agentaus_zoom: bool = field(default_factory=lambda: _bool("AGENTAUS_ZOOM", True))
    # How far either side of the cited lines to look for a section boundary.
    agentaus_zoom_radius_lines: int = field(
        default_factory=lambda: _int("AGENTAUS_ZOOM_RADIUS_LINES", 80)
    )
    # A floor on the window, in tokens. Boundary detection alone can return a
    # three-line "section" - tender and spec documents use a bold single line as a
    # sub-heading constantly - and three lines is technically a section and useless to
    # quote from. Below this, keep widening outward.
    #
    # In tokens, not lines, because lines are not a unit of size: 40 lines is 300 tokens
    # of source code and 4,000 tokens of tender prose. The line-counted version of this
    # setting, and a line-counted ceiling beside it, are what let a passage reach 25,000
    # characters and break the turn carrying it.
    agentaus_zoom_min_tokens: int = field(
        default_factory=lambda: _int("AGENTAUS_ZOOM_MIN_TOKENS", 600)
    )
    # Below this the passage is returned whole; above it, trimmed outward from the
    # citation so the nearest lines survive. There is no separate line ceiling: this is
    # the only size limit, and it is the one that matters.
    agentaus_zoom_max_tokens: int = field(
        default_factory=lambda: _int("AGENTAUS_ZOOM_MAX_TOKENS", 6000)
    )

    # --- Tool-result distillation ----------------------------------------------------
    # What exhausts the window is tool output, not conversation: one Read of a large
    # file can be most of the real headroom, and it stays in the transcript for the rest
    # of the session. Claude Code sends those results back to the bridge on the next
    # turn, so they can be condensed in flight - cached by content, so the conversation
    # prefix stays stable and the compaction cache keeps hitting.
    # OFF by default, on live evidence rather than principle. Distilling a 60k-character
    # document added a minute to one turn, and for work where the tool output IS the
    # subject - a tender document being edited, a log being read line by line -
    # condensing it destroys the thing the user asked about. It earns its place on long
    # agentic sessions that would otherwise compact; turn it on there and measure.
    agentaus_distill_results: bool = field(
        default_factory=lambda: _bool("AGENTAUS_DISTILL_RESULTS", False)
    )
    # Results smaller than this are left exactly as they are.
    agentaus_distill_threshold_tokens: int = field(
        default_factory=lambda: _int("AGENTAUS_DISTILL_THRESHOLD_TOKENS", 12000)
    )
    agentaus_distill_chunk_tokens: int = field(
        default_factory=lambda: _int("AGENTAUS_DISTILL_CHUNK_TOKENS", 4000)
    )
    # Distil only once a request is this share of the way to the compaction point.
    # Distillation exists to keep a conversation from reaching compaction; below this
    # there is nothing for it to save, and every condensation is a slow model call made
    # before the turn's own. Measured 2 Dec 2026 after the window went to 900k: a
    # 254k-token conversation spent 10 min 48 s condensing 15 results, one at a time,
    # to save ~1,822 tokens (0.7%), then answered in 39 s. 0 distils every request.
    agentaus_distill_from_share: float = field(
        default_factory=lambda: _float("AGENTAUS_DISTILL_FROM_SHARE", 0.5)
    )
    # A result whose condensation failed (a 524, a timeout) is sent raw, and not tried
    # again for this long. Retried every turn, the same 125 s failure was paid on three
    # turns in a row for one result.
    agentaus_distill_retry_after_seconds: float = field(
        default_factory=lambda: _float("AGENTAUS_DISTILL_RETRY_AFTER", 900.0)
    )
    # How long one turn waits for condensations still running. What is not ready by then
    # is sent raw this turn (compaction and clipping still make it fit) and keeps being
    # condensed for the next turn, even if this one is cancelled. Measured 7-8 Dec 2026:
    # a session that crossed the floor with ~370 chunk calls to make was cut at 900 s on
    # every turn, threw the work away, and was re-sent 14 times. 0 waits for all of it.
    agentaus_distill_turn_budget_seconds: float = field(
        default_factory=lambda: _float("AGENTAUS_DISTILL_TURN_BUDGET", 45.0)
    )
    # Start condensing in the background - without waiting - once a request is this share
    # of the way to the distillation floor, so the cache fills a few results per turn and
    # the turn that crosses the floor finds them ready. 0 turns warming off.
    agentaus_distill_warm_share: float = field(
        default_factory=lambda: _float("AGENTAUS_DISTILL_WARM_SHARE", 0.5)
    )

    # --- Truncated tool output -------------------------------------------------------
    # When a tool produces more than the client will carry, Claude Code saves the whole
    # output to a file and passes a 2 KB preview. Sensible for a client, terrible for a
    # model: one observed session surveyed a repository from 2 KB of a 1.6 MB listing and
    # invented the rest. The bridge runs on the same machine and reads the file.
    agentaus_restore_persisted: bool = field(
        default_factory=lambda: _bool("AGENTAUS_RESTORE_PERSISTED", True)
    )
    # Ceiling on what is read back. Beyond this the caller is told to narrow the command.
    agentaus_restore_max_bytes: int = field(
        default_factory=lambda: _int("AGENTAUS_RESTORE_MAX_BYTES", 400_000)
    )
    # The most of the context window everything restored in one request may take. Measured
    # (d12 c1913): a 705 KB `ls -R` was restored to 400 KB, the request never fitted the
    # window again, and the main loop died with the graph's result unread.
    agentaus_restore_window_share: float = field(
        default_factory=lambda: _float("AGENTAUS_RESTORE_WINDOW_SHARE", 0.15)
    )

    # --- Tool ledger -----------------------------------------------------------------
    # Derived from the conversation, never stored, and costs no Agentaus calls. Built
    # from the pre-compaction message list on purpose: the calls that fall out of the
    # window are exactly the ones the model forgets it already made.
    agentaus_tool_ledger: bool = field(
        default_factory=lambda: _bool("AGENTAUS_TOOL_LEDGER", True)
    )
    agentaus_tool_ledger_limit: int = field(
        default_factory=lambda: _int("AGENTAUS_TOOL_LEDGER_LIMIT", 40)
    )
    # Put the notes that change on every call - the ledger and task list above, the finish
    # nudges, the plan once it joins mid-turn - after the newest message instead of in the
    # system prompt, so consecutive calls of a tool loop share their prompt prefix and
    # Agentaus' prompt cache covers it. Measured: with the notes in the system prompt the
    # median call had 18% of its prompt cached, and a call took 4.7 s at the median with
    # under 5k uncached tokens against 19.5 s with 100-200k. Not applied to ultracode
    # (graph) turns. See tail_notes.py. False restores the system-prompt placement.
    agentaus_stable_prefix: bool = field(
        default_factory=lambda: _bool("AGENTAUS_STABLE_PREFIX", True)
    )
    # Tokens of file content per search call. Agentaus's window is large and a helper
    # call carries no system prompt, so most of that window was going unused - and the
    # cost of NOT using it is not latency, it is call volume. Measured on an 89,579-token
    # tender document, searching for facts known to be in it:
    #
    #    8000 tok  ->  25s, 10 calls, 2676 chars of evidence, 5/5 facts found
    #   48000 tok  ->  23s,  4 calls, 1782 chars,             5/5 facts found
    #
    # Same wall-clock and same recall for 60% fewer calls. That matters because the real
    # failure mode is saturating Agentaus: three concurrent searches at 8k queue ~30
    # requests behind a cap of 6 and the whole run stalls, which is how a batch job came
    # to make no progress at all. Bigger chunks quote less back per hit, so this is a
    # trade - but fewer, larger requests are markedly kinder to a busy upstream.
    agentaus_search_chunk_tokens: int = field(
        default_factory=lambda: _int("AGENTAUS_SEARCH_CHUNK_TOKENS", 48000)
    )
    # Ceiling on calls for one search. Truncation is reported in the result and logged -
    # a silent cap reads as full coverage, which is worse than a stated partial one.
    agentaus_search_max_chunks: int = field(
        default_factory=lambda: _int("AGENTAUS_SEARCH_MAX_CHUNKS", 120)
    )
    # Answer identifier lookups by word-boundary regex instead of model calls. A query
    # that names an exact identifier - `dropped_names`, `HttpClient` - used to spend a
    # query-expansion call, an outline call and several excerpt calls on what a regex
    # finds in one pass. Measured on 10 real identifier queries: 9/10 right either way,
    # 105 s on against 566 s off. It answers only when every name has a definition in the
    # tree and is rare enough that a regex cannot be lying about coverage.
    agentaus_search_literal_fast: bool = field(
        default_factory=lambda: _bool("AGENTAUS_SEARCH_LITERAL_FAST", True)
    )
    # Soft deadline for one search's excerpt reads, in seconds. The search keeps the
    # excerpts that already answered and reports the rest rather than losing everything
    # to the tool timeout. 0 turns the soft deadline off.
    agentaus_search_soft_deadline_seconds: float = field(
        default_factory=lambda: _float("AGENTAUS_SEARCH_SOFT_DEADLINE", 180.0)
    )
    # Once half the excerpts are in, a straggler gets this many times the first excerpt's
    # time (but never less than 30 s from the start) before the search stops waiting. 0 = off.
    agentaus_search_straggler_factor: float = field(
        default_factory=lambda: _float("AGENTAUS_SEARCH_STRAGGLER_FACTOR", 3.0)
    )
    # A straggler is never cut off sooner than this after the last excerpt got a slot.
    # Early answers are often cheap NONEs, and one Agentaus read takes about 30 s at the
    # median. Measured: 90 s cut half as many searches short but scored lower (F1 0.708 vs
    # 0.751 on answered questions, 7 vs 6 failures of 24), so the default stays at 30 s.
    agentaus_search_straggler_floor_seconds: float = field(
        default_factory=lambda: _float("AGENTAUS_SEARCH_STRAGGLER_FLOOR", 30.0)
    )
    # Below this many shortlisted files, distrust the shortlist and read everything.
    # This is the case a keyword prefilter gets wrong: the words simply are not there.
    agentaus_search_min_candidates: int = field(
        default_factory=lambda: _int("AGENTAUS_SEARCH_MIN_CANDIDATES", 3)
    )
    # Ceiling on files one search will read. The shortlist is ranked, so this keeps the
    # best-matching ones. Measured live: without it a loose expansion shortlisted 21 of
    # 40 files and the search took 75 seconds.
    # Aim before reading: build a free outline of the candidate files, spend ONE call
    # asking which sections matter, then read only those. The outline costs no upstream
    # request at all, and on a 434 KB tender response it is 9,276 tokens of structure
    # standing in for 89,579 tokens of content.
    #
    # This is symbol indexing applied to the corpus that is actually here. A Tree-sitter
    # index answers "where is this function defined" without a fan-out, and answers
    # nothing about a tender response, which has no functions in it. Documents have
    # headings; those are the addressable structure.
    agentaus_search_outline_first: bool = field(
        default_factory=lambda: _bool("AGENTAUS_SEARCH_OUTLINE_FIRST", True)
    )
    # Sections one aimed search will read. Beyond this it is cheaper to read everything.
    # Tokens per aimed section. Deliberately NOT the chunk size: a chunk is sized to
    # cover a whole file in a few reads, and a section is a passage around one citation.
    # Reusing the chunk budget here made the first window swallow the file and every
    # later pick get skipped as overlapping, so an aimed search read one chunk where an
    # unaimed one read eleven - the opposite of the point.
    agentaus_search_section_tokens: int = field(
        default_factory=lambda: _int("AGENTAUS_SEARCH_SECTION_TOKENS", 3000)
    )
    agentaus_search_max_sections: int = field(
        default_factory=lambda: _int("AGENTAUS_SEARCH_MAX_SECTIONS", 8)
    )
    agentaus_search_max_candidates: int = field(
        default_factory=lambda: _int("AGENTAUS_SEARCH_MAX_CANDIDATES", 12)
    )
    agentaus_search_max_file_bytes: int = field(
        default_factory=lambda: _int("AGENTAUS_SEARCH_MAX_FILE_BYTES", 1024 * 1024)
    )
    # The same cap is wrong for documents, because their size on disk is mostly images.
    # Measured on one corpus: 27 documents were excluded for being "too large", among
    # them a 93-page tender response of 1.3 MB whose text is 244k characters, and a
    # 16.7 MB PowerPoint holding a few thousand. The byte cap exists to stop the bridge
    # slurping a giant blob; for these formats it excluded exactly the richest files.
    # Extraction bounds the text on its own and the result is cached, so the raw size is
    # simply not the quantity worth limiting here.
    # An inventory costs a directory walk and no model calls, so there is no reason to
    # turn it off except to reproduce the behaviour without it.
    agentaus_inventory: bool = field(
        default_factory=lambda: _bool("AGENTAUS_INVENTORY", True)
    )
    agentaus_search_max_document_bytes: int = field(
        default_factory=lambda: _int("AGENTAUS_SEARCH_MAX_DOCUMENT_BYTES", 25 * 1024 * 1024)
    )
    # Colon-separated directories the search may read. Empty confines the bridge to the
    # working directory the request named (falling back to the bridge process's own cwd
    # when none was named) plus the bridge's skill library - NOT to any absolute path.
    # Set it to specific roots to widen or pin that.
    agentaus_search_roots: str = field(
        default_factory=lambda: os.environ.get("AGENTAUS_SEARCH_ROOTS", "").strip()
    )
    # Ceiling on how many files one walk may return. A search pointed at a home directory
    # or /Applications otherwise enumerates every document inside every app bundle, and
    # each one is a LibreOffice or OCR conversion. Observed: one search spent 90 minutes
    # converting installer RTFs and licence PDFs. The cap is announced in the result.
    agentaus_search_max_files: int = field(
        default_factory=lambda: _int("AGENTAUS_SEARCH_MAX_FILES", 5000)
    )
    # Wall-clock ceiling on ONE bridge-executed tool call (search, inventory, zoom,
    # investigate, web search). Measured tools run 8s median and 256s at worst; this is
    # set well above that so it only fires on a runaway. When it fires the model gets a
    # tool result saying so, and the turn carries on. 0 disables.
    agentaus_tool_timeout_seconds: float = field(
        default_factory=lambda: _float("AGENTAUS_TOOL_TIMEOUT", 480.0)
    )
    # Converted document text kept in memory, in characters. Least recently used goes
    # first. Unbounded, a walk over a large tree held every document it ever touched.
    agentaus_document_cache_chars: int = field(
        default_factory=lambda: _int("AGENTAUS_DOCUMENT_CACHE_CHARS", 64 * 1024 * 1024)
    )
    # How many rounds of bridge-executed tool calls one turn may run before the answer
    # has to stand. Stops a model that keeps searching from never replying.
    # 3 was chosen when search was the only bridge tool. A real workflow is now search,
    # then a zoom per citation, then the answer - and a zoom costs a round despite being
    # free (no model call, returned verbatim). Observed live: an evidence review died at
    # zoom, search, zoom with the work half done. The runaway protection that matters is
    # that every round needs the model to emit another tool call.
    agentaus_tool_rounds: int = field(
        default_factory=lambda: _int("AGENTAUS_TOOL_ROUNDS", 12)
    )
    # Rounds spent telling the model a tool it named does not exist. Counted separately
    # from tool rounds on purpose: a correction is the bridge fixing its upstream's
    # mistake, and charging it to the budget for real work is what made a live turn run
    # out of rounds before it could answer.
    agentaus_correction_rounds: int = field(
        default_factory=lambda: _int("AGENTAUS_CORRECTION_ROUNDS", 3)
    )
    # A client tool call that repeats the newest this-many identical calls, which all returned
    # the same result, is refused with a correction instead of being run again; once the
    # correction rounds are spent it is dropped. 0 turns it off. See repeat_guard.py.
    agentaus_repeat_limit: int = field(
        default_factory=lambda: _int("AGENTAUS_REPEAT_LIMIT", 2)
    )
    # A polling loop's older short results are stubbed to one line each once the same call
    # has run this many times, so a long watch stops crowding the context window. 0 turns
    # it off. See poll_compact.py.
    agentaus_poll_compact: int = field(
        default_factory=lambda: _int("AGENTAUS_POLL_COMPACT", 3)
    )

    # --- Finishing the job (finish.py) -------------------------------------------------
    # Before a main-loop turn ends on prose: re-ask when a requested file does not exist,
    # code was changed and nothing ran since, the last test run still failed, or - once -
    # to check the work against the request's own enumerated items and named spec.
    # Structural checks, so no model call to decide; one call only when one fires.
    agentaus_finish_gate: bool = field(
        default_factory=lambda: _bool("AGENTAUS_FINISH_GATE", True)
    )
    # The checklist re-ask is off by default: measured on three hard tasks already solved,
    # it added 1.6-3.7 min each (2-5 more requests) and changed no score.
    agentaus_finish_checklist: bool = field(
        default_factory=lambda: _bool("AGENTAUS_FINISH_CHECKLIST", False)
    )
    # After this many tool calls in a turn without writing a file the request asked for,
    # the system prompt says to write it now. 0 turns it off - the default, because
    # augment.write_now_note already says the same after WRITE_NOW_AFTER_CALLS calls, and
    # two notes saying it would only add weight.
    agentaus_deliverable_nudge_calls: int = field(
        default_factory=lambda: _int("AGENTAUS_DELIVERABLE_NUDGE_CALLS", 0)
    )
    # Once the turn has written a large file, the system prompt asks for Edits to it
    # rather than whole-file rewrites (each one minutes of generation on Agentaus).
    agentaus_rewrite_nudge: bool = field(
        default_factory=lambda: _bool("AGENTAUS_REWRITE_NUDGE", True)
    )

    # Trim what the bridge and Claude Code send Agentaus: a short operating block in place
    # of the long notes, no tool-selection or routing sections, capped tool descriptions,
    # and the Claude Code sections that do not apply to this model. See diet.py.
    agentaus_prompt_diet: bool = field(default_factory=lambda: _DIET)

    # --- Decoding --------------------------------------------------------------------
    # Sampling temperature sent with every main-loop request. Empty = send none, so
    # Agentaus uses its own default. "client" forwards whatever temperature Claude Code
    # asked for. Helper calls (planner, review, classifiers) are not affected.
    agentaus_temperature: str = field(
        default_factory=lambda: os.environ.get("AGENTAUS_TEMPERATURE", "0.2").strip()
    )
    # Nucleus sampling for main-loop requests. Empty = send none.
    agentaus_top_p: str = field(
        default_factory=lambda: os.environ.get("AGENTAUS_TOP_P", "").strip()
    )

    # --- Synthesised thinking --------------------------------------------------------
    # Agentaus has no native thinking, so it acts before it plans. The bridge runs one
    # planning call first and feeds the result into the answer call.
    agentaus_thinking: bool = field(default_factory=lambda: _bool("AGENTAUS_THINKING", True))
    # Show the plan as a real thinking block. Turn off if the client mishandles an
    # unsigned one; the plan is then folded into the answer call without being shown.
    agentaus_thinking_visible: bool = field(
        default_factory=lambda: _bool("AGENTAUS_THINKING_VISIBLE", True)
    )
    # Write the plan beside the turn's first call instead of before it, and carry it in every
    # later request of the turn. The first call no longer waits 8-57 s for the planner. See
    # plans.py. False restores the old order: plan first, then one planned call.
    agentaus_plan_async: bool = field(
        default_factory=lambda: _bool("AGENTAUS_PLAN_ASYNC", True)
    )
    # How long the turn's second request (the first after a tool result) may wait for a plan
    # still being written; later requests never wait. 0: never wait. Was 30: measured on the
    # live log, 25 waits had p50 8.5 s, p90 23.6 s, max 30 s - the tail was the planner
    # queued behind other calls, not writing. 10 keeps the median wait whole and caps the
    # tail; a plan that misses it joins a later call, which (with AGENTAUS_STABLE_PREFIX)
    # no longer costs the cached prefix.
    agentaus_plan_wait_seconds: float = field(
        default_factory=lambda: _float("AGENTAUS_PLAN_WAIT_SECONDS", 10.0)
    )

    # --- Agentaus compensation ------------------------------------------------------
    # Applied ONLY to Agentaus turns. Claude models keep default Claude Code behaviour:
    # the compensation exists for a specific capability gap, and adding it where there
    # is no gap would only cost latency.
    #
    # Supplement Claude Code's system prompt with operating notes aimed at the failure
    # modes actually observed from Agentaus - repeated tool calls, guessing at APIs,
    # happy-path-only code, editing before planning.
    agentaus_guidance: bool = field(
        default_factory=lambda: _bool("AGENTAUS_GUIDANCE", True)
    )
    # Skill and subagent routing: put each project skill's description back into the
    # listing (Claude Code 2.1.281 sends project skills by bare name), add a Markdown
    # "if this -> use that" section for every skill and agent type offered, and have the
    # planner name the skill it will load. Opus picks skills from bare names; Agentaus
    # did not load one in any baseline run.
    agentaus_skill_routing: bool = field(
        default_factory=lambda: _bool("AGENTAUS_SKILL_ROUTING", not _DIET)
    )
    # A subagent follows its session: started from an Agentaus session it runs on Agentaus,
    # from a Claude session on Claude. Off, a subagent goes by the model id Claude Code
    # gives it - which, for a session on `agentaus`, is a Claude model.
    # Offer the bridge's own skill library (agentaus_bridge/skill_library, adapted from
    # Anthropic's Apache-2.0 plugins) to Agentaus in every project, and answer `Skill`
    # calls for it in the bridge. Claude sessions never see these.
    agentaus_skill_library: bool = field(
        default_factory=lambda: _bool("AGENTAUS_SKILL_LIBRARY", not _DIET)
    )
    agentaus_subagents_follow_session: bool = field(
        default_factory=lambda: _bool("AGENTAUS_SUBAGENTS_FOLLOW_SESSION", True)
    )
    # Send every subagent to Agentaus, whatever session started it or model it names. Off by
    # default: following the session already keeps an Agentaus session's subagents there, and
    # a Claude session's subagents should stay on Claude. On for anyone who wants subagents
    # never to spend Claude usage, including after a bridge restart forgets the sessions.
    agentaus_subagents_only: bool = field(
        default_factory=lambda: _bool("AGENTAUS_SUBAGENTS_ONLY", False)
    )
    # Teach an Agentaus main loop to fan independent parts of a task out to background
    # `Agent` helpers, as Opus does: one helper per part, all started in one reply, each
    # with a short `description` (its row in Claude Code's agent map). Measured before this
    # (17 Dec 2026): 8 of 146 Agentaus sessions called `Agent` at all. See
    # augment.PARALLEL_AGENTS_GUIDANCE.
    agentaus_parallel_agents: bool = field(
        default_factory=lambda: _bool("AGENTAUS_PARALLEL_AGENTS", True)
    )
    # Run one of the bridge's agent graphs in place of the script Agentaus writes for a
    # `Workflow` call. See agentaus_bridge/graph.py. On by default for the dynamic graph,
    # on evidence: across five tasks it averaged 0.64 against 0.57 for Agentaus's own
    # workflow, with its gains on code - two bug-fix tasks from 0.57 to 0.88 and 0.14 to
    # 0.50. The fixed graph averaged 0.45. See docs/design/ultracode.md.
    agentaus_workflow_graph: bool = field(
        default_factory=lambda: _bool("AGENTAUS_WORKFLOW_GRAPH", True)
    )
    # How many of the graph's agents may run at once. Agentaus starts answering 524s past
    # about eight concurrent sessions, so lower it when several graphs run together.
    # Run the FIXED graph for tasks that change code too. Off by default, on evidence: on
    # code it lost to Agentaus's own workflow (ten functions in one file: 0.30-0.50 against
    # 0.80). The dynamic graph is not restricted - code is where it gains most.
    # Which graph runs when AGENTAUS_WORKFLOW_GRAPH is on: "dynamic" (planners decide the
    # shape of the work, in Markdown; graphs/dynamic.js) or "fixed" (graphs/solve.js).
    agentaus_graph_kind: str = field(
        default_factory=lambda: os.environ.get("AGENTAUS_GRAPH_KIND", "dynamic").strip().lower() or "dynamic"
    )
    agentaus_graph_for_code: bool = field(
        default_factory=lambda: _bool("AGENTAUS_GRAPH_FOR_CODE", False)
    )
    agentaus_graph_width: int = field(
        default_factory=lambda: _int("AGENTAUS_GRAPH_WIDTH", 8)
    )
    # How long, in seconds, a graph agent may run before its next request is sent with no
    # tools and an instruction to report. Measured: agents the graph had stopped waiting for
    # kept editing files 15+ minutes later. The writer roles (assemble, fix) get the second.
    agentaus_graph_agent_max_s: int = field(
        default_factory=lambda: _int("AGENTAUS_GRAPH_AGENT_MAX_S", 720)
    )
    agentaus_graph_writer_max_s: int = field(
        default_factory=lambda: _int("AGENTAUS_GRAPH_WRITER_MAX_S", 1500)
    )
    # The dynamic graph's budget for solve, merge and check, in seconds (args.budget_ms).
    # Measured (d12): on the graph's 3,600 s default a workflow ran 4,076-4,525 s, and a
    # whole run with its main loop did not fit inside 2 hours. 45 minutes leaves room.
    agentaus_graph_budget_s: int = field(
        default_factory=lambda: _int("AGENTAUS_GRAPH_BUDGET_S", 2700)
    )
    # The hard end for the whole graph (args.total_ms), less the session's time already spent
    # when the bridge knows it. Measured (d13 c1913): stragglers held a graph past the 7,200 s
    # kill and nothing it had decided reached the project.
    agentaus_graph_total_s: int = field(
        default_factory=lambda: _int("AGENTAUS_GRAPH_TOTAL_S", 5400)
    )
    # A graph agent this far past its limit gets "(out of time)" from the bridge, with no
    # upstream call: the graph has stopped waiting, and the agent still holds a harness slot.
    # Measured (d13, d14): stuck agents ran 68-81 min before Claude Code failed them.
    agentaus_graph_give_up_s: int = field(
        default_factory=lambda: _int("AGENTAUS_GRAPH_GIVE_UP_S", 300)
    )
    # Check a graph main loop's .py edits still import (see import_guard.py).
    agentaus_import_guard: bool = field(
        default_factory=lambda: _bool("AGENTAUS_IMPORT_GUARD", True)
    )
    # Repair an Edit's old_string against the file on disk (see repair.repair_edit).
    agentaus_edit_repair: bool = field(
        default_factory=lambda: _bool("AGENTAUS_EDIT_REPAIR", True)
    )
    # Put a Read ahead of an Edit/Write the client would refuse as unread or changed since
    # read (see read_first.py).
    # Say in an Edit's result when it left a name undefined in a Python function (see
    # name_check.py).
    agentaus_name_check: bool = field(
        default_factory=lambda: _bool("AGENTAUS_NAME_CHECK", True)
    )
    agentaus_read_first: bool = field(
        default_factory=lambda: _bool("AGENTAUS_READ_FIRST", True)
    )
    # Who a commit written on an Agentaus turn credits, as `Name <email>`. Claude Code asks
    # an unknown model for `Co-Authored-By: Claude Code <noreply@anthropic.com>`; the bridge
    # swaps in this one. GitHub credits the account the email is verified on. Empty leaves
    # Claude Code's line alone.
    agentaus_coauthor: str = field(
        default_factory=lambda: os.environ.get(
            "AGENTAUS_COAUTHOR", "Agentaus <theteam@trellisdata.com>").strip()
    )
    # Have the model review its own answer and revise it when defects are found.
    # "What is wrong with this?" is a much easier question for a smaller model than
    # getting it right first time, which is what makes the extra round trip pay.
    # Check an answer against the tools the turn actually ran. This is the pass ordinary
    # self-review cannot be - the reviewer sees the ledger of executed calls, so "you
    # claim this about a file you never opened" is checkable rather than a guess. It runs
    # on exactly the turns review has to sit out, which is where claims outrun evidence.
    # Check that Python in an answer actually parses. Costs nothing to detect - ast.parse
    # decides it - and one round trip to fix. The review pass is asked "is this correct",
    # which needs a model and which passed a mismatched bracket; "does this parse" needs
    # no model and is never a matter of opinion.
    agentaus_syntax_check: bool = field(
        default_factory=lambda: _bool("AGENTAUS_SYNTAX_CHECK", True)
    )
    agentaus_grounding_check: bool = field(
        default_factory=lambda: _bool("AGENTAUS_GROUNDING_CHECK", True)
    )
    # Check and rewrite in one call: "GROUNDED", or "REVISED" and the reissued answer. False
    # restores the two-call form (verdict, then a rewrite when it found gaps).
    # Start the answer's grounding check (or review) beside the stall/refusal check instead
    # of after it; cancelled when the verdict sends the turn back to the model.
    agentaus_overlap_checks: bool = field(
        default_factory=lambda: _bool("AGENTAUS_OVERLAP_CHECKS", True)
    )
    agentaus_grounding_one_pass: bool = field(
        default_factory=lambda: _bool("AGENTAUS_GROUNDING_ONE_PASS", True)
    )
    agentaus_self_review: bool = field(
        default_factory=lambda: _bool("AGENTAUS_SELF_REVIEW", True)
    )
    # Offer Agentaus a `run_tools` tool whose argument is a list of tool uses, beside the
    # tools themselves, so one reply can carry several calls. Its API returns at most one
    # tool call per response and drops the rest. See batching.py.
    agentaus_batch_tools: bool = field(
        default_factory=lambda: _bool("AGENTAUS_BATCH_TOOLS", True)
    )
    # Review and grounding run on agent turns only - requests that offer tools. Claude
    # Code's own utility calls offer none: the end-of-turn classifier that decides
    # whether to notify you, title and summary generation. Each wants a short answer in
    # an exact shape, and the review pass was observed rewriting the classifier's
    # one-word verdict into a 3,951-character essay, twice, for 38 seconds a turn.
    # true restores reviewing tool-less requests, for a harness that sends bare prompts.
    agentaus_review_toolless: bool = field(
        default_factory=lambda: _bool("AGENTAUS_REVIEW_TOOLLESS", False)
    )
    # Answers shorter than this skip the review: they are usually acknowledgements.
    agentaus_review_min_chars: int = field(
        default_factory=lambda: _int("AGENTAUS_REVIEW_MIN_CHARS", 200)
    )

    # How many times to recompact and retry when Agentaus itself rejects the prompt
    # as too long. Preferred over refusing on our own estimate: the API states its real
    # limit in the rejection, which is better evidence than anything computed here.
    agentaus_fit_attempts: int = field(
        default_factory=lambda: _int("AGENTAUS_FIT_ATTEMPTS", 3)
    )
    # How much tighter each retry aims. 0.6 shrinks fast enough to converge in a few
    # attempts without discarding far more of the conversation than necessary.
    agentaus_fit_shrink: float = field(
        default_factory=lambda: _float("AGENTAUS_FIT_SHRINK", 0.6)
    )

    # --- Agentaus Doc Hub (doc_hub.py) ----------------------------------------------
    # Index the session's codebase, the page captures under <dir>/pages and helpers'
    # reports in Agentaus Doc Hub datasets, in the background, and offer the
    # `agentaus_doc_hub` tool that searches them. false turns all of it off: no sync, no
    # tool, no overview for the agent graph.
    agentaus_doc_hub: bool = field(default_factory=lambda: _bool("AGENTAUS_DOC_HUB", True))
    # Where the sync state (state.json) and the page captures (pages/) live.
    agentaus_doc_hub_dir: str = field(default_factory=lambda: os.path.expanduser(
        os.environ.get("AGENTAUS_DOC_HUB_DIR", "").strip() or "~/.agentaus-bridge/doc-hub"))
    # A codebase (or the pages folder) is checked for changes at most this often.
    agentaus_doc_hub_resync_minutes: float = field(
        default_factory=lambda: _float("AGENTAUS_DOC_HUB_RESYNC_MINUTES", 30.0)
    )
    # How long to keep polling an upload's ingest. Measured (17 Dec 2026): uploads sat in
    # `pending` for 12-14 minutes before a batch picked them up.
    agentaus_doc_hub_ingest_timeout_minutes: float = field(
        default_factory=lambda: _float("AGENTAUS_DOC_HUB_INGEST_TIMEOUT_MINUTES", 60.0)
    )
    # Files larger than this are not uploaded: generated or vendored, as a rule.
    agentaus_doc_hub_max_file_kb: int = field(
        default_factory=lambda: _int("AGENTAUS_DOC_HUB_MAX_FILE_KB", 256)
    )

    # --- misc ---------------------------------------------------------------------
    log_level: str = field(default_factory=lambda: os.environ.get("BRIDGE_LOG_LEVEL", "info"))
    # The service's log file (the installer's), rotated past BRIDGE_LOG_MAX_MB with
    # BRIDGE_LOG_BACKUPS old copies kept - only when stderr really is this file. See
    # log_files.py. BRIDGE_LOG_MAX_MB=0 turns rotation off.
    log_file: str = field(default_factory=lambda: os.environ.get(
        "BRIDGE_LOG_FILE",
        os.path.join(os.environ.get("TEMP") or os.environ.get("TMP") or os.path.expanduser("~"),
                     "agentaus-bridge.log") if os.name == "nt" else "/tmp/agentaus-bridge.log"))
    log_max_mb: float = field(default_factory=lambda: _float("BRIDGE_LOG_MAX_MB", 20.0))
    log_backups: int = field(default_factory=lambda: _int("BRIDGE_LOG_BACKUPS", 5))
    log_bodies: bool = field(default_factory=lambda: _bool("BRIDGE_LOG_BODIES", False))
    # How much of a body to log. The old fixed 4000 was shorter than the system prompt
    # the bridge builds, so the interesting part - the tool list and the tool_selection
    # block - fell off the end of exactly the line you were reading the log to see.
    log_body_chars: int = field(
        default_factory=lambda: _int("BRIDGE_LOG_BODY_CHARS", 20000)
    )
    # Optional shared secret clients must present. Leave empty for localhost use.
    bridge_token: str = field(default_factory=lambda: os.environ.get("BRIDGE_TOKEN", ""))

    def routes_to_agentaus(self, model: str) -> bool:
        if self.force_all_to_agentaus:
            return True
        lowered = (model or "").lower()
        return any(marker in lowered for marker in self.agentaus_model_markers)

    @property
    def agentaus_url(self) -> str:
        return f"{self.agentaus_base_url}{self.agentaus_path}"

    @property
    def agentaus_fallback_url(self) -> str:
        """The fallback server's completions URL, or "" when failover is off (no URL or no key)."""
        if not (self.agentaus_fallback_base_url and self.agentaus_fallback_api_key):
            return ""
        return f"{self.agentaus_fallback_base_url}{self.agentaus_fallback_path or self.agentaus_path}"

    def compact_fraction(self, limit: int) -> float:
        """The fraction of `limit` at which to compact.

        `agentaus_compact_at` is in tokens, but compaction works in fractions so that a
        retry with a tightened target (context_window._fit_to_window's `scale`) moves the
        trigger with it. When the window in force is no larger than the compact point - a
        smaller limit learned from Agentaus, or AGENTAUS_MAX_INPUT_TOKENS set low - the
        configured proportion is kept instead, so compaction still fires before the edge.
        """
        if self.compact_threshold_is_explicit:
            return self.agentaus_compact_threshold
        if limit > 0 and 0 < self.agentaus_compact_at < limit:
            return self.agentaus_compact_at / limit
        return AGENTAUS_COMPACT_AT / AGENTAUS_CONTEXT_WINDOW

    def distill_from(self, limit: int) -> int:
        """The request size, in tokens, below which tool results are not distilled.

        A share of the compaction point, so it moves with the window and with a retry's
        tightened target. 0 - distil every request - when the window is unknown or the
        share is not positive.
        """
        if limit <= 0 or self.agentaus_distill_from_share <= 0:
            return 0
        return int(limit * self.compact_fraction(limit) * self.agentaus_distill_from_share)


settings = Settings()
