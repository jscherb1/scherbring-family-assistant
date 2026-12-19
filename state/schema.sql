-- Shared state store for agent results.
-- This is what makes follow-up questions work: a subagent writes a summary of
-- what it did, and reads its own recent rows back before answering later.

CREATE TABLE IF NOT EXISTS agent_results (
    id          INTEGER PRIMARY KEY,
    agent       TEXT NOT NULL,          -- e.g. 'todoist'
    task        TEXT NOT NULL,          -- the user request / what was asked
    created_at  TEXT NOT NULL,          -- ISO-8601 UTC, e.g. 2026-07-19T20:34:00Z
    summary     TEXT NOT NULL,          -- human-readable summary of what happened
    detail_json TEXT                    -- structured detail (JSON) for follow-ups
);

CREATE INDEX IF NOT EXISTS idx_agent_results_agent_created
    ON agent_results (agent, created_at DESC);

-- Recipe library for the meal-planner subagent. Seeded once from recipes.json,
-- then grown over time as new AI-generated meals are approved.
CREATE TABLE IF NOT EXISTS recipes (
    id               TEXT PRIMARY KEY,
    title            TEXT NOT NULL,
    description      TEXT,
    ingredients_json TEXT NOT NULL,   -- [{"text":..., "include_in_shopping_list":bool}]
    steps_json       TEXT NOT NULL,   -- ["step 1", "step 2", ...]
    tags_json        TEXT,            -- ["Crockpot", "Kid Friendly", ...]
    protein_type     TEXT,            -- "chicken" | "vegetarian" | "salmon" | null
    meal_type        TEXT,            -- "dinner" | "breakfast" | "misc" | ...
    prep_time_min    INTEGER,
    cook_time_min    INTEGER,
    total_time_min   INTEGER,
    servings         INTEGER,
    source_url       TEXT,
    notes            TEXT,
    last_cooked_at   TEXT,             -- ISO date, updated when a planned meal is approved
    rating           INTEGER,          -- latest sentiment from user feedback; null = none yet
    feedback_json    TEXT              -- [{"date":"YYYY-MM-DD","comment":"...","rating":N}]
);

CREATE INDEX IF NOT EXISTS idx_recipes_meal_type ON recipes (meal_type);

-- Scheduled tasks: proactive prompts the scheduler dispatcher runs on a cron schedule,
-- delivered via the local scheduler channel (scripts/scheduler_channel/) and fired
-- by the shared poller (scripts/scheduler_poll.py). Adding a new task is just a row
-- here - no code change or new Windows Scheduled Task needed.
CREATE TABLE IF NOT EXISTS scheduled_tasks (
    id                 TEXT PRIMARY KEY,       -- uuid4
    name               TEXT NOT NULL UNIQUE,   -- human-readable, e.g. "weekly-meal-plan"
    prompt             TEXT NOT NULL,          -- delivered as the <channel> content
    cron_expression    TEXT NOT NULL,          -- 5-field, e.g. "0 9 * * 0"
    target_chat_id     TEXT NOT NULL,          -- Telegram chat_id to reply into
    enabled            INTEGER NOT NULL DEFAULT 1,  -- 0/1
    created_at         TEXT NOT NULL,          -- ISO-8601 UTC
    last_dispatched_at TEXT,                   -- ISO-8601 UTC; NULL until first fire
    timeout_seconds    INTEGER                 -- per-task run limit; NULL = the dispatcher default (300 s)
);

CREATE INDEX IF NOT EXISTS idx_scheduled_tasks_enabled ON scheduled_tasks (enabled);

-- One row per dispatch attempt / completion of a scheduled task. The poller inserts
-- a 'dispatched' row when it fires the event; the run flips it to 'ok' or
-- 'failed' after actually completing the work, so the heartbeat task can tell
-- "ran fine" apart from "silently dropped". 'degraded' = exited cleanly and delivered its
-- message but some commands were denied (summary names them); not a failure, no alert.
CREATE TABLE IF NOT EXISTS scheduled_task_runs (
    id            INTEGER PRIMARY KEY,
    task_id       TEXT NOT NULL REFERENCES scheduled_tasks(id),
    run_at        TEXT NOT NULL,   -- nominal scheduled fire time (ISO-8601 UTC)
    dispatched_at TEXT,            -- actual wall-clock POST time, NULL if dispatch_failed
    status        TEXT NOT NULL,   -- 'dispatched' | 'dispatch_failed' | 'ok' | 'degraded' | 'failed'
    summary       TEXT,
    cost_usd      REAL,            -- claude total_cost_usd; NULL when unknown
    duration_s    REAL,
    model_usage_json TEXT          -- claude modelUsage (per-model tokens/cost), JSON
);

CREATE INDEX IF NOT EXISTS idx_scheduled_task_runs_task_run
    ON scheduled_task_runs (task_id, run_at DESC);

-- Kids memory keeper: quick memories/anecdotes about the kids, captured locally
-- and mirrored to per-child Google Drive subfolders (scripts/kid_memories_store.py)
-- for long-term archival. A memory about both kids is one row tagged with both
-- children, but is duplicated into each child's Drive subfolder on sync.
CREATE TABLE IF NOT EXISTS kid_memories (
    id                    TEXT PRIMARY KEY,      -- uuid4
    created_at            TEXT NOT NULL,         -- ISO-8601 local wall-clock when this was LOGGED, e.g. 2026-07-20T14:30:12
    memory_date           TEXT NOT NULL,         -- ISO date (YYYY-MM-DD) the memory actually HAPPENED; defaults to created_at's date if not told otherwise
    memory_date_precision TEXT NOT NULL DEFAULT 'exact', -- 'exact' | 'approximate' (vague timeframe like "last spring")
    children_json    TEXT NOT NULL,         -- ["Ruth"] | ["Claire"] | ["Ruth","Claire"]
    raw_text         TEXT NOT NULL,         -- verbatim as originally told - NEVER edited after insert
    memory_text      TEXT NOT NULL,         -- working copy; starts equal to raw_text, may be refined later
    source           TEXT NOT NULL,         -- 'telegram' | 'direct'
    tags_json        TEXT,                  -- free-form tags, e.g. ["funny","bedtime"]
    media_type       TEXT NOT NULL DEFAULT 'text',  -- future: 'photo' | 'audio'
    drive_files_json TEXT,                  -- {"Ruth": {"file_id":..., "path":...}, ...}
    drive_status     TEXT NOT NULL DEFAULT 'pending', -- 'pending' | 'synced' | 'failed'
    metadata_json    TEXT                   -- open-ended catch-all for future fields
);

CREATE INDEX IF NOT EXISTS idx_kid_memories_created ON kid_memories (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_kid_memories_memory_date ON kid_memories (memory_date DESC);

-- Learned trigger phrasing feedback for the kids-memory subagent: phrases that
-- correctly (or incorrectly) signaled a kid-specific memory, so recognition of
-- natural-language anecdotes vs. false positives improves over time.
CREATE TABLE IF NOT EXISTS kid_memory_triggers (
    id          INTEGER PRIMARY KEY,
    phrase      TEXT NOT NULL,
    kind        TEXT NOT NULL,          -- 'positive' | 'false_positive'
    created_at  TEXT NOT NULL,
    note        TEXT
);

CREATE INDEX IF NOT EXISTS idx_kid_memory_triggers_kind ON kid_memory_triggers (kind);

-- Lawn & garden agent: plant/bed locations (simple tracking — name, type, rough
-- location) for a ~10,000 sq ft yard in Rochester, MN.
CREATE TABLE IF NOT EXISTS lawn_garden_plants (
    id          TEXT PRIMARY KEY,      -- uuid4
    name        TEXT NOT NULL,         -- e.g. "hostas", "front foundation bed"
    plant_type  TEXT,                  -- e.g. "shrub", "perennial", "mulch bed" (free text)
    location    TEXT NOT NULL,         -- rough description, e.g. "front bed by garage"
    notes       TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- Chemical/product inventory (fertilizers, herbicides, etc. currently on hand).
CREATE TABLE IF NOT EXISTS lawn_garden_products (
    id                TEXT PRIMARY KEY,     -- uuid4
    name              TEXT NOT NULL,        -- e.g. "T-Zone SE", "Trimec Lawn Weed Killer"
    category          TEXT NOT NULL,        -- 'fertilizer' | 'herbicide' | 'other'
    active_ingredient TEXT,                 -- e.g. "Mesotrione", "Triclopyr/Sulfentrazone/2,4-D/Dicamba"
    epa_reg_no        TEXT,
    container_desc    TEXT,                 -- e.g. "1 quart concentrate", "4 lb/gal jug"
    in_stock          INTEGER NOT NULL DEFAULT 1,  -- 0/1, user-reported
    notes             TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

-- Reinders 6-Step program reference (seeded once from the printed program; editable
-- if the user changes products/timing in future years).
CREATE TABLE IF NOT EXISTS lawn_garden_program (
    id            TEXT PRIMARY KEY,     -- uuid4
    round_number  INTEGER NOT NULL,     -- 1-6
    task_label    TEXT NOT NULL,        -- e.g. "Pre-emerge fertilizer application"
    product_name  TEXT NOT NULL,        -- e.g. "15-0-0 Bar. 80% RxN or 19-0-6 Dim. 50% RxN"
    timing_desc   TEXT NOT NULL,        -- e.g. "Mid April (when grass starts greening up)"
    timing_month  INTEGER NOT NULL,     -- 1-12, approximate month for scheduling logic
    coverage_desc TEXT,                 -- e.g. "12500 sq. ft." / "1.5 oz per 1000 sq ft"
    notes         TEXT
);

CREATE INDEX IF NOT EXISTS idx_lawn_garden_program_round ON lawn_garden_program (round_number);

-- Log of actual applications/treatments performed (program rounds AND ad-hoc spot
-- sprays). Append-only history, like kid_memories.
CREATE TABLE IF NOT EXISTS lawn_garden_treatments (
    id                TEXT PRIMARY KEY,     -- uuid4
    treatment_date    TEXT NOT NULL,        -- ISO date (YYYY-MM-DD) it was applied
    round_number      INTEGER,              -- loosely refs lawn_garden_program.round_number, NULL for ad-hoc
    product_name      TEXT NOT NULL,
    method            TEXT NOT NULL,        -- 'broadcast' | 'spot-spray' | 'backpack'
    area              TEXT,                 -- e.g. "whole yard", "front bed", "back fence line"
    target_weeds_json TEXT,                 -- e.g. ["dandelion","clover"]
    notes             TEXT,
    created_at        TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_lawn_garden_treatments_date
    ON lawn_garden_treatments (treatment_date DESC);

-- Ongoing weed/pest/disease issues and their status, so recurring problems
-- (quackgrass, clover, dandelion, thistle) are tracked over time.
CREATE TABLE IF NOT EXISTS lawn_garden_issues (
    id            TEXT PRIMARY KEY,      -- uuid4
    issue         TEXT NOT NULL,         -- e.g. "quackgrass", "thistle patch"
    location      TEXT,
    status        TEXT NOT NULL DEFAULT 'active',  -- 'active' | 'resolved'
    first_noted   TEXT NOT NULL,         -- ISO date
    resolved_date TEXT,
    notes         TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_lawn_garden_issues_status ON lawn_garden_issues (status);

-- Free-form yard profile (size, location/coords for weather lookups, equipment on
-- hand). Simple key/value store — avoids a single-row table with nullable columns.
CREATE TABLE IF NOT EXISTS lawn_garden_config (
    key   TEXT PRIMARY KEY,   -- e.g. "yard_size_sqft", "latitude", "longitude", "equipment"
    value TEXT NOT NULL
);

-- Personal profile: the user, family, and friends. Single source of truth for
-- structured facts (birthdays, allergies, sizes, school, etc.) shared across all
-- subagents (scripts/profile_store.py). Ruth/Claire get rows here too for their
-- structured facts; kids-memory (kid_memories above) separately owns anecdotes/
-- stories and Drive sync — the two systems are complementary, not merged.
CREATE TABLE IF NOT EXISTS profile_people (
    id           TEXT PRIMARY KEY,      -- uuid4
    name         TEXT NOT NULL,
    relationship TEXT,                  -- 'self' | 'spouse' | 'child' | 'friend' | ...
    birthday     TEXT,                  -- MM-DD or YYYY-MM-DD
    notes        TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_profile_people_name ON profile_people (name);

-- Arbitrary structured facts per person (allergy, shirt_size, school, favorite_color,
-- etc.) — key/value per person, same rationale as lawn_garden_config: avoids a
-- single-row table with nullable columns for every possible fact type.
CREATE TABLE IF NOT EXISTS profile_people_facts (
    id         TEXT PRIMARY KEY,      -- uuid4
    person_id  TEXT NOT NULL REFERENCES profile_people(id),
    key        TEXT NOT NULL,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_profile_people_facts_person ON profile_people_facts (person_id);

-- Global facts not tied to a specific person (home_address, timezone, anniversary, etc.).
CREATE TABLE IF NOT EXISTS profile_facts (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Home maintenance agent: recurring indoor maintenance items (HVAC filters, smoke
-- detector batteries, etc.), same "definition + append-only log" split as the
-- lawn-garden plants/treatments tables above.
CREATE TABLE IF NOT EXISTS home_maintenance_items (
    id            TEXT PRIMARY KEY,      -- uuid4
    name          TEXT NOT NULL,         -- e.g. "HVAC filter change"
    category      TEXT NOT NULL,         -- 'hvac' | 'safety' | 'appliance' | 'cleaning' | 'seasonal' | 'other'
    interval_days INTEGER NOT NULL,      -- recurrence cadence, e.g. 90
    active        INTEGER NOT NULL DEFAULT 1,  -- 0/1, paused items excluded from due-checks
    notes         TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_home_maintenance_items_active ON home_maintenance_items (active);

-- Log of completed maintenance (append-only, like lawn_garden_treatments). An
-- item's "last done" date is MAX(completed_date) here, falling back to the
-- item's created_at if it has never been completed.
CREATE TABLE IF NOT EXISTS home_maintenance_completions (
    id             TEXT PRIMARY KEY,     -- uuid4
    item_id        TEXT NOT NULL REFERENCES home_maintenance_items(id),
    completed_date TEXT NOT NULL,        -- ISO date (YYYY-MM-DD)
    notes          TEXT,
    created_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_home_maintenance_completions_item
    ON home_maintenance_completions (item_id, completed_date DESC);

-- Weather-reminders agent: location/coords for the Open-Meteo lookup and the
-- alert thresholds (rain %, snow inches), same key/value rationale as
-- lawn_garden_config — avoids a single-row table with nullable columns.
CREATE TABLE IF NOT EXISTS weather_config (
    key   TEXT PRIMARY KEY,   -- e.g. "latitude", "longitude", "location", "rain_probability_threshold"
    value TEXT NOT NULL
);

-- Log of proactive weather alerts already sent, keyed by alert type + the date
-- the event is expected, so the daily check doesn't re-alert the same rain/snow/
-- storm event on consecutive mornings while it's still in the forecast window.
CREATE TABLE IF NOT EXISTS weather_alerts (
    id                   TEXT PRIMARY KEY,     -- uuid4
    alert_type           TEXT NOT NULL,        -- 'rain_cushions' | 'snow_shoveling' | 'severe_weather'
    target_date          TEXT NOT NULL,        -- ISO date (YYYY-MM-DD) the event is expected
    todoist_task_created INTEGER NOT NULL DEFAULT 0,  -- 0/1
    created_at           TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_weather_alerts_type_date
    ON weather_alerts (alert_type, target_date);

-- Hy-Vee cart builder: synced purchase-history snapshot (frequency/recency source).
CREATE TABLE IF NOT EXISTS hyvee_purchase_history (
    id           TEXT PRIMARY KEY,      -- uuid4 hex
    upc          TEXT,                  -- from product image URL (may be null)
    product_name TEXT NOT NULL,         -- from image altText
    order_date   TEXT NOT NULL,         -- ISO date (YYYY-MM-DD)
    purchase_id  TEXT NOT NULL,         -- Hy-Vee order uuid
    synced_at    TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_hyvee_history_unique
    ON hyvee_purchase_history (purchase_id, product_name);
CREATE INDEX IF NOT EXISTS idx_hyvee_history_name
    ON hyvee_purchase_history (product_name, order_date DESC);

-- Learned item->product map, one row per normalized item key (e.g. "milk").
CREATE TABLE IF NOT EXISTS hyvee_item_prefs (
    item                 TEXT PRIMARY KEY,   -- normalized key
    preferred_product_id TEXT,
    preferred_upc        TEXT,
    product_name         TEXT,
    size                 TEXT,
    confidence           REAL NOT NULL DEFAULT 0.0,  -- 0.0..1.0
    pref_brand           TEXT,
    max_price            REAL,
    prefer_on_sale       INTEGER NOT NULL DEFAULT 0, -- 0/1
    pref_size            TEXT,
    source               TEXT NOT NULL DEFAULT 'history', -- history|user|mealplan
    times_confirmed      INTEGER NOT NULL DEFAULT 0,
    times_rejected       INTEGER NOT NULL DEFAULT 0,
    updated_at           TEXT NOT NULL
);

-- Append-only feedback driving confidence changes (auditable).
CREATE TABLE IF NOT EXISTS hyvee_feedback_log (
    id                  TEXT PRIMARY KEY,   -- uuid4 hex
    ts                  TEXT NOT NULL,
    item                TEXT NOT NULL,
    proposed_product_id TEXT,
    action              TEXT NOT NULL,      -- accepted|rejected|substituted
    chosen_product_id   TEXT,
    note                TEXT
);
CREATE INDEX IF NOT EXISTS idx_hyvee_feedback_item ON hyvee_feedback_log (item, ts DESC);

-- Per cart-build run log.
CREATE TABLE IF NOT EXISTS hyvee_cart_runs (
    id            TEXT PRIMARY KEY,   -- uuid4 hex
    ts            TEXT NOT NULL,
    items_json    TEXT NOT NULL,      -- list of parsed input items
    resolved_json TEXT NOT NULL,      -- item -> product + auto/flagged
    cart_verified INTEGER NOT NULL DEFAULT 0,
    summary       TEXT
);

-- Personal finance agent (Monarch Money, via the local monarch-mcp-server since
-- the official MCP is paused). Learned merchant/account -> WHO-tag map, same
-- "learned map + append-only feedback log" shape as hyvee_item_prefs /
-- hyvee_feedback_log above, since it's the same confidence-building problem:
-- infer a WHO tag, act if confident, learn from the user's confirm/correct.
CREATE TABLE IF NOT EXISTS finance_who_map (
    signal_key       TEXT PRIMARY KEY,   -- normalized merchant name OR "account:<account_id>"
    signal_type      TEXT NOT NULL,      -- 'merchant' | 'account'
    who_tag_name     TEXT NOT NULL,      -- e.g. "WHO:Justin", "Adults", "Kids", "Family"
    confidence       REAL NOT NULL DEFAULT 0.0,  -- 0.0..1.0
    times_confirmed  INTEGER NOT NULL DEFAULT 0,
    times_rejected   INTEGER NOT NULL DEFAULT 0,
    source           TEXT NOT NULL DEFAULT 'inferred',  -- 'inferred' | 'user'
    updated_at       TEXT NOT NULL
);

-- Append-only audit of every tagging decision the finance agent makes or
-- proposes, so a review batch can be reconstructed/explained later and
-- finance_who_map confidence changes are traceable (mirrors hyvee_feedback_log).
CREATE TABLE IF NOT EXISTS finance_tag_log (
    id                TEXT PRIMARY KEY,   -- uuid4 hex
    ts                TEXT NOT NULL,
    transaction_id    TEXT NOT NULL,      -- Monarch transaction id
    merchant_name     TEXT,
    account_id        TEXT,
    amount            REAL,
    txn_date          TEXT,               -- ISO date (YYYY-MM-DD)
    proposed_who_tag  TEXT,               -- WHO tag inferred/proposed (null if none inferred)
    confidence        REAL,
    action            TEXT NOT NULL,      -- 'tagged_auto' | 'tagged_confirmed' | 'skipped_ambiguous' | 'marked_reviewed'
    user_decision      TEXT,              -- 'confirmed' | 'corrected' | 'rejected' | null (pending)
    note              TEXT
);
CREATE INDEX IF NOT EXISTS idx_finance_tag_log_txn ON finance_tag_log (transaction_id, ts DESC);

-- Proposed Monarch transaction rules (merchant -> WHO tag) awaiting the user's
-- approval before being created via create_transaction_rule. Once approved and
-- created, monarch_rule_id records the live rule's id for reference.
CREATE TABLE IF NOT EXISTS finance_rule_proposals (
    id               TEXT PRIMARY KEY,   -- uuid4 hex
    created_at       TEXT NOT NULL,
    merchant_name    TEXT NOT NULL,
    who_tag_name     TEXT NOT NULL,
    evidence_json    TEXT,               -- e.g. matching transaction ids/dates that justified the proposal
    status           TEXT NOT NULL DEFAULT 'proposed',  -- 'proposed' | 'approved' | 'rejected' | 'created'
    monarch_rule_id  TEXT,               -- set once created in Monarch
    decided_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_finance_rule_proposals_status ON finance_rule_proposals (status);

-- Free-form finance agent config (Drive working-folder id, cached WHO tag ids,
-- last historical-sweep cursor for resumability). Same key/value rationale as
-- lawn_garden_config / weather_config.
CREATE TABLE IF NOT EXISTS finance_config (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Phase 2: history of generated spending-summary reports (finance-reporter
-- subagent), so "link me last month's report" is answerable and reports are
-- traceable. Mirrors the finance_tag_log / finance_rule_proposals shape.
CREATE TABLE IF NOT EXISTS finance_report_log (
    id            TEXT PRIMARY KEY,   -- uuid4 hex
    created_at    TEXT NOT NULL,      -- local ISO
    period        TEXT NOT NULL,      -- 'weekly' | 'monthly' | 'annual'
    range_start   TEXT NOT NULL,      -- YYYY-MM-DD
    range_end     TEXT NOT NULL,
    drive_file_id TEXT,               -- set after Drive upload
    drive_url     TEXT,
    summary       TEXT                -- the Telegram brief that was sent
);
CREATE INDEX IF NOT EXISTS idx_finance_report_log_period ON finance_report_log (period, range_end DESC);

-- Local cache of the COROS Training Hub Workout Library (t.coros.com), synced
-- periodically by scripts/fitness/library_sync.py + scripts/fitness_store.py.
-- Source of truth for the fitness subagent's weekly plan: reuse an existing
-- row here before asking Coros to build a brand-new custom workout.
CREATE TABLE IF NOT EXISTS fitness_workout_library (
    id                TEXT PRIMARY KEY,      -- uuid4
    coros_workout_id  TEXT NOT NULL UNIQUE,  -- Coros's own numeric id (data-id on the card)
    name              TEXT NOT NULL,         -- e.g. "Peloton - 45 min", "800m Speed Workout"
    workout_type      TEXT NOT NULL,         -- Coros sport-icon slug: 'outrun' | 'strength' | 'cycle' | etc.
    sets_desc         TEXT,                  -- e.g. "15 set(s)"
    target_distance   TEXT,                  -- e.g. "4.8 mi", NULL if not applicable
    target_time       TEXT,                  -- e.g. "45 min"
    estimated_load    TEXT,                  -- Coros "Estimated load" TL figure, NULL if not shown
    last_synced_at    TEXT NOT NULL,
    created_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fitness_workout_library_type ON fitness_workout_library (workout_type);

-- One row per workout the fitness subagent has planned for a given week,
-- written after the user approves a proposed weekly plan. completion_status
-- is set later (not yet by any automation) so a future history-informed
-- planning phase has real data to read without needing a schema change.
CREATE TABLE IF NOT EXISTS fitness_weekly_plans (
    id                  TEXT PRIMARY KEY,     -- uuid4
    week_start_date     TEXT NOT NULL,        -- YYYY-MM-DD, Monday of the planned week
    day_of_week         TEXT NOT NULL,        -- 'Mon' | 'Tue' | ... | 'Sun'
    workout_type        TEXT NOT NULL,        -- 'run' | 'strength' | 'peloton' | 'other'
    subtype             TEXT,                 -- e.g. 'lower_body', 'tempo', free text
    matched_library_id  TEXT REFERENCES fitness_workout_library (id),
    is_custom           INTEGER NOT NULL DEFAULT 0,  -- 0/1 — built as a new Coros workout rather than reused
    planned_time        TEXT,                 -- HH:MM local
    coros_status        TEXT NOT NULL DEFAULT 'pending',  -- 'pending' | 'created' | 'manual_needed' | 'failed'
    coros_scheduled_id  TEXT,                 -- schedule_ops.py's scheduled_id, for later removal/rescheduling
    calendar_event_id   TEXT,                 -- Google Calendar event id once created
    completion_status   TEXT NOT NULL DEFAULT 'planned',  -- 'planned' | 'completed' | 'skipped'
    created_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fitness_weekly_plans_week ON fitness_weekly_plans (week_start_date);

-- Habit / streak tracker. Definition table + append-only log + key/value config.
-- Shared service: scripts/habits.py (used by both the habits subagent CLI and the dashboard).
CREATE TABLE IF NOT EXISTS habits (
    id            TEXT PRIMARY KEY,      -- uuid4
    name          TEXT NOT NULL,
    description   TEXT,
    owner         TEXT,                  -- NULL = shared; else e.g. 'Justin' | 'Caroline' | 'Kids' | 'Family'
    frequency     TEXT NOT NULL,         -- 'daily' | 'weekly'
    target_count  INTEGER,               -- completions needed per period; NULL = no goal (count only)
    remind        INTEGER NOT NULL DEFAULT 1,  -- 0/1: include in the daily at-risk nudge
    active        INTEGER NOT NULL DEFAULT 1,  -- 0/1: pause instead of delete
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS habit_logs (
    id          TEXT PRIMARY KEY,        -- uuid4
    habit_id    TEXT NOT NULL REFERENCES habits (id),
    log_date    TEXT NOT NULL,           -- YYYY-MM-DD the habit was done (backfill allowed)
    count       INTEGER NOT NULL DEFAULT 1,
    note        TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_habit_logs_habit_date ON habit_logs (habit_id, log_date);

CREATE TABLE IF NOT EXISTS habit_config (
    key         TEXT PRIMARY KEY,        -- e.g. 'nudge_enabled'
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- Kid chore chart (chores + dollar rewards + streaks). Shared service: scripts/chores.py
-- (used by the chores subagent CLI, the adult /chores dashboard section and the kid /kids page).
-- Money is integer cents. Streaks reuse scripts/habits.py habit_status.
CREATE TABLE IF NOT EXISTS chore_kids (
    id          TEXT PRIMARY KEY,        -- uuid4
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,  -- first name, e.g. 'Ruth' | 'Claire'
    avatar      TEXT,                    -- emoji
    color       TEXT,                    -- css colour for the kid's column
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chores (
    id            TEXT PRIMARY KEY,      -- uuid4
    name          TEXT NOT NULL,
    icon          TEXT,                  -- emoji
    description   TEXT,
    frequency     TEXT NOT NULL,         -- 'daily' | 'weekly'
    target_count  INTEGER NOT NULL DEFAULT 1,  -- completions needed per period
    days          TEXT,                  -- weekly only: 'mon,thu' = due on those days (target_count = len)
    value_cents   INTEGER NOT NULL DEFAULT 0,  -- earned per completion
    active        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chore_assignments (
    chore_id  TEXT NOT NULL REFERENCES chores (id),
    kid_id    TEXT NOT NULL REFERENCES chore_kids (id),
    PRIMARY KEY (chore_id, kid_id)
);

CREATE TABLE IF NOT EXISTS chore_completions (
    id          TEXT PRIMARY KEY,        -- uuid4
    chore_id    TEXT NOT NULL REFERENCES chores (id),
    kid_id      TEXT NOT NULL REFERENCES chore_kids (id),
    done_date   TEXT NOT NULL,           -- YYYY-MM-DD
    count       INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chore_completions_kid_chore_date ON chore_completions (kid_id, chore_id, done_date);

-- Signed amounts; a kid's balance is SUM(amount_cents). kind: earn (+, per completion) | payout (-)
CREATE TABLE IF NOT EXISTS chore_ledger (
    id             TEXT PRIMARY KEY,     -- uuid4
    kid_id         TEXT NOT NULL REFERENCES chore_kids (id),
    kind           TEXT NOT NULL,
    amount_cents   INTEGER NOT NULL,
    completion_id  TEXT,                 -- earn rows are removed with their completion on undo
    note           TEXT,
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chore_ledger_kid ON chore_ledger (kid_id, created_at);

CREATE TABLE IF NOT EXISTS chore_config (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- Day rating + insights. Shared services: scripts/dayrating.py (the 1-10 rating with a note) and
-- scripts/insights.py (pluggable daily-metric sources, correlation stats, stored AI narratives).
CREATE TABLE IF NOT EXISTS day_ratings (
    id           TEXT PRIMARY KEY,       -- uuid4
    rating_date  TEXT NOT NULL UNIQUE,   -- YYYY-MM-DD the rating is for (one per day, re-rating edits it)
    score        INTEGER NOT NULL,       -- 1..10
    note         TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

-- One value per (metric, day), written by the source modules in scripts/insight_sources/. A new
-- source just writes rows here and the analysis picks its metrics up automatically.
CREATE TABLE IF NOT EXISTS insight_daily (
    metric      TEXT NOT NULL,           -- e.g. 'habit:Workouts', 'weather:precip_in', 'coros:sleep_hours'
    day         TEXT NOT NULL,           -- YYYY-MM-DD
    value       REAL NOT NULL,
    source      TEXT NOT NULL,           -- source module name
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (metric, day)
);
CREATE INDEX IF NOT EXISTS idx_insight_daily_day ON insight_daily (day);

CREATE TABLE IF NOT EXISTS insight_reports (
    id          TEXT PRIMARY KEY,        -- uuid4
    created_at  TEXT NOT NULL,
    period_days INTEGER NOT NULL,
    stats_json  TEXT NOT NULL,           -- the statistics the narrative was written from
    narrative   TEXT NOT NULL            -- AI-written story (the insights subagent)
);

-- Per-day calendar load, computed by scripts/calendar_load.py from events the dayrating agent reads
-- through the Google Calendar connector (the Python scripts can't call it). Read by the
-- calendar_load insight source.
CREATE TABLE IF NOT EXISTS calendar_load (
    day           TEXT PRIMARY KEY,      -- YYYY-MM-DD
    events        INTEGER NOT NULL,      -- counted events (excluded calendars dropped)
    hours_booked  REAL NOT NULL,         -- timed events, overlaps merged
    caroline_work INTEGER NOT NULL,      -- 0/1: a "Caroline Work" block is on
    travel        INTEGER NOT NULL,      -- 0/1: travel keywords in a title
    kid_activity  INTEGER NOT NULL,      -- 0/1: dance / practice / lesson-type keywords
    synced_at     TEXT NOT NULL
);

-- My Hub: snapshot of today's/upcoming calendar events and open tasks. Google Calendar and Todoist are only
-- reachable through the agent connectors, so the `myhub` subagent reads them and stores them here via
-- `myhub_store.py snapshot set`; the hub page reads this table. Replaced wholesale per (kind, date range).
CREATE TABLE IF NOT EXISTS hub_items (
    id         TEXT PRIMARY KEY,         -- uuid4
    kind       TEXT NOT NULL,            -- 'event' | 'task'
    day        TEXT NOT NULL,            -- YYYY-MM-DD (event start day, or task due date)
    start_time TEXT,                     -- HH:MM or NULL (all-day / untimed)
    end_time   TEXT,
    title      TEXT NOT NULL,
    source     TEXT,                     -- calendar name or Todoist project
    detail     TEXT,
    priority   INTEGER,                  -- tasks: 1 (urgent) .. 4
    synced_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hub_items_kind_day ON hub_items (kind, day);

-- System health: one row per integration with the result of its latest check. Script-side checks are run by
-- `system_health_store.py check`; connector systems (Todoist, Calendar, Gmail, Home Assistant) are recorded by an
-- agent via `system_health_store.py record`. Read by the My Hub Systems tile.
CREATE TABLE IF NOT EXISTS system_health (
    key         TEXT PRIMARY KEY,        -- e.g. coros_mcp, todoist
    status      TEXT NOT NULL,           -- ok | warn | down | unknown
    detail      TEXT,
    checked_at  TEXT NOT NULL,           -- local ISO
    last_ok_at  TEXT,
    fail_streak INTEGER NOT NULL DEFAULT 0
);

-- My Hub: needs-attention items the user dismissed after reviewing them. The key is tied to the specific event
-- (see scripts/hub_providers), so a dismissed item stays hidden but a new occurrence shows up again. Entries whose
-- condition is gone, or older than 60 days, are pruned on the next dismiss.
CREATE TABLE IF NOT EXISTS hub_dismissed (
    key          TEXT PRIMARY KEY,
    text         TEXT,
    dismissed_at TEXT NOT NULL           -- local ISO
);

-- What the hub refresh has already told the user about (so it doesn't repeat itself).
CREATE TABLE IF NOT EXISTS hub_notified (
    key              TEXT PRIMARY KEY,   -- attention item key
    level            TEXT NOT NULL,      -- level when last told
    first_notified_at TEXT NOT NULL,     -- local ISO
    last_notified_at  TEXT NOT NULL      -- local ISO
);
CREATE TABLE IF NOT EXISTS hub_notify_meta (
    name  TEXT PRIMARY KEY,              -- e.g. 'digest_date'
    value TEXT NOT NULL
);

-- Daily yes/no journal (Whoop-style behaviours) and the nightly check-in. Shared service: scripts/journal.py
-- (used by the journal subagent CLI and the /wellness dashboard section). A day with no answer row is
-- "unanswered", never "no", so it stays out of the analysis.
CREATE TABLE IF NOT EXISTS journal_questions (
    id          TEXT PRIMARY KEY,        -- uuid4
    slug        TEXT NOT NULL UNIQUE,    -- short key used in replies and metrics, e.g. 'alcohol'
    text        TEXT NOT NULL,           -- the question as asked, e.g. 'Alcohol?'
    category    TEXT,                    -- e.g. 'substances' | 'sleep' | 'food' | 'social' | 'health'
    active      INTEGER NOT NULL DEFAULT 1,  -- 0/1: pause instead of delete
    sort        INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS journal_answers (
    id           TEXT PRIMARY KEY,       -- uuid4
    question_id  TEXT NOT NULL REFERENCES journal_questions (id),
    answer_date  TEXT NOT NULL,          -- YYYY-MM-DD the answer is about
    value        INTEGER NOT NULL,       -- 1 = yes, 0 = no
    source       TEXT,                   -- 'chat' | 'dashboard' | 'import:<habit name>'
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    UNIQUE (question_id, answer_date)
);

-- Money: a local snapshot of Monarch data, refreshed by scripts/money_sync.py (every 30 min, 6am-11pm,
-- plus the dashboard's Refresh button). Shared service: scripts/money.py (the finance agent's
-- money_store.py CLI and the /finance dashboard pages). Monarch stays the source of truth; these rows are
-- replaced on each sync. Ids are Monarch's own.
CREATE TABLE IF NOT EXISTS money_sync_runs (
    id           TEXT PRIMARY KEY,        -- uuid4 hex
    started_at   TEXT NOT NULL,           -- local ISO
    finished_at  TEXT,
    mode         TEXT NOT NULL,           -- 'quick' | 'window' | 'full'
    status       TEXT NOT NULL,           -- 'running' | 'ok' | 'error' | 'auth_failed'
    error        TEXT,
    counts_json  TEXT
);
CREATE INDEX IF NOT EXISTS idx_money_sync_runs_started ON money_sync_runs (started_at DESC);

CREATE TABLE IF NOT EXISTS money_accounts (
    id                    TEXT PRIMARY KEY,
    name                  TEXT NOT NULL,
    type                  TEXT,           -- depository | credit | brokerage | loan | real_estate | vehicle ...
    subtype               TEXT,
    institution           TEXT,
    data_provider         TEXT,           -- PLAID | MX | FINICITY | MANUAL ...
    balance               REAL,
    is_asset              INTEGER NOT NULL DEFAULT 1,
    include_in_net_worth  INTEGER NOT NULL DEFAULT 1,
    hidden                INTEGER NOT NULL DEFAULT 0,
    update_required       INTEGER NOT NULL DEFAULT 0,  -- the connection needs the user to re-link it
    disconnected_at       TEXT,
    last_updated_at       TEXT,           -- when Monarch last got data for it
    synced_at             TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS money_transactions (
    id                 TEXT PRIMARY KEY,
    date               TEXT NOT NULL,     -- YYYY-MM-DD
    amount             REAL NOT NULL,     -- negative = money out
    merchant           TEXT,
    category_id        TEXT,
    category           TEXT,
    category_group     TEXT,
    group_type         TEXT,              -- expense | income | transfer
    account_id         TEXT,
    account            TEXT,
    pending            INTEGER NOT NULL DEFAULT 0,
    needs_review       INTEGER NOT NULL DEFAULT 0,
    hide_from_reports  INTEGER NOT NULL DEFAULT 0,
    tags_json          TEXT NOT NULL DEFAULT '[]',
    has_who_tag        INTEGER NOT NULL DEFAULT 0,
    updated_at         TEXT,              -- Monarch's
    synced_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_money_transactions_date ON money_transactions (date);
CREATE INDEX IF NOT EXISTS idx_money_transactions_review ON money_transactions (needs_review, pending);

CREATE TABLE IF NOT EXISTS money_budget_totals (
    month      TEXT NOT NULL,             -- YYYY-MM-01
    kind       TEXT NOT NULL,             -- income | expenses | fixed | flexible | non_monthly
    planned    REAL,
    actual     REAL,
    remaining  REAL,                      -- Monarch's, includes rollover
    rollover   REAL,                      -- carried in from earlier months
    PRIMARY KEY (month, kind)
);

CREATE TABLE IF NOT EXISTS money_budget_lines (
    month        TEXT NOT NULL,
    line_id      TEXT NOT NULL,           -- category id, or group id when the group is budgeted as a whole
    name         TEXT NOT NULL,
    group_name   TEXT,
    group_type   TEXT,                    -- expense | income
    level        TEXT NOT NULL,           -- 'category' | 'group'
    variability  TEXT,                    -- fixed | flexible | non_monthly (null = Monarch default)
    planned      REAL,
    actual       REAL,
    remaining    REAL,
    rollover     REAL,
    PRIMARY KEY (month, line_id)
);

CREATE TABLE IF NOT EXISTS money_networth_history (
    date   TEXT PRIMARY KEY,
    value  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS money_recurring (
    id              TEXT PRIMARY KEY,     -- stream id + ':' + due date
    due_date        TEXT NOT NULL,
    merchant        TEXT,
    amount          REAL,
    category        TEXT,
    account         TEXT,
    frequency       TEXT,
    is_past         INTEGER NOT NULL DEFAULT 0,
    transaction_id  TEXT                  -- set once the charge has posted
);

-- Investment holdings per account, refreshed on full syncs only (one Monarch call per account).
-- Rows for an account are replaced whenever that account's holdings are fetched. Used by the
-- retirement service (scripts/retirement.py) to derive the portfolio's asset allocation.
CREATE TABLE IF NOT EXISTS money_holdings (
    account_id     TEXT NOT NULL,
    holding_id     TEXT NOT NULL,         -- Monarch's aggregate-holding id
    ticker         TEXT,
    name           TEXT,
    security_type  TEXT,                  -- mutual_fund | etf | equity | cash | fixed_income ...
    quantity       REAL,
    value          REAL,
    basis          REAL,
    synced_at      TEXT NOT NULL,
    PRIMARY KEY (account_id, holding_id)
);

-- Thresholds and settings for the money metrics (see money.CONFIG_DEFAULTS).
CREATE TABLE IF NOT EXISTS money_config (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);

-- Home Assistant health check history (scripts/ha.py): compact summary per check, throttled.
CREATE TABLE IF NOT EXISTS ha_health_runs (
    id            TEXT PRIMARY KEY,
    checked_at    TEXT NOT NULL,
    summary_json  TEXT NOT NULL
);

-- Golf rounds + handicap (18-hole rounds; mirrors Justin's "Handicap - 18 holes only" sheet tab).
-- Shared service: scripts/golf.py (used by both the golf subagent CLI and the dashboard).
CREATE TABLE IF NOT EXISTS golf_rounds (
    id            TEXT PRIMARY KEY,      -- uuid4
    played_on     TEXT NOT NULL,         -- YYYY-MM-DD
    course        TEXT NOT NULL,
    tee           TEXT,
    rating        REAL NOT NULL,         -- course rating
    slope         INTEGER NOT NULL,
    score         INTEGER NOT NULL,
    differential  REAL NOT NULL,         -- (score - rating) * 113 / slope, full precision
    notes         TEXT,
    sheet_synced  INTEGER NOT NULL DEFAULT 0,  -- 0/1: row appended to the Google Sheet
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_golf_rounds_played ON golf_rounds (played_on);

CREATE TABLE IF NOT EXISTS golf_courses (
    id          TEXT PRIMARY KEY,        -- uuid4
    name        TEXT NOT NULL,           -- as written in the sheet, e.g. 'Oaks - Whites'
    tee         TEXT,
    rating      REAL NOT NULL,
    slope       INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_golf_courses_name ON golf_courses (lower(name));

CREATE TABLE IF NOT EXISTS golf_config (
    key         TEXT PRIMARY KEY,        -- e.g. 'window', 'best_n', 'factor', 'sheet_id', 'sheet_tab'
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- Weekly step-back review (scripts/review.py; CLI scripts/review_store.py; page /review). One row per run, and
-- one row per finding. A finding's `key` is a stable slug chosen by the review agent: raising it again updates
-- that row (times_raised + 1) instead of adding a duplicate, and puts a dismissed or done one back to 'new'.
CREATE TABLE IF NOT EXISTS review_runs (
    id            TEXT PRIMARY KEY,     -- uuid4
    created_at    TEXT NOT NULL,        -- local ISO
    summary       TEXT NOT NULL,        -- the short run summary ("Nothing new this week" is valid)
    finding_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS review_findings (
    id               TEXT PRIMARY KEY,  -- uuid4
    run_id           TEXT NOT NULL REFERENCES review_runs(id),  -- the run that last raised it
    key              TEXT NOT NULL UNIQUE,
    domain           TEXT NOT NULL,     -- calendar | tasks | money | wellness | ... | assistant | cross-domain | other
    title            TEXT NOT NULL,
    why_it_matters   TEXT NOT NULL,
    evidence         TEXT NOT NULL,
    suggested_action TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'new',  -- new | accepted | dismissed | done
    times_raised     INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT NOT NULL,     -- local ISO
    updated_at       TEXT NOT NULL      -- local ISO
);
CREATE INDEX IF NOT EXISTS idx_review_findings_status ON review_findings (status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_review_findings_run ON review_findings (run_id);

-- Rivian R2 trips and parked drain (scripts/rivian.py; CLI scripts/rivian_store.py; page /home/ha/rivian).
-- Derived from Home Assistant's raw history (kept ~10 days) by rivian.sync(), which the assistant-rivian-sync timer
-- runs every 15 minutes; re-deriving the same window upserts, so start_at / day are the natural keys.
CREATE TABLE IF NOT EXISTS rivian_trips (
    id            TEXT PRIMARY KEY,      -- uuid4
    start_at      TEXT NOT NULL UNIQUE,  -- local ISO, left park
    end_at        TEXT NOT NULL,         -- local ISO, back in park (60 s debounce)
    miles         REAL NOT NULL,
    kwh           REAL,                  -- SOC drop x pack capacity
    efficiency    REAL,                  -- mi/kWh; NULL when the SOC didn't drop measurably
    soc_start     REAL,
    soc_end       REAL,
    odo_start     REAL,
    odo_end       REAL,
    minutes       REAL,
    avg_mph       REAL,
    drive_mode    TEXT,
    outside_f     REAL,                  -- home weather sensor mid-trip
    elevation_ft  INTEGER,               -- end minus start altitude
    confidence    TEXT NOT NULL,         -- good | rough (under 5 mi: odometer 0.62 mi steps, SOC 0.1% steps)
    capacity_kwh  REAL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rivian_drain (
    day           TEXT PRIMARY KEY,      -- local date
    parked_hours  REAL NOT NULL,         -- parked, unplugged, not driving
    drain_pct     REAL NOT NULL,         -- SOC points lost over those hours
    drain_kwh     REAL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rivian_sync (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    synced_at     TEXT NOT NULL,
    window_start  TEXT NOT NULL,
    trips         INTEGER NOT NULL,
    drain_days    INTEGER NOT NULL
);

-- Training: COROS activities (running volume, heart-rate-zone time). Written by scripts/training.py.
CREATE TABLE IF NOT EXISTS activities (
    id             TEXT PRIMARY KEY,
    coros_id       TEXT NOT NULL UNIQUE,   -- COROS labelId
    sport_type     INTEGER NOT NULL,       -- COROS sportType (100 run, 101 treadmill, 200 bike, ...)
    sport_name     TEXT,
    name           TEXT,
    is_indoor      INTEGER NOT NULL DEFAULT 0,
    start_local    TEXT,                   -- local ISO, from startTime + startTimezone
    day            TEXT NOT NULL,          -- local YYYY-MM-DD
    distance_m     REAL,
    moving_s       INTEGER,
    elapsed_s      INTEGER,
    avg_hr         INTEGER,
    max_hr         INTEGER,
    training_load  INTEGER,
    avg_cadence    REAL,
    ascent_m       REAL,
    raw_json       TEXT,
    synced_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activities_day ON activities(day);
CREATE INDEX IF NOT EXISTS idx_activities_sport ON activities(sport_type);

CREATE TABLE IF NOT EXISTS activity_zone_time (
    activity_id  TEXT NOT NULL REFERENCES activities(id) ON DELETE CASCADE,
    zone         INTEGER NOT NULL CHECK (zone BETWEEN 0 AND 5),  -- 0 = below Z1, 1..5 = COROS Z1..Z5
    seconds      INTEGER NOT NULL,
    percent      REAL,
    PRIMARY KEY (activity_id, zone)
);

CREATE TABLE IF NOT EXISTS training_config (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

-- Annual financial review (scripts/annual_review.py): next-year planning. The review's numbers are
-- computed on demand from the money_* snapshot; only the plan and the budget proposals are stored.
-- High-level estimates for next year's trips, holidays and events (directional, not a budget).
CREATE TABLE IF NOT EXISTS annual_event_plan (
    id             TEXT PRIMARY KEY,      -- uuid4 hex
    plan_year      INTEGER NOT NULL,
    name           TEXT NOT NULL,
    kind           TEXT NOT NULL DEFAULT 'event',  -- vacation | holiday | event | other
    month          INTEGER,               -- 1-12, optional
    estimate       REAL NOT NULL,
    reference_tag  TEXT,                  -- a past Monarch tag this estimate is based on, optional
    notes          TEXT,
    created_at     TEXT NOT NULL,         -- local ISO
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_annual_event_plan_year ON annual_event_plan (plan_year);

-- Proposed next-year monthly budget per Monarch budget line. Monarch is only changed after the user
-- approves a line (the finance agent applies it and marks it 'applied').
CREATE TABLE IF NOT EXISTS annual_budget_proposals (
    plan_year        INTEGER NOT NULL,
    line_id          TEXT NOT NULL,       -- Monarch category id, or group id for group-level budgets
    name             TEXT NOT NULL,
    level            TEXT NOT NULL,       -- category | group
    current_planned  REAL,                -- Monarch's monthly amount when proposed
    proposed         REAL NOT NULL,       -- proposed monthly amount
    basis            TEXT,                -- how the number was reached
    status           TEXT NOT NULL DEFAULT 'proposed',  -- proposed | applied | declined
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (plan_year, line_id)
);

CREATE TABLE IF NOT EXISTS annual_review_config (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);

-- Customizable landing page (scripts/landing.py): named layouts of reusable widgets; exactly one is active and
-- is what "/" shows. Widget types and their options are the catalog in scripts/landing_catalog.py.
CREATE TABLE IF NOT EXISTS landing_layout (
    id          TEXT PRIMARY KEY,         -- uuid4 hex
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    is_active   INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,            -- local ISO
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS landing_widget (
    id          TEXT PRIMARY KEY,         -- uuid4 hex
    layout_id   TEXT NOT NULL REFERENCES landing_layout(id) ON DELETE CASCADE,
    widget      TEXT NOT NULL,            -- catalog key, e.g. training.volume
    options     TEXT NOT NULL DEFAULT '{}',  -- JSON; same names/values as the source page's query params
    size        TEXT NOT NULL DEFAULT 'm',   -- s (1 column) | m (2) | l (full width)
    position    INTEGER NOT NULL DEFAULT 0,
    title       TEXT,                     -- optional heading override
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_landing_widget_layout ON landing_widget (layout_id, position);
