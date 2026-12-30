from __future__ import annotations

from typing import Any

from .db import Database


STATUS_LABELS = {
    0: "Arrêté",
    1: "Attente de démarrage",
    2: "Allumage",
    4: "Flamme présente",
    5: "Fonctionnement",
    7: "Nettoyage final",
    8: "Arrêt éco",
}
MAIN_LABELS = {
    2: "État du poêle",
    3: "Alarme",
    5: "Vitesse extracteur",
    6: "Température ambiante",
    50: "Consigne ambiante",
    51: "Puissance / mode de ventilation",
    175: "Configuration de canalisation",
    59: "Jour de la semaine — horloge",
    60: "Heure — horloge",
    61: "Minute — horloge",
    62: "Jour — horloge",
    63: "Mois — horloge",
    64: "Année — horloge",
}
DIRECTIONS = {
    0: "Arrière gauche",
    1: "3/4 arrière gauche",
    2: "Milieu",
    3: "3/4 arrière droit",
    4: "Arrière droit",
}
SPLITS = {
    0: "Avant / arrière gauche",
    1: "Égal",
    2: "Arrière / arrière droit",
}


def _registers(snapshot: dict[str, Any]) -> dict[int, int]:
    return {
        int(register): int(value)
        for register, value in snapshot["payload"].get("params", [])
    }


def _raw(value: Any) -> str:
    return "Non transmis" if value is None else str(value)


def _row(
    register: Any,
    label: str,
    raw: Any,
    display: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    return {
        "register": str(register),
        "label": label,
        "raw": raw,
        "value": _raw(raw) if display is None else display,
        "note": note,
    }


def _section(
    title: str,
    snapshot: dict[str, Any] | None,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "title": title,
        "updated_at": snapshot.get("updated_at") if snapshot else None,
        "rows": rows,
    }


def _main_row(register: int, raw: int | None, payload: dict[str, Any]) -> dict[str, Any]:
    label = MAIN_LABELS[register]
    note = ""
    display = None
    if register == 2:
        display = f"{_raw(raw)} · {STATUS_LABELS.get(raw, 'État inconnu')}"
    elif register == 3:
        alarm_text = str(payload.get("alr") or "").strip()
        display = _raw(raw) + (f" · {alarm_text}" if alarm_text else "")
        note = "Code et texte d’alarme brut."
    elif register == 5:
        display = f"Brut {_raw(raw)}"
        note = "Conversion en tr/min non validée pour le modèle 8."
    elif register == 6:
        display = "Non transmis" if raw is None else f"{raw} °C"
    elif register == 50:
        if raw is None:
            display = "Non transmis"
        elif raw == 41:
            display = "Manuel (41)"
        else:
            display = f"{raw} °C"
    elif register == 51:
        display = (
            _raw(raw)
            if raw is None or not 1 <= raw <= 5
            else f"Niveau {raw}"
        )
        note = "Niveau de chauffe et mode de ventilation selon la documentation tierce."
    elif register == 175:
        note = "Cette valeur détermine le rôle des registres 187 et 188."
    elif 59 <= register <= 64:
        note = "Valeur BCD brute de l’horloge du module."
    return _row(register, label, raw, display, note)


def _fan_value(raw: int | None) -> str:
    if raw is None:
        return "Non transmis"
    if raw == 0:
        return "OFF (0)"
    if 1 <= raw <= 5:
        return f"P{raw} ({raw})"
    if raw == 6:
        return "AUTO (6)"
    return f"Brut {raw}"


def _ducting_row(
    register: int,
    raw: int | None,
    configuration: int | None,
) -> tuple[str, dict[str, Any]]:
    if register == 175:
        return "documented", _row(
            register,
            "Configuration de canalisation",
            raw,
            note="Valeur lue en catégorie 6 et répétée en catégorie 2 si disponible.",
        )
    if register in {184, 185}:
        display = _raw(raw)
        if raw == 5:
            display = "OFF (5)"
        elif raw == 6:
            display = "Externe (6)"
        elif raw is not None:
            display = f"Brut {raw}"
        return "documented", _row(
            register,
            f"Consigne de canalisation — registre {register}",
            raw,
            display,
            "Valeurs spéciales documentées : 5 = OFF, 6 = externe.",
        )
    if register in {187, 188}:
        role = None
        if register == 187 and configuration == 3:
            role = "Ventilation avant"
        elif register == 187 and configuration == 4:
            role = "Ventilation arrière gauche"
        elif register == 188 and configuration == 2:
            role = "Ventilation arrière gauche"
        label = role or f"Registre {register} — rôle non confirmé"
        note = (
            f"Configuration 175 = {_raw(configuration)}. "
            "Lecture seule ; le rôle dépend de cette configuration."
        )
        return "documented", _row(
            register, label, raw, _fan_value(raw), note
        )
    if register == 189:
        return "documented", _row(
            register,
            "Direction de canalisation",
            raw,
            DIRECTIONS.get(raw, _raw(raw)),
            "Correspondance documentée ; effet physique non garanti.",
        )
    if register == 190:
        return "documented", _row(
            register,
            "Répartition de canalisation",
            raw,
            SPLITS.get(raw, _raw(raw)),
            "Correspondance documentée ; effet physique non garanti.",
        )
    if register in {191, 192, 193}:
        return "documented", _row(
            register,
            f"Sonde externe {register - 190}",
            raw,
            note="Valeur brute ; affectation précise non confirmée.",
        )
    return "unknown", _row(
        register,
        f"Registre {register}",
        raw,
        note="Valeur brute conservée pour rétro-ingénierie ; signification non documentée.",
    )


def build_stove_config(
    database: Database,
    thermostat_delta: float | None,
) -> dict[str, Any]:
    main = database.config_payload(2)
    ducting = database.config_payload(6)
    delta_display = (
        "Non configuré — ON désactivé"
        if thermostat_delta is None
        else f"{thermostat_delta:g} °C"
    )
    sections = [
        _section(
            "DomoPoel — thermostat logique",
            None,
            [
                _row(
                    "env",
                    "Delta ON/OFF (THERMOSTAT_DELTA)",
                    thermostat_delta,
                    delta_display,
                    "Valeur logicielle, pas un registre lu sur le poêle.",
                )
            ],
        )
    ]
    if main:
        payload = main["payload"]
        registers = _registers(main)
        rows = [
            _main_row(register, registers.get(register), payload)
            for register in (2, 3, 5, 6, 50, 51, 175)
        ]
        rows.extend(
            _main_row(register, registers[register], payload)
            for register in range(59, 65)
            if register in registers
        )
        rows.extend(
            [
                _row(
                    "chrono",
                    "Indicateur de programmation (chrono)",
                    payload.get("chrono"),
                    note="Ne suffit pas à identifier le programme actif.",
                ),
                _row(
                    "flame",
                    "Indicateur flamme (flame)",
                    payload.get("flame"),
                    note="Ne prouve pas la présence d’une flamme sur le modèle 8.",
                ),
            ]
        )
        sections.append(_section("Catégorie 2 — paramètres principaux", main, rows))
        unknown = [
            _row(
                register,
                f"Registre {register}",
                raw,
                note="Valeur brute non documentée ; aucune fonction supposée.",
            )
            for register, raw in sorted(registers.items())
            if register not in MAIN_LABELS
        ]
        if unknown:
            sections.append(
                _section("Catégorie 2 — registres non documentés", main, unknown)
            )
    else:
        sections.append(_section("Catégorie 2 — paramètres principaux", None, []))

    if ducting:
        registers = _registers(ducting)
        configuration = registers.get(175)
        documented = []
        unknown = []
        for register, raw in sorted(registers.items()):
            kind, row = _ducting_row(register, raw, configuration)
            if kind == "documented":
                documented.append(row)
            else:
                unknown.append(row)
        sections.append(
            _section("Catégorie 6 — ventilation et canalisation", ducting, documented)
        )
        if unknown:
            sections.append(
                _section("Catégorie 6 — registres non documentés", ducting, unknown)
            )
    else:
        sections.append(
            _section("Catégorie 6 — ventilation et canalisation", None, [])
        )
    return {
        "read_only": True,
        "sections": sections,
        "unavailable": [
            {
                "label": "Delta Confort Clima du poêle",
                "reason": "Registre 74 / catégorie 11 non documenté pour le KTR-AIR BLDC modèle 8 ; non interrogé.",
            },
            {
                "label": "Vitesse de descente des granulés / vis sans fin",
                "reason": "Aucun registre documenté dans les sources disponibles ; aucune valeur inventée.",
            },
        ],
    }
