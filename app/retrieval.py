"""Recuperación de evidencia: búsqueda FTS5 (palabras clave, sin acentos) sobre tu banco.

Es deliberadamente simple y no necesita modelo de embeddings, así que funciona igual en
cualquier computadora. La interfaz `retrieve()` permite sumar embeddings más adelante.
"""
import re

STOPWORDS = set(
    """
    de la que el en y a los se del las un por con no una su para es al lo como más pero sus le ya o
    este sí porque esta entre cuando muy sin sobre también me hasta hay donde quien desde todo nos
    durante todos uno les ni contra otros ese eso ante ellos e esto antes algunos qué que unos yo otro
    otras otra él tanto esa estos mucho quienes nada muchos cual poco ella estar estas algunas algo
    mi mis tú te ti tu tus ellas cómo cuál cuáles cuándo dónde quién tenés tienes tiene tenía tuviste
    podés puedes podrías podría contame cuéntame cuéntanos cuenta dime decime has hay son fue era
    ser estás estás está están hacer hace hiciste usaste usas usás usar
    the of and to in is you your have has had with for on at by an be this that are was were what how
    why when which tell me about do does did can could would should it as or from describe give tenes
    """.split()
)
TOKEN_RE = re.compile(r"[\w#+]+", re.UNICODE)

# Tipos de pregunta que necesitan "datos fijos" (disponibilidad, pretensión, modalidad...)
DATA_QTYPES = {"salario", "disponibilidad"}


def terms_from(text: str, limit: int = 14) -> list:
    out, seen = [], set()
    for tok in TOKEN_RE.findall((text or "").lower()):
        if len(tok) < 3 or tok in STOPWORDS or tok.isdigit() or tok in seen:
            continue
        seen.add(tok)
        out.append(tok)
        if len(out) >= limit:
            break
    return out


def fts_query(terms) -> str:
    """OR de prefijos de 5 letras: 'automatización' y 'automatizar' comparten 'autom'."""
    parts = []
    for t in terms:
        stem = (t if len(t) <= 5 else t[:5]).replace('"', "")
        if stem:
            parts.append(f'"{stem}"*')
    return " OR ".join(dict.fromkeys(parts))


def retrieve(db, question: str, extra_text: str = "", qtype: str = "general", limit: int = 5) -> list:
    """Devuelve entries relevantes (cada una con 'reason') para armar la respuesta."""
    terms = list(dict.fromkeys(terms_from(question) + terms_from(extra_text)))
    needs_data = qtype in DATA_QTYPES
    exclude = ("perfil",) if needs_data else ("perfil", "dato_fijo")

    results, seen = [], set()

    def add(entry, reason):
        if entry["id"] not in seen:
            seen.add(entry["id"])
            results.append({**entry, "reason": reason})

    for e in db.search_entries(fts_query(terms), limit=limit, exclude_types=exclude):
        add(e, "coincide con la pregunta")

    if not needs_data and len(results) < 2:
        for e in db.entries_by_types(("proyecto", "experiencia", "historia"), limit=3 - len(results)):
            add(e, "reciente (no hubo coincidencias)")

    for e in db.entries_by_types(("perfil",), limit=2):
        add(e, "perfil")
    if needs_data:
        for e in db.entries_by_types(("dato_fijo",), limit=6):
            add(e, "dato fijo")
    return results
