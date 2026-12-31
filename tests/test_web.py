from __future__ import annotations

import re
import unittest
from html.parser import HTMLParser
from pathlib import Path


WEB_ROOT = Path(__file__).parents[1] / "app" / "web"


class IdParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if values.get("id"):
            self.ids.append(str(values["id"]))


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = (WEB_ROOT / "index.html").read_text(encoding="utf-8")
        cls.javascript = (WEB_ROOT / "app.js").read_text(encoding="utf-8")
        cls.styles = (WEB_ROOT / "styles.css").read_text(encoding="utf-8")
        cls.parser = IdParser()
        cls.parser.feed(cls.html)

    def test_html_ids_are_unique_and_javascript_references_exist(self) -> None:
        self.assertEqual(len(self.parser.ids), len(set(self.parser.ids)))
        references = set(re.findall(r'byId\("([^"]+)"\)', self.javascript))
        self.assertFalse(references - set(self.parser.ids))
        self.assertTrue({"dashboard", "history", "pellets", "config", "schedules"}.issubset(self.parser.ids))

    def test_tab_controls_reference_existing_panels(self) -> None:
        controls = re.findall(r'id="tab-[^"]+"[^>]*aria-controls="([^"]+)"', self.html)
        self.assertCountEqual(controls, ["dashboard", "history", "pellets", "config", "schedules"])
        self.assertTrue(set(controls).issubset(self.parser.ids))

    def test_thermostat_status_and_dynamic_action_are_only_on_dashboard(self) -> None:
        match = re.search(r'<button id="thermostat-action"[^>]*>', self.html)
        self.assertIsNotNone(match)
        self.assertIn("disabled", match.group(0))
        self.assertNotIn('role="switch"', match.group(0))
        self.assertNotIn("aria-checked", match.group(0))
        self.assertIn('id="thermostat-stove-status"', self.html)
        self.assertIn("État du poêle : indisponible", self.html)
        self.assertIn('id="thermostat-automation-state"', self.html)
        self.assertIn("Automatisme : indisponible", self.html)
        self.assertIn("thermostatActionTarget", self.javascript)
        self.assertIn("handleThermostatAction", self.javascript)
        self.assertIn("Armer le démarrage auto", self.javascript)
        self.assertIn("Arrêter le poêle", self.javascript)
        self.assertIn("stove_status_code", self.javascript)
        self.assertNotIn("Fonctionnement : On/Off", self.html + self.javascript)
        self.assertNotIn("thermostat-toggle", self.html + self.javascript)
        self.assertNotIn("thermostat-threshold", self.html + self.javascript)
        self.assertNotIn("THERMOSTAT_DELTA", self.html + self.javascript)
        self.assertNotIn("thermostat-dialog", self.html)
        self.assertNotIn("thermostat-safety", self.html)
        self.assertIn('command.payload.source === "automation"', self.javascript)
        self.assertNotIn("startThermostatCountdown", self.javascript)

        self.assertEqual(self.html.count('class="thermostat-bar"'), 1)
        dashboard = self.html.index('<section id="dashboard"')
        history = self.html.index('<section id="history"')
        thermostat = self.html.index('class="thermostat-bar"')
        refresh = self.html.index('id="refresh"', dashboard)
        metrics = self.html.index('<div class="metrics">', dashboard)
        self.assertLess(dashboard, refresh)
        self.assertLess(refresh, thermostat)
        self.assertLess(thermostat, metrics)
        self.assertLess(metrics, history)
        self.assertNotIn('id="stove-state"', self.html)
        self.assertNotIn('byId("stove-state")', self.javascript)

    def test_config_tab_is_named_configuration(self) -> None:
        match = re.search(r'<button id="tab-config"[^>]*>(.*?)</button>', self.html, re.DOTALL)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "Configuration")

    def test_stove_registers_stay_read_only_with_separate_refresh_settings(self) -> None:
        match = re.search(r'<section id="config".*?</section>', self.html, re.DOTALL)
        self.assertIsNotNone(match)
        panel = match.group(0)
        self.assertIn("Registres du poêle en consultation uniquement", panel)
        self.assertIn('id="config-sections"', panel)
        self.assertIn('id="refresh-settings-form"', panel)
        self.assertIn('id="poll-interval"', panel)
        self.assertIn("loadStoveConfig", self.javascript)
        self.assertIn("saveRefreshSettings", self.javascript)

    def test_pellet_tab_documents_theoretical_estimate_and_manual_sacks(self) -> None:
        self.assertIn('id="pellet-season"', self.html)
        self.assertIn('id="pellet-usage-body"', self.html)
        self.assertIn("Estimation théorique, pas une mesure de consommation.", self.html)
        self.assertIn("notés manuellement", self.html)
        self.assertIn("ne sont ni détectés ni déduits automatiquement", self.html)
        self.assertIn('api(`/api/v1/pellet-usage${query}`)', self.javascript)
        self.assertIn("loadPelletUsage", self.javascript)

    def test_history_period_filter_defaults_to_day(self) -> None:
        match = re.search(r'<select id="history-period">(.*?)</select>', self.html, re.DOTALL)
        self.assertIsNotNone(match)
        options = match.group(1)
        self.assertIn('value="day" selected', options)
        for period in ("day", "week", "month", "year"):
            self.assertIn(f'value="{period}"', options)
        self.assertNotIn("history-limit", self.html + self.javascript)

    def test_svg_references_reference_existing_symbols(self) -> None:
        references = set(re.findall(r'href="#([^"]+)"', self.html))
        self.assertTrue(references)
        self.assertTrue(references.issubset(set(self.parser.ids)))

    def test_svg_visibility_uses_attributes_instead_of_html_property(self) -> None:
        self.assertNotIn("icon.hidden", self.javascript)
        self.assertEqual(self.javascript.count('icon.removeAttribute("hidden")'), 2)
        self.assertIn('icon.setAttribute("hidden", "")', self.javascript)

    def test_history_has_a_csv_export_for_the_selected_period(self) -> None:
        self.assertIn('id="export-history"', self.html)
        self.assertIn("Exporter CSV", self.html)
        self.assertIn("exportHistory", self.javascript)
        self.assertIn('/api/v1/measurements.csv?period=${encodeURIComponent(period)}', self.javascript)
        self.assertIn('addEventListener("click", exportHistory)', self.javascript)

    def test_refresh_interval_is_configurable_and_displayed(self) -> None:
        match = re.search(r'<input id="poll-interval"[^>]*>', self.html)
        self.assertIsNotNone(match)
        self.assertIn('min="1"', match.group(0))
        self.assertIn('max="60"', match.group(0))
        self.assertIn('value="30"', match.group(0))
        self.assertIn('id="refresh-interval-footer"', self.html)
        self.assertIn("Actualisation automatique : chargement…", self.html)
        self.assertIn("poll_interval_seconds", self.javascript)
        self.assertIn("scheduleRefresh", self.javascript)
        self.assertNotIn("30000", self.javascript)

    def test_header_actions_stay_on_one_row_on_small_screens(self) -> None:
        self.assertIn("flex-wrap: nowrap", self.styles)
        self.assertIn("flex-direction: row", self.styles)
        self.assertIn("font-size: 0.68rem", self.styles)

    def test_static_resources_are_versioned(self) -> None:
        self.assertRegex(self.html, r'<script defer src="/app\.js\?v=[^"]+"></script>')
        self.assertRegex(self.html, r'<link rel="stylesheet" href="/styles\.css\?v=[^"]+">')
        self.assertIn('/app.js?v=10', self.html)
        self.assertIn('/styles.css?v=10', self.html)

    def test_temperature_input_uses_safety_bounds(self) -> None:
        match = re.search(r'<input name="temperature"[^>]*>', self.html)
        self.assertIsNotNone(match)
        self.assertIn('min="5"', match.group(0))
        self.assertIn('max="28"', match.group(0))
        self.assertIn("currentConfig.setpoint_max : 28", self.javascript)

    def test_live_setpoint_controls_submit_without_modal(self) -> None:
        for element_id in ("setpoint-minus", "setpoint-plus", "setpoint-review"):
            with self.subTest(element_id=element_id):
                match = re.search(rf'<button id="{element_id}"[^>]*>', self.html)
                self.assertIsNotNone(match)
                self.assertIn("disabled", match.group(0))
        self.assertIn("submitSetpoint", self.javascript)
        self.assertIn('addEventListener("click", submitSetpoint)', self.javascript)
        self.assertNotIn("setpoint-dialog", self.html + self.javascript)
        self.assertNotIn("setpoint-confirm", self.html + self.javascript)
        self.assertNotIn("setpoint-cancel", self.html + self.javascript)
        self.assertNotIn("startSetpointCountdown", self.javascript)


if __name__ == "__main__":
    unittest.main()
