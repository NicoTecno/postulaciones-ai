"""Importador y analizador de CVs en formato PDF.

Extrae el texto del documento y lo procesa:
1. Determinista: extracción de texto con pypdf, detección de secciones y tecnologías conocidas.
2. IA (opcional): si hay un modelo configurado, estructura el contenido en formato compatible
   con el banco (perfil, experiencias, proyectos, cursos y habilidades clasificadas por nivel).
3. Fallback: si no hay LLM o falla, genera entradas estructuradas usando heurísticas de texto.
"""
import base64
import io
import json
import re
from typing import Optional

from . import techcatalog as tc
from .domain import ENTRY_TYPES, LEVELS


class CVError(RuntimeError):
    """Error legible para el usuario al procesar el CV."""


def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    """Extrae texto limpio de los bytes de un PDF."""
    if not pdf_bytes or len(pdf_bytes) < 10:
        raise CVError("El archivo PDF está vacío o no es válido.")

    try:
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
        pages_text = []
        for i, page in enumerate(reader.pages):
            txt = page.extract_text() or ""
            if txt.strip():
                pages_text.append(txt.strip())
        full_text = "\n\n".join(pages_text).strip()
        if not full_text:
            raise CVError("No se pudo extraer texto legible del PDF. Puede ser un documento escaneado como imagen.")
        return full_text
    except CVError:
        raise
    except Exception as e:
        raise CVError(f"Error al leer el archivo PDF: {e}") from e


# ------------------------------------------------------------- IA estructuradora
_CV_PROMPT_SYSTEM = """Sos un asistente especializado en estructurar perfiles profesionales y CVs.
Tu tarea es leer el texto de un Curriculum Vitae y extraer la información en formato JSON estricto.
NO inventes datos, empresas, fechas ni tecnologías que no figuren en el CV.
Niveles válidos para skills: "ninguno", "conceptual", "curso", "proyecto", "produccion".
  - "produccion": usado en un trabajo o empleo formal.
  - "proyecto": usado en proyectos personales, freelance o académicos prácticos.
  - "curso": visto en cursos, certificaciones o materias.
  - "conceptual": solo mencionado como conocimiento teórico o lista de keywords sin contexto laboral.
Tipos válidos para entries: "perfil", "experiencia", "proyecto", "curso", "dato_fijo".
"""

_CV_PROMPT_USER = """A continuación está el texto extraído de un CV. Analizalo y devolvé ÚNICAMENTE un objeto JSON con este formato:

{{
  "entries": [
    {{
      "type": "perfil | experiencia | proyecto | curso | dato_fijo",
      "title": "Título descriptivo (ej: Desarrollador Backend en Acme Corp o Proyecto X)",
      "content": "Descripción detallada en primera persona o formato profesional explicando qué se hizo, responsabilidades y resultados",
      "tags": "tags separados por coma (ej: python, postgresql, docker)"
    }}
  ],
  "skills": [
    {{
      "name": "Nombre canónico de la tecnología (ej: Python, Docker, PostgreSQL)",
      "level": "produccion | proyecto | curso | conceptual",
      "notes": "Breve contexto de dónde se usó (ej: En Empresa X para APIs REST)"
    }}
  ]
}}

TEXTO DEL CV:
{cv_text}
"""


def _parse_llm_json(raw: str) -> Optional[dict]:
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(raw[start:end + 1])
    except json.JSONDecodeError:
        return None


def _fallback_parse(cv_text: str) -> dict:
    """Parser determinista si no hay LLM disponible."""
    lines = [l.strip() for l in cv_text.splitlines() if l.strip()]
    if not lines:
        return {"entries": [], "skills": []}

    # Perfil con las primeras líneas representativas
    intro_lines = lines[:6]
    intro = "\n".join(intro_lines)
    entries = [
        {
            "type": "perfil",
            "title": "Perfil profesional (extraído de CV)",
            "content": intro,
            "tags": "perfil, cv",
        }
    ]

    # Detectar secciones comunes
    section_patterns = [
        ("experiencia", re.compile(r"^(?:experiencia|laboral|trayectoria|work experience|employment)", re.I)),
        ("proyecto", re.compile(r"^(?:proyectos|projects|portfolio)", re.I)),
        ("curso", re.compile(r"^(?:educaci[oó]n|cursos|certificaciones|formaci[oó]n|education|courses)", re.I)),
    ]

    current_type = "experiencia"
    current_title = "Experiencia laboral (CV)"
    current_buffer = []

    for line in lines[6:]:
        is_heading = False
        for stype, pat in section_patterns:
            if pat.search(line) and len(line) < 40:
                if current_buffer:
                    entries.append({
                        "type": current_type,
                        "title": current_title,
                        "content": "\n".join(current_buffer[:30]),
                        "tags": ", ".join(tc.detect("\n".join(current_buffer))[:8]).lower(),
                    })
                    current_buffer = []
                current_type = stype
                current_title = f"{line.capitalize()} (CV)"
                is_heading = True
                break
        if not is_heading:
            current_buffer.append(line)

    if current_buffer:
        entries.append({
            "type": current_type,
            "title": current_title,
            "content": "\n".join(current_buffer[:30]),
            "tags": ", ".join(tc.detect("\n".join(current_buffer))[:8]).lower(),
        })

    # Extraer skills deterministas
    detected_techs = tc.detect(cv_text)
    skills = []
    for tech in detected_techs:
        skills.append({
            "name": tech,
            "level": "conceptual",
            "category": tc.category_of(tech),
            "notes": "Detectado en CV",
        })

    return {"entries": entries, "skills": skills}


def parse_cv(pdf_bytes: bytes, llm=None, max_chars: int = 12000) -> dict:
    """Extrae texto de un CV en PDF y lo estructura en entries y skills."""
    text = extract_text_from_pdf(pdf_bytes)
    truncated_text = text[:max_chars]

    if llm:
        try:
            prompt = _CV_PROMPT_USER.format(cv_text=truncated_text)
            reply = llm.chat(_CV_PROMPT_SYSTEM, prompt, json_mode=True, temperature=0.1, max_tokens=1500)
            data = _parse_llm_json(reply)
            if data and isinstance(data.get("entries"), list):
                # Validar y limpiar
                clean_entries = []
                for e in data.get("entries", []):
                    etype = e.get("type", "experiencia")
                    if etype not in ENTRY_TYPES:
                        etype = "experiencia"
                    title = (e.get("title") or "Sin título").strip()
                    content = (e.get("content") or "").strip()
                    tags = (e.get("tags") or "").strip()
                    if title and content:
                        clean_entries.append({
                            "type": etype,
                            "title": title,
                            "content": content,
                            "tags": tags,
                        })

                clean_skills = []
                seen_skills = set()
                for s in data.get("skills", []):
                    name = (s.get("name") or "").strip()
                    if not name:
                        continue
                    canon = tc.canonical_of(name) or name
                    canon_key = canon.lower()
                    if canon_key in seen_skills:
                        continue
                    seen_skills.add(canon_key)
                    level = s.get("level", "conceptual")
                    if level not in LEVELS:
                        level = "conceptual"
                    clean_skills.append({
                        "name": canon,
                        "level": level,
                        "category": tc.category_of(canon),
                        "notes": (s.get("notes") or "").strip(),
                    })

                # Si el LLM extrajo algo coherente, lo usamos
                if clean_entries:
                    return {
                        "version": 1,
                        "raw_text_preview": text[:500],
                        "entries": clean_entries,
                        "skills": clean_skills,
                        "answers": [],
                    }
        except Exception:
            # Fallback a extracción determinista si el LLM falla
            pass

    fallback_data = _fallback_parse(text)
    return {
        "version": 1,
        "raw_text_preview": text[:500],
        "entries": fallback_data["entries"],
        "skills": fallback_data["skills"],
        "answers": [],
    }

