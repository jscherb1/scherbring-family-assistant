"""Customizable landing page: the shared service (scripts/landing.py), its CLI, and the dashboard surface
(routers/landing.py, widgets/registry.py) that runs the same code against the same data."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import landing  # noqa: E402
import landing_catalog  # noqa: E402
import landing_store  # noqa: E402

DEFAULT_TYPES = [w for w, _ in landing_catalog.DEFAULT_WIDGETS]


@pytest.fixture
def db(tmp_path):
    return tmp_path / "t.db"


# ---------------------------------------------------------------------------
# service: catalog and options
# ---------------------------------------------------------------------------


def test_default_layout_is_seeded_once_and_matches_the_old_today_page(db):
    lay = landing.get_layout(db_path=db)
    assert lay["name"] == "Default" and lay["active"]
    assert [w["widget"] for w in lay["widgets"]] == DEFAULT_TYPES
    assert [w["position"] for w in lay["widgets"]] == list(range(len(DEFAULT_TYPES)))
    landing.get_layout(db_path=db)
    assert len(landing.list_layouts(db_path=db)) == 1  # not seeded twice


def test_options_default_validate_and_normalize(db):
    assert landing.validate_options("training.volume", {}) == {"metric": "distance", "sports": [], "range": ""}
    # multi accepts a comma string, keeps catalog order, drops duplicates
    o = landing.validate_options("training.volume", {"sports": "cycling,running,cycling", "range": 90})
    assert o["sports"] == ["running", "cycling"] and o["range"] == "90"
    with pytest.raises(landing.LandingError) as e:
        landing.validate_options("training.volume", {"metric": "pace"})
    assert e.value.code == 2 and "distance" in e.value.message
    with pytest.raises(landing.LandingError) as e:
        landing.validate_options("training.volume", {"colour": "red"})
    assert e.value.code == 2
    with pytest.raises(landing.LandingError):
        landing.validate_options("nope.widget", {})


def test_options_from_query_maps_page_params_and_rolls_custom_dates(db):
    opts, note = landing.options_from_query("training.volume", {"metric": ["time"], "sports": ["running", "hiking"],
                                                                "bucket": ["day"], "range": [""]})
    assert opts == {"metric": "time", "sports": ["running", "hiking"], "range": ""} and note is None
    opts, note = landing.options_from_query("training.volume", {"start": ["2026-01-01"], "end": ["2026-03-25"]})
    assert opts["range"] == "90" and "rolling 90-day" in note


def test_sizes_are_checked_against_the_catalog(db):
    with pytest.raises(landing.LandingError):
        landing.add_widget("today.glance", size="s", db_path=db)  # glance is full width only
    w = landing.add_widget("training.volume", size="l", db_path=db)
    assert w["size"] == "l"


# ---------------------------------------------------------------------------
# service: widgets and layouts
# ---------------------------------------------------------------------------


def test_add_update_move_remove(db):
    w = landing.add_widget("training.volume", {"metric": "time"}, position=1, db_path=db)
    assert landing.get_layout(db_path=db)["widgets"][1]["id"] == w["id"]
    # partial update keeps the other options
    w2 = landing.update_widget(w["id"], options={"range": "30"}, title="Run hours", db_path=db)
    assert w2["options"] == {"metric": "time", "sports": [], "range": "30"} and w2["display_title"] == "Run hours"
    assert landing.update_widget(w["id"], title="", db_path=db)["display_title"] == "Weekly volume"
    landing.move_widget(w["id"], direction="top", db_path=db)
    ids = [x["id"] for x in landing.get_layout(db_path=db)["widgets"]]
    assert ids[0] == w["id"]
    landing.move_widget(w["id"], to=99, db_path=db)
    assert landing.get_layout(db_path=db)["widgets"][-1]["id"] == w["id"]
    landing.remove_widget(w["id"], db_path=db)
    lay = landing.get_layout(db_path=db)
    assert [x["position"] for x in lay["widgets"]] == list(range(len(DEFAULT_TYPES)))
    with pytest.raises(landing.LandingError) as e:
        landing.remove_widget(w["id"], db_path=db)
    assert e.value.code == 1


def test_layouts_one_active_copy_and_last_cannot_be_deleted(db):
    default = landing.get_layout(db_path=db)
    race = landing.create_layout("Race week", copy_from="default", db_path=db)  # name lookup is case-insensitive
    assert not race["active"] and [w["widget"] for w in race["widgets"]] == DEFAULT_TYPES
    assert race["widgets"][0]["id"] != default["widgets"][0]["id"]  # copies, not shared rows
    with pytest.raises(landing.LandingError):
        landing.create_layout("race WEEK", db_path=db)
    landing.activate_layout("Race week", db_path=db)
    assert [l["name"] for l in landing.list_layouts(db_path=db) if l["active"]] == ["Race week"]
    landing.add_widget("finance.networth", db_path=db)  # goes to the active layout
    assert landing.get_layout("Default", db_path=db)["widgets"][-1]["widget"] == "today.glance"
    res = landing.delete_layout("Race week", db_path=db)
    assert res == {"deleted": "Race week", "active": "Default"}
    with pytest.raises(landing.LandingError) as e:
        landing.delete_layout("Default", db_path=db)
    assert e.value.code == 2
    landing.rename_layout("Default", "Everyday", db_path=db)
    assert landing.get_layout(db_path=db)["name"] == "Everyday"


def test_pin_adds_or_updates_by_widget_id(db):
    res = landing.pin("training.volume", {"metric": ["time"]}, db_path=db)
    assert not res["updated"] and res["widget"]["options"]["metric"] == "time"
    upd = landing.pin("training.volume", {"metric": ["distance"], "range": ["180"]}, widget_id=res["widget"]["id"],
                      db_path=db)
    assert upd["updated"] and upd["widget"]["options"]["range"] == "180"
    assert sum(1 for w in landing.get_layout(db_path=db)["widgets"] if w["widget"] == "training.volume") == 1
    with pytest.raises(landing.LandingError):  # can't turn a volume widget into a longest-run one
        landing.pin("training.longest", {}, widget_id=res["widget"]["id"], db_path=db)


def test_resolve_widget_by_type_prefix_and_ambiguity(db):
    a = landing.add_widget("training.volume", db_path=db)
    assert landing.resolve_widget("training.volume", db_path=db)["id"] == a["id"]
    assert landing.resolve_widget(a["id"][:6], db_path=db)["id"] == a["id"]
    landing.add_widget("training.volume", db_path=db)
    with pytest.raises(landing.LandingError) as e:
        landing.resolve_widget("training.volume", db_path=db)
    assert e.value.code == 2
    with pytest.raises(landing.LandingError) as e:
        landing.resolve_widget("finance.budget", db_path=db)
    assert e.value.code == 1


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _cli(monkeypatch, capsys, db, *argv):
    monkeypatch.setattr(landing, "DB_PATH", db)
    code = landing_store.main(list(argv))
    out = capsys.readouterr()
    return code, (json.loads(out.out) if out.out.strip() else None), out.err


def test_cli_round_trip(db, monkeypatch, capsys):
    code, w, _ = _cli(monkeypatch, capsys, db, "widgets", "add", "--widget", "training.volume", "--opt", "metric=time",
                      "--opt", "sports=running,cycling", "--position", "2")
    assert code == 0 and w["options"] == {"metric": "time", "sports": ["running", "cycling"], "range": ""}
    code, w, _ = _cli(monkeypatch, capsys, db, "widgets", "update", "--id", "training.volume", "--size", "l")
    assert code == 0 and w["size"] == "l"
    code, w, _ = _cli(monkeypatch, capsys, db, "widgets", "move", "--id", "training.volume", "--top")
    assert code == 0 and w["position"] == 0
    code, lay, _ = _cli(monkeypatch, capsys, db, "layouts", "create", "--name", "Race week", "--copy-from", "Default",
                        "--activate")
    assert code == 0 and lay["active"] and lay["widgets"][0]["widget"] == "training.volume"
    code, lst, _ = _cli(monkeypatch, capsys, db, "widgets", "list")
    assert lst["layout"] == "Race week"
    code, cat, _ = _cli(monkeypatch, capsys, db, "catalog", "--widget", "training.volume")
    assert list(cat) == ["training.volume"] and cat["training.volume"]["options"]["metric"]["default"] == "distance"


def test_cli_error_codes(db, monkeypatch, capsys):
    code, _, err = _cli(monkeypatch, capsys, db, "widgets", "add", "--widget", "training.volume", "--opt", "metric=pace")
    assert code == 2 and "not valid" in json.loads(err)["error"]
    code, _, err = _cli(monkeypatch, capsys, db, "layouts", "activate", "--layout", "Nope")
    assert code == 1
    code, _, err = _cli(monkeypatch, capsys, db, "widgets", "remove", "--id", "finance.budget")
    assert code == 1
    code, _, err = _cli(monkeypatch, capsys, db, "widgets", "update", "--id", "today.ask")
    assert code == 2  # nothing to change


# ---------------------------------------------------------------------------
# dashboard
# ---------------------------------------------------------------------------


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSISTANT_STATE_DIR", str(tmp_path))
    (tmp_path / "logs").mkdir()
    conn = sqlite3.connect(tmp_path / "agent_results.db")
    conn.executescript((ROOT / "state" / "schema.sql").read_text())
    conn.close()
    from fastapi.testclient import TestClient
    from dashboard.app import app
    c = TestClient(app)
    c.state_db = tmp_path / "agent_results.db"
    return c


SAME = {"origin": "http://testserver"}
HX = {**SAME, "hx-request": "true"}


def test_every_catalog_widget_has_a_renderer_and_vice_versa():
    from dashboard.widgets import registry
    assert set(registry.RENDERERS) == set(landing_catalog.WIDGETS)


def test_landing_renders_the_default_layout(client):
    r = client.get("/")
    assert r.status_code == 200
    for label in ("Needs attention", "On today", "Check-in", "Weather", "Kids&#39; chores", "Body", "Week ahead"):
        assert label in r.text, label
    assert r.text.count('class="hub-panel w-panel') == len(DEFAULT_TYPES)
    assert 'id="attention"' in r.text  # "/#attention" links still land on the panel
    assert "Customize" in r.text and "w-gear" in r.text


def test_landing_before_database_exists_shows_default_without_gears(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSISTANT_STATE_DIR", str(tmp_path / "missing"))
    from fastapi.testclient import TestClient
    from dashboard.app import app
    r = TestClient(app).get("/")
    assert r.status_code == 200 and "w-gear" not in r.text


def test_every_widget_type_renders_on_the_page(client):
    for key in landing_catalog.WIDGETS:
        if key not in DEFAULT_TYPES:
            landing.add_widget(key, db_path=client.state_db)
    r = client.get("/")
    assert r.status_code == 200
    assert r.text.count('class="hub-panel w-panel') == len(landing_catalog.WIDGETS)
    assert "couldn&#39;t load" not in r.text


def test_a_failing_widget_does_not_take_the_page_down(client, monkeypatch):
    from dashboard.widgets import registry

    def boom(w, ctx):
        raise RuntimeError("kaput")
    monkeypatch.setitem(registry.RENDERERS, "today.weather", boom)
    r = client.get("/")
    assert r.status_code == 200 and "couldn&#39;t load (RuntimeError)" in r.text and "On today" in r.text


def test_gear_form_is_generated_from_the_catalog_and_saves(client):
    w = landing.add_widget("training.volume", db_path=client.state_db)
    r = client.get(f"/landing/widgets/{w['id']}/edit")
    assert r.status_code == 200
    spec = landing_catalog.WIDGETS["training.volume"]
    for key, opt in spec["options"].items():
        for val, _ in opt["values"]:
            assert f'name="opt_{key}" value="{val}"' in r.text
    assert 'name="opt_metric" value="distance" checked' in r.text
    assert "Open on page" in r.text and f"pin={w['id']}" in r.text
    # save: metric=time re-renders the widget in hours
    r = client.post(f"/landing/widgets/{w['id']}", data={"action": "update", "opt_metric": "time", "opt_range": "",
                                                          "has_sports": "1", "size": "l", "title": ""}, headers=HX)
    assert r.status_code == 200 and r.text.lstrip().startswith(f'<section id="w-{w["id"]}"')
    assert "Hours per week" in r.text and "w-l" in r.text
    # unticking every sport means [] (default sports), not "keep current"
    landing.update_widget(w["id"], options={"sports": ["cycling"]}, db_path=client.state_db)
    client.post(f"/landing/widgets/{w['id']}", data={"action": "update", "has_sports": "1"}, headers=HX)
    assert landing.get_widget(w["id"], db_path=client.state_db)["options"]["sports"] == []


def test_gear_form_rejects_bad_values_in_place(client):
    w = landing.add_widget("training.volume", db_path=client.state_db)
    r = client.post(f"/landing/widgets/{w['id']}", data={"action": "update", "opt_metric": "pace"}, headers=HX)
    assert r.status_code == 200 and "not valid" in r.text and "w-gear-form" in r.text
    assert landing.get_widget(w["id"], db_path=client.state_db)["options"]["metric"] == "distance"


def test_gear_remove_and_no_js_fallbacks(client):
    w = landing.add_widget("finance.networth", db_path=client.state_db)
    r = client.get(f"/?gear={w['id']}")
    assert "w-gear-form" in r.text  # the gear opens without JavaScript too
    r = client.post(f"/landing/widgets/{w['id']}", data={"action": "up", "next": "/?edit=1"}, headers=SAME,
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/?edit=1"
    r = client.post(f"/landing/widgets/{w['id']}", data={"action": "remove"}, headers=HX)
    assert r.status_code == 200 and r.text == ""
    assert all(x["id"] != w["id"] for x in landing.get_layout(db_path=client.state_db)["widgets"])


def test_add_widget_opens_its_gear(client):
    r = client.post("/landing/widgets", data={"widget": "wellness.trend"}, headers=SAME, follow_redirects=False)
    assert r.status_code == 303 and "gear=" in r.headers["location"] and r.headers["location"].startswith("/?edit=1")
    r = client.post("/landing/widgets", data={"widget": "nope"}, headers=SAME, follow_redirects=False)
    assert r.status_code == 303 and "error=" in r.headers["location"]


def test_pin_from_page_and_update_round_trip(client):
    r = client.post("/landing/pin", data={"widget": "training.volume", "metric": "time", "range": "90",
                                          "sports": ["running"], "next": "/training?metric=time"}, headers=HX)
    assert r.status_code == 200 and "Pinned to" in r.text
    w = landing.resolve_widget("training.volume", db_path=client.state_db)
    assert w["options"] == {"metric": "time", "sports": ["running"], "range": "90"}
    # "Open on page" carries the saved options and pin=<id> back to the page, whose button then updates it
    from dashboard.widgets import registry
    href = registry.open_on_page_href(w)
    assert href.startswith("/training?") and "metric=time" in href and "range=90" in href and f"pin={w['id']}" in href
    page = client.get(href)
    assert page.status_code == 200
    r = client.post("/landing/pin", data={"widget": "training.volume", "metric": "distance", "pin": w["id"]},
                    headers=SAME, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/#w-{w['id']}"
    assert landing.get_widget(w["id"], db_path=client.state_db)["options"]["metric"] == "distance"


def test_pin_buttons_on_section_pages(client):
    r = client.get("/wellness/trends?range=30")
    assert r.text.count("w-pin-btn") == len(landing_catalog.WELLNESS_CHARTS)
    w = landing.add_widget("wellness.trend", {"chart": "hrv"}, db_path=client.state_db)
    r = client.get(f"/wellness/trends?range=30&pin={w['id']}")
    assert "Update pinned widget" in r.text and f"&amp;pin={w['id']}" in r.text  # kept on the range links
    r = client.get("/home/ha/rivian?days=30")
    assert r.status_code == 200


def test_write_routes_need_same_origin(client):
    w = landing.add_widget("finance.networth", db_path=client.state_db)
    evil = {"origin": "http://evil.example"}
    for path, data in (("/landing/pin", {"widget": "training.volume"}), ("/landing/widgets", {"widget": "finance.budget"}),
                       (f"/landing/widgets/{w['id']}", {"action": "remove"}), ("/landing/layouts", {"name": "X"}),
                       ("/landing/layouts/switch", {"layout": "Default"})):
        assert client.post(path, data=data, headers=evil).status_code == 403, path


def test_pin_never_redirects_off_site(client):
    r = client.post("/landing/pin", data={"widget": "training.volume", "next": "https://evil.example/"},
                    headers=SAME, follow_redirects=False)
    assert r.headers["location"] == "/"


def test_layout_routes(client):
    lay = landing.get_layout(db_path=client.state_db)
    r = client.post("/landing/layouts", data={"name": "Race week", "copy_from": lay["id"]}, headers=SAME,
                    follow_redirects=False)
    assert r.status_code == 303
    names = {l["name"]: l for l in client.get("/api/landing/layouts").json()}
    assert names["Race week"]["active"] and names["Race week"]["widget_count"] == len(DEFAULT_TYPES)
    client.post("/landing/layouts/switch", data={"layout": lay["id"]}, headers=SAME)
    assert client.get("/api/landing").json()["layout"]["name"] == "Default"
    rid = names["Race week"]["id"]
    client.post(f"/landing/layouts/{rid}", data={"action": "rename", "name": "Taper"}, headers=SAME)
    client.post(f"/landing/layouts/{rid}", data={"action": "delete"}, headers=SAME)
    assert [l["name"] for l in client.get("/api/landing/layouts").json()] == ["Default"]
    r = client.post(f"/landing/layouts/{lay['id']}", data={"action": "delete"}, headers=SAME, follow_redirects=False)
    assert "error=" in r.headers["location"]  # the last layout stays


def test_ui_and_service_see_the_same_data(client, monkeypatch, capsys):
    """A widget added through the agent's CLI shows on the page, and /api/landing is the service output."""
    monkeypatch.setattr(landing, "DB_PATH", client.state_db)
    assert landing_store.main(["widgets", "add", "--widget", "training.volume", "--opt", "metric=time",
                               "--title", "Run hours"]) == 0
    capsys.readouterr()
    page = client.get("/")
    assert "Run hours" in page.text and "Hours per week" in page.text
    assert client.get("/api/landing").json()["layout"] == landing.get_layout(db_path=client.state_db)
