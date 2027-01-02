# MockMicAI project context

## Product

MockMicAI is a voice agent for data structures and algorithms mock interviews. The candidate explains an approach aloud, gets one focused follow-up or progressively stronger hints, and receives feedback at the end. Keep the initial scope to DSA. Each problem should have a private rubric with a reference solution, accepted alternatives, common mistakes, edge cases, and a hint ladder.

## Repository and workflow

- This repository is the FastAPI backend. A separate Next.js and TypeScript frontend is planned.
- Preserve the learning workflow. When the user asks how something works or asks for steps, give one runnable increment at a time and explain what each layer does. When the user asks for edits, keep them scoped to the requested increment.
- Keep `main.py` as the server entry point. Assemble routers and middleware in `src/application.py`. Use `src/lifespan.py` for startup and shutdown.
- Keep code together by feature under `src/service/`. Routers handle HTTP requests and responses, services implement business rules, and repositories own SQLAlchemy queries and transaction handling.
- Use `uv`, Python 3.14, SQLAlchemy 2.x with `asyncpg`, Alembic, and local Postgres for development. The package lock and `pyproject.toml` define exact versions.
- All backend environment reads go through `src/config.py`. It loads the repository's `.env` with dotenvy and gives process variables precedence. Document public setting names in `.env.example`. Keep credentials and signing secrets in local or deployment configuration.

## Local development

```sh
uv sync --locked
uv run alembic current
uv run alembic upgrade head
uv run uvicorn main:app --reload
uv run python -m unittest
```

Use `uv run alembic revision --autogenerate -m "describe change"` for intentional schema changes, and review the generated revision before upgrading. Migrations need the pgvector extension installed in Postgres. The startup check runs `SELECT 1`. The local database is `mockmicai`, with application tables in the `public` schema. The interactive API docs are at `http://127.0.0.1:8000/docs`.

## Implemented authentication

- `POST /auth/register` creates the user profile and Argon2 password credentials in one transaction. The application uses `username` or `email` for password login. The old `login_id` column was removed through a migration. `users.id` is the internal UUID.
- `POST /auth/login` sets an `access_token` JWT cookie and an opaque `refresh_token` cookie. Both are HttpOnly. The cookies use Secure outside local development. The access JWT carries `sub` (user UUID), `session_id`, `role`, and `exp`. Verify the signature, issuer, audience, and expiry locally.
- `POST /auth/refresh` reads the refresh cookie and requires `X-CSRF-Protection: 1`. Each successful refresh issues a new access JWT and rotates the refresh token. The replacement refresh token keeps the original session deadline.
- `ACCESS_TOKEN_TTL_MINUTES` defaults to 5 and `REFRESH_TOKEN_TTL_DAYS` defaults to 7. Access JWT expiry is capped at the refresh deadline. Postgres stores the current refresh token hash in `auth_sessions` and spent hashes in `used_refresh_tokens`. Reusing a spent token revokes that refresh session.
- HTTP auth middleware verifies the access cookie and sets `request.state.user_id`. `GET /auth/me` returns the verified `user_id` and `role` from `CurrentUser` without an account lookup for new tokens. Older access tokens without session and role claims use the account lookup until they expire.
- For browser calls across frontend and backend origins, configure `FRONTEND_ORIGIN` and send `credentials: "include"`. The frontend should send one refresh request at a time, retry the protected request after a successful refresh, and clear its signed-in state if refresh is rejected.
- `GET /auth/google/login` and `GET /auth/google/callback` implement Google sign-in with state and PKCE. Accounts are matched by `google_sub`. An email already in use returns `409` because password registration does not verify addresses. Configure `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REDIRECT_URI`.

## Implemented authorization

- `users.role` is required and accepts `user` or `admin`. The migration assigns `user` to existing accounts, and public registration uses the same default. A database operator can promote a specific account with `UPDATE users SET role = 'admin' WHERE id = '<user UUID>';`.
- Import `role_checked_route` from `src.service.authentication.middleware`. Use `APIRouter(route_class=role_checked_route(UserRole.ADMIN))` for admin-only routes, `role_checked_route(UserRole.USER)` for user-only routes, or pass both roles for shared routes. The role middleware runs after route matching and before the endpoint handler. `GET /auth/me` uses the shared policy. Registration, login, and refresh remain on the public auth router.
- Use `CurrentUser` to get the verified user UUID, role, and session ID. `Depends(require_roles(...))` also supports checks on individual routes. Role checks use the role in the access JWT. Login and refresh read the current role from Postgres when issuing a JWT. A role change or account deletion can take up to the access JWT's remaining lifetime to take effect on protected routes.
- Authentication failures return `401`. A signed-in account with a role outside the allowed list receives `403`. Check interview ownership separately before returning data or allowing voice setup.

## Implemented question service

- `POST /questions` lets an admin create and publish a DSA question. The request includes the Markdown-capable prompt, difficulty, examples, constraints, topic slugs, and a private rubric. The service validates the question and rubric before saving them with the topic links in one transaction.
- `GET /questions/{question_id}` returns the published question's candidate-facing fields. `GET /questions` returns summaries with `q`, `interview_type`, `difficulty`, `topic`, `limit`, and `offset` filters. Both roles can use these read endpoints.
- `questions` holds the shared fields and type-specific `details` as JSONB. `question_rubrics` stores private JSONB content keyed by `question_id`. DSA is the only supported type. Add validation for question details and rubric content when introducing LLD, HLD, or ML.
- Topic slugs are stable identifiers shared through `topics` and `question_topics`. The repository links topics and writes their searchable text in the same transaction. The generated PostgreSQL search vector weights the title, topic text, and prompt in that order and uses a GIN index.
- `src/service/question/search.py` handles nonblank `q` when `OPENAI_API_KEY` is set: BM25S and pgvector retrieval, reciprocal rank fusion, then ColBERT reranking (`RERANK_ENABLED`). Retrieval failures fall back to PostgreSQL keyword search, and reranker failures keep the fused order. Publishing embeds pending questions in the background. Backfill with `uv run python -m src.service.question.search`. Search inputs must never include the rubric.

## Later TO-DO

- **3. Search evaluation.** Measure recall@20, nDCG@10, and p95 latency with and without ColBERT. Benchmark HNSW, ParadeDB BM25, and MonoT5 where the measurements justify them.
- **4. Practice recommendations from interview feedback.** Record a topic ID and a short evidence note for each observed skill gap. Use those signals to retrieve relevant questions and tutorials and explain each recommendation.

## Planned interview flow

- REST handles question browsing, interview start and finish, transcript history, feedback, and WebRTC signaling. WebRTC carries live audio between one candidate and the interviewer. A self-built Python peer using `aiortc` was discussed for this connection.
- Keep a durable interview record in Postgres and a separate live voice connection. Store finalized chat text as ordered messages linked to the interview.
- The proposed low-cost pipeline is Whisper Large V3 Turbo on Groq for transcription, GPT-OSS 20B on Groq for reasoning, and Kokoro-82M on DeepInfra for speech. Treat these as baseline choices to evaluate during implementation.
- The interview, transcript, voice, and evaluation packages are scaffolds. The next milestone is starting an interview from a published `question_id` and saving one spoken turn to Postgres.

When a task changes architecture or completes a milestone, update the relevant section here so future project chats have current context.
