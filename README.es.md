<h1 align="center">DeltaRAG</h1>

<p align="center">
  <strong>Un motor de conocimiento con el mantenimiento como prioridad, para documentos que no dejan de cambiar</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/DeltaRAG-Studio/DeltaRAG?label=release&amp;color=111827&amp;style=flat-square" alt="Latest GitHub release" />
  <img src="https://img.shields.io/badge/python-3.11.5%20--%203.13-3776AB?style=flat-square" alt="Python 3.11.5-3.13" />
  <img src="https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite-61DAFB?style=flat-square" alt="React 19 + Vite" />
  <img src="https://img.shields.io/badge/MCP-Stdio%20%26%20HTTP-10B981?style=flat-square" alt="MCP Ready" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-2563EB?style=flat-square" alt="Apache-2.0 License" />
</p>
<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.fr.md">Français</a> ·
  <a href="README.de.md">Deutsch</a> ·
  <strong>Español</strong>
</p>

---
**DeltaRAG** es un motor de conocimiento que pone el mantenimiento en primer lugar, pensado para documentos que no dejan de cambiar. Los stacks de recuperación habituales gastan presupuesto de modelos generativos al ingerir, adivinando cómo se usará el conocimiento, y vuelven a pagar cada vez que se revisa una fuente. DeltaRAG mantiene la ingesta determinista y aplaza la comprensión al momento de la consulta: una edición local solo reprocesa las páginas afectadas, reutiliza los vectores del texto que no cambió y reconstruye los anclajes de cita del contenido que se movió.

Separa deliberadamente tres cosas, porque una revisión real las hace discrepar:

- **Identidad del contenido**: qué dice un pasaje. El hashing BLAKE3 permite que un texto idéntico reutilice sus vectores entre versiones.
- **Ubicación de la evidencia**: dónde se cita ese pasaje. En un estudio de revisión de 2.551 páginas, el 96,44 % de los fragmentos reutilizados (6.769 / 7.019) cambió de página o sección; reutilizar contenido sin reubicar las citas invalidaría silenciosamente cada referencia.
- **Tiempo de validez**: cuándo el pasaje es la fuente vigente. Las particiones bitemporales mantienen fuera de las respuestas actuales el texto derogado y el que aún no entra en vigor.

La ingesta no necesita un modelo generativo. El reordenamiento en consulta es opcional, y un modelo externo puede dirigir la recuperación vía MCP. Los servicios alojados de embeddings y reordenamiento pueden seguir facturándose.

**Alcance.** Esta es una plataforma de investigación y una implementación de referencia, no un producto empresarial de propósito general. Es más fuerte donde el corpus se revisa de forma continua y el coste de mantenimiento domina: normas técnicas, regulaciones, contratos, especificaciones de ingeniería y presentaciones financieras. No pretende ganar todos los benchmarks. En la partición completa de ViDoRe TAT-DQA, la recuperación de página con un solo vector alcanza 78,3 % de Page Recall@4 frente a 88,3 % de MaxSim multi-vector; las preguntas multi-salto siguen siendo más débiles que la precomputación en grafo; y el mantenimiento incremental no siempre es más barato: en un manual de 696 páginas con gran reflujo de maquetación tardó 1,6× más que una reconstrucción completa. Esos límites se miden y se reportan, no se ocultan.

<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG Cover" width="680" />
</p>

## Vistas de Studio

Interfaz en inglés con tema claro y documentos de ejemplo públicos.

| Vista general | Búsqueda histórica |
| --- | --- |
| [![Vista general](docs/screenshots/overview.jpg)](docs/screenshots/overview.jpg) | [![Búsqueda histórica](docs/screenshots/historical-search.jpg)](docs/screenshots/historical-search.jpg) |
| **Esquema en anillos** | **Esquema en mapa de rectángulos** |
| [![Esquema en anillos](docs/screenshots/outline-ring.jpg)](docs/screenshots/outline-ring.jpg) | [![Esquema en mapa de rectángulos](docs/screenshots/outline-treemap.jpg)](docs/screenshots/outline-treemap.jpg) |
| **Comparación de versiones** | **Evaluaciones** |
| [![Comparación de versiones](docs/screenshots/version-comparison.jpg)](docs/screenshots/version-comparison.jpg) | [![Evaluaciones](docs/screenshots/benchmark.jpg)](docs/screenshots/benchmark.jpg) |

## ¿Por qué DeltaRAG?

| Capacidad | RAG estático | GraphRAG / LightRAG | **DeltaRAG** |
| :--- | :--- | :--- | :--- |
| **Coste de LLM al indexar** | Bajo / Ninguno | Alto (extracción de entidades/relaciones por cambio) | **0 tokens de LLM** (maquetación determinista + diff por hash) |
| **Actualizaciones incrementales** | Re-embedding y re-indexado completos | Reconstrucción total / parcial del grafo | **93,33 % de reutilización exacta de fragmentos** (salto de página Stage-0 + BLAKE3) |
| **Recuperación de cláusulas obsoletas / borradas** | Fragmentos fantasma frecuentes | Entidades huérfanas en el grafo | **0 % de recuperación fantasma** (intercambio atómico bitemporal en 3 particiones) |
| **Gráficos, tablas y visuales PDF** | OCR con pérdida / subtitulado VLM | Centrado en texto | **Embeddings visuales sin OCR** (`visual_region` + CAS) |
| **Auditorías históricas y viaje en el tiempo** | No soportado | Limitado | **Point-in-Time (`at_time`)** y **Diff entre versiones** |
| **Control de acceso multiinquilino** | Requiere capa externa | Espacio de trabajo único | **Aislamiento de espacios y RBAC por espacio integrados** |

---

## Arquitectura

```mermaid
flowchart LR
  Input["PDF / DOCX / Markdown / Images"] --> Skip["Stage-0 Page Skip\n& Docling / PyMuPDF Parser"]
  Skip --> Diff["Exact Delta Diff Engine\nBLAKE3 + Perceptual Hash + Anchor Align"]
  Diff --> Hot["chunks_active\n(CURRENT · Hot HNSW + BM25)"]
  Diff --> Staged["chunks_staged\n(Future valid_from)"]
  Diff --> Cold["chunks_history\n(Superseded · Bi-Temporal Audit)"]
  Diff --> CAS["Content-Addressed Blob Store\n(Local CAS / RustFS S3)"]

  Query["Query (Text + Image + Temporal Mode)"] --> Recall["Multi-Channel Recall\nDense Text · Visual Multimodal · BM25"]
  Hot --> Recall
  Cold --> Recall
  Recall --> Fuse["PoTAS / RRF Fusion\n+ TOC Tree Boost + Reranker"]
  Fuse --> Studio["DeltaRAG Studio UI\nAI Chat · Playground · Treemap · Diff"]
  Fuse --> MCP["MCP Server (10 Tools)\nGrok Build · Claude · Windsurf · VS Code"]
```

---

## Resultados de evaluación

Mediciones de DeltaRAG en conjuntos de prueba públicos. Solo la última columna de puntuaciones activa el reordenamiento. Las diferencias comparan PoTAS con y sin reordenamiento sobre las mismas consultas y los mismos candidatos. Los intervalos se calculan con bootstrap pareado, agrupado por página anotada en ViDoRe. [informe de evaluación](benchmarks/BENCHMARK_REPORT.md#full-corpus-retrieval-paired-comparison)

### Evaluaciones completas

| Conjunto y tamaño de la evaluación | nDCG / Recall | BM25 | Denso | RRF | PoTAS | PoTAS con reordenamiento | Ganancia pareada de nDCG (IC del 95%, puntos porcentuales) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| BEIR SciFact · 5,183 documentos / 300 consultas | nDCG@10 / Recall@10 | 67.28% / 78.97% | 75.08% / 87.47% | 73.58% / 88.19% | 76.27% / 89.30% | 78.41% / 89.97% | +2.14 [+0.39, +3.97] |
| BEIR NFCorpus · 3,633 documentos / 323 consultas | nDCG@10 / Recall@10 | 31.05% / 15.08% | 37.36% / 18.61% | 37.88% / 18.64% | 38.38% / 18.96% | 39.94% / 18.79% | +1.56 [+0.66, +2.49] |
| ViDoRe TAT-DQA · 277 páginas / 1,663 consultas (sin OCR) | nDCG@5 / Recall@5 | — | — | — | 55.51% / 68.13% | 72.55% / 79.49% | +17.04 [+14.99, +19.15] |

### Ablaciones en subconjuntos

| Benchmark | Protocolo | Métrica clave | Resultado medido |
| :--- | :--- | :--- | ---: |
| BEIR SciFact | Conjunto de negativos difíciles de BM25, 142 documentos / 30 consultas, PoTAS + reordenamiento | NDCG@10 / Recall@10 | 89.71% / 99.33% |
| BEIR NFCorpus | Conjunto de negativos difíciles de BM25, 233 documentos / 30 consultas, PoTAS + reordenamiento | NDCG@10 / Recall@10 | 47.19% / 11.16% |
| ViDoRe TAT-DQA | 50 páginas / 50 consultas, sin OCR, Fast, sin reordenamiento | NDCG@5 / Recall@5 | 78.43% / 88.00% |
| ViDoRe TAT-DQA | 50 páginas / 50 consultas, sin OCR, Visual Accurate + reordenamiento | NDCG@5 / Recall@5 | 89.52% / 92.00% |

En una revisión simulada de un documento Markdown que reúne 40 resúmenes de artículos de SciFact, 56 de 60 fragmentos evitaron volver a generar embeddings (93.33%, incluidos 3 fragmentos desplazados). La revisión tardó 695.2 ms y la ingesta inicial 5,234.1 ms (relación de 7.53×). La indexación se ejecutó sin un modelo generativo. Los servicios alojados de embeddings pueden generar costes.

---

## Características principales

- **Diff incremental exacto**: salto rápido de páginas PDF Stage-0 combinado con hash exacto BLAKE3, hash perceptual visual y alineación de anclas entre versiones (`reused`, `shifted`, `inserted`, `expired`).
- **Aislamiento bitemporal en tres particiones**: separación estricta entre `chunks_active` (activo), `chunks_staged` (fechas de vigencia futuras programadas) y `chunks_history` (versiones archivadas), soportando los modos `latest`, `point_in_time` y `timeline_diff`.
- **Multimodal nativo y multiproveedor**: soporte de primera clase para **Alibaba Cloud Bailian (DashScope)**, **Local vLLM** y **APIs compatibles con OpenAI** (con selector multimodelo de chat y almacenamiento cifrado de claves API).
- **Banco de trabajo DeltaRAG Studio**:
  - **Chat IA**: chat agéntico en streaming con trazas de herramientas, bloques de razonamiento plegables, selector multimodelo, renderizado de medios Markdown en línea y citas clicables en el panel lateral.
  - **Explorador de estructura interactivo (`/tree`)**: vistas **Treemap** proporcional anidada y **Sunburst** concéntrica para analizar la composición de colecciones, densidad visual y diffs de 4 estados.
  - **Banco Diff (`/diff/:lineageId`)**: línea temporal interactiva de fragmentos con flujos delta animados, control deslizante y comparación visual lado a lado.
  - **Playground de recuperación (`/playground`)**: recuperación multicanal en vivo y desglose apilado de puntuación entre Vector de Texto, Multimodal Visual y BM25.
- **RBAC multiinquilino y gestión de perfil**: aislamiento lógico de colecciones y conversaciones por espacio de trabajo, roles por espacio (`admin` / `member` / `viewer` / `pending`), rutas de configuración protegidas por rol, gestión directa de miembros y perfil personal (`/settings/profile`).
- **Ecosistema MCP**: servidor MCP integrado con 10 herramientas (`list_collections`, `list_files`, `search_latest`, `routed_search`, `time_travel_search`, `compare_versions`, `browse_doc_tree`, `upsert_document`, `delete_document`, `web_fetch`) con configuración en un clic para **Grok Build**, **Claude Desktop**, **Claude Code**, **VS Code**, **Windsurf** y **Codex CLI**, además de agregación de servidores MCP externos y Skills personalizados.

---

## Inicio rápido

### Arrancar en esta máquina

```sh
pip install deltarag
deltarag
```

Escucha en `http://127.0.0.1:8000` y guarda SQLite en `~/.deltarag`. Si el directorio de trabajo ya tiene `deltarag.yaml`, o si ya definiste variables `DELTARAG_*`, se conservan ese almacenamiento y ese puerto. Studio se sirve cuando el paquete incluye la interfaz construida, o cuando existe `frontend/dist`. La misma wheel está en la [versión de GitHub v0.3.8](https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v0.3.8).

### Línea de comandos

`deltarag` es el comando del paquete y usa la misma versión que el servicio. Todos los comandos aceptan `--json` y `--quiet`.

```sh
deltarag kb create notes
deltarag sync ./docs --kb notes
deltarag search "lease timeout" --kb notes
deltarag doc history docs/lease.md --kb notes
deltarag version
deltarag mcp --print-config
```

`sync` deja los archivos en su sitio y usa la ruta relativa como identificador. Si los bytes coinciden con el resumen de origen guardado, no se crea una versión nueva. `sync --pull` escribe los archivos de texto de vuelta y no sobrescribe un archivo local que también cambió. Si ambos lados cambiaron, el comando sale con el código 3 y no sube nada. `--prune` exige `--yes`.

Inicio de sesión en la nube oficial, o una invocación contra un servidor propio:

```sh
deltarag login
deltarag --host https://rag.example.com login
deltarag context create team --host https://rag.example.com
deltarag context use team
deltarag kb list
deltarag logout
```

`login` sin `--host` usa `https://app.deltarag.org`. `--host` debe ser HTTPS, salvo `127.0.0.1`, `localhost` y `::1`. El navegador solo se abre en un terminal interactivo. Si no, pasa `--api-key` o define `DELTARAG_API_KEY`. La clave va al llavero del sistema o, si no está disponible, a un archivo con modo `0600` en `~/.deltarag/credentials/`. No se escribe en `contexts.json`. El inicio de sesión no cambia el contexto actual.

`deltarag serve --port 8080` es el mismo Studio local que un `deltarag` sin argumentos, en el puerto elegido. `--host` fija la dirección de escucha. `deltarag mcp` habla con la biblioteca local aunque haya una sesión remota. `deltarag eval CORPUS QUESTIONS` escribe `./deltarag-eval.json`. Las escrituras remotas exigen el mismo major.minor. `--allow-version-skew` omite esa comprobación.

| Código de salida | Significado |
| ---: | :--- |
| 0 | Éxito |
| 1 | Argumento no válido |
| 2 | No encontrado |
| 3 | Conflicto |
| 4 | No autenticado |
| 5 | Prohibido |
| 6 | Servidor no disponible |
| 7 | Resultado parcial |
| 8 | Versión de servidor incompatible |

### Arranque en modo ligero

Un solo contenedor Docker ofrece Studio y la API. SQLite y los archivos adjuntos se guardan en `./data/lite` por defecto.

En Linux, instala Docker Engine y el complemento de Docker Compose, y ejecuta el comando desde la raíz del repositorio. [Guía de instalación de Docker](https://docs.docker.com/compose/install/)

**Inicio sin clonar (Docker)**

```sh
docker run -d --name deltarag -p 18080:8080 -v deltarag_data:/app/data ghcr.io/deltarag-studio/deltarag:latest
```

**Asistente interactivo / Compose (Linux, macOS, WSL)**

```sh
sh scripts/deploy.sh --wizard
```

**Windows PowerShell**

```powershell
.\scripts\deploy.ps1 -Full -Components postgres
```

Abre `http://127.0.0.1:18080` y usa `.bootstrap-token` del directorio de datos para crear la primera cuenta administradora. Los puertos de host de Docker usan un rango sin conflictos `+10000` (Studio `18080`, ParadeDB `15432`, Qdrant `16333`/`16334`, Redis `16379`, RustFS `19000`/`19001`, vLLM `18001`–`18003`, Ollama `21434`, con servicios internos en `127.0.0.1`). Hay dos ejemplos multiversión disponibles sin conexión. Los cuatro paquetes BEIR/HotpotQA se descargan al importarlos por primera vez desde la etiqueta correspondiente de GitHub y se guardan en caché.

### Actualizar, respaldar o activar auto-actualización

`scripts/deploy.sh` y `scripts/deploy.ps1` cubren **Lite (`--lite`), Full (`--full`), Demo (`--demo`), Demo sobre Full (`--demo-full`) y Lite-to-Full**, con `--full --components postgres`, `--ollama`, `--proxy caddy|nginx --domain`, `--backup`, `--restore` y `--uninstall` (conservando datos por defecto):

```bash
sh scripts/deploy.sh --upgrade --version latest
sh scripts/deploy.sh --full --components postgres
sh scripts/deploy.sh --full --domain rag.example.com --proxy caddy
sh scripts/deploy.sh --lite --ollama
sh scripts/deploy.sh --lite --backup

# Auto-actualización cada 60 min (respaldo previo, rollback automático y corte tras 3 fallos)
sh scripts/deploy.sh --auto-update
# Opcional: obtener origin/main y fusionarlo en esta copia, en el mismo calendario
sh scripts/deploy.sh --auto-update --auto-sync
sh scripts/deploy.sh --auto-sync
sh scripts/deploy.sh --auto-update-status
sh scripts/deploy.sh --auto-update-disable
```

Sin `--version` (o con `--latest`) se descarga `latest`. La auto-actualización se adapta automáticamente a macOS (`launchd`), Linux (`systemd --user` / `crontab`) y Windows PowerShell (`.\scripts\deploy.ps1 -AutoUpdate`). Usa `--plan` para previsualizar. `--auto-sync` obtiene `origin/main` y lo fusiona en esta copia. Un árbol con cambios, un HEAD detached o un conflicto de fusión se deja igual. `data/lite`, `data/dev`, `data/demo`, `data/demo-production` y `data/demo-full` están fuera de Git, así que las bases, copias y claves de un despliegue en marcha no cuentan como cambios sin confirmar.

En modo Full, añade `docling` a los componentes para arrancar el sidecar oficial de Docling Serve, solo en la red de Compose. La imagen de la aplicación sigue siendo la estándar. [Comandos](README.md#upgrade-auto-update-or-extend-a-deployment).

### Modo Demo en Línea (costo API cero, sandbox en 1 clic)

Con `DELTARAG_DEMO_MODE=true`, la página de acceso muestra **Demo** como pestaña inicial junto a las opciones para iniciar sesión y registrarse. Un clic abre el entorno de solo lectura con almacenamiento independiente, modelos simulados y datos de ejemplo. Las cuentas normales mantienen los datos, los modelos y la política de registro del despliegue.

```sh
./scripts/deploy.sh --demo

# Entrada demo junto a un despliegue Full (PostgreSQL/Qdrant/RustFS/Redis + sandbox SQLite)
./scripts/deploy.sh --demo-full

./scripts/deploy.sh --demo --proxy caddy --domain demo.example.com
./scripts/deploy.sh --demo --proxy nginx
```

`--demo` es el sandbox Lite en un solo contenedor. `--demo-full` mantiene los servicios empresariales para las cuentas reales y añade el mismo sandbox al lado: la opción cuando producción ya necesita PostgreSQL/ParadeDB, Qdrant, RustFS y Redis. `deploy.ps1 -Demo` cubre solo el sandbox Lite.

Usa `./scripts/demo_reset.sh --snapshot` y `--reset` para reinicios periódicos mediante instantáneas. [Guía del modo demo](docs/ONLINE_DEMO_MODE.md)


Las versiones recientes (v0.2.5–v0.2.8) incorporan ajustes de tres ámbitos, modo demo en línea, estimación de costos multidivisa (`/usage`), visualizador SSE (`/benchmark`), búsqueda enrutada `routed_search`, cola asíncrona `ingest_jobs`, PostgreSQL RLS opcional (19 tablas), Jina AI y Bailian China/Internacional, Studio en 6 idiomas con esqueletos de carga y visualización de base de datos, RBAC con bloqueo optimista CAS, migraciones versionadas y opciones en **Configuración → Lab**. Evaluaciones dinámicas: [Exp 3](docs/MULTIMODAL_E2E_FORMAL_2026-12-06.md), [Exp 5](docs/EXP5_TREE_VS_PAGEINDEX_2026-12-07.md), [Exp 6](docs/EXP6_ABLATION_AND_CHURN_2026-12-06.md). [Documentación de despliegue y API](docs/USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)

### 1. Desarrollo local (sin Docker)

Usa SQLite (BM25 + escaneo vectorial en proceso) + CAS local + embedder mock de forma predeterminada para explorar de inmediato sin servicios externos; luego cambia a Bailian / vLLM / OpenAI directamente en **Configuración → Modelos**.

Con `uv`, Node.js, `pnpm` y `curl`, inicia ambos servidores de desarrollo desde la raíz del proyecto en macOS, Linux o WSL.

```bash
./scripts/dev.sh
```

Abre `http://127.0.0.1:5173/login`, crea la cuenta inicial de administrador e importa los seis conjuntos públicos desde **Conjuntos de datos de ejemplo**: BEIR SciFact, NFCorpus, FiQA-2018, HotpotQA, ViDoRe TAT-DQA y NIST FIPS 203. Prepáralos con `uv run python benchmarks/prepare_studio_samples.py`.

### 2. Stack de producción (Docker Compose)

El servicio `app` construye Studio y lo sirve en el mismo origen que FastAPI. La pila predeterminada es ParadeDB. El perfil `enterprise` añade Qdrant, Redis y RustFS. No arranques otro `deltarag-api` mientras Compose ya sirve la API.

El bloqueo de escritura del mismo documento es un arrendamiento en la base de datos. PostgreSQL puede ejecutar varios workers de API. Los push de Git de una colección siguen siendo locales al proceso y deben llegar a un solo worker. SQLite Lite sigue siendo un escritor por archivo de base de datos. La importación de GitHub está disponible de forma general. Google Drive, SharePoint, OneDrive, Notion, Feishu/Lark y Confluence Cloud son Beta: respuestas de hasta 8 MB, sondeo cada 5 minutos y, si se borra el origen, se conserva la copia importada y su historial. WeChat iLink es Preview. Los ajustes del analizador pueden usar Docling, PyMuPDF, un contenedor MinerU o la nube oficial de MinerU en `https://mineru.net/api/v4`. La clave de API de la nube se guarda en Ajustes y no se vuelve a mostrar.

```bash
export DELTARAG_BOOTSTRAP_TOKEN='replace-with-your-private-token'
docker compose up -d --build --wait
```

Abre `http://127.0.0.1:18080`. Introduce el token al crear el primer administrador.

Para una versión publicada, extrae `deltarag-compose-vX.Y.Z.tar.gz` y ejecuta:

```bash
DELTARAG_BOOTSTRAP_TOKEN='<your-first-admin-token>' docker compose -f docker-compose.yml -f compose.ghcr.yml up -d --wait --pull always
```

Puesta en marcha interactiva:

```bash
uv run deltarag-setup
uv run deltarag-setup --yes --profile enterprise --start
```

### 3. Servidor MCP

```bash
# Transporte Stdio (Grok Build, Claude Desktop, Windsurf, Cline)
uv run deltarag-mcp

# Transporte Streamable HTTP
uv run deltarag-mcp --transport streamable-http --port 8001
```

---

## Configuración

DeltaRAG carga `deltarag.yaml` (si existe) y admite anulaciones cifradas gestionadas desde la interfaz en `system_settings`. Variables de entorno clave:

| Variable | Descripción |
| :--- | :--- |
| `DASHSCOPE_API_KEY` | Clave API de Alibaba Cloud Bailian (DashScope) para `qwen3-vl-*` y modelos de chat |
| `DELTARAG_ADMIN_TOKEN` | Token Bearer de administrador estático opcional para acceso headless a la API de configuración |
| `DELTARAG_MASTER_KEY` | Clave maestra Fernet opcional para cifrar secretos de proveedores almacenados |
| `TAVILY_API_KEY` / `EXA_API_KEY` / `DEEPSEEK_API_KEY` | Claves opcionales de búsqueda web para el Chat IA, incluida DeepSeek Search |

Consulta [deltarag.example.yaml](deltarag.example.yaml) para el esquema completo.

### Instantáneas de la configuración de la plataforma

Los administradores de plataforma con sesión iniciada pueden exportar la configuración actual como JSON desde **Configuración → Acerca de**. La instantánea omite las credenciales y los datos de los espacios de trabajo. Antes de confirmar la importación se muestran los valores anteriores y nuevos. Se pueden importar los ajustes de Lab, búsqueda y análisis de documentos, junto con algunos parámetros de modelos ya configurados. La vista previa enumera los recursos y los ajustes de despliegue e identidad que requieren configuración manual. Se conservan las credenciales del destino.

---

## Estructura del proyecto

```text
DeltaRAG/
├── src/deltarag/
│   ├── auth.py               # RBAC multiinquilino, sesiones, perfil y propiedad de espacios
│   ├── config.py             # Modelos de configuración Pydantic y cargador YAML
│   ├── models.py             # Esquemas de API y dominio
│   ├── engine/               # Delta diff, recuperación, semántica TOC, motor de chat, datos de ejemplo
│   ├── interfaces/           # API REST/SSE FastAPI y servidor FastMCP
│   ├── parsers/              # Stage-0 page skip, Docling, PyMuPDF y MinerU remoto
│   ├── cli/                  # comando deltarag: biblioteca local, cliente remoto, sync y eval
│   ├── providers/            # Proveedores DashScope, vLLM, compatibles con OpenAI y mock
│   └── storage/              # Adaptadores SQLite, PostgreSQL/pgvector, CAS, Qdrant/Redis/S3
├── frontend/                 # Interfaz Studio React 19 + Vite + TypeScript + Tailwind CSS v4
├── benchmarks/               # Suites oficiales de evaluación BEIR, ViDoRe y Stage-0
├── tests/                    # Suite automatizada pytest (core, algoritmos, RBAC, chat, MCP)
├── docs/                     # Notas de arquitectura, definición del problema y hojas de ruta
├── CHANGELOG.md              # Historial de versiones (Keep a Changelog + SemVer)
└── docker-compose.yml        # Stack de infraestructura para producción
```

---

## Pruebas y calidad

```bash
# Pruebas unitarias e de integración del backend
uv run pytest -q tests/

# Linter del backend
uv run ruff check src/ tests/

# Comprobación de tipos y compilación de producción del frontend
pnpm --dir frontend typecheck && pnpm --dir frontend build
```

---

## Hoja de ruta

DeltaRAG está en una fase de consolidación. Las líneas de investigación siguientes siguen siendo afirmaciones verificables. La superficie de producto ya no está congelada por completo: el paquete oficial de Python descrito en [docs/design/deltarag-python-package.md](docs/design/deltarag-python-package.md) se entregó en **v0.3.6**. El resto de cambios de producto se limita a correcciones de defectos y a lo que necesite un experimento.

| Línea | Próximo hito | Por qué importa |
| :--- | :--- | :--- |
| **Frontera de coste** | Mapear la relación de coste incremental/reconstrucción sobre fracción de cambio × deriva de maquetación, y señalar dónde pierde lo incremental | Exp 7A ya muestra una pérdida de 1,6× en un manual con gran reflujo; el hallazgo es la frontera, no la media |
| **Identidad vs ubicación** | Reportar juntos la tasa de reutilización y la deriva de citas en una partición reservada | El 96,44 % de deriva es la tesis y necesita un número que nunca se usó para ajustar |
| **LivingDocBench** | Ejecutar el benchmark sin DeltaRAG instalado, contra al menos dos sistemas externos | Un benchmark contra el que la implementación de referencia no puede ajustarse |
| **Baselines** | Elevar la reconstrucción completa ingenua y un pipeline incremental hash/CDC a comparadores de primer nivel | Comparar solo con stacks de grafo costosos exagera la contribución |
| **Paquete Python** | Hecho en v0.3.6: `pip install deltarag`, un motor para uso local y remoto, con CLI, sincronización de directorios, inicio de sesión en el navegador, MCP, Studio local y `deltarag eval`. Hecho en v0.3.7: `deltarag login --device`, y `sync --pull` de un archivo original guardado, incluidos los binarios. Hecho en v0.3.8: un push de Git importa cada archivo admitido y rechaza más de 5000 archivos, un fallo de ingesta llega al cliente, un texto idéntico o un cambio solo de finales de línea no crea una versión, un commit sin confirmar sale con el código 7, un enlace que sale del directorio se rechaza, `deltarag eval` rechaza el directorio de DeltaRAG, `deltarag doctor` informa la configuración, la copia de seguridad y el archivo de credenciales, y las notas de la versión registran el tamaño de los paquetes. Sigue abierto: llavero y rutas de Windows. Diseño: [deltarag-python-package.md](docs/design/deltarag-python-package.md) | Un portátil y una instancia alojada comparten el mismo motor de conocimiento versionado. Git sigue siendo opcional |
| **Producto** | El paquete anterior se entregó en v0.3.6. Los demás cambios de superficie siguen siendo correcciones de defectos y el sandbox de demostración | Las funciones ajenas a las afirmaciones de investigación anteriores siguen fuera |

Hasta que alguna línea de investigación produzca un resultado verificable, queda fuera de alcance: nuevos conectores, autenticación más allá del flujo CLI del diseño del paquete, destinos de despliegue adicionales y cualquier función de recuperación que no corresponda a una línea anterior. El paquete Python se entregó en v0.3.6. El inicio de sesión con código de dispositivo y la descarga de los bytes originales se entregaron en v0.3.7. Las comprobaciones de Git, sincronización y doctor de la v0.3.8 están en la fila del paquete Python. Las credenciales y rutas de Windows siguen pendientes. Las cuatro líneas de investigación siguen abiertas.

Todos los resultados, incluidos los negativos, están indexados en [docs/ALPHA_AUDIT_AND_ROADMAP.md](docs/ALPHA_AUDIT_AND_ROADMAP.md), con el protocolo, los archivos de evidencia y los límites de cada cifra.

---

## Registro de cambios y licencia

- El historial de lanzamientos se mantiene en [CHANGELOG.md](CHANGELOG.md) siguiendo [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) y [Semantic Versioning](https://semver.org/).
- Distribuido bajo la licencia [Apache License 2.0](pyproject.toml).
