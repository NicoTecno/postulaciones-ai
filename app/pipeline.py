"""Pipeline de una respuesta: clasificar -> ficha de habilidades -> evidencia -> redactar -> controlar.

La honestidad no depende solo del modelo: el nivel de cada herramienta sale de TU banco, y
después de redactar se corren controles automáticos (números inventados, herramientas que no
figuran en tu banco, experiencia afirmada donde tu nivel es "ninguno" o "conceptual").
"""
import json
import re
import time

from . import techcatalog as tc
from .domain import LEVEL_RANK
from .prompts import (VERIFIER_SYSTEM, build_system, build_user, build_verifier_user, clip)
from .retrieval import fts_query, retrieve, terms_from
from .llm import LLMError

HANDS_ON = LEVEL_RANK["curso"]  # desde "curso" se considera práctica real para decir "algo parecido"

LEVEL_LABEL = {
    "es": {"produccion": "en un trabajo", "proyecto": "en proyectos propios", "curso": "en cursos",
           "conceptual": "a nivel conceptual"},
    "en": {"produccion": "at work", "proyecto": "in personal projects", "curso": "in courses",
           "conceptual": "at a conceptual level"},
}


# --------------------------------------------------------------- clasificación
def classify(question: str, asked_techs: list) -> str:
    q = question.lower()

    def has(*words):
        return any(w in q for w in words)

    if has("salario", "sueldo", "pretensi", "remuneraci", "salary", "compensation", "expected pay"):
        return "salario"
    if has("disponibilidad", "cuándo podés", "cuando podes", "cuándo podrías", "fecha de inicio",
           "start date", "notice period", "availability", "preaviso", "modalidad", "horario",
           "relocat", "remoto", "presencial", "híbrido", "hibrido", "remote", "on-site"):
        return "disponibilidad"
    if has("desafío", "desafio", "dificultad", "conflicto", "cometiste un error", "mistake",
           "tell me about a time", "describe a situation", "challenge", "cómo manejaste",
           "how did you handle", "trabajo en equipo", "teamwork", "situación en la que"):
        return "situacional"
    if has("por qué", "por que", "motiv", "why do you want", "why are you interested", "te interesa",
           "por qué te postul"):
        return "motivacion"
    if has("proyecto", "project", "portfolio", "logro", "achievement"):
        return "proyecto"
    if asked_techs or has("experiencia con", "usaste", "conoc", "have you used", "experience with",
                          "familiar with", "años de experiencia", "years of experience"):
        return "tecnica"
    return "general"


# ------------------------------------------------------------ ficha de habilidades
def _index(user_skills: list) -> dict:
    """clave (nombre canónico en minúscula) -> skill con categoría resuelta."""
    idx = {}
    for s in user_skills:
        names = [s["name"]] + [a.strip() for a in (s.get("aliases") or "").split(",") if a.strip()]
        canon = next((c for c in (tc.canonical_of(n) for n in names) if c), None)
        key = (canon or s["name"]).lower()
        item = {**s, "canon": canon or s["name"],
                "cat": s.get("category") or (tc.category_of(canon) if canon else "")}
        if key not in idx or LEVEL_RANK[item["level"]] > LEVEL_RANK[idx[key]["level"]]:
            idx[key] = item
    return idx


def _adjacent(tech: str, idx: dict) -> list:
    cat = tc.category_of(tech)
    if not cat:
        return []
    found = [s for k, s in idx.items()
             if k != tech.lower() and s["cat"] == cat and LEVEL_RANK[s["level"]] >= HANDS_ON]
    found.sort(key=lambda s: -LEVEL_RANK[s["level"]])
    return found[:3]


def base_phrase(tech: str, level: str, adjacent: list, category: str, lang: str) -> str:
    lab = LEVEL_LABEL[lang]
    adj = adjacent[0] if adjacent else None
    if lang == "es":
        if level == "produccion":
            return f"Usé {tech} en un entorno de trabajo real."
        if level == "proyecto":
            return f"Usé {tech} en proyectos propios (todavía no en un trabajo)."
        if level == "curso":
            return f"Trabajé con {tech} en cursos, con práctica guiada, sin experiencia laboral con él."
        near = (f" Lo más cercano que usé es {adj['canon']} ({lab[adj['level']]})." if adj else "")
        if level == "conceptual":
            return f"Conozco {tech} a nivel conceptual, todavía no lo apliqué en la práctica." + near
        if adj:
            return (f"No usé {tech}, pero sí trabajé con {adj['canon']} ({lab[adj['level']]}), que cumple un "
                    f"rol parecido ({category}), y estoy dispuesto a aprender {tech}.")
        return f"No usé {tech} todavía, pero estoy dispuesto a aprenderlo."
    # inglés, frases simples
    if level == "produccion":
        return f"I used {tech} in a real work environment."
    if level == "proyecto":
        return f"I used {tech} in personal projects (not at a job yet)."
    if level == "curso":
        return f"I worked with {tech} in courses, with guided practice, but not at work."
    near = (f" The closest tool I used is {adj['canon']} ({lab[adj['level']]})." if adj else "")
    if level == "conceptual":
        return f"I know {tech} at a conceptual level, but I have not applied it in practice yet." + near
    if adj:
        return (f"I have not used {tech}, but I have worked with {adj['canon']} ({lab[adj['level']]}), "
                f"which plays a similar role ({category}), and I am willing to learn {tech}.")
    return f"I have not used {tech} yet, but I am willing to learn it."


def skill_report(user_skills: list, asked: list, job_techs: list, lang: str = "es") -> list:
    idx = _index(user_skills)

    def item(tech: str, was_asked: bool) -> dict:
        s = idx.get(tech.lower())
        level = s["level"] if s else "ninguno"
        adjacent = _adjacent(tech, idx) if LEVEL_RANK[level] < HANDS_ON else []
        category = tc.category_of(tech)
        return {
            "tech": tech, "category": category, "level": level, "asked": was_asked,
            "notes": (s or {}).get("notes", ""),
            "adjacent": [{"name": a["canon"], "level": a["level"]} for a in adjacent],
            "phrase": base_phrase(tech, level, adjacent, category, lang),
        }

    report = [item(t, True) for t in asked]
    for tech in job_techs:
        if len(report) >= 8:
            break
        if tech in asked:
            continue
        s = idx.get(tech.lower())
        if s and LEVEL_RANK[s["level"]] >= LEVEL_RANK["conceptual"]:
            report.append(item(tech, False))
    return report


# --------------------------------------------------------------------- controles
NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")
CLAIM_RE = {
    "es": re.compile(r"\b(usé|use|utilicé|trabajé con|trabaje con|tengo experiencia|he usado|he trabajado|manejo|domino)\b"),
    "en": re.compile(r"\b(i used|i have used|i worked with|i have worked|i have experience|i use|i am proficient)\b"),
}
NEG_RE = {
    "es": re.compile(r"\b(no|nunca|todavía|todavia|aún|aun|sin|nada|conceptual|conozco|similar|parecid\w*)\b"),
    "en": re.compile(r"\b(not|never|yet|haven't|didn't|without|conceptual|similar|know)\b"),
}


def lint(draft: str, *, corpus: str, report: list, user_techs: set, question: str,
         language: str, max_words: int) -> list:
    warnings = []
    corpus_nums = set(NUM_RE.findall(corpus.lower()))
    flagged = []
    for n in NUM_RE.findall(re.sub(r"\[[^\]]*\]", "", draft)):
        if n not in corpus_nums and n not in flagged:
            flagged.append(n)
    for n in flagged:
        warnings.append({"level": "warn", "text": f"El número «{n}» no aparece en tus datos. Verificá que sea cierto o sacalo."})

    allowed = user_techs | set(tc.detect(question))
    for tech in tc.detect(draft):
        if tech not in allowed:
            warnings.append({"level": "warn", "text": f"Menciona «{tech}», que no figura en tu banco ni en la pregunta. Si viene del aviso, revisá que no suene a experiencia propia."})

    lang = language if language in CLAIM_RE else "es"
    weak = {r["tech"]: r["level"] for r in report if r["level"] in ("ninguno", "conceptual")}
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", draft):
        low = sentence.lower()
        if not CLAIM_RE[lang].search(low) or NEG_RE[lang].search(low):
            continue
        for tech in tc.detect(sentence):
            if tech in weak:
                warnings.append({"level": "warn", "text": f"Parece afirmar experiencia con «{tech}», pero tu nivel cargado es «{weak[tech]}»."})

    for placeholder in dict.fromkeys(re.findall(r"\[[^\]]+\]", draft)):
        warnings.append({"level": "info", "text": f"Completá {placeholder} antes de enviar."})
    if len(draft.split()) > max_words * 1.3:
        warnings.append({"level": "info", "text": f"Quedó más larga que el máximo pedido ({max_words} palabras)."})
    return warnings


def clean(text: str) -> str:
    t = (text or "").strip()
    t = re.sub(r"^```[a-zA-Z]*\s*\n?", "", t)
    t = re.sub(r"\n?```\s*$", "", t)
    t = re.sub(r"^(respuesta|answer)\s*:\s*", "", t, flags=re.I).strip()
    if len(t) > 1 and t[0] == '"' and t[-1] == '"':
        t = t[1:-1].strip()
    return t


def _parse_json(raw: str):
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return None


def verify(llm, facts: str, answer: str) -> dict:
    """Segunda opinión del modelo. Es orientativa: los modelos chicos pueden equivocarse."""
    try:
        raw = llm.chat(VERIFIER_SYSTEM, build_verifier_user(facts, answer), json_mode=True,
                       temperature=0.0, max_tokens=300)
    except LLMError as e:
        return {"status": "error", "unsupported": [], "detail": str(e)}
    data = _parse_json(raw)
    if not isinstance(data, dict) or not isinstance(data.get("sin_respaldo"), list):
        return {"status": "unavailable", "unsupported": []}
    items = [str(x).strip() for x in data["sin_respaldo"] if str(x).strip()]
    return {"status": "ok", "unsupported": items[:6]}


# ---------------------------------------------------------------------- principal
def generate(db, llm, req: dict, settings: dict) -> dict:
    t0 = time.time()
    question = req["question"].strip()
    company, role = req.get("company", "").strip(), req.get("role", "").strip()
    job = req.get("job_description", "") or ""
    language = req.get("language", "es")
    max_words = int(req.get("max_words", 180))

    user_skills = db.list_skills()
    asked = tc.detect(question)
    job_techs = tc.detect(f"{role} {job}")
    report = skill_report(user_skills, asked, job_techs, language)
    qtype = classify(question, asked)

    extra = " ".join([r["tech"] for r in report] + [a["name"] for r in report for a in r["adjacent"]])
    entries = retrieve(db, question, extra_text=extra, qtype=qtype, limit=5)
    examples = db.search_approved(fts_query(terms_from(question)), limit=2)

    system = build_system(language, settings.get("english_level", "B1"), max_words)
    user = build_user(question=question, qtype=qtype, company=company, role=role, job_description=job,
                      skills=report, entries=entries, examples=examples,
                      context_chars=settings["context_chars"], max_words=max_words)

    draft = clean(llm.chat(system, user, temperature=0.3, max_tokens=int(max_words * 2.2) + 120))
    if not draft:
        raise LLMError("El modelo devolvió una respuesta vacía. Probá de nuevo o con otro modelo.")

    facts_parts = [f"{e['title']}: {e['content']}" for e in entries]
    facts_parts += [r["phrase"] + (f" {r['notes']}" if r["notes"] else "") for r in report]
    facts = clip("\n".join(facts_parts), settings["context_chars"] // 2)
    corpus = "\n".join([question, job, role, company] + facts_parts)

    user_techs = set()
    for s in user_skills:
        canon = tc.canonical_of(s["name"])
        if canon:
            user_techs.add(canon)
    for e in entries:
        user_techs |= set(tc.detect(f"{e['title']} {e['content']} {e['tags']}"))

    warnings = lint(draft, corpus=corpus, report=report, user_techs=user_techs, question=question,
                    language=language, max_words=max_words)

    verifier = {"status": "skipped", "unsupported": []}
    if req.get("verify", True):
        verifier = verify(llm, facts, draft)
        for claim in verifier["unsupported"]:
            warnings.append({"level": "warn", "text": f"El verificador no encontró respaldo para: «{claim}»"})

    return {
        "question": question, "qtype": qtype, "company": company, "role": role,
        "job_description": job, "language": language, "draft": draft,
        "sources": [{"id": e["id"], "type": e["type"], "title": e["title"], "reason": e["reason"]} for e in entries],
        "skills": report, "warnings": warnings, "verifier": verifier,
        "model": getattr(llm, "label", ""), "seconds": round(time.time() - t0, 1),
    }
