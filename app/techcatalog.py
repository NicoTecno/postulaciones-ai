"""Catálogo de tecnologías conocidas, con categoría y alias.

Sirve para dos cosas, sin gastar una sola llamada al modelo (clave para IAs chicas):
  1. Detectar qué herramientas menciona una pregunta o un aviso.
  2. Encontrar herramientas "parecidas" (misma categoría) que la persona sí usó,
     para poder decir con verdad "no usé X, pero sí Y, que cumple un rol similar".
"""
import re

# (nombre canónico, categoría, alias en minúsculas)
CATALOG = [
    # Lenguajes
    ("Python", "lenguaje de programación", []),
    ("Java", "lenguaje de programación", []),
    ("JavaScript", "lenguaje de programación", ["js"]),
    ("TypeScript", "lenguaje de programación", []),
    ("C#", "lenguaje de programación", ["csharp"]),
    ("C++", "lenguaje de programación", []),
    ("PHP", "lenguaje de programación", []),
    ("Ruby", "lenguaje de programación", []),
    ("Golang", "lenguaje de programación", []),
    ("Rust", "lenguaje de programación", []),
    ("Kotlin", "lenguaje de programación", []),
    ("Swift", "lenguaje de programación", []),
    ("Scala", "lenguaje de programación", []),
    # Backend
    ("Spring Boot", "framework backend", ["springboot", "spring"]),
    ("Django", "framework backend", []),
    ("FastAPI", "framework backend", []),
    ("Flask", "framework backend", []),
    ("NestJS", "framework backend", ["nest.js"]),
    ("Express.js", "framework backend", ["expressjs"]),
    (".NET", "framework backend", ["dotnet", ".net core", "asp.net", "asp.net core"]),
    ("Laravel", "framework backend", []),
    ("Ruby on Rails", "framework backend", ["rails"]),
    ("Node.js", "runtime de JavaScript", ["nodejs", "node"]),
    # Frontend
    ("React", "framework frontend", ["react.js", "reactjs"]),
    ("Angular", "framework frontend", []),
    ("Vue", "framework frontend", ["vue.js", "vuejs"]),
    ("Svelte", "framework frontend", []),
    ("Next.js", "framework frontend", ["nextjs"]),
    ("HTML", "maquetación web", []),
    ("CSS", "maquetación web", []),
    ("Tailwind CSS", "framework CSS", ["tailwind"]),
    ("Bootstrap", "framework CSS", []),
    # Mobile y juegos
    ("Flutter", "desarrollo mobile", []),
    ("React Native", "desarrollo mobile", []),
    ("Android", "desarrollo mobile", []),
    ("iOS", "desarrollo mobile", []),
    ("Unity", "motor de juegos", []),
    ("Unreal Engine", "motor de juegos", ["unreal"]),
    ("Godot", "motor de juegos", []),
    # Bases de datos
    ("PostgreSQL", "bases de datos SQL", ["postgres"]),
    ("MySQL", "bases de datos SQL", []),
    ("MariaDB", "bases de datos SQL", []),
    ("SQL Server", "bases de datos SQL", ["sqlserver", "mssql"]),
    ("Oracle", "bases de datos SQL", ["oracle db", "oracle database"]),
    ("SQLite", "bases de datos SQL", []),
    ("SQL", "bases de datos SQL", []),
    ("MongoDB", "bases de datos NoSQL", ["mongo"]),
    ("Redis", "bases de datos NoSQL", []),
    ("Cassandra", "bases de datos NoSQL", []),
    ("DynamoDB", "bases de datos NoSQL", []),
    ("Elasticsearch", "bases de datos NoSQL", ["elastic search"]),
    # ORMs
    ("Hibernate", "ORM", []),
    ("JPA", "ORM", []),
    ("SQLAlchemy", "ORM", []),
    ("Prisma", "ORM", []),
    ("Entity Framework", "ORM", ["ef core"]),
    ("TypeORM", "ORM", []),
    ("Sequelize", "ORM", []),
    # Mensajería
    ("Kafka", "mensajería y colas", ["apache kafka"]),
    ("RabbitMQ", "mensajería y colas", ["rabbit mq"]),
    ("AWS SQS", "mensajería y colas", ["sqs"]),
    ("Google Pub/Sub", "mensajería y colas", ["pub/sub", "pubsub"]),
    ("ActiveMQ", "mensajería y colas", []),
    ("NATS", "mensajería y colas", []),
    # Nube
    ("AWS", "nube", ["amazon web services"]),
    ("Azure", "nube", []),
    ("GCP", "nube", ["google cloud"]),
    ("Heroku", "plataforma de despliegue", []),
    ("Vercel", "plataforma de despliegue", []),
    ("DigitalOcean", "plataforma de despliegue", []),
    # Contenedores
    ("Docker", "contenedores y orquestación", ["docker compose"]),
    ("Kubernetes", "contenedores y orquestación", ["k8s"]),
    ("Helm", "contenedores y orquestación", []),
    # CI/CD e IaC
    ("GitHub Actions", "CI/CD", []),
    ("GitLab CI", "CI/CD", ["gitlab-ci"]),
    ("Jenkins", "CI/CD", []),
    ("CircleCI", "CI/CD", []),
    ("Terraform", "infraestructura como código", []),
    ("Ansible", "infraestructura como código", []),
    ("CloudFormation", "infraestructura como código", []),
    # Testing
    ("JUnit", "testing", []),
    ("Mockito", "testing", []),
    ("pytest", "testing", []),
    ("Jest", "testing", []),
    ("Cypress", "testing", []),
    ("Selenium", "testing", []),
    ("Playwright", "testing", []),
    # APIs
    ("REST", "APIs y protocolos", ["restful", "rest api"]),
    ("GraphQL", "APIs y protocolos", []),
    ("gRPC", "APIs y protocolos", []),
    ("SOAP", "APIs y protocolos", []),
    ("WebSockets", "APIs y protocolos", ["websocket"]),
    # Control de versiones
    ("Git", "control de versiones", []),
    ("GitHub", "control de versiones", []),
    ("GitLab", "control de versiones", []),
    # IA
    ("LLM", "IA y LLMs", ["llms"]),
    ("RAG", "IA y LLMs", []),
    ("LangChain", "IA y LLMs", []),
    ("CrewAI", "IA y LLMs", []),
    ("Ollama", "IA y LLMs", []),
    ("OpenAI API", "IA y LLMs", ["openai"]),
    ("PyTorch", "machine learning", []),
    ("TensorFlow", "machine learning", []),
    ("scikit-learn", "machine learning", ["sklearn"]),
    ("Pandas", "análisis de datos", []),
    ("NumPy", "análisis de datos", []),
    ("Power BI", "análisis de datos", ["powerbi"]),
    ("Tableau", "análisis de datos", []),
    # Observabilidad
    ("Grafana", "observabilidad", []),
    ("Prometheus", "observabilidad", []),
    ("Datadog", "observabilidad", []),
    ("Sentry", "observabilidad", []),
    # Metodologías y arquitectura
    ("Scrum", "metodologías ágiles", []),
    ("Kanban", "metodologías ágiles", []),
    ("Microservicios", "arquitectura", ["microservices"]),
    ("Clean Architecture", "arquitectura", []),
    ("DDD", "arquitectura", ["domain-driven design"]),
    ("CQRS", "arquitectura", []),
    ("Linux", "sistemas operativos y shell", []),
    ("Bash", "sistemas operativos y shell", []),
]


def _build():
    alias_to_canon, category = {}, {}
    pairs = []
    for canon, cat, aliases in CATALOG:
        category[canon] = cat
        for name in {canon.lower(), *aliases}:
            alias_to_canon[name] = canon
            pairs.append((name, canon))
    # Los alias más largos primero: "react native" debe "ganarle" a "react".
    pairs.sort(key=lambda p: -len(p[0]))
    patterns = [
        (re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)"), canon) for name, canon in pairs
    ]
    return alias_to_canon, category, patterns


_ALIAS, _CATEGORY, _PATTERNS = _build()


def canonical_of(name: str):
    """'postgres' -> 'PostgreSQL'. None si no está en el catálogo."""
    return _ALIAS.get((name or "").strip().lower())


def category_of(canon: str) -> str:
    return _CATEGORY.get(canon, "")


def detect(text: str) -> list:
    """Tecnologías del catálogo que aparecen en el texto, en orden de aparición."""
    low = (text or "").lower()
    claimed, found = [], {}
    for pattern, canon in _PATTERNS:
        for m in pattern.finditer(low):
            s, e = m.span()
            if any(s < ce and e > cs for cs, ce in claimed):
                continue
            claimed.append((s, e))
            found.setdefault(canon, s)
    return [c for c, _ in sorted(found.items(), key=lambda kv: kv[1])]
