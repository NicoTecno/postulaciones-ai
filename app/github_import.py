"""Importador de proyectos desde GitHub.

Dos modos:
  - Rápido: usa la API de GitHub (3 requests por repo, sin necesitar git).
  - Profundo: clona el repo (shallow), analiza estructura y dependencias, y borra el clon.

El análisis es mayormente determinista (sin IA). El LLM solo se usa (opcionalmente) para
redactar la descripción del proyecto en lenguaje natural. Si no hay LLM, se usa una plantilla.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request

from . import techcatalog as tc

_UA = "PostulacionesAI/1.0"
_SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", "env", "dist",
         "build", "target", ".next", ".nuxt", "vendor", ".idea", ".vscode",
         ".gradle", "bin", "obj", ".tox", "coverage", ".cache", ".mypy_cache",
         ".pytest_cache", ".eggs", "site-packages", ".terraform"}
_MAX_DEPTH = 3
_MAX_README = 3000


class GitHubError(RuntimeError):
    """Error mostrable al usuario."""


# ------------------------------------------------------------------- GitHub API
def _api(path: str, timeout: int = 15) -> dict:
    url = f"https://api.github.com{path}"
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github.v3+json",
        "User-Agent": _UA,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise GitHubError("Rate limit de GitHub alcanzado (60 pedidos/hora sin token). Esperá unos minutos.") from e
        if e.code == 404:
            raise GitHubError(f"No se encontró en GitHub: {path}") from e
        raise GitHubError(f"Error de GitHub API (HTTP {e.code})") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise GitHubError(f"No se pudo conectar con GitHub: {e}") from e


def parse_url(url: str):
    """Extrae (owner, repo) de una URL de GitHub. Devuelve (user, None) si es perfil."""
    url = url.strip().rstrip("/")
    m = re.match(r"(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9_.-]+)(?:/([A-Za-z0-9_.-]+))?", url)
    if not m:
        raise GitHubError(f"URL no válida de GitHub: {url}")
    owner = m.group(1)
    repo = m.group(2)
    if repo:
        repo = re.sub(r"\.git$", "", repo)
    return owner, repo


def fetch_repo(owner: str, repo: str) -> dict:
    """Metadata, lenguajes y README de un repo vía la API."""
    meta = _api(f"/repos/{owner}/{repo}")
    langs = {}
    try:
        langs = _api(f"/repos/{owner}/{repo}/languages")
    except GitHubError:
        pass
    readme_text = ""
    try:
        readme_data = _api(f"/repos/{owner}/{repo}/readme")
        if readme_data.get("content"):
            readme_text = base64.b64decode(readme_data["content"]).decode("utf-8", "replace")
    except GitHubError:
        pass

    total_bytes = sum(langs.values()) or 1
    lang_pcts = {k: round(100 * v / total_bytes) for k, v in langs.items()}

    return {
        "name": meta.get("name", ""),
        "full_name": meta.get("full_name", ""),
        "description": meta.get("description") or "",
        "url": meta.get("html_url", ""),
        "clone_url": meta.get("clone_url", ""),
        "stars": meta.get("stargazers_count", 0),
        "language": meta.get("language") or "",
        "topics": meta.get("topics") or [],
        "languages": lang_pcts,
        "readme": readme_text[:_MAX_README],
        "fork": meta.get("fork", False),
    }


def fetch_user_repos(user: str, limit: int = 30) -> list:
    """Repos públicos de un usuario, sin forks, por actividad."""
    repos = _api(f"/users/{user}/repos?sort=pushed&per_page={min(limit, 100)}&type=owner")
    return [
        {"name": r["name"], "full_name": r["full_name"],
         "description": r.get("description") or "",
         "url": r["html_url"], "stars": r.get("stargazers_count", 0),
         "language": r.get("language") or "", "fork": r.get("fork", False)}
        for r in repos if not r.get("fork")
    ][:limit]


# ------------------------------------------------------------- clone & analyze
def _has_git() -> bool:
    try:
        subprocess.run(["git", "--version"], capture_output=True, timeout=5, check=True)
        return True
    except (FileNotFoundError, subprocess.SubprocessError):
        return False


def clone_and_analyze(clone_url: str) -> dict:
    """Clona (shallow), analiza y limpia. Devuelve análisis estructurado."""
    if not _has_git():
        raise GitHubError("git no está instalado. Usá el modo rápido (sin clonar).")

    tmpdir = tempfile.mkdtemp(prefix="postai_")
    try:
        subprocess.run(
            ["git", "clone", "--depth", "1", "--single-branch", clone_url, tmpdir],
            capture_output=True, timeout=120, check=True,
        )
        return _analyze_local(tmpdir)
    except subprocess.TimeoutExpired:
        raise GitHubError("El clon tardó demasiado (más de 2 minutos). El repo es muy grande.")
    except subprocess.CalledProcessError as e:
        msg = (e.stderr or b"").decode("utf-8", "replace")[:200]
        raise GitHubError(f"No se pudo clonar: {msg}")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _analyze_local(root: str) -> dict:
    dirs_l1, dirs_l2, files_root = [], [], []
    extensions: dict = {}
    dep_contents: dict = {}
    file_count = 0

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP]

        rel = os.path.relpath(dirpath, root)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        if depth > _MAX_DEPTH:
            dirnames.clear()
            continue

        if depth == 1:
            dirs_l1.append(os.path.basename(dirpath))
        elif depth == 2:
            dirs_l2.append(os.path.basename(dirpath))

        for f in filenames:
            file_count += 1
            if file_count > 2000:
                break

            ext = os.path.splitext(f)[1].lower()
            if ext:
                extensions[ext] = extensions.get(ext, 0) + 1

            if depth == 0:
                files_root.append(f)

            if f in _DEP_PARSERS:
                full = os.path.join(dirpath, f)
                try:
                    with open(full, "r", encoding="utf-8", errors="replace") as fh:
                        dep_contents[f] = fh.read(50_000)
                except OSError:
                    pass

    # Parse dependencies
    deps: set = set()
    for filename, content in dep_contents.items():
        parser = _DEP_PARSERS.get(filename)
        if parser:
            deps |= parser(content)

    # Detect patterns
    all_dirs = set(d.lower() for d in dirs_l1 + dirs_l2)
    arch_hints = _detect_arch(all_dirs)
    infra = _detect_infra(files_root, dirs_l1)

    # Map known deps to tech catalog
    techs: set = set()
    for dep in deps:
        canon = tc.canonical_of(dep)
        if canon:
            techs.add(canon)

    return {
        "dirs_l1": sorted(dirs_l1),
        "file_count": file_count,
        "extensions": dict(sorted(extensions.items(), key=lambda x: -x[1])[:10]),
        "dependencies": sorted(deps)[:40],
        "technologies": sorted(techs),
        "architecture": arch_hints,
        "infrastructure": infra,
    }


# ----------------------------------------------------------- dependency parsers
def _parse_requirements(content: str) -> set:
    pkgs: set = set()
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        name = re.split(r"[=<>!~;\[\s]", line)[0].strip()
        if name and not name.startswith("git+"):
            pkgs.add(name.lower())
    return pkgs


def _parse_package_json(content: str) -> set:
    pkgs: set = set()
    try:
        data = json.loads(content)
        for key in ("dependencies", "devDependencies", "peerDependencies"):
            for pkg in data.get(key) or {}:
                pkgs.add(pkg.lstrip("@").split("/")[-1].lower() if "/" in pkg else pkg.lower())
    except (json.JSONDecodeError, AttributeError):
        pass
    return pkgs


def _parse_cargo_toml(content: str) -> set:
    pkgs: set = set()
    in_deps = False
    for line in content.splitlines():
        if re.match(r"\[.*dependencies.*\]", line):
            in_deps = True
            continue
        if line.startswith("[") and in_deps:
            in_deps = False
        if in_deps:
            m = re.match(r"(\w[\w-]*)\s*=", line)
            if m:
                pkgs.add(m.group(1).lower())
    return pkgs


def _parse_go_mod(content: str) -> set:
    pkgs: set = set()
    in_require = False
    for line in content.splitlines():
        if "require" in line and "(" in line:
            in_require = True
            continue
        if in_require:
            if ")" in line:
                in_require = False
                continue
            parts = line.strip().split()
            if parts:
                pkgs.add(parts[0].rsplit("/", 1)[-1].lower())
    return pkgs


def _parse_pom_xml(content: str) -> set:
    return set(a.lower() for a in re.findall(r"<artifactId>([^<]+)</artifactId>", content))


def _parse_build_gradle(content: str) -> set:
    pkgs: set = set()
    for m in re.finditer(r"(?:implementation|compile|api|runtimeOnly)\s*[('\"]([^'\"]+)['\"]", content):
        parts = m.group(1).split(":")
        if len(parts) >= 2:
            pkgs.add(parts[1].lower())
    return pkgs


def _parse_gemfile(content: str) -> set:
    return set(m.group(1).lower() for m in re.finditer(r"gem\s+['\"]([^'\"]+)['\"]", content))


def _parse_composer_json(content: str) -> set:
    pkgs: set = set()
    try:
        data = json.loads(content)
        for key in ("require", "require-dev"):
            for pkg in data.get(key) or {}:
                pkgs.add(pkg.split("/")[-1].lower())
    except (json.JSONDecodeError, AttributeError):
        pass
    return pkgs


_DEP_PARSERS = {
    "requirements.txt": _parse_requirements,
    "package.json": _parse_package_json,
    "Cargo.toml": _parse_cargo_toml,
    "go.mod": _parse_go_mod,
    "pom.xml": _parse_pom_xml,
    "build.gradle": _parse_build_gradle,
    "build.gradle.kts": _parse_build_gradle,
    "Gemfile": _parse_gemfile,
    "composer.json": _parse_composer_json,
}


# --------------------------------------------------------- architecture detection
def _detect_arch(dirs: set) -> list:
    hints = []
    if dirs & {"controllers", "models", "views", "templates"}:
        hints.append("MVC")
    if dirs & {"domain", "infrastructure", "application", "use_cases", "usecases"}:
        hints.append("Clean Architecture / DDD")
    if dirs & {"adapters", "ports"}:
        hints.append("Hexagonal")
    if dirs & {"commands", "queries"}:
        hints.append("CQRS")
    if dirs & {"routes", "routers", "api", "endpoints"}:
        hints.append("API REST")
    if dirs & {"components", "pages"}:
        hints.append("Component-based UI")
    if dirs & {"store", "stores", "redux", "state"}:
        hints.append("State management")
    if dirs & {"workers", "jobs", "tasks", "celery", "queues"}:
        hints.append("Background processing")
    if dirs & {"tests", "test", "__tests__", "spec", "e2e", "integration"}:
        hints.append("Testing")
    if dirs & {"migrations", "alembic"}:
        hints.append("DB migrations")
    if dirs & {"graphql"}:
        hints.append("GraphQL")
    if dirs & {"proto", "protobuf"}:
        hints.append("gRPC / Protocol Buffers")
    return hints


def _detect_infra(files: list, dirs: list) -> list:
    found = []
    f_low = set(f.lower() for f in files)
    d_low = set(d.lower() for d in dirs)

    if "dockerfile" in f_low:
        found.append("Docker")
    if f_low & {"docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"}:
        found.append("Docker Compose")
    if ".github" in d_low:
        found.append("GitHub Actions")
    if ".gitlab-ci.yml" in f_low:
        found.append("GitLab CI")
    if "jenkinsfile" in f_low:
        found.append("Jenkins")
    if f_low & {"vercel.json", "netlify.toml", "fly.toml", "render.yaml"}:
        found.append("PaaS deploy")
    if "terraform" in d_low or f_low & {"main.tf"}:
        found.append("Terraform")
    if d_low & {"kubernetes", "k8s", "helm"}:
        found.append("Kubernetes")
    if "makefile" in f_low:
        found.append("Make")
    if "procfile" in f_low:
        found.append("Heroku")
    if f_low & {"nginx.conf"}:
        found.append("Nginx")
    return found


# ---------------------------------------------------------- build import data
_SUM_SYSTEM = {
    "es": "Redactás descripciones breves de proyectos de programación en primera persona, como si fueras el autor contándoselo a un entrevistador. No inventás nada: solo usás la información dada.",
    "en": "You write brief first-person project descriptions, as if the author were telling an interviewer. Do not make anything up: only use the given information.",
}
_SUM_USER = {
    "es": """Con esta información de un repositorio mío, redactá una descripción breve (80-150 palabras) en primera persona. Solo usá la información dada.

Nombre: {name}
Descripción: {description}
Lenguajes: {languages}
Tecnologías: {techs}
{extra}
Redactá la descripción del proyecto:""",
    "en": """Using this information about my repository, write a brief first-person description (80-150 words). Only use the given information.

Name: {name}
Description: {description}
Languages: {languages}
Technologies: {techs}
{extra}
Write the project description:""",
}


def _build_content(repo: dict, analysis: dict | None = None, llm=None, lang: str = "es") -> str:
    """Genera el contenido de la entrada. Con LLM: texto natural. Sin LLM: plantilla."""
    # Gather info
    langs = ", ".join(f"{k} ({v}%)" for k, v in repo.get("languages", {}).items() if v >= 5)
    langs = langs or repo.get("language", "")

    techs: set = set(repo.get("topics") or [])
    if analysis:
        techs |= set(analysis.get("technologies", []))
    for text in [repo.get("description", ""), repo.get("readme", "")]:
        techs |= set(tc.detect(text))
    techs_str = ", ".join(sorted(techs))

    arch = analysis.get("architecture", []) if analysis else []
    infra = analysis.get("infrastructure", []) if analysis else []
    readme = (repo.get("readme") or "").strip()

    # Try LLM first
    if llm:
        extra_parts = []
        if arch:
            extra_parts.append(f"Arquitectura: {', '.join(arch)}")
        if infra:
            extra_parts.append(f"Infraestructura: {', '.join(infra)}")
        if readme:
            extra_parts.append(f"README (extracto):\n{readme[:1200]}")

        system = _SUM_SYSTEM.get(lang, _SUM_SYSTEM["es"])
        user = _SUM_USER.get(lang, _SUM_USER["es"]).format(
            name=repo["name"], description=repo.get("description", "") or "(sin descripción)",
            languages=langs or "no indicados", techs=techs_str or "no detectadas",
            extra="\n".join(extra_parts),
        )
        try:
            text = llm.chat(system, user, temperature=0.3, max_tokens=300).strip()
            if text and len(text) > 30:
                return text
        except Exception:
            pass  # fallback

    # Template fallback (no LLM)
    parts = []
    if repo.get("description"):
        parts.append(repo["description"] + ".")
    if langs:
        parts.append(f"Lenguajes: {langs}.")
    if techs_str:
        parts.append(f"Tecnologías: {techs_str}.")
    if arch:
        parts.append(f"Arquitectura: {', '.join(arch)}.")
    if infra:
        parts.append(f"Infraestructura: {', '.join(infra)}.")
    if analysis and analysis.get("dependencies"):
        deps_str = ", ".join(analysis["dependencies"][:15])
        parts.append(f"Dependencias: {deps_str}.")
    if readme:
        first = readme.split("\n\n")[0].replace("#", "").strip()
        if first and len(first) > 20 and first not in str(parts):
            parts.append(f"\n{first}")
    return "\n".join(parts) if parts else repo.get("description") or repo["name"]


def build_import_data(repo: dict, analysis: dict | None = None, llm=None, lang: str = "es") -> dict:
    """Construye datos compatibles con /api/import."""
    content = _build_content(repo, analysis, llm, lang)

    # Tags
    tags: set = set()
    for k in repo.get("languages", {}):
        tags.add(k.lower())
    for t in repo.get("topics") or []:
        tags.add(t)
    if analysis:
        for t in analysis.get("technologies", []):
            tags.add(t.lower())
    for t in tc.detect(content):
        tags.add(t.lower())

    entry = {
        "type": "proyecto",
        "title": repo["name"],
        "content": content,
        "tags": ", ".join(sorted(tags)),
    }

    # Skills: detectar tecnologías del catálogo
    all_techs: set = set()
    for text in [content, entry["tags"], repo.get("description", ""), repo.get("readme", "")]:
        all_techs |= set(tc.detect(text))
    if analysis:
        all_techs |= set(analysis.get("technologies", []))

    skills = [
        {"name": t, "level": "proyecto", "category": "",
         "aliases": "", "notes": f"Usado en el proyecto {repo['name']}."}
        for t in sorted(all_techs)
    ]

    return {
        "version": 1,
        "entries": [entry],
        "skills": skills,
        "answers": [],
        "meta": {
            "url": repo.get("url", ""),
            "stars": repo.get("stars", 0),
            "language": repo.get("language", ""),
            "deep": analysis is not None,
        },
    }


# ---------------------------------------------------------------- entry point
def analyze_repo(url: str, llm=None, deep: bool = False, lang: str = "es") -> dict:
    """Analiza un repo de GitHub y devuelve datos de importación."""
    owner, repo = parse_url(url)
    if not repo:
        raise GitHubError(
            "Necesito la URL de un repositorio, no de un perfil. "
            "Ejemplo: github.com/usuario/proyecto. "
            "Para listar repos de un usuario, usá el botón correspondiente."
        )

    repo_info = fetch_repo(owner, repo)
    analysis = None
    if deep:
        analysis = clone_and_analyze(repo_info["clone_url"])

    return build_import_data(repo_info, analysis, llm, lang)

