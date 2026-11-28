"""api.py: los eventos al frontend pasan por _dispatch, que además avisa a los observadores."""
import json
import re

from api import AudioToolsAPI


class FakeWindow:
    def __init__(self):
        self.events = []

    def evaluate_js(self, js):
        m = re.search(r"new CustomEvent\('([^']+)', \{ detail: (.*) \}\)\);$", js, re.S)
        self.events.append((m.group(1), json.loads(m.group(2))))


def make_api():
    api = AudioToolsAPI()
    window = FakeWindow()
    api.set_window(window)
    return api, window


def test_events_reach_the_window_and_every_observer():
    api, window = make_api()
    seen_a, seen_b = [], []
    api._add_event_observer(lambda e, d: seen_a.append((e, d)))
    api._add_event_observer(lambda e, d: seen_b.append((e, d)))

    api._dispatch("audiotools:log", {"job_id": "j", "message": "hola"})

    assert window.events == [("audiotools:log", {"job_id": "j", "message": "hola"})]
    assert seen_a == seen_b == window.events


def test_a_broken_observer_does_not_stop_the_event():
    api, window = make_api()
    seen = []

    def broken(event, detail):
        raise RuntimeError("roto")

    api._add_event_observer(broken)
    api._add_event_observer(lambda e, d: seen.append(e))
    api._dispatch("audiotools:done", {"job_id": "j"})

    assert [e for e, _ in window.events] == ["audiotools:done"]
    assert seen == ["audiotools:done"]


def test_removing_an_observer_stops_its_notifications():
    api, _ = make_api()
    seen = []
    remove = api._add_event_observer(lambda e, d: seen.append(e))
    api._dispatch("audiotools:log", {})
    remove()
    remove()  # quitarlo dos veces no falla
    api._dispatch("audiotools:log", {})
    assert seen == ["audiotools:log"]


def test_tool_events_go_through_the_dispatcher():
    # Un run con opciones inválidas emite log + done por el contrato de jobs: el observador los ve.
    api, window = make_api()
    seen = []
    api._add_event_observer(lambda e, d: seen.append((e, d)))
    api.run_optimize_image({"file_paths": [], "job_id": "j-1"})
    assert [e for e, _ in seen] == ["audiotools:log", "audiotools:done"]
    assert seen == window.events
    assert seen[-1][1]["job_id"] == "j-1"


def test_the_observer_helpers_are_not_exposed_to_javascript():
    # pywebview expone los métodos públicos: los del despacho deben ser privados.
    public = {name for name in dir(AudioToolsAPI) if not name.startswith("_")}
    assert "dispatch" not in public and "add_event_observer" not in public
