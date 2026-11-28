"""Migración 0003: context.device en las sesiones del Taller ya guardadas (ADR 006)."""

import importlib
from datetime import datetime, timezone
from types import SimpleNamespace

from django.test import SimpleTestCase

from telemetry import store
from telemetry.tests.test_schema import valid_session

migration = importlib.import_module("telemetry.migrations.0003_workshop_context_device")


NOW = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)


def started(**data):
    # Con todos los campos obligatorios: el validador $jsonSchema rechaza los eventos incompletos
    return [{"sequence": 1, "timestamp": NOW, "received_at": NOW, "type": "assembly_started",
             "data": {"furniture_id": "stool", "app_version": "1.1.1", "joints": 4, **data}}]


class ContextDeviceMigrationTests(SimpleTestCase):
    def setUp(self):
        self.sessions = store.sessions_collection()
        self.editor = SimpleNamespace(connection=SimpleNamespace(database={"sessions": self.sessions}))

    def tearDown(self):
        self.sessions.delete_many({})

    def add(self, events, context, simulation_id="taller-ensamblado"):
        document = valid_session(session_id=str(len(list(self.sessions.find())) + 1),
                                 simulation_id=simulation_id, events=events, event_count=len(events),
                                 context=context, summary={"source": "client"}, summary_version=1)
        self.sessions.insert_one(document)
        return document["session_id"]

    def run_migration(self):
        migration.apply(None, self.editor)

    def get(self, session_id):
        return self.sessions.find_one({"session_id": session_id})

    def test_legacy_sessions_get_device_from_mobile(self):
        web = self.add(started(mobile=False), {"furniture_id": "stool", "mobile": False})
        phone = self.add(started(mobile=True), {"furniture_id": "stool", "mobile": True})
        self.run_migration()
        self.assertEqual(self.get(web)["context"]["device"], "desktop")
        self.assertEqual(self.get(phone)["context"]["device"], "mobile")

    def test_headset_sessions_get_device_from_event(self):
        # Guardadas antes de esta versión: el evento trae device, el contexto no
        headset = self.add(started(device="xr", mobile=False), {"furniture_id": "stool", "mobile": False})
        self.run_migration()
        self.assertEqual(self.get(headset)["context"]["device"], "xr")

    def test_only_context_changes(self):
        session_id = self.add(started(mobile=True), {"furniture_id": "stool", "mobile": True})
        before = self.get(session_id)
        self.run_migration()
        after = self.get(session_id)
        self.assertEqual(after["events"], before["events"])
        self.assertEqual(after["summary"], before["summary"])
        self.assertEqual(after["summary_version"], 1)

    def test_is_idempotent_and_skips_other_simulations(self):
        other = self.add(started(mobile=True), {}, simulation_id="otra")
        done = self.add(started(device="xr"), {"device": "xr", "custom": 1})
        self.run_migration()
        self.run_migration()
        self.assertEqual(self.get(other)["context"], {})
        self.assertEqual(self.get(done)["context"], {"device": "xr", "custom": 1})