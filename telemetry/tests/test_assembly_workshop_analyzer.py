"""
Tests del analizador del Taller (docs/metricas.md). No usan la base de datos.

La sesión de ejemplo, "Tero Alegre", es una sesión real del servidor de prueba: mesa ratona,
24 eventos, con fallas, uniones deshechas y consultas a la ayuda.
"""

import copy
import json
from pathlib import Path

from django.test import SimpleTestCase

from telemetry.analyzers import get_analyzer
from telemetry.analyzers.assembly_workshop import AssemblyWorkshopAnalyzer

SAMPLE = json.loads((Path(__file__).parent / "data" / "sesion_tero_alegre.json").read_text(encoding="utf-8"))


def sample_events():
    return copy.deepcopy(SAMPLE["events"])


class AssemblyWorkshopAnalyzerTests(SimpleTestCase):
    def setUp(self):
        self.analyzer = AssemblyWorkshopAnalyzer()

    def test_is_registered(self):
        self.assertIsInstance(get_analyzer("taller-ensamblado"), AssemblyWorkshopAnalyzer)

    def test_context(self):
        self.assertEqual(self.analyzer.context(sample_events()), {
            "furniture_id": "living_room_table",
            "app_version": "1.1.1",
            "device": "desktop",   # deducido de mobile: la sesión es anterior al visor
            "mobile": False,
            "joints_total": 4,
        })

    def test_summary_of_sample_session(self):
        # Los mismos valores de la verificación en docs/metricas.md
        self.assertEqual(self.analyzer.summary(sample_events(), "completed"), {
            "source": "client",
            "outcome": "checked",
            "completed": True,
            "correct": True,
            "duration_seconds": 166.3,
            "time_to_first_joint_seconds": 26.0,
            "joints_total": 4,
            "joints_completed": 4,
            "incorrect_joints": 0,
            "connections": 7,
            "undos": 2,
            "detaches": 1,
            "failed_attempts": 8,
            "failures_by_reason": {"blocked": 2, "position": 6},
            "help_requests": 2,
            "help_seconds": 3.1,
            "controls_views": 2,
            "controls_seconds": 6.1,
            "grabs": 52,
            "rotations": 23,
            "consistent": True,
            "discrepancies": [],
            "resets": 0,
            "attempts": [{"outcome": "checked", "source": "client", "duration_seconds": 166.3,
                          "joints_completed": 4, "incorrect_joints": 0, "failed_attempts": 8,
                          "help_requests": 2}],
        })

    def test_without_final_event_uses_events(self):
        # Por ejemplo, si se cerró la pestaña: el último evento no llega
        events = [e for e in sample_events() if e["type"] != "assembly_checked"]
        summary = self.analyzer.summary(events, "abandoned")
        self.assertEqual(summary["source"], "events")
        self.assertEqual(summary["outcome"], "none")
        self.assertEqual(summary["joints_completed"], 4)
        self.assertEqual(summary["failed_attempts"], 8)
        self.assertEqual(summary["duration_seconds"], 165.4)   # último elapsed_seconds registrado
        self.assertIsNone(summary["grabs"])
        self.assertIsNone(summary["consistent"])
        self.assertIsNone(summary["discrepancies"])

    def test_abandoned_assembly(self):
        events = sample_events()
        events[-1]["type"] = "assembly_abandoned"
        self.assertEqual(self.analyzer.summary(events, "abandoned")["outcome"], "abandoned")

    def test_missing_event_is_a_discrepancy(self):
        events = [e for e in sample_events() if e["sequence"] != 2]   # una falla menos
        summary = self.analyzer.summary(events, "completed")
        self.assertFalse(summary["consistent"])
        self.assertEqual(summary["discrepancies"],
                         [{"field": "failed_attempts", "client": 8, "events": 7, "attempt": 1}])
        # El valor informado es el del cliente
        self.assertEqual(summary["failed_attempts"], 8)

    def test_incorrect_joint_from_events(self):
        events = [e for e in sample_events() if e["type"] != "assembly_checked"]
        for e in events:
            if e["sequence"] == 21:   # la última unión, que queda vigente
                e["data"]["expected"] = False
        summary = self.analyzer.summary(events, "abandoned")
        self.assertEqual(summary["incorrect_joints"], 1)
        self.assertTrue(summary["completed"])
        self.assertFalse(summary["correct"])

    def test_seconds_tolerate_rounding(self):
        events = sample_events()
        events[-1]["data"]["help_seconds"] = 3.2   # suma sin redondear del cliente: 3.15
        self.assertTrue(self.analyzer.summary(events, "completed")["consistent"])

    def test_no_events(self):
        self.assertEqual(self.analyzer.context([]), {})
        summary = self.analyzer.summary([], "abandoned")
        self.assertEqual(summary["source"], "events")
        self.assertIsNone(summary["joints_total"])
        self.assertFalse(summary["completed"])
        self.assertIsNone(summary["duration_seconds"])
        self.assertIsNone(summary["time_to_first_joint_seconds"])


def started(**data):
    return {"type": "assembly_started",
            "data": {"furniture_id": "stool", "app_version": "1.2.0", "pieces": 5, "joints": 4, **data}}


class DeviceTests(SimpleTestCase):
    def setUp(self):
        self.analyzer = AssemblyWorkshopAnalyzer()

    def context(self, **data):
        return self.analyzer.context([started(**data)])

    def test_device_is_copied(self):
        self.assertEqual(self.context(device="xr", mobile=False)["device"], "xr")
        self.assertEqual(self.context(device="mobile", mobile=True)["device"], "mobile")

    def test_legacy_sessions_use_mobile(self):
        self.assertEqual(self.context(mobile=True)["device"], "mobile")
        self.assertEqual(self.context(mobile=False)["device"], "desktop")

    def test_mobile_is_derived_from_device(self):
        # El visor no cuenta como móvil, aunque el evento diga otra cosa
        self.assertFalse(self.context(device="xr", mobile=True)["mobile"])
        self.assertTrue(self.context(device="mobile")["mobile"])

    def test_unknown_device(self):
        context = self.context(device="tv")
        self.assertIsNone(context["device"])
        self.assertIsNone(context["mobile"])


class ResetTests(SimpleTestCase):
    """Sesiones con reinicios: resultado del último intento, esfuerzo de todos (docs/metricas.md, Reinicios)."""

    def setUp(self):
        self.analyzer = AssemblyWorkshopAnalyzer()
        self.first = [e for e in sample_events() if e["type"] != "assembly_checked"]
        self.checked = sample_events()[-1]

    def reset(self, **data):
        return {"type": "assembly_reset", "data": data}

    def full_reset(self):
        # El mismo resumen del evento final, como recomienda metricas.md
        return self.reset(**{**self.checked["data"], "completed": True})

    def second_attempt(self, final=True):
        events = [started(), {"type": "joint_attempt_failed",
                              "data": {"mortise": "m1", "reason": "orientation", "elapsed_seconds": 5.0}},
                  {"type": "joint_completed",
                   "data": {"tenon": "t1", "mortise": "m1", "expected": True, "elapsed_seconds": 9.0}}]
        if final:
            events.append({"type": "assembly_checked", "data": {
                "completed": False, "correct": False, "duration_seconds": 12.0, "joints_total": 4,
                "joints_completed": 1, "incorrect_joints": 0, "failed_attempts": 1, "undos": 0, "detaches": 0,
                "help_requests": 0, "help_seconds": 0, "controls_views": 0, "controls_seconds": 0,
                "grabs": 3, "rotations": 1}})
        return events

    def test_without_resets_has_one_attempt(self):
        summary = self.analyzer.summary(sample_events(), "completed")
        self.assertEqual(summary["resets"], 0)
        self.assertEqual(len(summary["attempts"]), 1)

    def test_result_from_last_attempt_and_effort_from_all(self):
        events = self.first + [self.full_reset()] + self.second_attempt()
        summary = self.analyzer.summary(events, "completed")

        self.assertEqual(summary["resets"], 1)
        self.assertEqual([a["outcome"] for a in summary["attempts"]], ["reset", "checked"])
        # Resultado: el del último intento
        self.assertEqual(summary["outcome"], "checked")
        self.assertFalse(summary["completed"])
        self.assertEqual(summary["joints_completed"], 1)
        # Esfuerzo: la suma
        self.assertEqual(summary["duration_seconds"], 178.3)    # 166.3 + 12.0
        self.assertEqual(summary["failed_attempts"], 9)          # 8 + 1
        self.assertEqual(summary["failures_by_reason"], {"position": 6, "blocked": 2, "orientation": 1})
        self.assertEqual(summary["connections"], 8)              # 7 + 1
        self.assertEqual(summary["help_requests"], 2)
        self.assertEqual(summary["grabs"], 55)                   # 52 + 3
        self.assertEqual(summary["time_to_first_joint_seconds"], 26.0)
        self.assertTrue(summary["consistent"])

    def test_joints_do_not_carry_over(self):
        # Sin resumen del cliente: las uniones del primer intento no cuentan en el segundo
        events = self.first + [self.reset(joints_completed=4, elapsed_seconds=166.3)] + self.second_attempt(final=False)
        summary = self.analyzer.summary(events, "abandoned")
        self.assertEqual(summary["joints_completed"], 1)
        self.assertEqual(summary["outcome"], "none")
        self.assertEqual(summary["source"], "events")

    def test_partial_reset_uses_events(self):
        # El assembly_reset actual del Taller solo trae uniones y tiempo
        events = self.first + [self.reset(joints_completed=4, elapsed_seconds=166.3)] + self.second_attempt()
        summary = self.analyzer.summary(events, "completed")
        self.assertEqual(summary["attempts"][0]["source"], "events")
        self.assertEqual(summary["failed_attempts"], 9)
        self.assertIsNone(summary["grabs"])      # el primer intento no los tiene
        self.assertTrue(summary["consistent"])   # el último intento se verificó

    def test_discrepancy_names_the_attempt(self):
        second = self.second_attempt()
        second[-1]["data"]["failed_attempts"] = 2
        summary = self.analyzer.summary(self.first + [self.full_reset()] + second, "completed")
        self.assertFalse(summary["consistent"])
        self.assertEqual(summary["discrepancies"], [{"field": "failed_attempts", "client": 2, "events": 1, "attempt": 2}])

    def test_events_after_close_stay_in_last_attempt(self):
        events = sample_events() + [{"type": "session_paused", "data": None}]
        summary = self.analyzer.summary(events, "completed")
        self.assertEqual(len(summary["attempts"]), 1)
        self.assertEqual(summary["outcome"], "checked")
