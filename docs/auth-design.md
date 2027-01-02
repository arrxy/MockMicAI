# MockMicAI auth service design

This design covers password registration, login, Google sign-in, protected requests, and refresh-token rotation in the current FastAPI backend. The browser flow describes the contract for the planned frontend. The session changes from the sketch are design proposals.

## High-level design

```mermaid
flowchart TB
    Browser(["Browser"])

    subgraph FastAPI["MockMicAI FastAPI backend"]
        Login["Register or sign in<br/>Argon2 password credentials"]
        Access{"Verify access JWT and check signed role"}
        Refresh["Refresh session<br/>Check CSRF header and rotate refresh token"]
    end

    Response(["Protected response"])
    Denied(["403 · Access denied"])
    SignIn(["Prompt for sign-in"])
    DB[("PostgreSQL<br/>Accounts · Credentials<br/>Refresh sessions · Spent token hashes")]

    Browser -->|"Credentials"| Login
    Login -->|"Login sets HttpOnly cookies"| Browser
    Browser -->|"Protected request with access cookie"| Access
    Access -->|"Allowed"| Response
    Access -->|"Role denied"| Denied
    Access -->|"401 · Browser sends refresh request"| Refresh
    Refresh -->|"New cookies · Browser retries once"| Browser
    Refresh -->|"Refresh rejected"| SignIn
    Login -->|"Read credentials and role · Create session"| DB
    Refresh -->|"Read role · Rotate session token"| DB
```

FastAPI verifies the access JWT and checks its signed role locally. PostgreSQL holds the durable refresh-session state and supplies the current role on login and refresh.

## Table relationships

```mermaid
erDiagram
    USERS ||--o| USER_AUTH : has
    USERS ||--o{ AUTH_SESSIONS : opens
    AUTH_SESSIONS ||--o{ USED_REFRESH_TOKENS : records

    USERS {
        uuid id PK
        varchar username UK
        varchar email UK
        varchar role "user or admin"
        timestamptz created_at
    }

    USER_AUTH {
        uuid user_id PK, FK
        varchar password_hash "Argon2, nullable"
        varchar google_sub UK "Nullable Google account ID"
    }

    AUTH_SESSIONS {
        uuid session_id PK
        uuid user_id FK
        varchar session_token_hash "Current refresh-token hash"
        timestamptz created_at
        timestamptz expires_at
        timestamptz revoked_at "Nullable"
    }

    USED_REFRESH_TOKENS {
        uuid session_id PK, FK
        varchar token_hash PK
    }
```

Mermaid uses uppercase entity labels for the actual tables `users`, `user_auth`, `auth_sessions`, and `used_refresh_tokens`.

| Table | Rules the code relies on |
| --- | --- |
| `users` | The UUID is the internal account identifier. Username and email are each unique. Public registration creates a `user` role. |
| `user_auth` | `user_id` is both the primary key and a foreign key to `users.id`. At least one of `password_hash` or `google_sub` must be present. Password registration creates the profile and credential row in one transaction. |
| `auth_sessions` | Each successful password login creates its own session. The row stores the current refresh-token hash, a fixed expiry, and optional revocation time. |
| `used_refresh_tokens` | The primary key is `(session_id, token_hash)`. Each successful rotation adds the previous hash. The foreign key cascades when its session is deleted. |

## Registration and login

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant A as FastAPI Auth
    participant P as PostgreSQL

    B->>A: POST /auth/register with username, email, password
    A->>A: Validate input and hash password with Argon2
    A->>P: Insert users and user_auth in one transaction
    P-->>A: Account created
    A-->>B: 201 with user_id, username, email

    B->>A: POST /auth/login with username or email, and password
    A->>P: Load account credentials and current role
    A->>A: Verify password and generate tokens
    A->>P: Create auth_sessions row with refresh hash and deadline
    P-->>A: Commit session
    A-->>B: 200 with user_id and two HttpOnly cookies
```

Registration returns `409` when the account identifier already exists and `422` for validation errors. Login returns `401` for invalid credentials. Registration and login are separate requests.

## Google sign-in

1. The browser opens `GET /auth/google/login`. The backend sets a 10-minute HttpOnly `google_oauth` cookie holding the state and PKCE verifier, then redirects to Google.
2. Google redirects to `GET /auth/google/callback`. The backend checks the state, exchanges the code over TLS, and validates the ID token's issuer, audience, expiry, and verified email.
3. The backend finds the account by `google_sub`, or creates a `user` account with a generated username. It opens a normal refresh session, sets both auth cookies, and redirects to `FRONTEND_ORIGIN`, or `/docs` when that is unset.

If the email already belongs to another account, the callback returns `409`. Accounts are not linked by email because password registration does not verify address ownership. A bad state returns `400`, a failed or cancelled sign-in returns `401`, and missing configuration returns `503`.

Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and `GOOGLE_REDIRECT_URI`. Register the same redirect URI with Google.

## Protected request and refresh

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant A as FastAPI Auth
    participant P as PostgreSQL

    B->>A: GET /auth/me with access cookie
    A->>A: Verify JWT signature, issuer, audience and expiry
    alt Valid access JWT
        A->>A: Read user ID and role from verified claims
        A-->>B: 200 with user_id and role
    else Missing or invalid access JWT
        A-->>B: 401
        B->>A: POST /auth/refresh with refresh cookie and X-CSRF-Protection header
        alt CSRF header missing or incorrect
            A-->>B: 403
        else Header and refresh cookie received
            A->>P: Lock refresh session row and load current role
            A->>A: Check the submitted token hash
            alt Current token and active session
                A->>P: Save spent hash and replace current hash in one transaction
                P-->>A: Commit rotation with original expiry
                A-->>B: 200 with replacement access and refresh cookies
                B->>A: Retry GET /auth/me once
            else Known spent token for an active session
                A->>P: Revoke the refresh session and commit
                A-->>B: 401
            else Session expired or revoked, or token unknown
                A-->>B: 401
            end
        else Refresh cookie missing
            A-->>B: 401
        end
    end
```

- `GET /auth/me` permits both roles. Other routers can restrict roles and return `403` when the signed-in account lacks permission.
- Older access JWTs without `session_id` and `role` use the account lookup until they expire.
- Refresh requires `X-CSRF-Protection: 1`. The client shares one in-flight refresh request across concurrent API calls, retries a protected request at most once, and clears signed-in state if refresh is rejected.
- An issued access JWT can keep access until its expiry after a role change, account deletion, or refresh-session revocation. Login and refresh issue tokens with the current role, and revoked sessions cannot refresh.

## Browser and token contract

| | Access cookie | Refresh cookie |
| --- | --- | --- |
| Name | `access_token` | `refresh_token` |
| Purpose | Authenticate protected requests | Renew the access JWT and rotate the refresh token |
| Format | Signed JWT with `sub`, `session_id`, `role`, and `exp` | Opaque to the browser |
| Default lifetime | 5 minutes, capped at the session deadline | 7 days from login, with the same deadline after rotation |
| Cookie path | `/` | `/auth/refresh` |

Both cookies are `HttpOnly` and `SameSite=Lax`. The backend sets `Secure` outside `ENVIRONMENT=development`. For browser calls from a separate frontend origin, configure `FRONTEND_ORIGIN` and use `credentials: "include"`.

### Access JWT claims

| Field | JWT claim | Value |
| --- | --- | --- |
| User ID (`userId`) | `sub` | Internal account UUID from `users.id` |
| Session ID | `session_id` | Refresh-session UUID from `auth_sessions.session_id` |
| Role | `role` | Account role at issuance, either `user` or `admin` |
| Expiry | `exp` | Expiration timestamp, capped at the refresh-session deadline |

The JWT also carries `iat`, `iss`, and `aud`. Protected routes read the user ID and role from the verified JWT.

## Sketch decisions before coding

| Design area | Current backend | Sketch proposal |
| --- | --- | --- |
| Google account linking | Google sign-in creates a separate account and rejects an email already in use. | Let a signed-in password user link a Google account. |
| Active sessions | Each login opens a session in PostgreSQL. A user can have several concurrent sessions. | Keep one active session per user and cache its ID and status in Redis. Decide which store enforces the rule. |
| Access JWT | Includes `session_id` and `role`. Protected routes verify the JWT and use its signed role. | Decide whether replacing a session should immediately invalidate its existing access JWTs. |
| Expiry and retention | The refresh session defaults to 7 days. Spent hashes have no independent TTL column. | Use a 30-day session and 7-day spent-token retention. Decide how long replay detection should remain effective before choosing the retention policy. |
| Session metadata | Session ID, user ID, current hash, creation, expiry, and revocation. | Consider IP, device, browser, time zone, and update time. |

## Handoff checks

Before asking a coding agent to modify auth, select the specific proposal or client flow to implement and treat the current contract above as the baseline. Verify that registration saves both rows atomically, login accepts one identifier, refresh rotation keeps the original deadline, reuse of a spent token revokes that session, and protected routes distinguish authentication failure from insufficient role.

