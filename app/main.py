"""API HTTP (FastAPI). Las rutas son finas: la lógica está en pipeline.py, db.py y llm.py."""
import base64
import os
import threading
import time
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import pipeline
from .config import SETTING_KEYS, effective_settings, load_config, public_settings
from .cv_import import CVError, parse_cv
from .db import Database
from .domain import ENTRY_TYPES, LANGS, LEVELS
from .github_import import GitHubError, analyze_repo, fetch_user_repos
from .llm import LLMError, autopull, llm_status, make_llm, pull_state, start_pull

cfg = load_config()
db = Database(os.path.join(cfg.data_dir, "postulaciones.db"))
db.init()

STATIC_INDEX = os.path.join(os.path.dirname(__file__), "static", "index.html")


def settings() -> dict:
    return effective_settings(cfg, db.get_settings())


@asynccontextmanager
async def lifespan(_app):
    threading.Thread(target=autopull, args=(settings,), daemon=True).start()
    yield


app = FastAPI(title="Postulaciones AI", lifespan=lifespan)


# ------------------------------------------------------------------- modelos
class EntryIn(BaseModel):
    type: str = "proyecto"
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(default="", max_length=20000)
    tags: str = Field(default="", max_length=300)


class SkillIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    level: str = "ninguno"
    category: str = Field(default="", max_length=80)
    aliases: str = Field(default="", max_length=200)
    notes: str = Field(default="", max_length=1000)


class GenerateIn(BaseModel):
    question: str = Field(min_length=3, max_length=3000)
    company: str = Field(default="", max_length=200)
    role: str = Field(default="", max_length=200)
    job_description: str = Field(default="", max_length=30000)
    language: str = "es"
    max_words: int = Field(default=180, ge=20, le=600)
    verify: bool = True


class AnswerUpdate(BaseModel):
    final: Optional[str] = Field(default=None, max_length=10000)
    approved: Optional[bool] = None


class CVImportIn(BaseModel):
    pdf_base64: Optional[str] = None
    save: bool = True


class GitHubImportIn(BaseModel):
    url: str = Field(min_length=5, max_length=500)
    deep: bool = False
    save: bool = True


class GitHubListIn(BaseModel):
    username: str = Field(min_length=1, max_length=100)


# ----------------------------------------------------------------------- web
@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_INDEX)


@app.get("/api/meta")
def meta():
    return {"levels": LEVELS, "entry_types": ENTRY_TYPES, "languages": LANGS}


# ------------------------------------------------------------------- entries
@app.get("/api/entries")
def list_entries(q: str = "", type: str = ""):
    return db.list_entries(q=q, type=type)


@app.post("/api/entries")
def create_entry(body: EntryIn):
    entry_id = db.create_entry(body.type, body.title, body.content, body.tags)
    return db.get_entry(entry_id)


@app.put("/api/entries/{entry_id}")
def update_entry(entry_id: int, body: EntryIn):
    if not db.update_entry(entry_id, body.type, body.title, body.content, body.tags):
        raise HTTPException(404, "No existe esa entrada")
    return db.get_entry(entry_id)


@app.delete("/api/entries/{entry_id}")
def delete_entry(entry_id: int):
    if not db.delete_entry(entry_id):
        raise HTTPException(404, "No existe esa entrada")
    return {"ok": True}


# -------------------------------------------------------------------- skills
@app.get("/api/skills")
def list_skills():
    return db.list_skills()


@app.post("/api/skills")
def upsert_skill(body: SkillIn):
    if body.level not in LEVELS:
        raise HTTPException(400, f"Nivel inválido. Opciones: {', '.join(LEVELS)}")
    db.upsert_skill(body.name, body.level, body.category, body.aliases, body.notes)
    return db.list_skills()


@app.delete("/api/skills/{skill_id}")
def delete_skill(skill_id: int):
    if not db.delete_skill(skill_id):
        raise HTTPException(404, "No existe esa habilidad")
    return {"ok": True}


# ------------------------------------------------------------------- answers
@app.post("/api/answers/generate")
def generate_answer(body: GenerateIn):
    s = settings()
    try:
        result = pipeline.generate(db, make_llm(s), body.model_dump(), s)
    except LLMError as e:
        raise HTTPException(502, str(e))
    result["id"] = db.create_answer(
        question=result["question"], qtype=result["qtype"], company=result["company"],
        role=result["role"], job_description=result["job_description"], language=result["language"],
        draft=result["draft"], sources=result["sources"], skills=result["skills"],
        warnings=result["warnings"], verifier=result["verifier"],
    )
    return result


@app.get("/api/answers")
def list_answers(approved: bool = False):
    return db.list_answers(approved_only=approved)


@app.put("/api/answers/{answer_id}")
def update_answer(answer_id: int, body: AnswerUpdate):
    if not db.update_answer(answer_id, final=body.final, approved=body.approved):
        raise HTTPException(404, "No existe esa respuesta")
    return db.get_answer(answer_id)


@app.delete("/api/answers/{answer_id}")
def delete_answer(answer_id: int):
    if not db.delete_answer(answer_id):
        raise HTTPException(404, "No existe esa respuesta")
    return {"ok": True}


# ------------------------------------------------------------------ settings
@app.get("/api/settings")
def get_settings():
    return public_settings(settings())


@app.put("/api/settings")
def put_settings(body: dict):
    """Solo claves conocidas. Una clave ausente no cambia; un valor vacío vuelve al default."""
    updates = {k: v for k, v in body.items() if k in SETTING_KEYS}
    db.set_settings(updates)
    return public_settings(settings())


@app.get("/api/llm/status")
def get_llm_status():
    return llm_status(settings())


@app.post("/api/llm/pull")
def pull_model():
    s = settings()
    if s["provider"] != "ollama":
        raise HTTPException(400, "Solo se puede descargar modelos cuando el proveedor es Ollama.")
    started = start_pull(s["ollama_url"], s["model"])
    return {"started": started, "pull": pull_state()}


@app.post("/api/llm/test")
def test_llm():
    s = settings()
    t0 = time.time()
    try:
        text = make_llm(s).chat("Respondé en una sola palabra.", "Decí: listo", temperature=0.0, max_tokens=20)
    except LLMError as e:
        raise HTTPException(502, str(e))
    return {"ok": True, "reply": text, "seconds": round(time.time() - t0, 1)}


# ------------------------------------------------------------- backup / import
@app.get("/api/export")
def export_all():
    return db.export_all()


@app.post("/api/import")
def import_all(body: dict):
    return db.import_all(body)


@app.post("/api/import/cv")
def import_cv(body: CVImportIn):
    if not body.pdf_base64:
        raise HTTPException(400, "Debe enviar el archivo PDF codificado en base64.")

    raw_b64 = body.pdf_base64
    if "," in raw_b64:
        raw_b64 = raw_b64.split(",", 1)[1]

    try:
        pdf_bytes = base64.b64decode(raw_b64)
    except Exception as e:
        raise HTTPException(400, f"Error al decodificar base64: {e}")

    s = settings()
    llm = None
    try:
        llm = make_llm(s)
    except Exception:
        pass

    try:
        data = parse_cv(pdf_bytes, llm=llm)
    except CVError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"Error procesando el CV: {e}")

    saved = None
    if body.save:
        saved = db.import_all(data)

    return {**data, "saved": saved}


@app.post("/api/import/github")
def import_github(body: GitHubImportIn):
    s = settings()
    llm = None
    try:
        llm = make_llm(s)
    except Exception:
        pass

    try:
        data = analyze_repo(body.url, llm=llm, deep=body.deep, lang=s.get("language", "es"))
    except GitHubError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"Error analizando el repositorio: {e}")

    saved = None
    if body.save:
        saved = db.import_all(data)

    return {**data, "saved": saved}


@app.post("/api/import/github/list")
def list_github_repos(body: GitHubListIn):
    try:
        repos = fetch_user_repos(body.username)
        return {"repos": repos}
    except GitHubError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"Error consultando repositorios: {e}")
