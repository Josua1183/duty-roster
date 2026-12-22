"""Kompatibilitäts-Fassade für die Dienstplanberechnung."""

from ortools.sat.python import cp_model

from .solver_constants import (
    ALLOWED_COMBIS,
    FULL_TIME_ROLES,
    SCHEDULED_ROLES,
    TASKS,
    TASKS_SET,
)
from .solver_demand import (
    _normalize_task_for_model,
    berechne_hausputz,
    berechne_kuechenhelfer,
    bestimme_fruehdienst_typ,
    ermittle_tages_bedarfe,
)
from . import solver_engine


def berechne_monatsplan_in_db(year: int, month: int, preserve_manual: bool = True) -> tuple[bool, str]:
    """Berechnet den Monatsplan und speichert ihn; alter Importpfad bleibt erhalten."""
    return solver_engine._berechne_monatsplan_in_db(
        year, month, preserve_manual=preserve_manual, cp_model_module=cp_model
    )
