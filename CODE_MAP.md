# Planning RAG Code Map

本文件是后续查找、修改和继续开发的代码索引。它按“我要改什么”来组织，而不是按目录机械罗列。

最近完整验收提交：`fix: tighten hybrid retrieval ranking`

## 先看这里

| 目标 | 主要文件 | 配套测试 |
| --- | --- | --- |
| 改上传、项目列表、项目详情、重命名 | `backend/app/api/projects.py`, `backend/app/repositories.py`, `frontend/src/views/ProjectsView.vue`, `frontend/src/stores/projects.ts` | `backend/tests/test_projects_api.py`, `frontend/src/views/ProjectsView.test.ts`, `frontend/src/stores/projects.test.ts` |
| 改 SQLite 表结构或关系 | `backend/app/models.py`, `backend/app/db.py`, `backend/app/schemas.py` | `backend/tests/test_models.py`, `backend/tests/test_db_init.py` |
| 改本地文件保存规则 | `backend/app/services/storage.py` | `backend/tests/test_storage.py` |
| 改 TXT/PDF 解析 | `backend/app/services/parsing.py` | `backend/tests/test_chunking.py`, `backend/tests/test_ingestion.py` |
| 改 chunk、表格、图签、父子块 | `backend/app/services/chunking.py` | `backend/tests/test_chunking.py` |
| 改 ingestion 状态流和后台索引 | `backend/app/services/ingestion.py`, `backend/app/api/projects.py` | `backend/tests/test_ingestion.py`, `backend/tests/test_projects_api.py` |
| 改 embedding 或模型 HTTP 调用 | `backend/app/services/embeddings.py`, `backend/app/services/chat.py` | `backend/tests/test_vector_store.py`, `backend/tests/test_chat_api.py` |
| 改 Qdrant collection、payload、search | `backend/app/services/vector_store.py` | `backend/tests/test_vector_store.py`, `backend/tests/test_retrieval.py` |
| 改检索聚合、去重、rerank、source 回填 | `backend/app/services/retrieval.py` | `backend/tests/test_retrieval.py`, `backend/tests/test_chat_api.py` |
| 改 chat API、prompt、session、sources | `backend/app/api/chat.py`, `backend/app/services/chat.py`, `frontend/src/components/ChatPanel.vue` | `backend/tests/test_chat_api.py`, `frontend/src/components/ChatPanel.test.ts` |
| 改切分预览 UI | `frontend/src/components/ChunkPreview.vue`, `frontend/src/views/ProjectDetailView.vue` | `frontend/src/components/ChunkPreview.test.ts`, `frontend/src/views/ProjectDetailView.test.ts` |
| 改检索调试 UI | `frontend/src/components/RetrievalDebug.vue`, `frontend/src/api/client.ts` | `frontend/src/components/RetrievalDebug.test.ts`, `frontend/src/api/client.test.ts` |
| 改前端 dev API 代理 | `frontend/vite.config.ts` | `frontend/tests/devServerProxy.test.ts` |
| 改本地运行文档 | `README.md`, `config.example.yaml`, `.env.example` | 手动验收 |

## End-To-End Flow

```text
Vue upload
-> POST /api/projects/upload
-> create Project + ProjectFile rows
-> save originals under data/projects/<project_id>/originals/
-> BackgroundTasks: ingest_project(project_id, file_ids)
-> parse_txt / parse_pdf
-> chunk_pages
-> insert KnowledgeObject rows in SQLite
-> EmbeddingClient.embed_texts()
-> QdrantVectorStore.ensure_collection()
-> QdrantVectorStore.upsert_objects()
-> file.status = indexed
-> frontend polling/detail refresh
-> preview / retrieve / chat
```

Chat flow:

```text
ChatPanel
-> POST /api/projects/{project_id}/chat
-> ChatService.answer()
-> RetrievalService.retrieve()
-> EmbeddingClient query embedding
-> Qdrant project_id-filtered search
-> group by parent_id / target_object_id
-> rank groups
-> backfill parent/table/figure objects from SQLite
-> OpenAICompatibleChatClient
-> save ChatMessage rows
-> return answer + sources
```

## Backend Map

### App Entry And Configuration

- `backend/app/main.py`
  - `create_app()` creates FastAPI app, initializes DB schema, registers routers.
  - Health endpoint: `GET /api/health`.
  - Important: `init_database()` is called at app startup so local runtime DB has tables before first upload.

- `backend/app/config.py`
  - `load_settings()` loads repo-root `config.yaml` by default, plus repo-root `.env`.
  - Settings classes: `LlmSettings`, `QdrantSettings`, `RagSettings`, `PdfSettings`, `AppSettings`.
  - API keys come from process env first, then `.env`.

- `backend/app/db.py`
  - SQLite engine: `sqlite:///./data/app.db`.
  - `SessionLocal` is used by APIs and ingestion.
  - `enable_sqlite_foreign_keys()` turns on SQLite FK enforcement.
  - `init_database()` imports models and creates tables.

### Data Model

- `backend/app/models.py`
  - `Project`: upload package/project root.
  - `ProjectFile`: one uploaded PDF/TXT, status lives here.
  - `KnowledgeObject`: all chunks and parsed objects.
    - `object_type`: `parent_chunk`, `paragraph_chunk`, `table_object`, `table_vector`, `figure_object`, `figure_caption`.
    - `display_text`: user-facing text shown in preview/chat sources.
    - `embedding_text`: text sent to embedding provider.
    - `heading_path`, `page_start`, `page_end`, `object_metadata`: citation/preview metadata.
    - `parent_id`: paragraph -> parent chunk.
    - `target_object_id`: vector/caption -> table or figure object.
  - `ChatSession`, `ChatMessage`: chat history and persisted sources.

- `backend/app/schemas.py`
  - Pydantic API response/request shapes.
  - Frontend TypeScript interfaces mirror these names in `frontend/src/api/client.ts`.

- `backend/app/repositories.py`
  - Thin DB helper layer used by APIs/tests.
  - Use this when adding common DB queries or filters.

### API Routers

- `backend/app/api/projects.py`
  - `POST /api/projects/upload`: creates project, saves files, starts ingestion.
  - `GET /api/projects`: list project summaries.
  - `GET /api/projects/{project_id}`: project detail and files.
  - `PATCH /api/projects/{project_id}`: rename.
  - `DELETE /api/projects/{project_id}`: best-effort cleans Qdrant vectors from current and legacy collections, then deletes SQLite rows and local project files. Qdrant cleanup failures must not leave the project stuck in the UI; local file cleanup failures keep the SQLite row so the user can retry.
  - `GET /api/projects/{project_id}/objects`: preview object list with filters.

- `backend/app/api/objects.py`
  - `GET /api/objects/{object_id}`: full object detail, linked parent/target summary.

- `backend/app/api/chat.py`
  - `POST /api/projects/{project_id}/chat`: answer with persisted session and sources.
  - `POST /api/projects/{project_id}/debug/retrieve`: retrieval trace for debugging.

### Services

- `backend/app/services/storage.py`
  - Owns `data/projects/<project_id>/...` paths.
  - Sanitizes Windows-unsafe filenames and path traversal IDs.
  - Has explicit single-file delete helper `unlink_file()`.
  - Do not add recursive delete here; AGENTS.md forbids batch deletion.

- `backend/app/services/parsing.py`
  - `parse_txt()` splits paragraphs into text elements.
  - `parse_pdf()` uses PyMuPDF for text blocks and images.
  - `_extract_pdf_tables()` uses pdfplumber for tables and writes table Markdown/JSON exports.
  - Image export metadata includes `image_path`, `image_exported`, `image_placeholder`.

- `backend/app/services/chunking.py`
  - `chunk_pages()` converts parsed elements into `KnowledgeObject`-like dicts.
  - Heading detection:
    - Chinese heading patterns.
    - Numbered headings like `1.1 Project Background`.
    - Inline heading block support: first line heading, following lines body.
  - Figure captions:
    - Chinese `图 1-1 ...`.
    - English `Figure 1-1 ...`.
  - Table behavior:
    - One `table_object` for full table display.
    - Multiple `table_vector` entries for title/schema/summary/context.
    - Table export metadata: `table_markdown_path`, `table_json_path`.
  - Figure behavior:
    - `figure_object` holds image path, bbox, page.
    - `figure_caption` embeds caption text and links to nearest figure by bbox/page.

- `backend/app/services/ingestion.py`
  - `ingest_project()` is the full parse -> chunk -> persist -> embed -> upsert path.
  - Status sequence is roughly `pending -> parsing -> indexing -> indexed`; failures set `failed` and `error_message`.
  - Embedding requests are batched with `EMBEDDING_BATCH_SIZE` before one consolidated Qdrant upsert, which avoids provider batch-size failures on larger PDFs.
  - `_embed_and_upsert()` calls `vector_store.ensure_collection(len(vector))` before first upsert.
  - `_validated_stored_path()` prevents reading files outside storage base.

- `backend/app/services/embeddings.py`
  - `EmbeddingClient` calls OpenAI-compatible `/embeddings`.
  - Also auto-detects DashScope native embedding endpoints under `dashscope.aliyuncs.com/api/v1/services/embeddings` and sends `input.texts` plus `parameters.dimension`.
  - Uses `httpx.AsyncClient(trust_env=False)` so local model endpoints do not get hijacked by environment proxies.
  - Sets an explicit request timeout and wraps HTTP failures with the provider response body, so quota/rate-limit errors are visible in `ProjectFile.error_message`.
  - Validates provider count, list shape, numeric finite values, and configured dimension.
  - `FakeEmbeddingClient` is deterministic test helper.

- `backend/app/services/vector_store.py`
  - `QdrantVectorStore.ensure_collection()` creates missing collection and validates dimension/distance.
  - Constructor uses `QdrantClient(..., trust_env=False)` for local Qdrant.
  - `upsert_objects()` builds deterministic UUID point IDs and required payload.
  - `search()` supports both older `client.search()` and newer `client.query_points()`.
  - `delete_project()` deletes by `project_id` from the active collection and configured cleanup collections, used for old collection migrations such as `planning_rag_objects -> planning_rag_objects_1024`.
  - Payload fields include `project_id`, `file_id`, `object_id`, `target_object_id`, `parent_id`, `object_type`, `page_start`, `page_end`, `heading_path`, `vector_type`.

- `backend/app/services/retrieval.py`
  - `RetrievalService.retrieve()` embeds query, searches Qdrant, adds tightly-scored SQLite keyword candidates, normalizes hits, groups, ranks, and backfills contexts/sources.
  - Grouping rules:
    - `table_vector` / `figure_caption` with `target_object_id` group to target.
    - paragraph hits with `parent_id` group to parent.
    - otherwise group to self.
  - Hybrid retrieval rules:
    - Qdrant vector hits are still the primary recall path.
    - Keyword recall is only a supplemental path for precise terms; it filters weak terms such as generic “规划/编制/问题” language and caps keyword-only candidates.
    - Table/figure objects participate in keyword recall only when the question has table/figure intent.
    - Keyword-only groups need a higher score threshold than vector-backed groups.
  - When multiple paragraph child hits belong to the same parent, final contexts are emitted in source order (`page_start`, `page_end`, `object_id`) rather than similarity-score order. This protects answer structure for sections such as `六、存在问题及建议 -> 第一/第二/第三/第四`.
  - Neighbor expansion can add same-heading nearby table/text evidence for mixed table+paragraph questions, but only after the main group has enough confidence.
  - Dataclasses: `RawHit`, `GroupedResult`, `ContextItem`, `Source`, `RetrievalResult`.
  - There is also a module-level `retrieve(...)` compatibility wrapper near the bottom.

- `backend/app/services/chat.py`
  - `OpenAICompatibleChatClient` calls `/chat/completions` with `trust_env=False`.
  - `ChatService.answer()` stores user and assistant messages and returns `ChatResponse`.
  - Chat context labels include `原文顺序 N`; prompt rules require preserving chapter headings and original section order instead of inventing a new similarity-ranked outline.
  - `NO_EVIDENCE_ANSWER` is used when retrieval returns no contexts.
  - `source_to_response_dict()` shapes backend source dataclasses into API source objects.

## Frontend Map

### Entry, Router, API

- `frontend/src/main.ts`
  - Creates Vue app with `RouterView`, Pinia, router, and global CSS.

- `frontend/src/router.ts`
  - `/`: `ProjectsView`.
  - `/projects/:projectId`: `ProjectDetailView`.

- `frontend/src/api/client.ts`
  - Single API wrapper layer.
  - `API_BASE = "/api"`; Vite dev proxy sends this to backend `127.0.0.1:8000`.
  - Exports interfaces matching backend schemas.
  - Functions:
    - `uploadProject`
    - `listProjects`
    - `getProject`
    - `renameProject`
    - `listObjects`
    - `getObject`
    - `debugRetrieve`
    - `sendChatMessage`
  - Error formatting handles FastAPI `detail` payloads.

- `frontend/vite.config.ts`
  - Vue plugin.
  - Dev proxy for `/api`.
  - Vitest includes both `src/**/*.test.ts` and `tests/**/*.test.ts`.

### State And Views

- `frontend/src/stores/projects.ts`
  - Pinia store for project list/upload.
  - Polls projects whose status is currently in `POLLABLE_STATUSES`.

- `frontend/src/views/ProjectsView.vue`
  - First screen.
  - File selection, upload button, project queue table.
  - Navigates to detail page after upload or row selection.

- `frontend/src/views/ProjectDetailView.vue`
  - Owns project detail shell and tabs.
  - Tabs: file status, chunk preview, chat, retrieval debug.
  - Keeps `ChatPanel` mounted with `v-show` so chat session/transcript survives source navigation.
  - Source click calls `openPreviewObject()` and switches to preview with selected object.

### Components

- `frontend/src/components/ChunkPreview.vue`
  - Lists objects with filters: object type, file, page.
  - Fetches object detail on selection.
  - Shows display text, embedding text, metadata, linked parent/target.
  - Watches `selectedObjectId` prop for source navigation from chat.

- `frontend/src/components/ChatPanel.vue`
  - Current-project chat UI.
  - Tracks local transcript and `sessionId`.
  - Sends `sendChatMessage(projectId, message, sessionId)`.
  - Renders source cards; clicking a source emits `open-source`.

- `frontend/src/components/RetrievalDebug.vue`
  - Sends debug question.
  - Shows sources, final contexts, raw hits, and grouped results JSON.

- `frontend/src/styles.css`
  - Global management-console styling.

## Test Index

Backend:

| Test file | Covers |
| --- | --- |
| `backend/tests/test_config.py` | config path, `.env`, env override |
| `backend/tests/test_db_init.py` | app startup DB table creation |
| `backend/tests/test_models.py` | model relationships, cascade behavior, repository helpers |
| `backend/tests/test_storage.py` | storage paths, safe filenames, explicit file delete |
| `backend/tests/test_projects_api.py` | upload, project CRUD, rollback on storage failure |
| `backend/tests/test_chunking.py` | headings, inline heading blocks, parent/paragraph chunks, tables, figures, PDF dependency error |
| `backend/tests/test_ingestion.py` | status flow, rollback on vector failure, parser injection, ensure Qdrant collection |
| `backend/tests/test_vector_store.py` | embedding client validation, Qdrant collection/search/upsert/payload/proxy behavior |
| `backend/tests/test_retrieval.py` | grouping, scoring, keyword supplemental recall, source/context backfill, dedup, neighbor expansion, cross-project protection |
| `backend/tests/test_preview_api.py` | object list filters and object detail links |
| `backend/tests/test_chat_api.py` | chat/session persistence, no-evidence answer, debug retrieve schema, chat proxy behavior |

Frontend:

| Test file | Covers |
| --- | --- |
| `frontend/src/api/client.test.ts` | API paths, request bodies, FastAPI error formatting |
| `frontend/src/stores/projects.test.ts` | project store load/upload/poll behavior |
| `frontend/src/views/ProjectsView.test.ts` | upload UI and project navigation |
| `frontend/src/views/ProjectDetailView.test.ts` | tabs, loading behavior, chat source navigation |
| `frontend/src/components/ChunkPreview.test.ts` | object filters, details, stale response guards |
| `frontend/src/components/ChatPanel.test.ts` | chat send, session reuse, source emit |
| `frontend/src/components/RetrievalDebug.test.ts` | debug retrieval rendering |
| `frontend/tests/devServerProxy.test.ts` | Vite `/api` proxy config |
| `eval_retrieval/run_eval.py` | external retrieval evaluation via `/debug/retrieve`; writes Excel metrics without changing business code |

## Common Change Recipes

### Add A New API Field

1. Add column or computed value in `backend/app/models.py` or query layer.
2. Add Pydantic field in `backend/app/schemas.py`.
3. Update router response creation in `backend/app/api/...`.
4. Mirror the field in `frontend/src/api/client.ts`.
5. Update the component that displays it.
6. Add/adjust backend API test and frontend component/client test.

### Add A New Object Type

1. Generate it in `backend/app/services/chunking.py`.
2. Persist it through existing ingestion row conversion in `backend/app/services/ingestion.py`.
3. Decide whether it should be embeddable by setting `embedding_text`.
4. Add vector payload handling if metadata needs a new `vector_type`.
5. Add retrieval grouping behavior in `backend/app/services/retrieval.py` if it should backfill to another object.
6. Add preview and retrieval tests.

### Change Retrieval Ranking

1. Start in `backend/app/services/retrieval.py`.
2. Update or add tests in `backend/tests/test_retrieval.py`.
3. Use `POST /api/projects/{id}/debug/retrieve` to inspect raw hits/grouped results/final contexts.
4. If changing keyword recall, check `backend/app/repositories.py` query helpers and keep keyword-only thresholds stricter than vector-backed groups.
5. Run `python eval_retrieval\run_eval.py --project-id <id> --api-base http://127.0.0.1:8000/api --input eval_retrieval\eval_questions.csv --output eval_retrieval\results\retrieval_eval.xlsx` against an indexed project.
6. Check UI in `frontend/src/components/RetrievalDebug.vue` only if response shape changes.

### Change Chat Prompt Or Source Shape

1. Prompt and model call: `backend/app/services/chat.py`.
2. API route stays in `backend/app/api/chat.py`.
3. Response schema: `backend/app/schemas.py`.
4. Frontend source rendering: `frontend/src/components/ChatPanel.vue`.
5. Tests: `backend/tests/test_chat_api.py`, `frontend/src/components/ChatPanel.test.ts`.

### Change Project Delete Cleanup

1. API orchestration: `backend/app/api/projects.py`.
2. Local project directory rules: `backend/app/services/storage.py`.
3. Qdrant active/legacy collection cleanup: `backend/app/services/vector_store.py`.
4. Database cascade behavior: `backend/app/models.py`.
5. Tests: `backend/tests/test_projects_api.py`, `backend/tests/test_vector_store.py`.

### Change Dev Or Local Runtime Behavior

1. Backend runtime: `README.md`, `backend/app/config.py`, `backend/app/main.py`.
2. Frontend runtime: `frontend/vite.config.ts`.
3. Local model/Qdrant connectivity:
   - embedding/chat clients use `trust_env=False`.
   - Qdrant client uses `trust_env=False`.
4. Tests: `backend/tests/test_vector_store.py`, `backend/tests/test_chat_api.py`, `frontend/tests/devServerProxy.test.ts`.

## Local Verification Commands

Backend:

```powershell
cd D:\codex-study\rag-project\backend
python -m pytest -q
```

Frontend:

```powershell
cd D:\codex-study\rag-project\frontend
npm test -- --run
npm run build
```

Services:

```powershell
# Qdrant must be reachable at config.yaml qdrant.url

cd D:\codex-study\rag-project\backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

cd D:\codex-study\rag-project\frontend
npm run dev
```

Useful API probes:

```powershell
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/api/health
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:5173/api/projects
```

Retrieval evaluation:

```powershell
python eval_retrieval\run_eval.py --project-id 13 --api-base http://127.0.0.1:8000/api --input eval_retrieval\eval_questions.csv --output eval_retrieval\results\retrieval_eval.xlsx
```

## Search Shortcuts

```powershell
# Find an endpoint
rg -n "@router|/chat|/objects|/upload" backend/app

# Find object-type handling
rg -n "parent_chunk|paragraph_chunk|table_object|table_vector|figure_object|figure_caption" backend frontend/src

# Find retrieval logic
rg -n "GroupedResult|target_object_id|parent_id|final_score|raw_hits" backend/app backend/tests

# Find frontend API usage
rg -n "sendChatMessage|debugRetrieve|listObjects|uploadProject" frontend/src frontend/tests

# Find tests for a module
rg -n "chunk|retrieval|qdrant|chat|upload" backend/tests frontend/src frontend/tests
```

## Known Runtime Notes

- `config.yaml` and `.env` are local runtime files; `config.example.yaml` and `.env.example` are the committed templates.
- Current workspace has local manual-acceptance artifacts that are intentionally not source code, such as generated PDFs, PNGs, fake model server, and `.playwright-mcp/`.
- The app assumes one global Qdrant collection and filters by `project_id`.
- The collection dimension must match `llm.embedding_dimension`.
- Qdrant collection is created lazily during ingestion before first upsert.
- Vite dev server must load `frontend/vite.config.ts`; stale generated `vite.config.js` can shadow it if present.
- Do not bulk delete files or directories. The project AGENTS.md forbids recursive/batch deletion. Delete only one explicit file path at a time when necessary.
