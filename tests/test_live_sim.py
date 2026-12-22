"""Offline checks for scripts/live.py scenario planning (no Chrome needed)."""

import importlib.util
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def _load_live():
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location("tbh_live_sim", SCRIPTS / "live.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


live = _load_live()


class ScenarioTests(unittest.TestCase):
    def test_every_builtin_scenario_validates(self):
        for name in ("tour", "discover", "finder", "selected", "roxxy", "mobile"):
            with self.subTest(scenario=name):
                live.validate_steps(live.SCENARIOS[name])

    def test_every_action_has_an_executor(self):
        for action in live.ACTION_FIELDS:
            with self.subTest(action=action):
                self.assertTrue(
                    hasattr(live.LiveSession, f"do_{action}"),
                    f"ACTION_FIELDS[{action!r}] has no LiveSession.do_{action}",
                )

    def test_unknown_action_and_missing_field_are_rejected(self):
        with self.assertRaises(ValueError):
            live.validate_steps([{"action": "teleport"}])
        with self.assertRaises(ValueError):
            live.validate_steps([{"action": "nav"}])  # needs "view"
        with self.assertRaises(ValueError):
            live.validate_steps([])

    def test_tour_performs_real_clicks_and_views(self):
        tour = live.SCENARIOS["tour"]
        actions = [step["action"] for step in tour]
        for needed in ("nav", "tab", "card", "scroll", "close", "reload", "back"):
            with self.subTest(action=needed):
                self.assertIn(needed, actions)
        views = [step.get("view") for step in tour if step["action"] == "nav"]
        self.assertIn("home", views)
        self.assertIn("discover", views)
        self.assertIn("library", views)

    def test_finder_scenario_opens_a_registry_site_and_reads_its_sources(self):
        steps = live.SCENARIOS["finder"]
        registry = [step for step in steps if step["action"] == "registry"]
        self.assertTrue(registry)
        self.assertEqual(registry[0].get("index", 0), 0)
        # Opening the detail sheet must not click any send/download button.
        for step in steps:
            self.assertNotIn("nzb", str(step.get("selector") or ""))
            self.assertNotIn("Kirim", str(step.get("note") or ""))

    def test_selected_scenario_opens_a_keyword_card_and_reads_its_sources(self):
        steps = live.SCENARIOS["selected"]
        tabs = [step for step in steps if step["action"] == "tab"]
        self.assertTrue(any(step.get("label") == "Selected Adults Media" for step in tabs))
        registry = [step for step in steps if step["action"] == "registry"]
        self.assertTrue(registry)
        self.assertEqual(registry[0].get("index", 0), 0)
        for step in steps:
            self.assertNotIn("nzb", str(step.get("selector") or ""))
            self.assertNotIn("Kirim", str(step.get("note") or ""))

    def test_tour_checks_filter_hash_reload_and_back(self):
        steps = live.SCENARIOS["tour"]
        reloads = [step for step in steps if step["action"] == "reload"]
        backs = [step for step in steps if step["action"] == "back"]
        self.assertEqual(len(reloads), 1)
        self.assertEqual(len(backs), 1)
        self.assertIn("location.hash", str(reloads[0].get("js") or ""))
        self.assertIn("taste", str(backs[0].get("js") or ""))

    def test_tour_checks_person_autocomplete_from_the_catalog(self):
        joined = " ".join(
            f"{step.get('js') or ''} {step.get('after') or ''}"
            for step in live.SCENARIOS["tour"]
        )
        for needle in ("v6-director-options", "v6-cast-options", "nolan", "opt.label"):
            with self.subTest(needle=needle):
                self.assertIn(needle, joined)

    def test_list_js_targets_selector_index_and_text(self):
        js = live.list_js(".v6-channel-tab", index=1, text="Movies & series")
        self.assertIn('document.querySelectorAll(".v6-channel-tab")', js)
        self.assertIn('"Movies & series"', js)
        # Hidden duplicates (header pill + phone menu sheet) never get clicked.
        self.assertIn("const visible = list.filter((x) => x.checkVisibility", js)
        self.assertIn("visible[1]", js)
        self.assertIn("scrollIntoView", js)


if __name__ == "__main__":
    unittest.main()
