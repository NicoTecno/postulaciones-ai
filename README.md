# Postulaciones AI

Cargás una vez todo sobre vos (proyectos, cursos, herramientas, historias, datos fijos) y la app arma la mejor
respuesta **verdadera** a cada pregunta de cada postulación. Corre local; no necesita instalar LM Studio.

La idea central: **no se miente, pero se te muestra bien**. Si no usaste una herramienta, la respuesta lo dice
y lo da vuelta a tu favor: *"No usé Kafka, pero sí trabajé con RabbitMQ en un proyecto propio, que cumple un rol
parecido, y estoy dispuesto a aprender Kafka."*

## Arrancar (Docker)

```bash
docker compose up --build
```

Abrí http://localhost:8000. La primera vez descarga la imagen de Ollama y el modelo (varios GB; el indicador de
arriba a la derecha muestra el progreso). Con GPU NVIDIA (necesita NVIDIA Container Toolkit):

```bash
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up --build
```

Después: **Mi banco** → podés cargar tus datos manualmente, importar `seed/ejemplo.json`, subir tu **CV en PDF** o importar directamente tus proyectos desde **GitHub**.

## Carga inteligente de datos

1. **Subir CV en PDF**: La app lee el documento, extrae tu perfil, experiencias laborales, proyectos y herramientas con su nivel correspondiente de forma automática y honesta.
2. **Importar desde GitHub**: Pegás el link de tu repositorio y:
   - **Modo rápido**: usa la API pública de GitHub para obtener README, lenguajes y topics.
   - **Análisis profundo**: clona el repositorio temporalmente (`--depth 1`), analiza estructura de carpetas (detecta patrones como Clean Architecture, MVC, API REST, etc.), parsea archivos de dependencias (`requirements.txt`, `package.json`, `Cargo.toml`, etc.) y detecta infraestructura (`Dockerfile`, `docker-compose`, `CI/CD`), borrando el repositorio clonado al terminar para liberar espacio.
   - El 90% del análisis es determinista (sin costo de IA), permitiendo que hasta el modelo más básico redacte el resumen en segundos.

## Qué modelo usar

El modelo no resuelve problemas de programación ni de matemática: solo lee tus datos y redacta. Un modelo chico
alcanza para eso. Cambiás el modelo desde **Ajustes** o con `LLM_MODEL` en `.env`.

| Equipo | Modelo sugerido (Ollama) | Tamaño aprox. |
|---|---|---|
| Cualquier PC, sin GPU, 4–8 GB de RAM | `qwen2.5:1.5b` | ~1 GB |
| PC común, 8 GB de RAM (por defecto) | `qwen2.5:3b` | ~2 GB |
| 16 GB de RAM o GPU con 8 GB | `qwen2.5:7b` | ~5 GB |
| GPU potente | un modelo más grande de la biblioteca de Ollama | — |

Los nombres y tamaños cambian con el tiempo: verificalos en https://ollama.com/library. En CPU, una respuesta
puede tardar de decenas de segundos a un par de minutos; con GPU, segundos.

### Otros motores

- **Ya tenés LM Studio u otro servidor compatible con OpenAI en tu PC:** Ajustes → *Servidor compatible con OpenAI*,
  URL `http://host.docker.internal:1234/v1` y el nombre del modelo tal como aparece en LM Studio.
- **API key propia (Anthropic u OpenAI):** Ajustes → pegás la key. Ojo: lo que escribas en una pregunta viaja a ese proveedor.

## Cómo evita inventar cosas

1. **El nivel manda.** Cada herramienta tiene un nivel que cargás vos: *ninguno, conceptual, curso, proyectos propios,
   trabajo real*. La app arma una **frase base** verdadera por herramienta y el modelo no puede subirla.
2. **"Lo más parecido".** Un catálogo de ~120 tecnologías agrupadas por categoría (mensajería, ORMs, bases SQL…) permite
   decir "no usé X, pero sí Y". Solo cuenta lo que usaste en la práctica (curso o más).
3. **Solo tus datos.** El modelo recibe únicamente tus entradas relevantes, y reglas estrictas de no inventar.
4. **Controles automáticos** al terminar: números que no están en tus datos, herramientas que no figuran en tu banco,
   frases que afirman experiencia donde tu nivel es *ninguno/conceptual*, y marcadores `[completar]` pendientes.
5. **Verificación extra** con la IA (opcional). Es orientativa: los modelos chicos pueden dar falsos positivos.

Los controles ayudan, pero **la última lectura es tuya**: sos quien va a sostener esa respuesta en la entrevista.

## Datos y privacidad

- Todo se guarda en un único archivo SQLite dentro del volumen `app_data` (`/data/postulaciones.db`).
- La app no tiene login: por eso el puerto solo se abre en `127.0.0.1`. No la expongas a internet.
- Las API keys cargadas desde Ajustes se guardan **sin cifrar** en ese archivo.
- Copia de seguridad: **Mi banco → Exportar (JSON)**. Importar no duplica entradas existentes.

## Sin Docker

```bash
pip install -r requirements.txt
# Con Ollama instalado y corriendo en tu PC:
uvicorn app.main:app --port 8000
```

## Tests

```bash
python -m unittest discover -s tests -v     # o: pytest tests
```

Cubren el catálogo, la ficha de habilidades, la recuperación, los controles anti-invención, la base de datos y los
clientes de IA contra servidores simulados (no usan modelos reales).

## Estructura

```
app/
  main.py          rutas HTTP (FastAPI)
  pipeline.py      clasificar → ficha de habilidades → evidencia → redactar → controles → verificación
  prompts.py       reglas de honestidad e instrucciones por tipo de pregunta
  retrieval.py     búsqueda FTS5 sobre tu banco
  techcatalog.py   catálogo de tecnologías, categorías y alias
  cv_import.py     extractor y estructurador de CV en PDF
  github_import.py análisis rápido y profundo (shallow clone) de repositorios
  llm.py           Ollama / compatible OpenAI / Anthropic + descarga de modelos
  db.py            SQLite
  static/index.html interfaz
```

## Limitaciones del MVP

- La búsqueda es por palabras clave (FTS5), no semántica: conviene escribir las entradas con los nombres de las
  herramientas. Los embeddings (p. ej. `nomic-embed-text` en Ollama) son el siguiente paso natural.
- Las herramientas que no están en el catálogo no se detectan solas en la pregunta (igual podés cargarlas en tu banco).
- No hay respaldo por afirmación: la UI lista las fuentes usadas, no enlaza cada frase con su fuente.
