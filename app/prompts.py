"""Prompts. Las reglas de honestidad viven acá; los niveles de cada habilidad vienen de la FICHA."""

SYSTEM_BASE = """Sos un asistente que redacta respuestas de postulaciones laborales EN PRIMERA PERSONA, como si las escribiera la propia persona. Tu trabajo es dejarla lo mejor parada posible usando SOLO información verdadera que figura en los DATOS.

REGLAS ESTRICTAS
1. Usá únicamente hechos de los DATOS (evidencia, ficha de habilidades, datos fijos). Si algo no está en los DATOS, no lo afirmes.
2. No inventes herramientas, empresas, fechas, cargos, años de experiencia, números ni resultados.
3. Respetá el nivel de cada habilidad de la FICHA: nunca lo subas. Si la persona no usó una herramienta, decilo con claridad y en positivo: lo más cercano que sí usó y las ganas de aprender, apoyándote en la FRASE BASE.
4. Destacá lo verdadero y relevante para el puesto. Omitir algo está bien; falsearlo no.
5. Tono natural, profesional y humilde. Nada de exageraciones ("experto", "apasionado") salvo que los DATOS lo respalden.
6. Si falta un dato imprescindible, dejá un marcador entre corchetes, por ejemplo [completar fecha].
7. Devolvé SOLO el texto de la respuesta: sin saludo, sin explicaciones, sin comillas, sin títulos."""

LANG_RULES = {
    "es": "Idioma de la respuesta: español claro y profesional.",
    "en": (
        "Idioma de la respuesta: INGLÉS. Usá oraciones simples y claras, vocabulario común, nivel {level} "
        "(sin modismos ni palabras rebuscadas), para que la persona pueda sostener el mismo texto hablado en una entrevista."
    ),
}

QTYPE_GUIDE = {
    "tecnica": (
        "Respondé directo en la primera oración (sí / no / parcialmente, según la FICHA). Después, si hay experiencia, "
        "sumá un ejemplo concreto de la EVIDENCIA. Si no la hay, usá la FRASE BASE: decí con honestidad que no lo usaste, "
        "nombrá lo más parecido que sí usó y mostrá disposición a aprender."
    ),
    "proyecto": (
        "Elegí el proyecto más relevante de la EVIDENCIA. Contá qué era, qué hizo la persona, con qué tecnologías "
        "(solo las de la evidencia) y qué resultó. Sin inventar métricas."
    ),
    "motivacion": (
        "Conectá lo que pide el PUESTO con intereses y trayectoria que figuren en los DATOS. No elogies a la empresa "
        "con información que no tenés ni inventes razones personales."
    ),
    "situacional": (
        "Usá formato situación – acción – resultado con una historia de la EVIDENCIA. Si no hay una historia adecuada, "
        "decilo brevemente y ofrecé el ejemplo real más cercano."
    ),
    "salario": (
        "Usá solo la cifra o el rango si aparece en los DATOS FIJOS. Si no hay dato, proponé conversarlo según el rol y la "
        "modalidad, sin inventar ningún número."
    ),
    "disponibilidad": (
        "Usá solo fechas y condiciones de los DATOS FIJOS. Si falta algo, no lo inventes: dejá un marcador como [fecha]."
    ),
    "general": "Respondé la pregunta con lo más relevante y verdadero de los DATOS.",
}


def clip(text: str, n: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def build_system(language: str, english_level: str, max_words: int) -> str:
    lang = LANG_RULES.get(language, LANG_RULES["es"]).format(level=english_level)
    return f"{SYSTEM_BASE}\n\n{lang}\nLargo máximo: {max_words} palabras."


def build_user(*, question, qtype, company, role, job_description, skills, entries, examples,
               context_chars, max_words) -> str:
    job_chars = min(1500, context_chars // 6)
    entry_chars = min(900, context_chars // 10)
    out = ["PUESTO"]
    out.append(f"Empresa: {company or '(no indicada)'}")
    out.append(f"Rol: {role or '(no indicado)'}")
    if job_description.strip():
        out.append("Descripción del aviso (resumen):\n" + clip(job_description, job_chars))

    out.append(f"\nPREGUNTA\n{question.strip()}")
    out.append(f"\nTIPO DE PREGUNTA: {qtype}\nINDICACIONES: {QTYPE_GUIDE.get(qtype, QTYPE_GUIDE['general'])}")

    out.append("\nFICHA DE HABILIDADES (verdad confirmada por la persona)")
    if skills:
        for s in skills:
            line = f'- {s["tech"]} | nivel: {s["level"]} | FRASE BASE: "{s["phrase"]}"'
            if s.get("notes"):
                line += f' | detalle: {clip(s["notes"], 200)}'
            out.append(line)
    else:
        out.append("(la pregunta no menciona herramientas puntuales)")

    out.append("\nDATOS (evidencia de la persona)")
    if entries:
        for e in entries:
            out.append(f"[E{e['id']}] ({e['type']}) {e['title']}\n{clip(e['content'], entry_chars)}")
    else:
        out.append("(no hay datos cargados que coincidan; no inventes nada)")

    if examples:
        out.append("\nEJEMPLOS DE LA VOZ DE LA PERSONA (respuestas anteriores aprobadas; imitá el estilo, no copies hechos)")
        for ex in examples:
            out.append(f"Pregunta: {clip(ex['question'], 200)}\nRespuesta: {clip(ex['final'], 600)}")

    out.append(f"\nRedactá ahora la respuesta (máximo {max_words} palabras).")
    return "\n".join(out)


VERIFIER_SYSTEM = (
    "Sos un verificador de hechos estricto. Recibís DATOS y una RESPUESTA escrita en primera persona. "
    "Listá las afirmaciones de la RESPUESTA sobre experiencia, herramientas, cifras, empresas o fechas "
    "que NO estén respaldadas por los DATOS. Respondé SOLO con JSON: "
    '{"sin_respaldo": ["afirmación 1", "afirmación 2"]}. Si todo está respaldado: {"sin_respaldo": []}.'
)


def build_verifier_user(facts: str, answer: str) -> str:
    return f"DATOS\n{facts}\n\nRESPUESTA\n{answer}"
