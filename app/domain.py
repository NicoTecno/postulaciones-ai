"""Constantes del dominio compartidas por todo el backend."""

# Niveles de experiencia con una herramienta, de menor a mayor.
# El nivel es la "fuente de verdad" que impide inflar la experiencia al redactar.
LEVELS = ["ninguno", "conceptual", "curso", "proyecto", "produccion"]
LEVEL_RANK = {name: i for i, name in enumerate(LEVELS)}

ENTRY_TYPES = [
    "perfil",       # resumen breve de quién sos (se incluye siempre)
    "proyecto",
    "experiencia",
    "curso",
    "herramienta",
    "concepto",
    "historia",     # anécdotas tipo situación-acción-resultado
    "dato_fijo",    # disponibilidad, pretensión salarial, modalidad, etc.
    "otro",
]

LANGS = ["es", "en"]
