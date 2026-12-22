from typing import Set, Tuple

# -------------------------------------------------------------
# Konstanten
# -------------------------------------------------------------
TASKS = ["KL", "K", "FD", "S", "HR", "H", "HL", "B", "W", "P_gruen", "P", "A", "SC", "U", "KR", "-"]
TASKS_SET = set(TASKS)

FULL_TIME_ROLES = {"FSJ", "AZUBI", "FEST", "FERIE"}
SCHEDULED_ROLES = FULL_TIME_ROLES | {"PART_TIME"}

# Erlaubte Schicht-Kombinationen an einem Tag (Slot1, Slot2)
ALLOWED_COMBIS: Set[Tuple[str, str]] = {
    ("K", "H"), ("H", "K"),
    ("K", "FD"), ("P", "FD"),
    ("FD", "H"), ("FD", "P"),
    ("S", "H"), ("H", "S"), ("H", "P"),
    ("S", "P"), ("P", "S"),
    ("S", "K"), ("K", "S"),
    ("W", "S"), ("P_gruen", "S"),
    ("HR", "K"), ("K", "HR"),
    ("HR", "P"), ("P", "HR"),
    ("HR", "W"), ("W", "HR"),
    ("W", "H"), ("H", "W"),
    ("W", "K"), ("K", "W"),
    ("W", "P"), ("P", "W"),
    ("K", "P"), ("P", "K"),
    ("P_gruen", "W"), ("W", "P_gruen"),
    ("P_gruen", "K"), ("K", "P_gruen"),
    ("P_gruen", "H"), ("H", "P_gruen"),
}
