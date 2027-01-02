# MockMicAI question service design

This design covers publishing DSA questions, browsing the published catalog, and reading question details in the FastAPI backend. The browser flows describe the API contract for the planned frontend.

- **Implemented.** Admins can publish a question with a private rubric. Signed-in users and admins can browse and search the catalog and read published question details.
- **Proposed.** Add semantic retrieval and reranking on top of PostgreSQL keyword search. A future interview flow can start from a published question ID and load the rubric on the server.
- **Open.** Choose search and enrichment methods using relevance and latency measurements. Decide how question edits, rubric revisions, and repeated publish requests should behave.

## High-level design

```mermaid
flowchart TB
    Admin(["Admin client"])
    Reader(["Signed-in user or admin"])
    Result(["HTTP response to the calling client"])

    subgraph FastAPI["MockMicAI FastAPI backend"]
        Access["Authentication middleware<br/>Verify access cookie and attach identity"]
        Gate{"Matched route policy<br/>Admin can publish · Both roles can read"}
        Router["Question router<br/>Validate body or parameters<br/>Map service results to HTTP responses"]
        Service["Question service<br/>Prepare published records and topic text<br/>Build summaries and detail responses"]
        Repo["Question repository<br/>Own SQL, topic loading, and transactions"]
    end

    DB[("PostgreSQL<br/>Questions · Private rubrics · Topics · Topic links<br/>Shared users table")]

    Admin -->|"POST /questions · access_token cookie · question JSON and rubric"| Access
    Reader -->|"GET /questions or GET /questions/{question_id} · access_token cookie · filters or UUID"| Access
    Access -->|"Request and verified identity, if available"| Gate
    Gate <-->|"Legacy access JWT only · User UUID and account row"| DB
    Gate -->|"Authorized request"| Router
    Gate -->|"401 or 403 · Error detail"| Result
    Router <-->|"Validated body, filters, or UUID · Created ID, page, or detail result"| Service
    Service <-->|"Question values, rubric JSON, and slugs, or catalog lookup criteria · ID or loaded rows"| Repo
    Repo <-->|"Write question, rubric, and topic links · Read published questions and topics"| DB
    Router -->|"201 question ID · 200 catalog data · 404 unavailable question · 422 validation errors"| Result
```

The feature runs inside the FastAPI application. PostgreSQL stores the catalog and computes the keyword search vector. The write path stores the rubric in a separate table, and the read path selects questions and topics and serializes candidate-facing schemas.

## Table relationships

```mermaid
erDiagram
    QUESTIONS ||--o| QUESTION_RUBRICS : has
    QUESTIONS ||--o{ QUESTION_TOPICS : has
    TOPICS ||--o{ QUESTION_TOPICS : classifies

    QUESTIONS {
        uuid id PK
        text interview_type "API accepts dsa"
        varchar(200) title
        text prompt
        varchar(6) difficulty "easy, medium, hard"
        varchar(9) status "draft, published, archived"
        jsonb details "DSA examples and constraints"
        text topic_search_text "Defaults to empty text"
        tsvector search_vector "Stored generated column"
        timestamptz created_at "Defaults to now"
        timestamptz updated_at "Defaults to now"
    }

    QUESTION_RUBRICS {
        uuid question_id PK, FK
        jsonb content "Private DSA rubric"
    }

    TOPICS {
        varchar(64) slug PK
    }

    QUESTION_TOPICS {
        uuid question_id PK, FK
        varchar(64) topic_slug PK, FK
    }
```

The diagram shows the four tables created by Alembic revision `44fb93ac2a16`. Each primary key is unique. The two key columns in `question_topics` are unique as a pair. The question catalog has no additional unique constraints.

| Table | Rules the code relies on |
| --- | --- |
| `questions` | SQLAlchemy generates the UUID. PostgreSQL enforces the difficulty and status values. The database defaults to `draft`, and the publish service explicitly sets `published`. The API validates `interview_type` and the DSA JSON shape. The database supplies both timestamps on insert, and SQLAlchemy defines `updated_at` for ORM updates. |
| `question_rubrics` | `question_id` is both the primary key and a foreign key, so each question can have at most one rubric. The publish endpoint always creates one in the same transaction. Deleting the question cascades to its rubric. |
| `topics` | The slug is the stable identity. Creating a question inserts any missing slugs and reuses existing rows. |
| `question_topics` | The composite key prevents duplicate links. The links form a many-to-many relationship. Deleting a question cascades to its links. The index on `(topic_slug, question_id)` supports filtering by topic. |

**Proposed schema change.** Add `question_embeddings` using pgvector, keyed to `questions.id`. Derive embeddings from candidate-facing fields. Choose the embedding model, vector dimensions, indexing strategy, and versioning scheme before writing a migration.

## Authorization and browser retry

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant A as FastAPI middleware and route policy
    participant U as User repository
    participant P as PostgreSQL
    participant F as Auth refresh endpoint

    C->>A: Question request with access_token cookie
    A->>A: Verify JWT locally and resolve the matched route policy
    opt Verified legacy JWT with neither role nor session_id
        A->>U: Resolve account by verified user UUID
        U->>P: Select users row by primary key
        P-->>U: Account row or no row
        U-->>A: Current account role or no account
    end
    alt Missing or invalid access JWT, or legacy account missing
        A-->>C: 401 with error detail
        opt Planned browser client tries to renew the session
            C->>F: POST /auth/refresh with refresh cookie and X-CSRF-Protection
            Note over F,P: Session lookup and token rotation are covered in auth-design.md
            alt Refresh succeeds
                F-->>C: 200 and replacement cookies
                C->>A: Retry original question request once
            else Refresh rejected
                F-->>C: 401 or 403
                C->>C: Clear signed-in state
            end
        end
    else Role outside the route policy
        A-->>C: 403 with error detail
    else Role allowed
        A->>A: Hand off request to FastAPI input validation
    end
```

For current JWTs, the route policy reads the role already verified by middleware. Login and refresh pick up role changes for newly issued tokens. The planned client shares one in-flight refresh across concurrent requests and avoids refreshing on `403`. The `401` gate runs before the question handler, so the one retry after successful refresh also applies to publish requests. See [the auth design](auth-design.md) for the refresh transaction.

## Publish a question

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant R as Question router
    participant S as Question service
    participant Q as Question repository
    participant P as PostgreSQL

    C->>R: POST /questions with access cookie and question JSON
    alt Authentication or admin check fails
        R-->>C: 401 or 403
    else Authorized admin
        R->>R: Validate CreateQuestionRequest
        alt Invalid JSON or DSA fields
            R-->>C: 422 with validation details
        else Valid request
            R->>S: create_question with validated request
            S->>S: Deduplicate and sort slugs, build topic text, set published
            S->>Q: save_question with question, rubric JSON, and slugs
            Q->>Q: Enter one write transaction
            alt Database operations succeed
                opt At least one topic slug
                    Q->>P: Insert missing topics with ON CONFLICT DO NOTHING
                    Q->>P: Select topics for the requested slugs
                    P-->>Q: Topic rows
                    Q->>Q: Attach topic rows to question
                end
                Q->>P: Flush question, rubric, and links and commit
                P-->>Q: Commit acknowledged
                Q-->>S: Question UUID from the inserted object
                S-->>R: Question UUID
                R-->>C: 201 with question_id
            else A database operation fails before commit
                P-->>Q: Database error
                Q->>P: Roll back transaction
                Q-->>R: Error propagates through service
                R-->>C: 500 for unhandled database error
            end
        end
    end
```

PostgreSQL computes `search_vector` as part of the question write. The repository returns the UUID already held by SQLAlchemy after commit. Retrying after an uncertain outcome, such as a lost response after commit, can create another question because the endpoint assigns a new UUID per create and has no idempotency key.

## Browse and search questions

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant R as Question router
    participant S as Question service
    participant Q as Question repository
    participant P as PostgreSQL

    C->>R: GET /questions with access cookie and optional query filters
    alt Authentication or role check fails
        R-->>C: 401 or 403
    else Authorized user or admin
        R->>R: Validate QuestionFilters and apply defaults
        alt Invalid query parameters
            R-->>C: 422 with validation details
        else Valid filters
            R->>S: browse_questions with filters
            S->>Q: list_published_questions with filters
            Q->>P: Select published summaries with filters, ordering, offset and limit plus one
            P-->>Q: Summary rows
            opt At least one question row returned
                Q->>P: Load topics for returned question IDs through question_topics
                P-->>Q: Topic rows with question IDs
            end
            Q-->>S: Loaded questions and topics
            S->>S: Build summaries from loaded data and use extra row to set has_more
            S-->>R: QuestionPage
            R-->>C: 200 with items, limit, offset, and has_more
        end
    end
```

With a nonempty `q`, PostgreSQL matches `search_vector @@ websearch_to_tsquery('english', q)` and sorts by `ts_rank` descending. The stored vector uses weight A for title, B for topic text, and C for prompt. `ix_questions_search_vector` supports term matching with GIN. The topic filter matches `question_topics.topic_slug` in the same SQL statement. Browse orders by `created_at DESC, id DESC` when `q` is absent or blank, and uses the same order to break rank ties. The catalog index covers `(status, created_at, id)`. An empty page returns `200` with `items: []` and `has_more: false`.

## Read question details

```mermaid
sequenceDiagram
    autonumber
    participant C as Client
    participant R as Question router
    participant S as Question service
    participant Q as Question repository
    participant P as PostgreSQL

    C->>R: GET /questions/{question_id} with access cookie
    alt Authentication or role check fails
        R-->>C: 401 or 403
    else Authorized user or admin
        R->>R: Validate question_id as UUID
        alt Invalid UUID
            R-->>C: 422 with validation details
        else Valid UUID
            R->>S: get_question with UUID
            S->>Q: get_published_question with UUID
            Q->>P: Select question by UUID and published status
            P-->>Q: Question row or no row
            alt Published question found
                Q->>P: Load topics through question_topics
                P-->>Q: Topic rows
                Q-->>S: Question with loaded topics
                S->>S: Build QuestionDetail from loaded data
                S-->>R: QuestionDetail
                R-->>C: 200 with candidate-facing detail
            else Question missing, draft, or archived
                Q-->>S: No published question
                S-->>R: None
                R-->>C: 404 with Question not found.
            end
        end
    end
```

Both read flows use a repository-owned session and eagerly load topics while that session is open. The service builds its response from the returned rows. An unexpected database error in either read flow propagates as `500`. The question repository has no application-level retry.

## API and configuration contracts

| Endpoint | Input | Success |
| --- | --- | --- |
| `POST /questions` | Admin. JSON with `title`, `prompt`, `difficulty`, `details`, and `rubric`. `interview_type` defaults to `dsa`. `topics` defaults to an empty list. | `201` with `{question_id}`. The question is published when the transaction commits. |
| `GET /questions` | User or admin. Optional `q`, `interview_type`, `difficulty`, `topic`, `limit`, and `offset`. | `200` with `{items, limit, offset, has_more}`. Each item contains `id`, `interview_type`, `title`, `difficulty`, `topics` as objects with `slug`, and `created_at`. |
| `GET /questions/{question_id}` | User or admin. UUID in the path. | `200` with the summary fields plus `prompt`, `details`, and `updated_at`. A missing or unpublished question returns `404`. |

- **Publish validation.** The API supports `dsa` and the difficulty values `easy`, `medium`, and `hard`. Title and prompt are nonblank text, and title is capped at 200 characters. The prompt supports Markdown. Topic slugs use lowercase alphanumeric segments separated by hyphens, up to 64 characters each. The request accepts at most 20 topic entries before deduplication.
- **Details and rubric.** `details` requires at least one example with JSON `input` and `output` and an optional `explanation`. `constraints` is a required list. Example values reject non-finite numbers, strings containing NUL, and strings that cannot be encoded as UTF-8. `rubric` requires `reference_solution`, `expected_time_complexity`, `expected_space_complexity`, `accepted_alternatives`, `common_mistakes`, `edge_cases`, and at least one `hints` entry. Each alternative requires an `approach` and can specify time and space complexity.
- **Query validation.** `q` is trimmed and limited to 200 characters. Type, difficulty, and topic follow the corresponding publish rules. `limit` defaults to 20 and accepts 1–100. `offset` defaults to 0 and accepts 0–2,147,483,647. Unknown body fields and query parameters produce `422`, as do other validation failures on authorized requests.
- **Browser auth.** Send the HttpOnly `access_token` cookie. For a separate frontend origin, set `FRONTEND_ORIGIN` and use `credentials: "include"`. `ACCESS_TOKEN_TTL_MINUTES` defaults to 5, capped at the refresh-session deadline. `REFRESH_TOKEN_TTL_DAYS` defaults to 7. Cookies use `SameSite=Lax` and are Secure outside `ENVIRONMENT=development`. Refresh requires `X-CSRF-Protection: 1` on `POST /auth/refresh`.
- **Persistence.** The feature uses the shared PostgreSQL connection configured in `src/config.py`. There are no Question Service-specific environment variables. Apply Alembic revision `44fb93ac2a16` or a later head that includes it before using these routes.

### Design choices and tradeoffs

- **Atomic publish.** One transaction keeps the private rubric and searchable topic text in step with the published question. Concurrent writes can share a topic safely because PostgreSQL resolves slug conflicts. Title and prompt can repeat, so request-level deduplication would need its own contract.
- **Typed API with JSONB storage.** Shared question fields support catalog filtering while `details` and `content` can evolve by interview type. The type-specific validation lives in Pydantic. Any future import or write path needs to preserve that validation, rubric presence, and topic search text.
- **Search in PostgreSQL.** Generated text vectors keep indexing in the same transaction as the catalog write. The GIN index accelerates matching, while relevance ranking still runs on matching rows. Weighted keywords provide a baseline for measuring semantic retrieval. Offset pagination is simple for clients, but large offsets cost more to scan and new writes can shift rows between pages.
- **Private rubric access.** The catalog queries and response schemas omit rubric data for both roles. A future interview service will need an internal lookup that applies the interview's access policy before using the rubric.

## Open decisions

| Decision | Current baseline | Proposal or question |
| --- | --- | --- |
| Hybrid retrieval | PostgreSQL English full-text search and exact filters | Retrieve keyword and pgvector candidates using the same publication and filter constraints, then merge and rerank. Measure recall, top-result relevance, and latency before choosing model, fusion, and reranking settings. |
| Search engine and index | PostgreSQL GIN and `ts_rank` | Benchmark pgvector HNSW and PostgreSQL-compatible BM25 as needed. Consider Elasticsearch if measured relevance, scale, or operational needs justify maintaining another index. |
| Metadata enrichment | Admin-supplied topic slugs and one question-level difficulty | Decide whether LLM-generated concepts or difficulty tags improve ranking. If adopted, choose review and refresh rules for that derived metadata. |
| Authoring lifecycle | POST creates a published question with a new UUID | Decide whether to add draft, edit, and archive endpoints, how to refresh derived search data on edits, whether interviews need rubric snapshots, and whether publish needs idempotency. |

## Handoff checks

- Confirm `401` with a missing or expired access token, `403` for a signed-in user attempting publish, and `422` for invalid input after authorization.
- Publish with existing, new, and repeated topic slugs. Verify one question, one rubric, and one link per unique slug. Force a write failure before commit and check that all changes in the transaction roll back.
- Verify that browse and detail expose published questions and that both response types omit the rubric. Check `404` for a valid UUID belonging to a missing, draft, or archived question.
- Verify combined filters, keyword ranking, stable tie ordering, and `has_more` with empty, full, and partial pages. Exercise a blank query and a text query with no matches.
- If implementing hybrid search, verify that both retrieval paths honor visibility and filters, index only candidate-facing content, and record relevance and latency against the keyword baseline.
