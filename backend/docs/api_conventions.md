# API conventions (Phase 2A, implemented)

These conventions are implemented and tested. They refine `docs/api_specification.md`
(the contract); where this document adds detail (versioning, roles, request ids), the
specification's rules still hold.

## Versioning and base paths

* All endpoints live under `/api/v1`. A breaking change gets `/api/v2`; additive changes stay in v1.
* `GET /api/health` is kept as an unversioned liveness alias because the specification names it.
* OpenAPI: `/api/v1/openapi.json` (also `/api/v1/docs`, `/api/v1/redoc`); disabled in production unless explicitly enabled.

## Content and units

JSON UTF-8. Units per the specification: m, s, km/h, veh/h, mm/h. `road_id = "{u}_{v}_{key}"`
(validated as `^\d{1,20}_\d{1,20}_\d{1,4}$`; malformed ids give 422).

## Timestamps

* Every timestamp is ISO-8601 **with offset**, serialized in Asia/Dhaka (`+06:00`), for example `2026-09-02T08:35:00+06:00`.
* Inputs must carry an offset; naive datetimes are rejected with 422 (`type: timezone_aware`). Inputs in another offset are accepted and converted.
* SQLite stores UTC; values are returned in Asia/Dhaka (`app/db/base.py: AwareDateTime`).

## Freshness

Traffic payloads carry `as_of`, `data_age_s`, `stale` (`stale` = `data_age_s > 600`). Helper:
`app.core.timeutils.compute_freshness`; contract base: `app.domains.base.Freshness`.

## Error envelope

```json
{"error": {"code": "NOT_IMPLEMENTED", "message": "human readable",
           "details": {"domain": "traffic_conditions", "dependency": "requires ...", "phase": "2B"},
           "request_id": "9f0c..."}}
```

`request_id` was added to the specification's envelope; it equals the `X-Request-ID` header.

| Status | `code` | When |
|---|---|---|
| 400 | `BAD_REQUEST` | malformed request not covered by validation |
| 401 | `UNAUTHORIZED` | missing, malformed or invalid bearer token (with `WWW-Authenticate: Bearer`) |
| 401 | `AUTH_NOT_CONFIGURED` | protected endpoint while no token digests are configured (fail closed) |
| 403 | `FORBIDDEN` | valid token, role not allowed (`details.required_roles`) |
| 404 | `NOT_FOUND` | unknown route or disabled feature |
| 405 | `METHOD_NOT_ALLOWED` | wrong method (with `Allow`) |
| 409 | `CONFLICT` | state conflicts (Phase 2B, e.g. starting a running simulation) |
| 413 | `PAYLOAD_TOO_LARGE` | body above `TRANSITIQ_MAX_REQUEST_BODY_BYTES` (Content-Length or streamed) |
| 422 | `VALIDATION_ERROR` | invalid body/query/path; `details.errors[] = {loc, msg, type}` (input values are never echoed) |
| 429 | `RATE_LIMITED` | per-client limit exceeded (`Retry-After`, `X-RateLimit-*`) |
| 500 | `INTERNAL_ERROR` | unhandled exception; fixed safe message, no stack trace or internals |
| 501 | `NOT_IMPLEMENTED` | domain service not implemented yet (`details.domain`, `details.dependency`, `details.operation`) |
| 503 | readiness body | readiness failed (`/health/ready` returns its own body, not the envelope) |
| 504 | `TIMEOUT` | no response within `TRANSITIQ_REQUEST_TIMEOUT_S` |

Phase 2B adds domain codes from the specification (`UNKNOWN_ROAD` 404, `OUT_OF_COVERAGE` 422)
through `app.core.errors.AppError`.

## Authentication and roles

* Read endpoints are public (rate limited). Mutating and operator endpoints need `Authorization: Bearer <token>`.
* Roles: `public` (no token), `traffic_operator`, `emergency_operator`, `admin`. `admin` satisfies every requirement.
* Tokens are configured only as SHA-256 digests; there is no default token or account.
* Authentication is evaluated **before** body validation: an unauthenticated invalid request gets 401, not 422.

| Endpoint group | Required role |
|---|---|
| incidents (create, clear), optimization plans, diversion impact | `traffic_operator` |
| emergency requests | `emergency_operator` |
| simulation control, experiments, audit log, test events | `admin` |
| metrics | `traffic_operator` or `emergency_operator` |

The specification lists incidents as "admin"; the role model keeps admin access and adds the
traffic operator role.

## Request headers and response headers

| Header | Direction | Meaning |
|---|---|---|
| `X-Request-ID` | in/out | accepted if it matches `^[A-Za-z0-9._:-]{1,64}$`, otherwise a new 32-hex id is generated; always echoed |
| `X-Response-Time-Ms` | out | time until the response started, in ms |
| `X-RateLimit-Limit/Remaining/Reset`, `Retry-After` | out | rate-limit state |
| `Cache-Control: no-store` | out | on every `/api` response unless the endpoint sets its own |
| security headers | out | `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` (web-app pages: `strict-origin-when-cross-origin`, required by the OpenStreetMap tile policy), `Cross-Origin-Opener-Policy`, `Cross-Origin-Resource-Policy`, `Permissions-Policy`, `Content-Security-Policy` (not on the docs pages), `Strict-Transport-Security` only if `TRANSITIQ_HSTS_ENABLED=true` |

CORS: only `TRANSITIQ_CORS_ORIGINS`; exposed headers include the request id, timing and rate-limit headers.

## Pagination

`?limit=20&offset=0` (limit 1-100, offset ≥ 0). Response:

```json
{"items": [...], "pagination": {"limit": 20, "offset": 0, "total": 57, "next_offset": 20}}
```

`next_offset` is null on the last page. Implemented in `app/api/pagination.py`; used by
`GET /api/v1/system/audit-log` (working) and `GET /api/v1/incidents` (provisional).

## Rate limit

Sliding window, default 120 requests per 60 s per client IP, per process. Liveness
endpoints and CORS preflights are exempt. `X-Forwarded-For` is used only if
`TRANSITIQ_TRUST_FORWARDED_FOR=true` (behind a trusted proxy).

## WebSocket protocol

Endpoints: `/api/v1/ws` (subscribe by message) and `/api/v1/ws/{channel}` (pre-subscribed).
Channels: `traffic`, `alerts`, `incidents`, `closures`, `routes`, `emergency`, `simulation`, `network_health`.
The specification's `/ws/traffic` maps to `/api/v1/ws/traffic`.

Server messages all use one envelope:

```json
{"event_id": "hex", "type": "infrastructure.test", "channel": "traffic",
 "emitted_at": "2026-12-24T15:10:15+06:00", "payload": {...}, "test": true}
```

| `type` | Meaning |
|---|---|
| `connection.ack` | after accept: `connection_id`, `subscribed`, `available_channels`, `heartbeat_interval_s`, `max_message_bytes` |
| `subscription.ack` | after subscribe/unsubscribe: current `subscribed` list |
| `heartbeat` | every `TRANSITIQ_WS_HEARTBEAT_INTERVAL_S` (default 15 s, as in the specification) |
| `pong` | reply to `{"action": "ping"}` |
| `error` | `payload.code` in `INVALID_MESSAGE`, `UNKNOWN_CHANNEL`, `UNKNOWN_ACTION`, `TOO_MANY_CONNECTIONS` |
| `infrastructure.test` | verification event published by an admin; `test: true`; carries no traffic data |

Client messages: `{"action": "subscribe"|"unsubscribe", "channels": [...]}`, `{"action": "ping"}`.
Text frames only, at most `TRANSITIQ_WS_MAX_MESSAGE_BYTES` (default 4096).

Close codes: 1000 normal, 1001 server shutdown, 1003 binary frame, 1008 origin not allowed or
unknown channel path, 1009 message too big, 1013 connection limit reached.

Phase 2B event types (for example the specification's `frame` on `traffic`, and `resync`)
are added as new `type` values inside the same envelope.
