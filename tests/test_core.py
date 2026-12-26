"""Tests del núcleo (sin FastAPI ni modelos reales): catálogo, ficha de habilidades,
recuperación FTS, controles anti-invención, clientes de IA contra servidores falsos."""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

os.environ.setdefault("NO_PROXY", "127.0.0.1,localhost")
os.environ.setdefault("no_proxy", "127.0.0.1,localhost")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import llm, pipeline, techcatalog as tc  # noqa: E402
from app.config import effective_settings, load_config, public_settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.retrieval import fts_query, retrieve, terms_from  # noqa: E402

SETTINGS = {"english_level": "B1", "context_chars": 9000}


class FakeLLM:
    label = "fake"

    def __init__(self, answer, verifier_json='{"sin_respaldo": []}'):
        self.answer, self.verifier_json, self.calls = answer, verifier_json, []

    def chat(self, system, user, json_mode=False, **kw):
        self.calls.append({"system": system, "user": user, "json": json_mode})
        return self.verifier_json if json_mode else self.answer


def make_db():
    d = tempfile.mkdtemp()
    db = Database(os.path.join(d, "t.db"))
    db.init()
    return db


class CatalogTests(unittest.TestCase):
    def test_detect_orden_y_longest_match(self):
        found = tc.detect("¿Usaste Kafka o Spring Boot con React Native y Postgres?")
        self.assertEqual(found, ["Kafka", "Spring Boot", "React Native", "PostgreSQL"])
        self.assertNotIn("React", found)

    def test_java_vs_javascript_y_dotnet(self):
        self.assertEqual(tc.detect("Java"), ["Java"])
        self.assertEqual(tc.detect("JavaScript y TypeScript"), ["JavaScript", "TypeScript"])
        self.assertEqual(tc.detect("experiencia en ASP.NET y C#."), [".NET", "C#"])
        self.assertEqual(tc.detect("hola mundo"), [])

    def test_canonical(self):
        self.assertEqual(tc.canonical_of("postgres"), "PostgreSQL")
        self.assertIsNone(tc.canonical_of("algo raro"))


class SkillReportTests(unittest.TestCase):
    def skills(self):
        return [
            {"name": "RabbitMQ", "level": "proyecto", "category": "", "aliases": "", "notes": "cola en un proyecto"},
            {"name": "Postgres", "level": "curso", "category": "", "aliases": "", "notes": ""},
            {"name": "Docker", "level": "produccion", "category": "", "aliases": "", "notes": ""},
            {"name": "Redis", "level": "conceptual", "category": "", "aliases": "", "notes": ""},
        ]

    def test_ninguno_con_adyacente_honesto(self):
        rep = pipeline.skill_report(self.skills(), ["Kafka"], [], "es")
        self.assertEqual(rep[0]["level"], "ninguno")
        self.assertEqual(rep[0]["adjacent"][0]["name"], "RabbitMQ")
        self.assertIn("No usé Kafka", rep[0]["phrase"])
        self.assertIn("RabbitMQ", rep[0]["phrase"])
        self.assertIn("dispuesto a aprender", rep[0]["phrase"])

    def test_niveles_no_se_inflan(self):
        rep = {r["tech"]: r for r in pipeline.skill_report(self.skills(), ["PostgreSQL", "Docker", "Redis"], [], "es")}
        self.assertIn("cursos", rep["PostgreSQL"]["phrase"])
        self.assertIn("sin experiencia laboral", rep["PostgreSQL"]["phrase"])
        self.assertIn("trabajo real", rep["Docker"]["phrase"])
        self.assertIn("conceptual", rep["Redis"]["phrase"])

    def test_adyacente_requiere_practica_real(self):
        # Redis es solo conceptual: no sirve como "algo parecido" para MongoDB.
        rep = pipeline.skill_report(self.skills(), ["MongoDB"], [], "es")
        self.assertEqual(rep[0]["adjacent"], [])
        self.assertIn("dispuesto a aprenderlo", rep[0]["phrase"])

    def test_ingles_simple(self):
        rep = pipeline.skill_report(self.skills(), ["Kafka"], [], "en")
        self.assertIn("I have not used Kafka", rep[0]["phrase"])

    def test_aviso_solo_suma_lo_que_tenes(self):
        rep = pipeline.skill_report(self.skills(), [], ["Docker", "Kubernetes"], "es")
        self.assertEqual([r["tech"] for r in rep], ["Docker"])


class ClassifyTests(unittest.TestCase):
    def test_tipos(self):
        c = pipeline.classify
        self.assertEqual(c("¿Cuál es tu pretensión salarial?", []), "salario")
        self.assertEqual(c("¿Tenés disponibilidad para trabajar presencial?", []), "disponibilidad")
        self.assertEqual(c("Contame un desafío técnico que hayas resuelto", []), "situacional")
        self.assertEqual(c("¿Por qué querés trabajar con nosotros?", []), "motivacion")
        self.assertEqual(c("Contame sobre un proyecto personal", []), "proyecto")
        self.assertEqual(c("¿Usaste Kafka?", ["Kafka"]), "tecnica")
        self.assertEqual(c("Hablame de vos", []), "general")


class RetrievalTests(unittest.TestCase):
    def test_fts_sin_acentos_y_prefijos(self):
        db = make_db()
        db.create_entry("proyecto", "Automatización de facturas", "Extraje datos de PDFs con Python.", "python")
        db.create_entry("curso", "Curso de Java", "Backend con Java y JPA.", "java")
        res = retrieve(db, "¿Qué automatizaciones hiciste?", qtype="general")
        self.assertEqual(res[0]["title"], "Automatización de facturas")
        res = retrieve(db, "experiencia con JPA", qtype="tecnica")
        self.assertEqual(res[0]["title"], "Curso de Java")

    def test_fallback_perfil_y_datos_fijos(self):
        db = make_db()
        db.create_entry("perfil", "Quién soy", "Estudiante de sistemas.")
        db.create_entry("dato_fijo", "Disponibilidad", "Puedo empezar en 15 días.")
        db.create_entry("proyecto", "Juego", "Un juego 2D.")
        tecnica = [e["title"] for e in retrieve(db, "zzzzz", qtype="tecnica")]
        self.assertIn("Quién soy", tecnica)
        self.assertNotIn("Disponibilidad", tecnica)
        disp = [e["title"] for e in retrieve(db, "¿Cuándo podés empezar?", qtype="disponibilidad")]
        self.assertIn("Disponibilidad", disp)

    def test_query_segura(self):
        self.assertEqual(fts_query(terms_from('hola "mundo" kafka')), '"hola"*  OR "mundo"* OR "kafka"*'.replace("  ", " "))


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.db = make_db()
        self.db.create_entry("proyecto", "Chat en tiempo real", "Sala WebSocket con RabbitMQ y Docker.", "websocket")
        self.db.upsert_skill("RabbitMQ", "proyecto")
        self.db.upsert_skill("Docker", "proyecto")

    def run_gen(self, answer, question="¿Tenés experiencia con Kafka?", **extra):
        llm_ = FakeLLM(answer, **extra)
        req = {"question": question, "company": "Acme", "role": "Backend", "job_description": "Usamos Kafka y Kubernetes.",
               "language": "es", "max_words": 120, "verify": True}
        return pipeline.generate(self.db, llm_, req, SETTINGS), llm_

    def test_respuesta_honesta_sin_alertas(self):
        ans = "No usé Kafka, pero sí trabajé con RabbitMQ en un proyecto propio, que cumple un rol parecido, y estoy dispuesto a aprender Kafka."
        res, llm_ = self.run_gen(ans)
        self.assertEqual(res["qtype"], "tecnica")
        self.assertEqual([w for w in res["warnings"] if w["level"] == "warn"], [])
        self.assertIn("FRASE BASE", llm_.calls[0]["user"])
        self.assertIn("No usé Kafka", llm_.calls[0]["user"])
        self.assertIn("RabbitMQ", llm_.calls[0]["user"])
        self.assertEqual(res["verifier"]["status"], "ok")

    def test_detecta_experiencia_inventada(self):
        ans = "Usé Kafka en producción y mejoré el rendimiento un 40% con Kubernetes."
        res, _ = self.run_gen(ans)
        texts = " | ".join(w["text"] for w in res["warnings"])
        self.assertIn("«40»", texts)
        self.assertIn("Parece afirmar experiencia con «Kafka»", texts)
        self.assertIn("«Kubernetes»", texts)

    def test_verificador_orientativo(self):
        ans = "Trabajé con RabbitMQ en un proyecto propio."
        res, _ = self.run_gen(ans, verifier_json='Claro: {"sin_respaldo": ["trabajé en Acme"]}')
        self.assertEqual(res["verifier"]["unsupported"], ["trabajé en Acme"])
        self.assertTrue(any("trabajé en Acme" in w["text"] for w in res["warnings"]))
        res2, _ = self.run_gen(ans, verifier_json="no es json")
        self.assertEqual(res2["verifier"]["status"], "unavailable")

    def test_marcadores_y_limpieza(self):
        res, _ = self.run_gen('Respuesta: "Puedo empezar el [fecha]."', question="¿Cuándo podés empezar?")
        self.assertEqual(res["draft"], "Puedo empezar el [fecha].")
        self.assertTrue(any("[fecha]" in w["text"] for w in res["warnings"]))

    def test_respuesta_vacia(self):
        with self.assertRaises(llm.LLMError):
            self.run_gen("")

    def test_ejemplos_de_voz_aprobados(self):
        aid = self.db.create_answer(question="Contame de tu experiencia con Docker", qtype="tecnica", company="", role="",
                                    job_description="", language="es", draft="x", sources=[], skills=[], warnings=[], verifier={})
        self.db.update_answer(aid, final="Uso Docker para levantar mis proyectos.", approved=True)
        _, llm_ = self.run_gen("Uso Docker.", question="¿Tenés experiencia con Docker?")
        self.assertIn("Uso Docker para levantar mis proyectos.", llm_.calls[0]["user"])


class DbTests(unittest.TestCase):
    def test_export_import_roundtrip(self):
        a = make_db()
        a.create_entry("proyecto", "P1", "contenido", "t")
        a.upsert_skill("Kafka", "conceptual", notes="leí la doc")
        aid = a.create_answer(question="Q?", qtype="general", company="", role="", job_description="", language="es",
                              draft="d", sources=[], skills=[], warnings=[], verifier={})
        a.update_answer(aid, final="final", approved=True)
        data = a.export_all()
        b = make_db()
        self.assertEqual(b.import_all(data), {"entries": 1, "skills": 1, "answers": 1})
        self.assertEqual(b.import_all(data)["entries"], 0)  # no duplica
        self.assertEqual(b.list_skills()[0]["level"], "conceptual")

    def test_editar_actualiza_indice(self):
        db = make_db()
        eid = db.create_entry("proyecto", "Viejo", "nada")
        db.update_entry(eid, "proyecto", "Nuevo", "usé Flutter", "")
        self.assertEqual(db.search_entries('"flutt"*')[0]["title"], "Nuevo")
        self.assertEqual(db.search_entries('"viejo"*'), [])
        db.delete_entry(eid)
        self.assertEqual(db.search_entries('"flutt"*'), [])

    def test_settings_override_y_mascara(self):
        db = make_db()
        cfg = load_config()
        db.set_settings({"model": "otro:7b", "anthropic_api_key": "sk-secreta"})
        s = effective_settings(cfg, db.get_settings())
        self.assertEqual(s["model"], "otro:7b")
        pub = public_settings(s)
        self.assertNotIn("anthropic_api_key", pub)
        self.assertTrue(pub["anthropic_api_key_set"])
        db.set_settings({"model": ""})
        self.assertNotEqual(effective_settings(cfg, db.get_settings())["model"], "otro:7b")


# ------------------------------------------------------------ servidores falsos
class _Handler(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def _send(self, obj, lines=False):
        body = ("\n".join(json.dumps(o) for o in obj) if lines else json.dumps(obj)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/tags":
            self._send({"models": [{"name": "qwen2.5:3b"}]})
        elif self.path == "/v1/models":
            self._send({"data": []})
        else:
            self.send_error(404)

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Handler.seen.append((self.path, payload, dict(self.headers)))
        if self.path == "/api/chat":
            self._send({"message": {"role": "assistant", "content": " hola desde ollama "}})
        elif self.path == "/v1/chat/completions":
            self._send({"choices": [{"message": {"content": "hola desde compat"}}]})
        elif self.path == "/api/pull":
            self._send([{"status": "pulling manifest"}, {"status": "downloading", "total": 100, "completed": 50},
                        {"status": "success"}], lines=True)
        else:
            self.send_error(404)


class ClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_ollama_chat_y_json_mode(self):
        out = llm.OllamaLLM(self.base, "qwen2.5:3b", 4096, 10).chat("sys", "usr", json_mode=True, max_tokens=50)
        self.assertEqual(out, "hola desde ollama")
        path, payload, _ = _Handler.seen[-1]
        self.assertEqual(payload["format"], "json")
        self.assertEqual(payload["options"]["num_ctx"], 4096)
        self.assertFalse(payload["stream"])

    def test_openai_compat_con_key(self):
        out = llm.OpenAICompatLLM(self.base + "/v1", "m", "k123", 10).chat("s", "u")
        self.assertEqual(out, "hola desde compat")
        self.assertEqual(_Handler.seen[-1][2].get("Authorization"), "Bearer k123")

    def test_status_y_pull(self):
        s = {"provider": "ollama", "model": "qwen2.5:3b", "ollama_url": self.base}
        st = llm.llm_status(s)
        self.assertTrue(st["reachable"] and st["model_available"])
        s["model"] = "otro:1b"
        self.assertFalse(llm.llm_status(s)["model_available"])
        self.assertTrue(llm.start_pull(self.base, "otro:1b"))
        for _ in range(100):
            if llm.pull_state()["status"] != "pulling":
                break
            threading.Event().wait(0.05)
        st = llm.pull_state()
        self.assertEqual(st["status"], "done")
        self.assertEqual((st["completed"], st["total"]), (50, 100))

    def test_error_de_conexion_legible(self):
        with self.assertRaises(llm.LLMError) as cm:
            llm.OllamaLLM("http://127.0.0.1:1", "m", 4096, 2).chat("s", "u")
        self.assertIn("No se pudo conectar", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
