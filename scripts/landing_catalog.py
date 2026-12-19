"""Widget catalog for the customizable landing page: data only, no logic.

Each entry describes one reusable widget the landing page can show:
  title     default heading
  group     where it sits in the "+ Add widget" list
  href      the page the widget comes from (its "Open on page" link)
  size      default size; sizes = the sizes it allows. s = one grid column, m = two, l = full width.
  options   the widget's settings. Option names and values are the SAME as the source page's query params
            (e.g. training volume uses metric=distance|time exactly like /training), so pinning a chart is
            copying the page's params and "Open on page" is linking back with them.
            type enum  -> one of `values` ([value, label] pairs); type multi -> any subset of `values`.
            `default` is used when an option is missing. An empty multi means "the page's own default".
  date_range  (optional) how a pinned custom start/end date window maps onto a rolling preset option, so a
            pinned widget never freezes on old dates: {"option": <enum option>, "presets": [days, ...]}.

scripts/landing.py validates every write against this catalog, and the dashboard's gear form is generated from
it, so the agent, the pin button and the gear editor can never disagree about what a widget accepts. Adding a
widget = an entry here + a renderer in dashboard/widgets/registry.py (a test checks the two match).
"""

SIZES = ("s", "m", "l")
SIZE_LABELS = {"s": "Small", "m": "Medium", "l": "Full width"}

_TRAINING_SPORTS = [["running", "Running"], ["walking", "Walking"], ["cycling", "Cycling"], ["hiking", "Hiking"],
                    ["strength", "Strength"], ["other", "Other"], ["all", "All sports"]]
_TRAINING_RANGE = [["", "Last 12 weeks"], ["30", "30 days"], ["90", "90 days"], ["180", "180 days"],
                   ["365", "365 days"]]
_TRAINING_OPTIONS = {
    "metric": {"type": "enum", "label": "Metric", "values": [["distance", "Miles"], ["time", "Time"]],
               "default": "distance"},
    "sports": {"type": "multi", "label": "Sports", "values": _TRAINING_SPORTS, "default": [],
               "hint": "None selected = your default sports"},
    "range": {"type": "enum", "label": "Range", "values": _TRAINING_RANGE, "default": ""},
}
_TRAINING_DATES = {"option": "range", "presets": [30, 90, 180, 365]}

SUMMARY_TILES = ["Agent", "Scheduled tasks", "Home & yard", "Golf", "Habits", "Wellness", "Rivian", "Chores",
                 "Dinner", "Money", "Fitness", "Family", "Review", "Hy-Vee"]

WELLNESS_CHARTS = [["sleep", "Hours asleep"], ["window", "Sleep window"], ["score", "Sleep score"],
                   ["stages", "Sleep stages"], ["hrv", "Overnight HRV"], ["rhr", "Resting heart rate"],
                   ["load", "Training load"], ["ratio", "Load ratio"], ["steps", "Steps per day, by week"],
                   ["exercise", "Exercise per week"], ["mood", "Day rating"], ["weekday", "Rating by weekday"]]

RIVIAN_CHARTS = [["soc", "Battery state of charge"], ["miles", "Miles driven"], ["range", "Estimated range"],
                 ["efficiency", "Driving efficiency"], ["drain", "Parked drain"]]


def _today(title, size, href="/", sizes=SIZES):
    return {"title": title, "group": "Today", "href": href, "size": size, "sizes": sizes, "options": {}}


WIDGETS = {
    # ---- the Today page's own panels ----
    "today.ask": _today("Ask the assistant", "l", sizes=("m", "l")),
    "today.attention": _today("Needs attention", "l", "/#attention", sizes=("m", "l")),
    "today.schedule": _today("On today", "m", "/week"),
    "today.checkin": _today("Check-in", "s", "/checkin"),
    "today.weather": _today("Weather", "s", "/home/weather"),
    "today.chores": _today("Kids' chores", "m", "/kids"),
    "today.body": _today("Body", "m", "/wellness"),
    "today.week": _today("Week ahead", "l", "/week", sizes=("m", "l")),
    "today.glance": _today("At a glance", "l", sizes=("l",)),
    "summary.tile": {
        "title": "Summary tile", "group": "Today", "href": "/", "size": "s", "sizes": SIZES,
        "options": {"tile": {"type": "enum", "label": "Tile", "values": [[t, t] for t in SUMMARY_TILES],
                             "default": "Money"}},
    },
    # ---- training (/training) ----
    "training.volume": {
        "title": "Weekly volume", "group": "Training", "href": "/training", "size": "m", "sizes": SIZES,
        "options": _TRAINING_OPTIONS, "date_range": _TRAINING_DATES,
    },
    "training.longest": {
        "title": "Longest run per week", "group": "Training", "href": "/training", "size": "m", "sizes": SIZES,
        "options": _TRAINING_OPTIONS, "date_range": _TRAINING_DATES,
    },
    # ---- wellness (/wellness/trends) ----
    "wellness.trend": {
        "title": "Wellness trend", "group": "Wellness", "href": "/wellness/trends", "size": "m", "sizes": SIZES,
        "options": {
            "chart": {"type": "enum", "label": "Chart", "values": WELLNESS_CHARTS, "default": "sleep"},
            "range": {"type": "enum", "label": "Range",
                      "values": [["30", "30 days"], ["90", "90 days"], ["180", "180 days"]], "default": "90"},
        },
    },
    # ---- Rivian (/home/ha/rivian) ----
    "rivian.chart": {
        "title": "Rivian", "group": "Home", "href": "/home/ha/rivian", "size": "m", "sizes": SIZES,
        "options": {
            "chart": {"type": "enum", "label": "Chart", "values": RIVIAN_CHARTS, "default": "soc"},
            "days": {"type": "enum", "label": "Days", "values": [["7", "7 days"], ["30", "30 days"], ["90", "90 days"]],
                     "default": "7"},
        },
    },
    # ---- money (/finance) ----
    "finance.budget": {"title": "This month's budget", "group": "Money", "href": "/finance", "size": "m",
                       "sizes": ("m", "l"), "options": {}},
    "finance.networth": {"title": "Net worth", "group": "Money", "href": "/finance", "size": "s", "sizes": SIZES,
                         "options": {}},
    # ---- habits (/habits) ----
    "habits.streaks": {
        "title": "Habit streaks", "group": "Me", "href": "/habits", "size": "m", "sizes": SIZES,
        "options": {"owner": {"type": "enum", "label": "Whose",
                              "values": [["", "Everyone"], ["Justin", "Justin"], ["Caroline", "Caroline"],
                                         ["Kids", "Kids"], ["Family", "Family"]], "default": ""}},
    },
}

# What a brand-new install shows: the Today page exactly as it was before layouts existed.
DEFAULT_LAYOUT_NAME = "Default"
DEFAULT_WIDGETS = [
    ("today.ask", "l"), ("today.attention", "l"), ("today.schedule", "m"), ("today.checkin", "s"),
    ("today.weather", "s"), ("today.chores", "m"), ("today.body", "m"), ("today.week", "l"), ("today.glance", "l"),
]
