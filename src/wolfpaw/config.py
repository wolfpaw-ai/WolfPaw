"""Application config. Read from env vars (and `.env` for local dev).

Step 1 carries only what the foundation needs (env, log level, model IDs,
service URLs, feature flags). Later steps add credentials, channel tokens,
provider keys.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_prefix="WOLFPAW_",
    )

    env: str = "dev"
    log_level: str = "INFO"

    # Per-agent model IDs (implementation_plan.md §11)
    model_triage: str = "claude-haiku-4-5"
    model_quick: str = "claude-haiku-4-5"
    model_planner: str = "claude-sonnet-4-6"
    model_planner_opus: str = "claude-opus-4-7"
    model_executor: str = "claude-sonnet-4-6"
    model_post_evaluator: str = "claude-haiku-4-5"

    # Output-token ceiling for every model call that doesn't override it.
    # This is not just a length cap on prose: a tool call's arguments are
    # generated as output tokens too, so a `write_doc` whose content is a
    # multi-page document has to fit inside this budget or the tool_use block
    # is truncated mid-JSON. The old value of 1024 silently broke any tool
    # call carrying a real document.
    model_max_tokens: int = 8192

    # Model-call tracing → `model_call_logs`. On by default: this is the only
    # record of *failed* calls, which `token_usage` never sees.
    trace_sink_enabled: bool = True
    # Per-call cap on stored request+response payload bytes. Anything longer is
    # clipped and the row is flagged `truncated`. Keeps one pathological
    # 500k-token prompt from dominating the table.
    trace_payload_max_bytes: int = 64_000
    # Retention for the fat payload rows, in days. Metering rows in
    # `token_usage` are unaffected and keep their own (much longer) lifetime.
    # Enforced by dropping whole monthly partitions, so the effective cutoff
    # rounds up to the end of the month containing `now - N days`.
    trace_retention_days: int = 14

    database_url: str = "postgresql://localhost/wolfpaw"
    redis_url: str = "redis://localhost:6379/0"

    # Background workers (step 23). When enabled, fire-and-forget work
    # (thread compaction, Tasks, Telegram + Slack inbound dispatch) goes
    # to a Redis-backed arq queue and is run by the worker process from
    # `wolfpaw.workers.arq_app`. When disabled (the dev default), the
    # same code paths fall back to `asyncio.create_task` inside the
    # caller's event loop — so a fresh checkout works without Redis.
    # The web channel always runs in-process (SSE streams require it).
    workers_enabled: bool = False
    workers_redis_max_connections: int = 20

    # Sleep Cycle (step 26). Periodic maintenance: re-score old plans
    # against current Post-Evaluator prompts, consolidate near-duplicate
    # emitted skills, garbage-collect threads that never accumulated any
    # messages. Opt-in (default off) because each operation costs tokens
    # (re-scoring) or makes user-visible changes (skill supersession).
    # The cron fires only when the worker is running AND this flag is
    # true, on Sunday 03:00 UTC (tune the cron schedule in arq_app.py).
    # Manual / one-shot runs go through `enqueue_sleep_cycle()`.
    sleep_cycle_enabled: bool = False
    # How many of the oldest scored plans to re-evaluate per run.
    # Bounded so a single cycle's Haiku spend is predictable.
    sleep_cycle_rescore_batch: int = 20
    # Cosine threshold for merging two user-emitted skills. Higher than
    # the emit-time dedup threshold (0.85) because post-hoc consolidation
    # is destructive (soft-delete via superseded_by_skill_id); we want
    # high confidence the two skills really cover the same task.
    sleep_cycle_dedup_threshold: float = 0.92
    # Threads with zero messages older than this many days get
    # garbage-collected. Empty threads come from `/reset` followed by
    # the user never returning, or a channel-link mishap.
    sleep_cycle_orphan_thread_age_days: int = 30

    # Schedules. A per-minute dispatcher (workers/jobs/dispatch_schedules.py)
    # turns due `schedules` rows into Tasks. The cron is always registered on
    # the worker; flipping this flag enables the dispatch without redeploying
    # (mirrors sleep_cycle). Off by default because scheduled tasks re-run the
    # agent pipeline — that's recurring token spend the operator should opt in
    # to. Min interval is the dispatch granularity floor (the cron fires once
    # a minute, so anything finer can't be honored).
    schedules_enabled: bool = False
    schedules_dispatch_batch: int = 50
    schedules_min_interval_seconds: int = 60

    # Auth
    secret_key: str = "dev-only-secret-CHANGE-ME-in-non-dev-envs"
    magic_link_ttl_minutes: int = 15
    session_ttl_days: int = 30
    session_cookie_name: str = "wp_session"
    email_backend: str = "console"            # "console" | "ses"
    web_base_url: str = "http://localhost:3000"

    # SES (used only when email_backend == "ses"). Credentials come from the
    # standard AWS chain — on EC2 that means an instance role, so nothing
    # secret has to live in .env. `ses_from_email` must be an address (or
    # be under a domain) you've verified in the SES console.
    ses_region: str = "us-east-1"
    ses_from_email: str = ""
    ses_configuration_set: str = ""           # optional, for bounce tracking

    # Sign-in allowlist. Comma-separated addresses; empty (the default)
    # leaves sign-up open, which is what a single-user self-host wants.
    # Set it to pin a deployment to a known set of people — every other
    # address gets the same silent 202, so it can't be probed.
    allowed_emails: str = ""

    # Model client
    anthropic_api_key: str = ""

    # Storage / workspace (step 7)
    storage_backend: str = "local"            # "local" | "s3"
    local_storage_root: str = ".wolfpaw_workspace"
    s3_bucket: str = ""                       # set when storage_backend == "s3"
    s3_region: str = "us-east-1"
    workspace_signed_url_ttl_seconds: int = 300
    workspace_upload_max_bytes: int = 50 * 1024 * 1024  # 50 MB

    # Tools (step 7)
    tavily_api_key: str = ""
    http_get_timeout_seconds: float = 15.0
    http_get_max_bytes: int = 2 * 1024 * 1024  # 2 MB

    # Embeddings (step 12)
    embedding_backend: str = "voyage"     # "voyage" | "stub" (tests/dev)
    voyage_api_key: str = ""
    voyage_model: str = "voyage-3"
    voyage_dimensions: int = 1024

    # Tiered conversational memory (step 22). Together: messages newer
    # than `recent_window_size` stay verbatim; older messages get folded
    # into L1 summaries of `compaction_window_size` each once a thread
    # crosses `compaction_trigger_threshold`; once `l2_fold_threshold`
    # un-folded L1s accumulate, the oldest fold into an L2. The Planner
    # additionally pulls `vector_recall_k` semantically-matching older
    # messages from `message_embeddings` on every plan request.
    recent_window_size: int = 20
    compaction_window_size: int = 20
    compaction_trigger_threshold: int = 40  # recent_window + compaction_window
    l2_fold_threshold: int = 10
    # Per-thread vector recall (memory-improvement step 3). `k` hits are
    # ranked by cosine distance minus a recency bonus so a recent-and-
    # relevant message beats an ancient-and-equally-relevant one. The bonus
    # is `recency_weight * 0.5^(age_days / half_life_days)` — bounded by
    # `recency_weight` so it breaks near-ties without overriding a strong
    # semantic match. Each hit is returned with `recall_window` neighbor
    # messages on either side (by thread order) for conversational coherence.
    vector_recall_k: int = 15
    vector_recall_recency_weight: float = 0.15
    vector_recall_half_life_days: float = 30.0
    vector_recall_window: int = 2
    # L3 digest (memory-improvement step 2). Once `l3_fold_threshold`
    # un-folded L2s accumulate, they fold — together with the current L3
    # — into the thread's single rewritten-in-place L3 digest. `l3_max_tokens`
    # bounds the summarizer's output; `l3_char_cap` is a hard truncation
    # backstop so the digest that lands in every prompt can never blow past
    # budget even if the model ignores its token limit.
    l3_fold_threshold: int = 10
    l3_max_tokens: int = 1200
    l3_char_cap: int = 6000

    # Skills auto-emission (step 25). When the Post-Evaluator scores a
    # plan at or above `skill_emit_min_score` AND the plan looks
    # reusable (multi-step + uses tools), the Skill Distiller runs to
    # generalize it into a named skill. Dedup against existing skills
    # is by cosine similarity on the plan's query embedding — anything
    # with a hit above `skill_dedup_similarity_threshold` is dropped.
    skill_emit_min_score: int = 90
    skill_dedup_similarity_threshold: float = 0.85

    # Procedural-memory plan retrieval (step 14). The Planner only adapts
    # past plans that scored at or above this — failed attempts must not be
    # offered back as templates. (NULL-score in-flight plans still pass.)
    plan_retrieval_min_score: int = 50

    # Tool Creator (step 28). When the Planner emits a `tool_creator`
    # step the Executor invokes the Tool Creator agent, which drafts a
    # spec, asks the user to approve via `ask_user`, persists on
    # approval. The approved tool then dispatches via the sandbox
    # whenever the Planner names it on subsequent plans.
    # Default on — the spec calls out "high risk for a first pass" but
    # also says "gate behind a feature flag," and we've gated the
    # actual execution behind ``ask_user`` approval, so the flag is
    # mainly for operators who want to disable the capability entirely.
    tool_creator_enabled: bool = True
    # Cosine threshold for skipping a Tool Creator proposal that
    # duplicates an existing approved user-tool (same shape as the
    # Skill Distiller's dedup, similar threshold).
    tool_dedup_similarity_threshold: float = 0.85

    # OAuth integrations (Phase C). Each provider gets a client_id +
    # client_secret pair the operator registers with the provider and
    # pastes into `.env`. Blank values mean the integration is
    # disabled on this deployment — the install-url endpoint returns
    # 503 and the tools surface "not connected" errors.
    integration_state_ttl_minutes: int = 15

    # Dropbox (step 29). App-folder scope. Register an app at
    # https://www.dropbox.com/developers/apps with permission_type =
    # "App folder". Callback URL must match
    # ${WOLFPAW_WEB_BASE_URL}/integrations/dropbox/oauth/callback.
    dropbox_client_id: str = ""
    dropbox_client_secret: str = ""

    # Notion (step 30). Public OAuth integration. Create one at
    # https://www.notion.so/my-integrations. Callback URL must match
    # ${WOLFPAW_WEB_BASE_URL}/integrations/notion/oauth/callback.
    notion_client_id: str = ""
    notion_client_secret: str = ""

    # Microsoft Calendar (step 32). Register an "App registration" in
    # the Azure portal under Entra ID; configure a Web platform with
    # redirect ${WOLFPAW_WEB_BASE_URL}/integrations/microsoft/oauth/callback;
    # API permissions: Microsoft Graph delegated Calendars.ReadWrite +
    # offline_access + User.Read. `microsoft_tenant` is the OAuth
    # tenant id — "common" works for any user account; pin to a
    # specific tenant id when the deployment is single-tenant.
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""
    microsoft_tenant: str = "common"

    # Document Organizer (Dmitri's Fabulous) public API integration. Off
    # unless the operator sets a base URL, e.g.
    #   WOLFPAW_DF_BASE_URL=https://api.dmitrisfabulous.com      (prod)
    #   WOLFPAW_DF_BASE_URL=https://dev.api.dmitrisfabulous.com  (dev)
    # Users then paste a personal API key (df_live_… / df_test_…) from
    # Profile. A blank URL hides the integration entirely.
    df_base_url: str = ""
    # Seconds to wait on /v1/search and /v1/reports (the DF agent can take
    # a minute); other calls use a short timeout.
    df_agent_timeout_seconds: float = 120.0

    # Persona (step 17). Soul file path; empty → fall back to the
    # repo-root `soul.md` discovered via `persona.soul.default_soul_path()`.
    soul_path: str = ""

    # Telegram (step 18). Hosted uses one shared `@WolfpawBot`; OSS users
    # provision their own bot via @BotFather and set these env vars.
    telegram_bot_token: str = ""
    telegram_bot_username: str = "WolfpawBot"     # for deep-link URLs
    telegram_webhook_secret: str = ""             # X-Telegram-Bot-Api-Secret-Token
    telegram_link_token_ttl_minutes: int = 15

    # Voice devices (Raspberry Pi etc.). A pairing code shown on the Profile
    # page is valid this long, once. Device presence (used to decide whether
    # to speak or fall back to Telegram) goes stale after the TTL if a device
    # stops pinging.
    voice_pair_code_ttl_minutes: int = 15
    voice_presence_ttl_seconds: int = 120
    # A location older than this when a turn starts is ignored.
    voice_location_max_age_seconds: int = 120

    # Places lookups (`nearby_places`, `locate`, `route`) for devices that
    # share their location. "osm" uses OpenStreetMap and needs no key;
    # "none" turns the tools off. The default endpoints are shared public
    # servers with fair-use limits; point these at your own if you outgrow
    # them. Nominatim requires an identifying User-Agent. `routing_url` is the
    # OSM-based routing server used by `route` (paths /routed-foot, /routed-bike,
    # /routed-car).
    places_provider: str = "osm"               # "osm" | "none"
    overpass_url: str = "https://overpass-api.de/api/interpreter"
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    places_user_agent: str = "wolfpaw-places/1"
    routing_url: str = "https://routing.openstreetmap.de"
    places_timeout_seconds: float = 12.0

    # Slack (step 21). One Slack app per deployment; each workspace
    # installs the app via the OAuth flow which stores a per-workspace
    # bot token in `slack_workspaces`. All three of these come from the
    # Slack app's "Basic Information" + "OAuth & Permissions" pages.
    slack_client_id: str = ""
    slack_client_secret: str = ""
    slack_signing_secret: str = ""                # for HMAC verify on events + commands
    slack_install_token_ttl_minutes: int = 15     # OAuth state token TTL

    # Sandbox (step 8). Provider selection + per-execution limits.
    sandbox_backend: str = "subprocess"        # "subprocess" | "docker" | "e2b"
    sandbox_idle_timeout_seconds: int = 15 * 60
    sandbox_default_cpu_seconds: int = 60
    sandbox_max_cpu_seconds: int = 5 * 60
    sandbox_default_memory_mb: int = 1024
    sandbox_max_memory_mb: int = 4096
    sandbox_compute_per_second_micros: int = 100   # 0.01¢/s placeholder
    docker_image: str = "python:3.12-slim"
    e2b_api_key: str = ""
    e2b_template: str = "base"


@lru_cache
def get_settings() -> Settings:
    return Settings()
