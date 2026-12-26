"""Tests de importación de CVs y repositorios de GitHub."""
import base64
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import cv_import, github_import
from app.db import Database


class GitHubImportTests(unittest.TestCase):
    def test_parse_url_repo(self):
        owner, repo = github_import.parse_url("https://github.com/torvalds/linux.git")
        self.assertEqual(owner, "torvalds")
        self.assertEqual(repo, "linux")

        owner, repo = github_import.parse_url("github.com/my-user/my-repo/")
        self.assertEqual(owner, "my-user")
        self.assertEqual(repo, "my-repo")

    def test_parse_url_user(self):
        owner, repo = github_import.parse_url("https://github.com/torvalds")
        self.assertEqual(owner, "torvalds")
        self.assertIsNone(repo)

    def test_parse_url_invalida(self):
        with self.assertRaises(github_import.GitHubError):
            github_import.parse_url("https://google.com/algo")

    def test_analyze_local_dir(self):
        tmpdir = tempfile.mkdtemp()
        try:
            # Crear estructura de proyecto de prueba
            os.makedirs(os.path.join(tmpdir, "app", "domain"))
            os.makedirs(os.path.join(tmpdir, "app", "api"))
            os.makedirs(os.path.join(tmpdir, "tests"))

            req_txt = os.path.join(tmpdir, "requirements.txt")
            with open(req_txt, "w", encoding="utf-8") as f:
                f.write("fastapi>=0.100\nuvicorn\npsycopg2-binary\nredis\n")

            dockerfile = os.path.join(tmpdir, "Dockerfile")
            with open(dockerfile, "w", encoding="utf-8") as f:
                f.write("FROM python:3.11\n")

            compose = os.path.join(tmpdir, "docker-compose.yml")
            with open(compose, "w", encoding="utf-8") as f:
                f.write("services:\n  app:\n    build: .\n")

            res = github_import._analyze_local(tmpdir)

            self.assertIn("FastAPI", res["technologies"])
            self.assertIn("Redis", res["technologies"])
            self.assertIn("Docker", res["infrastructure"])
            self.assertIn("Docker Compose", res["infrastructure"])
            self.assertTrue(any("Clean Architecture" in a or "API REST" in a for a in res["architecture"]))
        finally:
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)

    def test_build_import_data(self):
        repo_meta = {
            "name": "mi-ecommerce",
            "full_name": "usuario/mi-ecommerce",
            "description": "API REST con FastAPI, PostgreSQL y Docker para procesar pagos.",
            "url": "https://github.com/usuario/mi-ecommerce",
            "languages": {"Python": 90, "Dockerfile": 10},
            "topics": ["ecommerce", "fastapi", "docker"],
            "readme": "Proyecto desarrollado con FastAPI y PostgreSQL.",
        }
        data = github_import.build_import_data(repo_meta)

        self.assertEqual(len(data["entries"]), 1)
        entry = data["entries"][0]
        self.assertEqual(entry["title"], "mi-ecommerce")
        self.assertEqual(entry["type"], "proyecto")
        self.assertIn("FastAPI", entry["content"])

        skill_names = [s["name"] for s in data["skills"]]
        self.assertIn("FastAPI", skill_names)
        self.assertIn("PostgreSQL", skill_names)
        self.assertIn("Docker", skill_names)


class CVImportTests(unittest.TestCase):
    def test_fallback_parse_sections_and_skills(self):
        cv_text = """Juan Pérez
Desarrollador Backend Senior
Buenos Aires, Argentina

EXPERIENCIA LABORAL
TechCorp (2021 - Presente)
Desarrollo de microservicios con Python, Django y PostgreSQL.
Uso de Docker y Kubernetes en producción para despliegues continuos.

PROYECTOS
Bot de trading en FastAPI con Redis para caché y RabbitMQ para colas de órdenes.

EDUCACIÓN Y CURSOS
Ingeniería en Informática - Universidad de Buenos Aires
Certificación AWS Solutions Architect
"""
        res = cv_import._fallback_parse(cv_text)

        self.assertTrue(len(res["entries"]) >= 2)
        titles = [e["title"] for e in res["entries"]]
        self.assertTrue(any("Perfil" in t for t in titles))

        skills = [s["name"] for s in res["skills"]]
        self.assertIn("Python", skills)
        self.assertIn("Django", skills)
        self.assertIn("PostgreSQL", skills)
        self.assertIn("Docker", skills)
        self.assertIn("FastAPI", skills)
        self.assertIn("Redis", skills)
        self.assertIn("RabbitMQ", skills)

    def test_parse_empty_pdf(self):
        with self.assertRaises(cv_import.CVError):
            cv_import.extract_text_from_pdf(b"")

    def test_parse_cv_roundtrip_db(self):
        # Simular parseo e importación a la DB
        cv_data = {
            "entries": [
                {
                    "type": "experiencia",
                    "title": "Backend Dev en Globant",
                    "content": "Trabajé con Python y Docker creando microservicios.",
                    "tags": "python, docker",
                }
            ],
            "skills": [
                {"name": "Python", "level": "produccion", "category": "lenguaje de programación", "notes": "Globant"},
                {"name": "Docker", "level": "produccion", "category": "contenedores", "notes": "Globant"},
            ],
        }

        d = tempfile.mkdtemp()
        try:
            db = Database(os.path.join(d, "test_cv.db"))
            db.init()
            added = db.import_all(cv_data)

            self.assertEqual(added["entries"], 1)
            self.assertEqual(added["skills"], 2)

            entries = db.list_entries()
            self.assertEqual(entries[0]["title"], "Backend Dev en Globant")

            skills = db.list_skills()
            self.assertEqual({s["name"] for s in skills}, {"Python", "Docker"})
        finally:
            import shutil
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

