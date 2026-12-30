from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from app.db import Database
from app.stove_config import build_stove_config


class StoveConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.temporary.name) / "domopoel.db")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_empty_config_marks_unavailable_parameters(self) -> None:
        report = build_stove_config(self.database, None)
        self.assertTrue(report["read_only"])
        self.assertEqual(len(report["sections"]), 3)
        self.assertEqual(
            report["sections"][0]["rows"][0]["value"],
            "Non configuré — ON désactivé",
        )
        self.assertEqual(
            {item["label"] for item in report["unavailable"]},
            {
                "Delta Confort Clima du poêle",
                "Vitesse de descente des granulés / vis sans fin",
            },
        )

    def test_documented_and_unknown_registers_are_separated(self) -> None:
        self.database.update_config_payload(
            2,
            {
                "model": 8,
                "params": [
                    [0, 0],
                    [2, 5],
                    [3, 0],
                    [5, 100],
                    [6, 18],
                    [7, 239],
                    [50, 21],
                    [51, 2],
                    [175, 3],
                ],
                "chrono": 1,
                "flame": 1,
                "alr": "",
            },
        )
        self.database.update_config_payload(
            6,
            {
                "model": 8,
                "params": [
                    [175, 3],
                    [184, 20],
                    [185, 5],
                    [187, 6],
                    [188, 1],
                    [189, 2],
                    [190, 1],
                    [199, 42],
                ],
            },
        )
        report = build_stove_config(self.database, 2)
        sections = {section["title"]: section for section in report["sections"]}
        main = {
            row["register"]: row
            for row in sections["Catégorie 2 — paramètres principaux"]["rows"]
        }
        self.assertEqual(main["2"]["value"], "5 · Fonctionnement")
        self.assertEqual(main["5"]["value"], "Brut 100")
        self.assertEqual(main["6"]["value"], "18 °C")
        self.assertEqual(main["50"]["value"], "21 °C")
        self.assertEqual(main["51"]["value"], "Niveau 2")
        unknown_main = sections["Catégorie 2 — registres non documentés"]["rows"]
        self.assertEqual({row["register"] for row in unknown_main}, {"0", "7"})

        ducting = {
            row["register"]: row
            for row in sections["Catégorie 6 — ventilation et canalisation"]["rows"]
        }
        self.assertEqual(ducting["175"]["raw"], 3)
        self.assertEqual(ducting["184"]["value"], "Brut 20")
        self.assertEqual(
            ducting["184"]["label"], "Consigne de canalisation — registre 184"
        )
        self.assertEqual(ducting["185"]["value"], "OFF (5)")
        self.assertEqual(ducting["187"]["label"], "Ventilation avant")
        self.assertEqual(ducting["187"]["value"], "AUTO (6)")
        self.assertIn("rôle non confirmé", ducting["188"]["label"])
        self.assertEqual(ducting["189"]["value"], "Milieu")
        self.assertEqual(ducting["190"]["value"], "Égal")
        unknown_ducting = sections[
            "Catégorie 6 — registres non documentés"
        ]["rows"]
        self.assertEqual([row["register"] for row in unknown_ducting], ["199"])
        self.assertEqual(report["sections"][0]["rows"][0]["value"], "2 °C")
        serialized = json.dumps(report)
        self.assertNotIn("ssid", serialized.lower())
        self.assertNotIn("192.168", serialized)

    def test_fan_role_follows_ducting_configuration(self) -> None:
        for configuration, register in ((2, "188"), (4, "187")):
            with self.subTest(configuration=configuration):
                self.database.update_config_payload(
                    6,
                    {
                        "model": 8,
                        "params": [[175, configuration], [187, 5], [188, 2]],
                    },
                )
                report = build_stove_config(self.database, None)
                section = next(
                    section
                    for section in report["sections"]
                    if section["title"] == "Catégorie 6 — ventilation et canalisation"
                )
                rows = {row["register"]: row for row in section["rows"]}
                self.assertEqual(rows[register]["label"], "Ventilation arrière gauche")


if __name__ == "__main__":
    unittest.main()
