# MockMicAI question service design

This design covers publishing DSA questions, browsing the published catalog, and reading question details in the FastAPI backend. The browser flows describe the API contract for the planned frontend.

- **Implemented.** Admins can publish a question with a private rubric. Signed-in users and admins can browse and search the catalog and read published question details. With `OPENAI_API_KEY` set, search combines BM25 and semantic retrieval, merges candidates with reciprocal rank fusion, and reranks the shortlist with ColBERT.
- **Proposed.** A future interview flow can start from a published question ID and load the rubric on the server.
- **Open.** Tune search cutoffs and decide whether to add metadata enrichment. Decide how question edits, rubric revisions, and repeated publish requests should behave.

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

**Embeddings.** Revision `8b2e6f0c91d4` adds `question_embeddings` using pgvector, keyed to `questions.id`. It stores one `vector(1536)` per question with its model identifier. Vectors come from candidate-facing fields and `text-embedding-3-small`. Search uses exact cosine distance. Decide how to backfill a replacement model before introducing model versions.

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

## Hybrid search

Hybrid search is implemented in `src/service/question/search.py` and runs for nonblank `q` on `GET /questions` when `OPENAI_API_KEY` is set. Without the key, the PostgreSQL keyword query handles the search. PostgreSQL owns question visibility, filters, and response data. Use the title, topic tags, and prompt for both retrieval paths and for ColBERT. Keep the private rubric outside the search inputs.

```mermaid
flowchart TB
    Query["Authorized GET /questions<br/>Query text and catalog filters"]
    BM25["Lexical retrieval<br/>BM25S in FastAPI"]
    Dense["Semantic retrieval<br/>OpenAI query embedding and pgvector"]
    Fuse["Reciprocal rank fusion<br/>Merge by question ID"]
    Load["Question repository<br/>Load candidate-facing text"]
    Rerank["ColBERT<br/>Rerank the first 20"]
    Page["QuestionPage<br/>Paginate the final ranking"]

    Query -->|"Query and eligible question IDs"| BM25
    Query -->|"Query and eligible question IDs"| Dense
    BM25 -->|"Up to 50 ranked IDs"| Fuse
    Dense -->|"Up to 50 ranked IDs"| Fuse
    Fuse -->|"Top 20 ranked IDs"| Load
    Load -->|"Question IDs and candidate-facing text"| Rerank
    Fuse -->|"Remaining IDs in fused order"| Page
    Rerank -->|"Reordered top 20 IDs"| Page
```

| Stage | Baseline |
| --- | --- |
| BM25 | Use Python BM25S to score the published catalog. Apply the eligible ID set before selecting up to 50 matching questions. Rebuild the index from PostgreSQL after catalog changes in the initial manually maintained corpus. The implemented keyword scorer is PostgreSQL `ts_rank`. [BM25S documentation](https://github.com/xhluca/bm25s) |
| Dense retrieval | Encode the query with `text-embedding-3-small` and retrieve up to 50 eligible IDs using exact cosine search in pgvector. Use the same model and dimensions for query and question vectors. [OpenAI embeddings guide](https://developers.openai.com/api/docs/guides/embeddings) · [pgvector documentation](https://github.com/pgvector/pgvector) |
| Fusion | Sum each ID's reciprocal rank contributions, using `1 / (60 + rank)` per list with ranks starting at 1. An ID absent from a list contributes zero for that list. Merge duplicate IDs and break score ties by question ID. [RRF paper](https://cormack.uwaterloo.ca/cormack/cormacksigir09-rrf.pdf) |
| Reranking | Send the query and the first 20 fused questions' text to ColBERT. It produces token-level embeddings for its own scorer. Use fused order to break ColBERT score ties and append the rest of the fused list in its existing order. [ColBERT documentation](https://github.com/stanford-futuredata/ColBERT) |

```mermaid
sequenceDiagram
    autonumber
    participant R as Question router
    participant S as Hybrid search module
    participant B as BM25S
    participant E as OpenAI Embeddings API
    participant P as Question repository and PostgreSQL
    participant C as ColBERT

    R->>S: Authorized nonblank query, filters, limit, and offset
    S->>P: Load published question IDs matching filters
    P-->>S: Eligible question IDs
    par Lexical candidates
        S->>B: Score query and select matches among eligible IDs
        B-->>S: Up to 50 ranked IDs or error
    and Semantic candidates
        S->>E: Embed query text with text-embedding-3-small
        alt Query vector available
            E-->>S: 1536-dimensional query vector
            S->>P: Rank eligible IDs by exact cosine distance
            P-->>S: Up to 50 ranked IDs
        else Embedding unavailable
            E-->>S: API error or timeout
        end
    end
    alt Both retrieval paths available
        S->>S: Fuse by ID with reciprocal rank fusion
        opt At least one fused candidate
            S->>P: Fetch candidate-facing text for the first 20 IDs
            P-->>S: Text for eligible candidates
            S->>C: Rerank shortlist using query and question text
            alt Rerank succeeds
                C-->>S: Ranked shortlist IDs
                S->>S: Append remaining IDs in fused order
            else Reranker unavailable
                S->>S: Use fused order
            end
            S->>P: Load eligible summaries and topics in final rank order
            P-->>S: Candidate-facing summaries
        end
        S->>S: Apply offset and limit and compute has_more
    else Lexical or embedding stage unavailable
        S->>P: Run existing PostgreSQL keyword query with filters and pagination
        P-->>S: Up to limit plus one published summaries and topics
        S->>S: Build keyword page and compute has_more
    end
    S-->>R: QuestionPage
```

`uv run python -m src.service.question.search` backfills missing embeddings. Each publish also embeds pending questions after it commits. There is no edit endpoint yet, so an edit must delete the question's embedding row to trigger a new one. Store the question ID, model identifier, and vector. A question can appear in BM25 once the lexical index includes it, even while its embedding is pending.

The initial cutoffs are **50 candidates per retriever, 20 reranked, and 10 for first-page evaluation**. The existing API applies `limit` and `offset` to the bounded candidate window, which can contain up to 100 unique IDs before the final eligibility check. A client can request `limit=10` for a ten-result first page. `has_more` describes the remaining eligible results within that window. Blank queries continue through the catalog browse path.

Compare hybrid retrieval with and without ColBERT on the same queries. Measure recall@20 at the reranker input, nDCG@10 on final results, and end-to-end p95 latency including query embedding and ColBERT scoring. Tune the candidate cutoffs using those results.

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
- **Persistence.** The feature uses the shared PostgreSQL connection configured in `src/config.py`. `OPENAI_API_KEY` enables hybrid search, and `RERANK_ENABLED` (default `true`) controls ColBERT. Publishing and keyword search need Alembic revision `44fb93ac2a16`. Hybrid search needs `8b2e6f0c91d4` and the pgvector extension.

### Design choices and tradeoffs

- **Atomic publish.** One transaction keeps the private rubric and searchable topic text in step with the published question. Concurrent writes can share a topic safely because PostgreSQL resolves slug conflicts. Title and prompt can repeat, so request-level deduplication would need its own contract.
- **Typed API with JSONB storage.** Shared question fields support catalog filtering while `details` and `content` can evolve by interview type. The type-specific validation lives in Pydantic. Any future import or write path needs to preserve that validation, rubric presence, and topic search text.
- **Search in PostgreSQL.** Generated text vectors keep indexing in the same transaction as the catalog write. The GIN index accelerates matching, while relevance ranking still runs on matching rows. Weighted keywords provide a baseline for measuring semantic retrieval. Offset pagination is simple for clients, but large offsets cost more to scan and new writes can shift rows between pages.
- **Private rubric access.** The catalog queries and response schemas omit rubric data for both roles. A future interview service will need an internal lookup that applies the interview's access policy before using the rubric.

## Open decisions

| Decision | Current baseline | Proposal or question |
| --- | --- | --- |
| Hybrid search tuning | BM25S, pgvector, and ColBERT, with PostgreSQL full-text search as the fallback | Evaluate the BM25, pgvector, and ColBERT pipeline. Tune how many candidates each path returns and how many ColBERT reranks. |
| Search engine and index | In-process BM25S and exact pgvector search | Evaluate HNSW or a persistent BM25 index if the catalog size, update rate, or latency warrants it. |
| Metadata enrichment | Admin-supplied topic slugs and one question-level difficulty | Decide whether LLM-generated concepts or difficulty tags improve ranking. If adopted, choose review and refresh rules for that derived metadata. |
| Authoring lifecycle | POST creates a published question with a new UUID | Decide whether to add draft, edit, and archive endpoints, how to refresh derived search data on edits, whether interviews need rubric snapshots, and whether publish needs idempotency. |

## Handoff checks

- Confirm `401` with a missing or expired access token, `403` for a signed-in user attempting publish, and `422` for invalid input after authorization.
- Publish with existing, new, and repeated topic slugs. Verify one question, one rubric, and one link per unique slug. Force a write failure before commit and check that all changes in the transaction roll back.
- Verify that browse and detail expose published questions and that both response types omit the rubric. Check `404` for a valid UUID belonging to a missing, draft, or archived question.
- Verify combined filters, keyword ranking, stable tie ordering, and `has_more` with empty, full, and partial pages. Exercise a blank query and a text query with no matches.
- For hybrid search, verify that both retrievers apply visibility and filters before selecting candidates. Confirm that both indexes and the reranker use candidate-facing content.
- Verify that fusion deduplicates IDs, ColBERT only reranks its shortlist, and pagination follows the final ranking. Exercise an embedding timeout and a reranker failure.
- Record recall@20, nDCG@10, and end-to-end p95 latency against the existing keyword baseline. Compare the hybrid ranking with and without ColBERT.
