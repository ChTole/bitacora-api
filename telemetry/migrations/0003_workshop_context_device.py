"""
Agrega context.device a las sesiones del Taller que no lo tienen. Ver docs/decisiones/006.

El contexto se recalcula con el analizador, desde los eventos guardados, que no se modifican:
las sesiones anteriores al visor deducen device de mobile, y las del visor lo toman del evento.
Solo cambia context: summary y summary_version quedan como estaban.
Se puede ejecutar más de una vez: solo busca las sesiones sin context.device.
"""

from django.db import migrations

COLLECTION = "sessions"
SIMULATION_ID = "taller-ensamblado"


def apply(apps, schema_editor):
    from telemetry.analyzers import get_analyzer

    analyzer = get_analyzer(SIMULATION_ID)
    sessions = schema_editor.connection.database[COLLECTION]
    pending = sessions.find({"simulation_id": SIMULATION_ID, "context.device": {"$exists": False}},
                            {"events": 1})
    for session in pending:
        context = analyzer.context(session.get("events") or [])
        if context:
            sessions.update_one({"_id": session["_id"]}, {"$set": {"context": context}})


class Migration(migrations.Migration):
    dependencies = [
        ("telemetry", "0002_sessions_validator_and_workshop_index"),
    ]

    operations = [
        # Sin reversión: el contexto anterior es el mismo, sin device
        migrations.RunPython(apply, migrations.RunPython.noop),
    ]
