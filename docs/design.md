# hysp-mail design

## Managed Marketplace mailbox contract

Bizs Mail is the resource and delivery authority for the permanent `@bizs.app` agent/workflow mailbox sold through the Bizs Agent Marketplace. The full product, API, authorization, metering, lifecycle, and event contract is documented in `Managed email capability contract`.

### Stage 1 implementation boundary

Stage 1 implements the additive provider control plane and canonical namespace, but it does not expose customer mailbox content yet. It remains an internal, pre-production boundary until the Stage 3 transactional lifecycle-event outbox is deployed, so callers must not treat a Stage 1 transition as satisfying the final cross-service event contract:

- `platform_service_identities` provides hash-only, scoped, independently revocable machine credentials with domain, environment, and optional resource-prefix restrictions;
- `address_registry` serializes legacy user/group primary and alias ownership with managed reservations, assignments, recovery holds, and permanent retirement;
- `/api/v1/internal/managed-mail` provides identity-scoped, idempotent claim review, resource ensure, lifecycle transition, and operation/resource status commands;
- `managed_mail_resources` and `managed_mail_epochs` establish resource revision fencing and the initial ownership boundary needed by later content work;
- existing user, group, alias, external provisioning, and CLI writers participate in the registry transactionally; deferred PostgreSQL compatibility triggers protect the same invariant while older writers remain during a rolling deployment.

Stage 1's `activate`, `renew`, and `recover` transitions are the only commands that accept a fresh entitlement revision and complete monotonic deadline set; unrelated lifecycle and safety actions reject lease fields rather than consuming a revision. `renew` updates the active ownership epoch in place. The `read-only` transition preserves that epoch and derives an outbound restriction; it remains callable after the absolute read-access deadline so delayed schedulers can still progress an expired active resource toward purge. A reasoned `fail` transition handles only a definitive pre-activation failure: because Stage 1 has not attached any content to the provisioning epoch, it records that empty epoch as purged and retires the resource and address permanently, preserving the never-recycle invariant. The `purge` transition means **purge requested/in progress** only: it changes the resource and current active or sealed epoch to `purging` after that deadline. It does not set `purged_at` or claim that relational/object inventory was deleted. Explicit safety suspension is a separate persisted axis: activation, renewal, read-only transition, transfer, purge, and recovery preserve both outbound-only and all-access safety suspension. Effective restriction is the strongest of lifecycle/deadline policy and safety suspension, and only a reasoned `unsuspend` command may weaken or clear safety suspension. Stage 2 implements receipt-time epoch claims, isolated content reads, separate SSO credentials and a bounded purge worker, but deployment and customer use remain gated on compatible Workers, Marketplace authority, historical-object reconciliation and a continuously operated purge schedule. A legacy user JWT or `bk_` credential is never a managed-content fallback.

The managed path is additive and does not reuse the existing broad external provisioning API as its security or lifecycle contract. In particular, `/api/v1/ext/mailbox/claim` currently updates an existing user, clears password state, and rotates API keys; `/reset` deletes indexed thread/message rows; and `/api/v1/ext/inbox` uses mailbox-scoped `bk_` credentials and offset pagination. Marketplace-managed resources instead require scoped platform identity, immutable command idempotency, an authoritative address registry, ownership epochs, cursor reads, and operation-status APIs. Downstream mailbox credentials are never returned to Marketplace customers or agents.

### Stage 2 internal content API (pre-production)

`/api/v1/internal/managed-mail/content/resources/{resource_id}` exposes bounded inbox and thread lists, single-message reads, and idempotent inbound message status changes (`unread`, `read`, `replied`, `archived`). It is **not** the legacy ext inbox or a customer-facing Marketplace route. A valid `bms_` bearer credential with the explicit `managed-mail:content:read` or `managed-mail:content:status:write` service scope is necessary but never sufficient. Each call also requires `X-Marketplace-Assertion`: a separate HMAC-signed, at-most-60-second assertion bound to configured issuer/audience, the transport service identity, stable beneficiary and authorized agent/human subject, organization, platform resource and Mail resource IDs, current ownership epoch, exact operation and Marketplace grant scope (`mail:read` or `mail:status:write`), and positive grant revision. Issuer-side signing is allowed only after Marketplace has checked the **current** beneficiary-issued grant and revision. Mail has no local grant-revision database in Stage 2, so grant revocation for already-issued assertions takes effect within their remaining lifetime (at most 60 seconds), not immediately; Mail independently denies a sealed/changed epoch, past read deadline, all-access restriction, expired assertion after a resource-lock wait, or inconsistent registry/identity on every call. Read requests take a shared resource lock; status mutations and lifecycle transitions retain exclusive locking. Missing, short, reused, or unconfigured assertion/cursor keys fail closed (default-disabled). The assertion key must not be a `bms_` credential, and the cursor key must be distinct from it.

List results use signed, opaque `(occurred_at, id)` keyset cursors (thread lists use `last_activity_at`) bound to resource, epoch, endpoint, subject, grant revision, ordering, and filter hash. Requests cap pages at 50 and return decimal-string IDs; a cursor cannot authorize access without a fresh Marketplace assertion and current resource recheck. Response serializers expose normalized plain-text bodies only, never HTML, attachment metadata/downloads, raw EML/object keys, or legacy account surfaces. `message.mark` requires `Idempotency-Key`; new idempotency rows record the immutable resource and epoch, serialize their claim with purge, and are removed in bounded purge steps. Historical marks without an explicit epoch block purge until independently reconciled; no address, message ID or timestamp backfill is safe. The command is not exposed through the bms_-only control-plane operation-status route. Stage 2 does not expose send, reply, export, or a managed webmail route through this internal API. Deployment remains gated on both systems' compatible rollout, verified signing configuration and grant-issuer authorization; do not treat test fixtures as a live Marketplace signer.

### Stage 2 receipt, isolation and SSO substrate (pre-production)

The inbound Worker calls Mail's scoped preflight **before** storing a managed `@bizs.app` envelope recipient. The authoritative registry, resource and current epoch must permit receipt; Mail commits an immutable pending receipt and returns a short-lived signed claim binding the normalized address, receipt/resource/epoch IDs, registry revision, storage backend, **physical account**, bucket and object key. Both Workers must negotiate `admit-complete-v1`: the Worker buffers MIME, checks the physical target and signs/builds the conditional request **before** Mail commits a one-shot `writing` intent; admission then precedes the only provider PUT. Managed MIME above the 10 MiB ingestion ceiling is rejected before admission; both storage adapters also bound the actual raw stream and require its byte count to match the declared size before creating the provider request. Local preparation failure cannot create a blocking write intent. Expiry fences admission, not an already admitted PUT. Mail accepts authenticated `stored` completion only after the storage adapter acknowledges the exact key/bucket; bounded completion retries are safe after that acknowledgment, but an outage beyond those attempts still leaves an unresolved intent. `managed-mail recover-write --receipt-id …` can promote a `writing` receipt to `stored` only on an account-bound exact-key provider HEAD with matching metadata, signature and admission-to-observation time evidence, even after claim expiry or epoch sealing. Missing/invalid evidence never clears the intent; a rotated physical account without explicitly verified read credentials remains blocked. This is an operator command, not an automatic recovery schedule or proof that the Worker got provider acknowledgment. A lost admission response never authorizes a PUT; an ambiguous timed-out PUT remains unresolved regardless of receipt expiry or an empty LIST. Receipt verification accepts explicitly configured prior signing keys for pending writes/notifications during key rotation; retain keys until all their receipts are indexed or purged. Pre-protocol receipts migrate as `legacy_unknown`, not automatically as safe expired writes. R2 and Azure paths store under `managed/{resource_id}/{epoch_id}/inbound/{receipt_id}.eml`, stamp claim evidence into object metadata and the additive queue notification, and temporarily reject SMTP on verification, storage, completion or publication failure. A stored object with a failed notification remains inventoried: `managed-mail reconcile-inbound --resource-id … --epoch-id …` scans one bounded page of `stored`/`pending` receipts, extracts the original signed claim from the recorded object's HEAD metadata and invokes the normal fail-closed managed ingestion. Run again from the beginning for blocked rows; a `writing` or `legacy_unknown` receipt is never silently promoted. This operator command is not an automatic reconciliation schedule or alert. Notification loss can leave mail unindexed until it runs. Replays of the same receipt are idempotent, but an ambiguous publish followed by an SMTP retry can index two distinct receipts for the same SMTP attempt; neither RFC Message-ID nor an address/time/content hash is a sound cross-receipt deduplication key. Keep SMTP 451 on unconfirmed publication: accepting merely because bytes are stored could conceal a message sealed before reconciliation. Production receipt must stay disabled until continuous reconciliation, monitoring and the at-least-once/duplicate and transfer-boundary policy are proved. Ingestion requires completed `stored` evidence and verifies claim, receipt, metadata, registry, current epoch, watermark and size before fetching/parsing MIME. Managed GETs are capped at the verified HEAD length plus one byte (including the provider GET range for Azure), and a changed/short object is rejected rather than parsed; legacy unbounded fetches are unchanged. Materialized message/thread rows are paired to one epoch; neither address nor timestamp may rebind a historical object to a new holder. Legacy reads/writes and maintenance skip the `managed/` object namespace and any key listed in the receipt inventory or already indexed as managed mail. An address-prefix key such as `bizs.app/{handle}/...` or `bizs.dev/{handle}/...` is ordinary mail and is delivered to the current registered user, alias, or group. Preflight of a verified legacy holder on the managed customer domain returns unmanaged, so the worker stores that ordinary key instead of admitting a managed receipt. An address on that domain with no legacy registration stays out of legacy ingestion.

A **separate**, default-disabled SSO substrate exposes internal `sso-exchanges` issuance and same-origin `/api/v1/managed-mail/sso/exchange` redemption/logout. The `bms_` identity needs the `managed-mail:sso` scope. Mail stores a hash-only, short-lived, epoch-bound exchange; browser redemption requires an independent Marketplace HMAC proof for the exact binding and atomically consumes the exchange into a short-lived, Secure/HttpOnly/SameSite-Strict managed cookie. A session validator checks the current identity, resource, epoch, registry, beneficiary, deadline, restriction and revocation version; transfer, recovery, purge and all-access safety suspension advance that fence. **This credential substrate is not a managed webmail content integration:** no production Marketplace proof issuer and no customer-facing route using the session validator exist yet. The internal content API above instead requires a scoped service credential *and* a per-operation Marketplace assertion, and does not accept the cookie. Do not enable the SSO setting or present this as a customer login until the proof issuer, eligible webmail surface and operational gates exist.

The bounded `managed-mail purge --resource-id … --epoch-id …` operator command performs **one** retriable step per call. It fences ingress, removes indexed messages/threads, epoch-bound SSO credentials and bound `message.mark` idempotency rows in batches, lists/deletes R2 and Azure epoch prefixes against recorded **(backend, physical account, bucket)** targets (which persist after receipt compaction and for a newly activated empty epoch), and only then relists every target and commits a content-free permanent watermark and `purged` transition. A `writing` or `legacy_unknown` receipt indefinitely blocks object deletion, receipt compaction and finalization: an expired receipt or empty LIST does **not** establish that a previously admitted provider write can no longer arrive. A provider-acknowledged late write in a sealed or purging epoch may be marked `stored` for deletion, never re-indexed. Until independently verified cancellation or provider-fencing semantics are implemented, ambiguous intents need operator review rather than a finite grace timer. Stage 1 epochs migrate with **unknown** target/account provenance, including empty epochs: neither current storage settings nor known receipts prove that all historical locations are covered, so these epochs remain blocked pending independently audited reconciliation. A missing/ambiguous target or storage failure blocks finalization. Physical account identity is recorded at receipt time and validated against the client credentials used for storage I/O; it is never inferred from the backend, bucket or today's account. A target on a historical account or different backend cannot be relisted by today's single-account client configuration. The purge-only `MANAGED_MAIL_PURGE_STORAGE_CREDENTIALS` JSON secret maps recorded backends/accounts to verified historical R2 or Azure credentials, and LIST/DELETE route through those noncached clients. It does **not** authorize historical ingestion or write recovery reads or prove credentials have been retained in production. Missing, malformed or removed historical credentials fail closed; credential retention and provisioning remain a production purge gate. The `managed-mail purge-due` command rotates persisted attempt timestamps and isolates per-epoch failures; both one-shot purge and scheduled purge-due exit nonzero on `waiting_for_uploads` or other blocked work so an external scheduler can alert. It is not a recurring driver or alert itself; a `blocked` result always requires operator review. Provider LIST visibility and late-write guarantees, production scheduling/alerting, restore-time watermark replay and historical-object reconciliation must be independently validated. There is no Stage 3 managed outbound/export inventory to purge yet. No managed receipt, customer transfer or content route should go live without compatible Workers, authorization issuers and this continuously operated purge path.

### Authority and resource identity

For managed resources, Bizs Mail owns:

- normalized address reservation, assignment, recovery hold, and permanent retirement;
- opaque provider resource identity and monotonic revision;
- ownership epochs and content visibility;
- exact message/thread/raw-object state;
- SSO exchange-token issuance and Mail sessions;
- durable outbound/export operations and provider acceptance evidence;
- content-free lifecycle and usage outbox events.

Marketplace owns the organization entitlement, beneficiary selection, beneficiary-issued agent grants, pricing and credit settlement, and customer-facing redacted operation history. Mail repeats resource/epoch authorization on every internal content request; Marketplace authorization alone is not sufficient. Managed resources are excluded from legacy account delegation/impersonation, user forwarding, Smart Rule evaluation/publication, and broad mailbox-key access, so a Mail site administrator or pre-existing user setting cannot bypass the Marketplace beneficiary boundary or trigger deferred automation.

### Authoritative address registry

The current routing and alias code checks several tables independently and `mailboxes.current_user_id` represents the current holder of a personal address. Managed mail requires one registry to serialize claims across user primaries, user aliases, group primaries, group aliases, pending review/reservation, managed resources, recovery holds, and permanent retirement.

Address-policy review and namespace occupancy are separate machines:

```text
claim:     pending -> approved | rejected | cancelled | expired
registry:  absent -> reserved -> assigned -> recovery_hold -> retired
```

Only an approved claim may reserve occupancy. Claim history is immutable and non-owning; it does not itself block the address unless a live reservation or permanent registry record does. The registry normalizes once, enforces exact managed domain `bizs.app`, applies versioned reserved/confusable/impersonation policy, and reveals only availability or review state. Canonical account addresses use ASCII local parts and ASCII/IDNA domains. The migration fails closed if historical owner, mailbox-projection, or tombstone mailbox-key rows contain non-ASCII addresses. Before the collision check, it removes an empty group primary or group alias when exactly one personal owner already holds that canonical address and any mailbox projection agrees with that owner. A group whose primary is one of those addresses is deleted only when it has no threads, messages, rules, or outbound logs and every remaining alias is superseded the same way. Remaining canonical collisions, inconsistent mailbox holders, and linked tombstones that identify a different mailbox address still fail closed. It then rewrites legacy owner, projection, and tombstone keys to the canonical lowercase form used by registry and retention lookups. It obtains the cutover locks with a bounded PostgreSQL lock timeout so a busy deployment fails atomically and can be retried instead of waiting indefinitely. Existing address-writing paths must claim the registry before mutation. PostgreSQL also retains compatibility triggers on the four legacy owner tables: a `BEFORE` trigger rejects non-ASCII values and canonicalizes the source row, while a deferred registry trigger treats a new writer's exact dual-write as an idempotent replay. Matching `BEFORE` triggers protect mailbox projections and tombstone retention keys. These triggers cover old application versions after migration commit and remain until a later deployment-floor audit proves no legacy writer or rollback image exists. A managed address cannot be reassigned by mailbox convenience helpers. Once assigned, it never returns to the generally available pool.

### Ownership epochs and visibility

Every managed message, thread, raw-object association, login token, operation payload, export, cursor, and grant is bound to an immutable ownership epoch. Current-holder pointers may be convenient projections but are not sufficient authorization. Inbound routing resolves a signed/versioned registry claim at receipt time and carries resource ID, epoch ID, and registry revision in the object namespace or authenticated metadata and queue event. Ingestion rejects a missing, stale, held, or retired claim rather than resolving an old address object against the current holder; backfill reuses the captured ingress identity and never infers an epoch from the address.

Nomination is Marketplace-only and does not disrupt the current epoch. On replacement acceptance, one expected-revision Mail command atomically freezes the old epoch, revokes its tokens/sessions/grants, and creates a new empty epoch. Old messages, threads, raw objects, cursors, exports, and operations are never relabeled for the new holder. The sealed old epoch is inaccessible to the replacement and is purged on its independently snapshotted retention deadline.

The final SSO exchange remains a Mail responsibility. Marketplace verifies the exact beneficiary/resource relation and requests a short-lived token; Mail stores it hash-only, binds it to stable Marketplace issuer/subject, resource, epoch, audience, expiry, and safe return path, consumes it atomically once, rechecks current lifecycle state, and then issues a resource-scoped session. The session carries or resolves to a session ID, subject, resource, epoch, managed-surface policy, expiry, and revocation version; every request validates those bindings instead of treating managed SSO as a legacy user-only JWT. Email-address matching is not an identity link.

### Durable outbound operations

Managed send/reply does not use the current synchronous ext-inbox contract. Mail durably accepts one operation ID and canonical request hash, stores one canonical authenticated envelope-encrypted blob containing the exact retry content and deterministic RFC822 representation, creates a deterministic Message-ID, and calls Resend outside database locks with a stable provider idempotency key.

```text
prepared -> dispatching -> accepted
                  |
                  +-> retryable / ambiguous -> reconciliation
                  `-> failed
```

Same operation and request returns the original state; changed request conflicts. A provider timeout after possible acceptance remains ambiguous. A lease takeover inside Resend's documented 24-hour idempotency window reuses the same key and may not create a new send. Mail must not redispatch after that window can have expired; it may resolve only from independently authenticated evidence correlated to the cross-service operation, such as a stored provider message ID or verified callback correlation. Because the current client learns the provider ID only from a successful response, a lost response with no correlated callback remains for review with reserved exposure. The provider-window deadline is snapshotted with the operation so adapter-policy changes cannot silently widen retries. Mail emits one content-free accepted-recipient fact when Resend accepts. Later delivery, bounce, and complaint state is operational evidence and does not change the original acceptance fact.

For managed sends, the encrypted canonical EML blob is durable before provider dispatch and also supplies retry content without a second full-content copy. The existing `deliver_and_archive` behavior—send first and best-effort archive—is retained for legacy callers until they are migrated, but is not sufficient for this contract. Retry-only key material is deleted after terminal durability; the epoch-bound EML archive is deleted by contractual purge.

### Managed retention and purge

The existing user thread-delete and `deleted_mail_messages` flow intentionally leaves raw EML available for later blob purge and allows backfill to restore an index. Managed contractual purge is different and must remove both the materialized index and canonical objects without permitting restoration.

At the purge deadline, Mail:

1. marks the epoch `purging` and denies content access;
2. revokes login tokens/sessions and pending operation permission;
3. inventories and deletes messages, threads, raw inbound/outbound EML, attachments within EML, encrypted operation payloads/keys, exports, and derived content;
4. walks an epoch-indexed manifest in bounded, resumable keyset batches, bulk-deletes objects, and repeats inventory until empty;
5. writes a compact content-free epoch purge watermark plus opaque identity/digest records only for unresolved exceptions, avoiding an unbounded replacement row for every deleted object;
6. marks the epoch purged only after relational and object deletion succeeds;
7. makes backfill reject purged epoch/object identities permanently.

The current `deleted_mail_messages` rows retain content metadata and therefore cannot serve as the final contractual purge record without a scrub/closure design. After purge, inbound for held/retired addresses is rejected or irrecoverably discarded and cannot accumulate recoverable content. Live deletion does not itself erase backups or upstream provider data; production retention, key destruction, and restore-time purge replay must be configured separately.

### Managed event privacy

Mail writes lifecycle and usage events transactionally with the authoritative change and publishes them at least once. Events may include opaque resource, epoch and operation IDs, revisions, timestamps, quantities, units, state, and bounded reason codes. They must not include addresses, recipients, senders, subject/body, headers, snippets, raw EML, attachment metadata, credentials, export keys or URLs, or raw provider errors. Marketplace deduplicates by stable event ID and immutable payload hash.

## Supported domains

| Env | Purpose |
| --- | --- |
| `MAIL_GROUP_DOMAIN` | Primary domain (default `bizs.dev`). Default domain for legacy CLI group lookups when the address has no `@`. |
| `MAIL_EXTRA_DOMAINS` | CSV of additional domains (e.g. `hysp.org,moe-team.com`). Same capabilities as the primary domain. |

All configured domains support user primary email, user aliases, mail groups, and group aliases. Operators add users via CLI or admin API; domains are listed in env (not self-service).

**Same-domain rules (all domains):**

| Action | Rule |
| --- | --- |
| User alias | Alias domain must equal the user's primary email domain. |
| Group alias | Alias domain must equal the group's primary email domain. |
| Group member | Member's primary email domain must equal the group's domain. |
| Create group (admin API / CLI) | Group address domain must equal the creating admin's (or CLI `--owner`) domain; owner becomes group owner. |

Authenticated clients can read supported domains from `GET /api/v1/config` (`primary_domain`, `supported_domains`).

**Outbound Resend keys:** Per-domain overrides use `RESEND_API_KEY__<DOMAIN>` (`.` and `-` → `_`, uppercased). For the primary domain only, if the override is unset, `RESEND_API_KEY` is used. Extra domains **must** set their own `RESEND_API_KEY__…`; there is no fallback to `RESEND_API_KEY`.

## Inbound pipeline (Pub/Sub + R2)

The processor subscribes to the configured queue backend. Each message must include a `type` attribute equal to `HYSP_MAIL_PUBSUB_MESSAGE_TYPE` (default `bizs_inbound_mail`). The message body is JSON, compatible with the bizs-app inbound notification shape:

| Field | Purpose |
| --- | --- |
| `envelopeTo` or `toAddress` | Recipient used to resolve the mailbox (`users.email`, `user_email_aliases.email`, `mail_groups.email`, or `mail_group_aliases.email`) |
| `envelopeFrom` | SMTP MAIL FROM; stored on `mail_messages.envelope_from` (inbound only) |
| `subject` | Subject line |
| `messageId` | RFC Message-ID for deduplication per user |
| `objectKey` | Object key of the raw `.eml` in R2 |
| `r2Bucket` or `bucket` | Bucket name (optional if `R2_INBOUND_BUCKET` is set in env) |
| `storedAtMs` | Optional received timestamp (ms since epoch) |
| `rawSize` | Raw object size in bytes |

The processor downloads the `.eml` via S3-compatible API (`boto3`) using `R2_*` settings, parses threading headers and plain text, then creates or updates an `email_threads` row and inserts a `mail_messages` row with `direction=inbound`.

**From fields (inbound):**

| DB column | Source | Use |
| --- | --- | --- |
| `from_address` | MIME `From:` header when `.eml` is parsed; otherwise Pub/Sub `envelopeFrom` | UI, thread participants, reply `To`, forward `Reply-To` |
| `envelope_from` | Pub/Sub `envelopeFrom` (SMTP MAIL FROM); nullable | Ops / bounce correlation; not exposed on normal user APIs |

After parsing, if `subject` or `messageId` were missing from the notification (e.g. admin backfill with empty `envelopeFrom`), they are filled from MIME headers. Admin backfill leaves `envelope_from` null when the notification has no envelope.

**Deploy / fix bad rows:** run Alembic migration, deploy processor, then optional `POST /api/v1/admin/backfill?overwrite=true` to re-import `from_address` from R2 `.eml` files.

**R2 object keys (Worker):** `{domain}/{canonical_handle}/{YYYY-MM-DD}/{from}/{storedAtMs}/{subject}-{rand}.eml`. The local-dev `.local` routing suffix only selects a Pub/Sub topic (`email-local-events`); it is **not** part of the R2 path.

**Admin backfill** (`POST /api/v1/admin/backfill`): Lists `.eml` keys from object storage and re-ingests them into `mail_messages`. Query parameters:

| Parameter | Purpose |
| --- | --- |
| `user_id` | Scope to one user's mailbox prefixes (mutually exclusive with `group_id`) |
| `group_id` | Scope to one group's mailbox prefixes |
| `since` / `until` | Optional inclusive UTC bounds on key timestamp (`storedAtMs` in path, else `YYYY-MM-DD` at UTC midnight) |
| `dry_run` | When `true`, only return counts (no fetch/ingest) |
| `overwrite` | When `true`, delete existing rows per key before re-import |
| `direction` | `inbound`, `outbound`, or `both` (default `both`) — which archives to scan |

With no `user_id` or `group_id`, scans the **entire bucket** for the selected direction(s). **Inbound** keys: `{domain}/{handle}/...`. **Mailbox outbound** keys: `outbound/{domain}/{handle}/...` (excludes `outbound/_system/`). Scoped backfill lists under the same prefixes per mailbox address (primary + aliases share handle path).

Inbound backfill passes `storedAtMs` from the object key into ingestion so `mail_messages.occurred_at` matches the original receipt time (same as live Pub/Sub ingest), not the sync wall clock.

By default only keys not yet stored are imported. With `overwrite=true`, existing rows for that key are removed first. Forwarding is disabled (`skip_forward`). Successful import sets `restored_at` on matching tombstones (see thread deletion). Admin UI (**Maintenance tools**, `/admin/maintenance`): **EML data sync** modal (direction selector; per-user/group dry-run, sync, overwrite; time presets).

### Object storage as canonical truth

**Invariant:** a live `mail_messages` row with `r2_object_key` set must have a corresponding object in storage. `mail_messages` is a materialized index; `.eml` blobs are the source of truth.

- **Delete thread** removes DB rows only; blobs remain until admin blob purge.
- **EML sync** rebuilds the index from blobs; marks matching `deleted_mail_messages` rows with `restored_at` so they leave the purge queue.
- **Blob purge** deletes storage objects only when no live `mail_messages` row references the same `(r2_bucket, r2_object_key)` and the tombstone is not already `restored_at`.

## Outbound

The API sends mail through Resend (`resend_client.ResendClient`) with a per-sender-domain API key (`hysp_mail.features.mailing.resend_keys`). Resend only accepts senders verified for that key’s account. Replies set `In-Reply-To` and `References` when prior `message_id` values exist.

### Outbound object storage (`outbound/`)

After every successful Resend send, hysp-mail builds an RFC822 `.eml` and uploads it to the same object-storage bucket as inbound mail (`R2_INBOUND_BUCKET` / `AZURE_BLOB_CONTAINER`). Keys use an `outbound/` prefix. Admin backfill can re-import **mailbox** outbound archives (`outbound/{domain}/{handle}/...`) into `mail_messages`; `outbound/_system/` is excluded.

| Kind | Path pattern | DB row |
| --- | --- | --- |
| Mailbox (compose, reply, rules, ext inbox) | `outbound/{domain}/{handle}/{YYYY-MM-DD}/{to}/{storedAtMs}/{subject}-{rand}.eml` | `mail_messages` with `r2_bucket` / `r2_object_key` |
| System (`verification`, `auto-forward`) | `outbound/_system/{kind}/{domain}/{YYYY-MM-DD}/{to}/{storedAtMs}/{subject}-{rand}.eml` | none |

- **Timing** — upload runs immediately after Resend returns; if storage fails, the API still succeeds and `r2_*` may stay null.
- **Disable** — `OUTBOUND_STORAGE_ENABLED=false` skips uploads (send unchanged).
- **Dates** — path date segments use **UTC** (`occurred_at`).
- **Attachments** — compose/reply (personal, group, ext inbox) accept optional `attachments[]` in JSON (`filename`, `content_type`, `content_base64`). Total decoded size is capped at **20MB** (`MAX_COMPOSE_ATTACHMENTS_TOTAL_BYTES`). Outbound `.eml` archives include MIME attachment parts; download APIs serve attachments from stored `.eml` for both inbound and outbound messages.

Implementation: `hysp_mail.features.mailing.send.deliver_and_archive` (all Resend call sites).

### Outbound source badges (`mail_messages.outbound_source`)

Outbound rows may carry an optional source tag for the web UI message header:

| Send path | `outbound_source` | `outbound_source_label` | UI badge |
| --- | --- | --- | --- |
| Web UI compose / reply (personal + group) | `NULL` | — | none |
| Smart Rules (`reply`, `forward`, `sendto`) | `smart_rule` | `email_rules.name` | **Rule** (tooltip = rule name) |
| Ext inbox API (`POST .../send`, `POST .../{id}/reply`) | `agent` | `sent_by` (e.g. `agent:my-ref`) | **Agent** (tooltip = `sent_by`) |

- Only **outbound** messages expose these fields in `MessageOut`; inbound is unchanged.
- **Historical mail is not backfilled** — migration `hysp020` adds columns only; existing rows stay `NULL` until re-sent.
- Outbound EML re-import (`features/maintenance/jobs/outbound_backfill`) may set `smart_rule` when `X-Hysp-Rule-Reply`, `X-Hysp-Rule-Forward`, or `X-Hysp-Rule-Sendto` is present (label optional).

**Personal thread replies** (`POST /api/v1/threads/{id}/reply`): the **From** header is chosen by `hysp_mail.features.mailing.identity.resolve_outbound_from`. Resolution order:

1. **Latest inbound** — If any inbound has `to_address` (normalized) equal to the user's primary `users.email` or a row in `user_email_aliases`, use that identity for **From**. The display name in **From** is: primary → `users.name` (may be empty → bare address only); **alias** → `user_email_aliases.display_name` if set, otherwise **bare address only** (the alias row does not fall back to `users.name`). **`MAIL_FROM` is not applied** in this case.

2. **Thread mailbox** — If step 1 finds no qualifying inbound (e.g. the thread is **outbound-only** after compose), use `email_threads.mailbox_id` → `mailboxes.normalized_address`, if that address is the user's primary or an owned alias (same identity as `POST /threads/compose` `from_identity`).

3. **Legacy** — Otherwise: if `MAIL_FROM` is set, it is used as the full **From** string; otherwise the primary email (with optional display name).

**Listing messages** (`GET /api/v1/threads/{id}/messages`) returns JSON `{ "messages": [...], "reply_from_address": "<email>" | null, "reply_from_display_name": "<string>" | null }`. `reply_from_address` is the normalized mailbox identity for the next reply (non-null when step 1 or 2 applies; `null` only when step 3 legacy applies). `reply_from_display_name` matches what the UI should show as the human-readable part of **From** for that identity (e.g. profile name for primary, `user_email_aliases.display_name` for an alias if set, otherwise `null` meaning “show address only”).

**New personal message** (`POST /api/v1/threads/compose`): Creates a personal `email_threads` row (with `mailbox_id` for `from_identity`) and sends the first outbound message via Resend. JSON body: `to` (comma- or semicolon-separated addresses), optional `cc` / `bcc`, `subject`, `text`, and `from_identity` (must be the user's primary email or an active alias). **From** uses the same display-name rules as personal reply: primary → `users.name`; alias → `user_email_aliases.display_name` or bare address. Returns `{ "thread_id", "message" }`.

**New group message** (`POST /api/v1/groups/{group_id}/compose`): Creates a group `email_threads` row (`group_id` set, no `mailbox_id`) and sends the first outbound message **from the group primary address or an optional alias**. **From** display name: primary → `mail_groups.name`; **alias** → `mail_group_aliases.display_name` if set, otherwise bare address only (no fallback to group name). Optional body field `from_identity` must be the group's `mail_groups.email` or a row in `mail_group_aliases` for that group; if omitted, the primary `group.email` is used. Requires a group role that can reply (owner/manager/member, not viewer). Body: `to` / optional `cc` / `bcc` / `subject` / `text`, optional `from_identity`. Returns `{ "thread_id", "message" }`.

**Group thread replies** (`POST /api/v1/groups/{group_id}/threads/{thread_id}/reply`): **From** is chosen by `hysp_mail.features.mailing.identity.resolve_group_outbound_from` when `from_identity` is omitted: use the latest inbound `to_address` if it matches the group primary or a group alias; otherwise the group primary. Optional JSON field `from_identity` overrides and must be the group primary or an owned group alias. Body: `text` and optional `from_identity` (`GroupReplyRequest`).

**Listing group messages** (`GET /api/v1/groups/{group_id}/threads/{thread_id}/messages`) returns `{ "messages": [...], "reply_from_address": "<email>", "reply_from_display_name": "<string>" | null }` — `reply_from_address` is the normalized identity for the next reply when `from_identity` is omitted; `reply_from_display_name` matches the intended display name for the reply UI (group name for primary, `mail_group_aliases.display_name` for an alias if set, else `null`).

### Thread deletion (local DB hard delete)

Before removing rows, the API writes a snapshot to **`deleted_mail_messages`** (tombstone) for each `mail_messages` row, preserving `r2_bucket` / `r2_object_key` and metadata for later blob purge. Then `hysp_mail.features.threads.delete.delete_thread_messages_and_row` deletes messages and the thread from Postgres. **Object storage is not deleted automatically** on user delete.

- **Personal** — `DELETE /api/v1/threads/{thread_id}`: same access as reading the thread (current holder of `mailboxes` via `assert_personal_thread_access`). Tombstone `deletion_source=user_thread`, `deleted_by_user_id` set. Response **204**.
- **Group** — `DELETE /api/v1/groups/{group_id}/threads/{thread_id}`: **owner or manager** (`MANAGE_ROLES`). Tombstone `deletion_source=group_thread`. Response **204**. Members and viewers receive **403** if they call it.

Until an admin runs **blob purge**, `.eml` files remain in the bucket. **EML data sync** (`direction=both`) can rebuild inbound and mailbox outbound `mail_messages` from storage after a thread delete. Tombstones with `restored_at` set are no longer eligible for purge.

### Admin: deleted mail blob purge

`POST /api/v1/admin/deleted-mail/purge` (admin only) scans **`deleted_mail_messages`** where `blob_purged_at` and `restored_at` are null. Query params mirror scoped backfill: optional `user_id` or `group_id` (mutually exclusive), `since` / `until` on tombstone `occurred_at`, and `dry_run` (default `true`). Before deleting each object, the service skips keys still referenced by a live `mail_messages` row (`skipped_live_reference`). Apply deletes objects via `object_store.delete_object` (R2 or Azure); 404 / NoSuchKey is treated as success. Tombstones with no `r2_object_key` / `r2_bucket` (typical of outbound that never archived) are marked `blob_purged_at` without a storage call so they leave the queue. Tombstone rows are retained; `blob_purged_at` is set on success. Admin UI (**Maintenance tools**): **Blob purge** modal (per-user/group dry-run and purge; purge all pending).

After purge, EML sync cannot re-import those keys (objects are gone).

### Admin: audit & logs

Admin UI at **`/admin/audit`** (legacy `/admin/operation-audit` redirects) has two tabs:

1. **Maintenance operations** — existing **`admin_operation_audits`** table: actor, timestamp, `operation` (`r2_backfill`, `personal_mail_orphans`, `deleted_mail_blob_purge`), `request_params` JSON, `result` JSON, `success`, optional `error_detail`, `duration_ms`. Dry-runs are logged.
   - `GET /api/v1/admin/operation-audits` — list with optional `operation`, `since` / `until`, `limit`, `offset`. For `r2_backfill`, the list response includes `eml_total` and up to 20 rows in `sample` (full `eml_entries` are omitted).
   - `GET /api/v1/admin/operation-audits/{id}/result/download` — download the full `result` JSON for an audit row (includes all stored `eml_entries`, up to 10k per run).
   - **`r2_backfill` result shape:** per-key rows in `eml_entries` (`object_key`, `direction`, `outcome`, optional `stored_at_ms`, `mail_message_id`, `error`); `eml_total` is the scanned count; `sample` is the first 20 rows; `eml_entries_capped` when the run exceeded the storage cap.

2. **System email log** — **`system_outbound_operation_logs`** records verification-code sends and inbound auto-forward outbound mail (not mailbox compose/rules). One row per send attempt (including Resend failures). Columns include `operation` (`verification` | `auto_forward`), `trigger`, `user_email`, optional `group_email`, `destination_email`, optional `inbound_message_id`, `send_success`, `storage_success`, `r2_object_key`, `error_detail`.
   - Triggers: `set_forwarding`, `resend_verification`, `inbound_personal`, `inbound_group_member`.
   - Written by `deliver_system_outbound` after Resend + best-effort EML archive (`outbound/_system/...`).
   - `GET /api/v1/admin/system-operation-logs` — list with optional `operation`, `user_id`, `group_id`, `since` / `until`, `limit`, `offset`.

Admin sidebar (site admin only): **User management** → **Group management** → **Audit & logs** (`/admin/audit`) → **Maintenance tools** (`/admin/maintenance`: Data Sync, blob purge, orphan prune).

## Inbound recipient routing

When a Pub/Sub message arrives, `_resolve_recipient` maps the envelope `To` address to exactly one mailbox using this priority order:

1. **Personal mailbox** — `envelope_to` matches an active row in `users.email` → message stored with `user_id` (ingest snapshot), `mailbox_id` pointing at the `mailboxes` row for the normalized address, and `mailboxes.current_user_id` updated to that user. Group threads do not use `mailboxes`.
2. **User alias** — no primary match, but `envelope_to` matches a row in `user_email_aliases.email` for an **active** user → same as personal (`user_id` of the alias owner). Inbound `mail_messages.to_address` stores the envelope recipient (the alias). Alias create/delete keeps `mailboxes` in sync.

### `mailboxes` and personal inbox visibility

The **`mailboxes`** table holds one row per **normalized** personal inbound address (`normalized_address` unique) and **`current_user_id`** (who currently holds that address for personal mail, or **NULL** when no one holds it). **`email_threads.mailbox_id`** and **`mail_messages.mailbox_id`** (personal) reference it; the row is **not** deleted when an alias is removed — **`current_user_id` is cleared** instead, so old threads for that address are no longer visible to anyone. **`UserEmailAlias`** remains the source of truth for user-configured aliases; `mailboxes` is updated on ingest, user creation, and alias CRUD.

Personal inbox listing and thread access (`GET /api/v1/threads`, thread messages, reply) use **`email_threads.mailbox_id` → `mailboxes.current_user_id`**: the current user sees a thread only if they are the **current holder** of that mailbox (not merely the ingest-time `user_id` snapshot). If **`current_user_id` is NULL**, the thread does not appear in any personal inbox. Group mail is unchanged (`group_id` only).

**Personal thread merging** — Ingestion and outbound backfill merge messages into an existing personal thread only when RFC `In-Reply-To` / `References` match a prior `message_id` **and** the referenced thread’s `mailbox_id` equals the current recipient mailbox. Cross-alias references (e.g. Smart Rule `sendto` delivered to the user’s primary while the rule ran on an alias thread) create a **separate** thread under the recipient mailbox. Group threads are unchanged (no `mailbox_id`; merge by `group_id` + RFC headers only).

3. **Group mailbox** — no user or alias match, but `envelope_to` matches an active row in `mail_groups.email` → message stored with `group_id`, visible to all group members.
4. **Group alias** — no prior match, but `envelope_to` matches a row in `mail_group_aliases.email` for an **active** `mail_groups` row → same as step 3 (`group_id` of that group). Inbound `mail_messages.to_address` stores the envelope recipient (the alias).
5. **Discard** — no match → message is dropped and logged.

Creating a **user** alias is rejected if the address is already used as another user's primary email, any group primary email, any user alias, or any **group** alias (`POST /api/v1/settings/aliases`). Creating a **group** alias uses the same global uniqueness rules (`POST /api/v1/groups/{group_id}/aliases`, owner or manager).

**Each message is stored once.** There is no fan-out to multiple mailboxes, even if an address conceptually belongs to more than one entity.

**User email forwarding** (settings → ingestion, not Smart Rules) runs after storage (best-effort, non-blocking):
- Personal mail: forwarded to the user's verified `UserForwardSettings.forward_email`, if configured.
- Group mail: forwarded to each group member who has a verified forward address.
- Outbound copies use header `X-Hysp-User-Forward: hysp-mail` and are **not** stored as `mail_messages` on the thread (external copy only). Bodies and inline images are built from the source `.eml` via `prepare_mime_forward` (same MIME-forward path as rule forward). Legacy `X-Auto-Forward` is still recognized on re-ingest.

### Admin: orphan personal threads (DB hygiene)

Separate from **R2 backfill** (`POST /api/v1/admin/backfill`). Admins may run **`POST /api/v1/admin/personal-mail-orphans`** with query `dry_run` (default `true`) to find **personal** threads (`group_id` null) that no longer have a valid claim:

- `mailbox_id` is null; or
- the referenced `mailboxes` row is missing; or
- `mailboxes.normalized_address` does not appear in `users.email` or `user_email_aliases.email`.

The endpoint returns counts and sample thread ids. With `dry_run=false`, it records tombstones for orphan thread messages, then deletes `mail_messages` and `email_threads` rows (in a transaction). This does not import from R2 or delete blobs.

### User API (aliases and inbox)

- `GET /api/v1/settings/aliases` — list the current user's aliases (any authenticated user). `POST` / `PATCH` / `DELETE` require **site admin** (`users.role == admin`) for the logged-in account. Domain must match the user's primary domain; global uniqueness enforced. Optional `display_name` on create. **`PATCH /api/v1/settings/aliases/{alias_id}`** — set or clear `display_name` (JSON body `{ "display_name": "<string>" | null }`; validated length/characters). Aliases without a display name send as **bare address** from that identity (compose/reply **From** does not use `users.name` for the alias).
- `GET /api/v1/threads?recipient=<email>` — optional filter: only threads whose **`email_threads.mailbox_id`** points at a `mailboxes` row with `normalized_address` equal to the normalized recipient (covers both inbound and outbound for that identity; used for inbox tabs: All vs primary vs each alias).

### Inbound attachments and inline images

**Parsing** (`hysp_mail/protocol/parse.py`, `mime_walk.py`, `inline_cid.py`):

- **Downloadable attachments** — MIME parts with `Content-Disposition: attachment`, or `inline` with a non-image filename (e.g. PDF), or a non-text part with a filename — **except** image parts whose `Content-ID` is referenced from HTML `cid:` src (those are inline). Stored in `mail_messages.attachment_meta` with stable 0-based indices. `has_attachments` is true only when this list is non-empty.
- **Inline images** — HTML `cid:` references resolve at display time: stored `html_body` keeps original `cid:` URLs (no ingest rewrite to `data:`). The Web UI fetches `GET .../messages/{message_id}/inline/{content_id}` and substitutes `blob:` URLs before rendering. Inline CID parts are **not** listed in `attachment_meta`.
- **Download** — `GET /api/v1/threads/{thread_id}/messages/{message_id}/attachments/{index}` (personal) and `GET /api/v1/groups/{group_id}/threads/{thread_id}/messages/{message_id}/attachments/{index}` (group) stream bytes from the stored `.eml` in R2/Azure. **Inline images** (by Content-ID): `GET .../messages/{message_id}/inline/{content_id}` on the same personal/group paths (inbound and outbound thread messages with archived `.eml`). Ext inbox: `GET /api/v1/ext/inbox/{email_id}/attachments/{index}` (unchanged JSON base64 shape).
- **Re-import stale rows** — After parser upgrades or R2 key migration, run scoped **Overwrite** backfill (`POST /api/v1/admin/backfill?overwrite=true` with mailbox + time range) to delete and re-ingest matching messages so `text_body`, `html_body`, and attachment fields pick up current parse rules.

### Group members

- **`GET/POST/PATCH/DELETE /api/v1/groups/{group_id}/members`** — Caller must be a group member. `GET` lists members for any member; `POST` / `PATCH` / `DELETE` require **owner or manager** (`MANAGE_ROLES`). Rank rules match `hysp_mail/routers/groups.py`: the actor may only manage members with **strictly lower** roles; cannot change or remove the **group owner**.
- **`GET/POST/PATCH/DELETE /api/v1/admin/groups/{group_id}/members`** — Requires **site admin** (`users.role == admin`); does **not** require group membership. Mutations use the same implementation with an **effective owner** role (same rank constraints: cannot remove the owner or change the owner’s role).

| | Group API | Admin API |
| --- | --- | --- |
| **Membership** | Required (caller must be in the group). | Not required. |
| **Site role** | Any member can `GET`; mutations need owner/manager. | `users.role == admin` only. |

The group inbox at `/groups/:groupId` uses the **group** API. **Group management** at `/groups/manage` uses the **admin** API for the members modal (alongside existing admin group/alias endpoints).

### Group aliases

- **Table** — `mail_group_aliases`: `group_id`, globally unique `email`, optional `display_name`, `created_at`. No `mailboxes` row; group threads remain keyed by `group_id` only.
- **API** — `GET /api/v1/groups/{group_id}/aliases` (any member with view access) lists aliases. `POST` / `PATCH` / `DELETE` require **owner or manager** (`MANAGE_ROLES`), same as member management. Optional `display_name` on create; **`PATCH .../aliases/{alias_id}`** with `{ "display_name": "<string>" | null }` updates it. Admin (`/api/v1/admin/groups/.../aliases`) supports the same fields including **`PATCH`** for `display_name`.
- **CLI** — `hysp-mail groups alias list|add|remove` (by group address).
- **Outbound** — `POST .../compose` and `POST .../threads/{id}/reply` accept optional `from_identity` (group primary or alias). Listing group messages returns `reply_from_address` and `reply_from_display_name` for the default next reply identity.

## Account delegation (impersonation)

Users can grant other **active** hysp-mail users permission to work their mailbox and group memberships. Grants are instant (no invite/accept). The grantor manages delegates in **`/settings`** (max **10** per account; no self-delegation). Site admins can also self-grant via **User management → Become delegate** for `role=user` accounts. Cross-domain delegates are allowed.

| API | Auth user | Notes |
| --- | --- | --- |
| `GET/POST/DELETE /api/v1/settings/delegations` | JWT (`sub`) | Grantor CRUD only |
| `POST /api/v1/admin/users/{id}/delegate-self` | Site admin JWT | Admin adds **themselves** as delegate of a `role=user` mailbox (not other admins). Same `account_delegations` row as Settings. |
| `GET /api/v1/admin/users` | Site admin JWT | Includes `i_am_delegate` for the calling admin |
| `GET /api/v1/auth/impersonation-targets` | JWT | Grantors who delegated to the caller |
| Mail + group routes (`/api/v1/threads`, `/api/v1/groups`, …) | **Effective** user | Optional header `X-Impersonate-User-Id` (grantor snowflake id); server verifies `account_delegations` row |
| `GET /api/v1/settings/aliases` | JWT user by default; effective user when client sends `X-Impersonate-User-Id` (inbox tabs / compose only) | `POST`/`PATCH`/`DELETE` aliases always JWT only |
| Settings forwarding, `/api/v1/auth/me`, `/api/v1/admin` | JWT only | Impersonation header rejected on admin (`403`) |

**Scope while impersonating:** Personal inbox and group membership behave as the grantor. Outbound mail is stored and sent as the grantor (no separate “acted by” field). **Not** included: grantor’s site-admin role, `/settings` for the grantor, or `/api/v1/admin`. Site admins impersonate only accounts that delegated to them (no blanket admin bypass); they can self-grant via **User management → Become delegate**.

**Frontend:** `sessionStorage` key `hysp_mail_impersonate_user_id`; header control **Impersonate** / **Exit**; one grantor at a time. Admin **Users** list offers **Become delegate** on active `role=user` rows.

## Unread state (personal + group)

Unread is **message-level** on `mail_messages.inbox_status` (same field the ext inbox / GIS API already uses). There is no per-user read table. A thread is unread when it has at least one **inbound** message with `inbox_status=unread`. Outbound rows default to `unread` in the schema and are **excluded** from counts and the thread flag.

| Action | Effect on inbound rows |
| --- | --- |
| Open thread (Web UI) | `unread` → `read`, sets `read_at` |
| Mark read | same as open |
| Mark unread | `read` or `replied` → `unread`, clears `read_at`; leaves `archived` |
| Ext inbox / GIS | may set `read` / `replied` / `archived` |

**Group mail is shared:** any member (including **viewer**) who marks a thread read/unread updates the same rows. One person opening the thread means the group has seen it.

**Do not backfill** historical inbound `unread` → `read`. That would empty GIS unread queues.

| API | Auth | Notes |
| --- | --- | --- |
| `GET /api/v1/inbox/unread-counts` | Effective user | `{ inbox_total, by_mailbox: [{address, count}], groups: [{group_id, unread_count}] }` |
| `GET /api/v1/threads` / `GET /api/v1/groups/{id}/threads` | Effective user | Each `ThreadSummary` includes `unread` |
| `POST /api/v1/threads/{id}/read-state` | Effective user | JSON `{ "unread": bool }`; 204 |
| `POST /api/v1/groups/{gid}/threads/{id}/read-state` | Effective user, any group role including viewer | same body; 204 |
| `GET /api/v1/auth/impersonation-targets` | JWT only | each target includes `unread_count` (grantor **personal** inbox only) |

Partial indexes: `ix_mail_msg_unread_personal` (`user_id`, `mailbox_id`) and `ix_mail_msg_unread_group` (`group_id`), both restricted to inbound `unread`.

## Auth

There is no self-service registration. Operators create users with:

`hysp-mail users create --email user@example.com`

Creating a user (CLI or admin API) ensures a **`mailboxes`** row exists for the primary email.

## Smart email rules

Users and group managers define ordered **rules** (`email_rules`): a natural-language **prompt**, one **action** per rule (`nop`, `reply`, `forward`, `sendto`), optional `forward_to` / `reply_prompt` / `sendto_prompt`, optional per-rule `llm_model` / `ocr_model` / `vision_model` / `image_classify_model` (site admin only in UI), `stop_on_match`, and `is_enabled`. Evaluation uses **hysp-llm-router** (`HYSP_LLM_ROUTER_BASE_URL`, `HYSP_LLM_ROUTER_API_KEY`). Default matching model is **`gpt-5.6-terra`** (`RULES_LLM_MODEL`); default OCR model is **`mistral-ocr-4-0`** (`RULES_OCR_MODEL`); default vision model is **`gpt-5.6-terra`** (`RULES_VISION_MODEL`); default image classify model is **`gpt-5.6-luna`** (`RULES_IMAGE_CLASSIFY_MODEL`) — env overrides the cluster default; per-rule values (site admins only) still win.

### Code layout

| Package | Role |
| --- | --- |
| ``hysp_mail/protocol/`` | Pure MIME/address utilities (no DB, no FastAPI) |
| ``hysp_mail/storage/`` | Object storage I/O (R2 / Azure) |
| ``hysp_mail/features/`` | Product feature modules (business logic) |
| ``hysp_mail/features/mailing/`` | Outbound identity, compose/reply, Resend send, EML archive |
| ``hysp_mail/features/threads/`` | Thread visibility, delete, preview, attachments, tombstones |
| ``hysp_mail/features/aliases/`` | Alias validation rules |
| ``hysp_mail/features/maintenance/`` | Admin backfill, blob purge, orphan prune; `jobs/` for batch work, `audit` / `system_log` for observability |
| ``hysp_mail/rules/`` | Smart Rules **domain** (Agent semantics) |
| `rules/context/` | Agent input: readable asset manifest, body trimming, user prompt assembly |
| `rules/agent/` | Single-rule tool loop (`evaluate_rule_match`) |
| `rules/capabilities/` | Boundary tools (`read_mail_attachment` → R2/OCR) |
| `rules/observability/` | `match_trace` collection and API display DTO |
| `rules/workflow/` | Per-message rule ordering, action execution, execution logs |
| ``hysp_mail/processor/`` | Worker runtime: inbound ingestion, MQ subscribe/publish |
| ``hysp_mail/processor/mq/`` | MQ transport (`gcp.py`, `azure.py`, `publish`, `subscribe`, `channels`) |
| ``hysp_mail/prompts/`` | Jinja2 matching prompts |

### Message queue (`processor/mq`)

`HYSP_MAIL_MQ_BACKEND` selects **`gcp_pubsub`** (default) or **`azure_servicebus`**. Inbound and rule-eval share the same backend; channel configs live in ``mq/channels.py``.

| Channel | GCP env | Azure env |
| --- | --- | --- |
| Inbound subscribe | `HYSP_MAIL_PUBSUB_PROJECT` + `HYSP_MAIL_PUBSUB_SUBSCRIPTION` | `AZURE_SB_INBOUND_TOPIC` + `AZURE_SB_INBOUND_SUBSCRIPTION` |
| Rule-eval publish | `HYSP_MAIL_PUBSUB_PROJECT` + `HYSP_MAIL_RULE_EVAL_TOPIC` | `AZURE_SB_RULE_EVAL_TOPIC` |
| Rule-eval subscribe | `HYSP_MAIL_PUBSUB_PROJECT` + `HYSP_MAIL_RULE_EVAL_SUBSCRIPTION` | `AZURE_SB_RULE_EVAL_TOPIC` + `AZURE_SB_RULE_EVAL_SUBSCRIPTION` |

Shared: `AZURE_SERVICEBUS_CONNECTION_STRING` (Azure only). Message types: inbound `HYSP_MAIL_PUBSUB_MESSAGE_TYPE`; rule-eval `HYSP_MAIL_RULE_EVAL_MESSAGE_TYPE`. Rule-eval Azure subscription uses **600s** lock renewal (long LLM eval).

Example topic names: `inbound-events` and `rule-eval`.

### Pipeline (two MQ stages)

1. **Inbound** — existing subscriber ingests mail (R2 `.eml`, `mail_messages`, optional **user forward**). On success it **publishes** a rule-eval message. It does **not** call the LLM.
2. **Rule-eval** — separate topic/subscription; subscriber loads the inbound row, runs enabled rules in `position` order, writes **`rule_execution_logs`**, and executes actions.

| Environment | Inbound subscription | Rule-eval topic | Rule-eval subscription |
| --- | --- | --- | --- |
| Dev (K8s) | `email-dev-events-subscription` | `hysp-mail-rule-eval-dev` | `hysp-mail-rule-eval-dev-subscription` |
| Local (Docker Compose) | `email-local-events-subscription` | `hysp-mail-rule-eval-local` | `hysp-mail-rule-eval-local-subscription` |

Rule-eval subscriptions use **`ack_deadline_seconds = 600`**. Local processor Pub/Sub env (inbound + rule-eval) lives in `docker/local.env` — use **local** subscription/topic names so laptops do not compete with the dev cluster.

**Triggers:** only the live inbound Pub/Sub callback publishes rule-eval. **Admin backfill**, **`hysp-mail dev simulate-inbound`**, and tests that call `_process_inbound_message` directly do **not** publish.

**User forward** (`user_forward_settings`, ingestion) and **rule forward** (`email_rules.forward_to`, rule-eval) are **independent systems**. User forward still runs during ingestion (before rule-eval is published) when the inbound message is not a hysp-mail loop-back (see Loop guard).

### LLM body context

Each rule has **`body_context_chars`** (default **200,000**; max **1,000,000**, matching ingest-time body storage in ``config/limits.py``). Only the email **body** sent to the LLM is capped; **From**, **To**, **Subject**, **Date**, and rule text are always included in full. **Forward** and **sendto** outbound delivery still use the full stored message body.

**Advanced rule fields** (`llm_model`, `ocr_model`, `vision_model`, `image_classify_model`, `body_context_chars`) are writable only by **site admins** (API strips them for other users; UI hides them under collapsed **Advanced configuration**).

**UI attachments vs rule readable assets** — Ingestion sets `has_attachments` / `attachment_meta` only for **downloadable** parts (see Inbound attachments). For **rule matching**, eval builds a separate **readable asset manifest** (eval-time, not stored): downloadable files (same indices as `attachment_meta`) plus **inline images** referenced as `cid:` in HTML (loaded from the stored `.eml`). UI 📎 semantics are unchanged. User rule text that says “attachment” / “no attachment” is interpreted as **downloadable files only**; inline images are content sources via the unified readable asset index.

When the manifest is non-empty, matching runs a **multi-round tool loop** with a single tool:

| Tool | Purpose |
| --- | --- |
| `read_mail_attachment({ index })` | Read extracted text for unified readable asset `index` (file or inline) |

The manifest is **preloaded in the user message** — there is no `list_mail_attachments` tool. Plain text / `.txt` / `.csv` / `.md` / etc. are UTF-8 decoded. **PDFs** go to **hysp-llm-router** `POST /v1/ocr` (per-rule `ocr_model`, default **`mistral-ocr-4-0`** / `RULES_OCR_MODEL`). **Images** (including inline) are auto-classified (per-rule `image_classify_model`, default **`gpt-5.6-luna`** / `RULES_IMAGE_CLASSIFY_MODEL`): **document** images → OCR (`ocr_model`); **non-document** images → vision describe (`vision_model`, default **`gpt-5.6-terra`** / `RULES_VISION_MODEL`) returning `kind: image_description` (description language follows the rule’s user-written `prompt`, defaulting to English when empty or unclear). Classify failures fall back to document/OCR. Other MIME types return `unsupported`. The outer agent loop and `read_mail_attachment` tool parameters (`index` only) are unchanged.

**Prompt templates** — Matching and image-routing prompts live under ``hysp_mail/prompts/`` as Jinja2 templates (`rule_match_system.jinja`, `rule_match_user.jinja`, `image_classify.jinja`, `image_describe.jinja`). ``prompts/loader.py`` renders them. User-written rule `prompt` stays minimal; `rule_match_system.jinja` defines content sufficiency, tool usage, security, and output schema. Image classify/describe prompts are separate templates (not Python string constants).

**HTML to LLM** — Sender-native `data:` inline images in HTML are stripped before LLM context (`[embedded image removed]`); `cid:` images are loaded via `read_mail_attachment` on manifest `kind=inline` entries.

Per **one rule evaluation** (one `rule_execution_log` row):

| Limit | Default | Meaning |
| --- | --- | --- |
| `RULES_TOOL_MAX_READS` | 20 | Max `read_mail_attachment` calls in that evaluation |
| `RULES_TOOL_MAX_ROUNDS` | 20 | Max matching LLM chat rounds (tool call → result → reply) |
| `RULES_MATCH_TIMEOUT_S` | 300 | Wall-clock cap for the whole evaluation |
| `RULES_MATCH_MAX_OUTPUT_TOKENS` | 32,768 | Max completion tokens per rule-match LLM call (`reply_text` / `sendto_*` included) |
| `RULES_ATTACHMENT_MAX_BYTES` | 10 MiB | Per-attachment byte cap before read/OCR |
| `RULES_ATTACHMENT_TEXT_MAX_CHARS` | 200,000 | Truncation after decode/OCR/vision (tool result to LLM); batched PDF OCR stops when reached |
| `RULES_OCR_TIMEOUT_S` | 600 | Wall-clock cap per PDF OCR batch or document-image `call_ocr` |
| `RULES_IMAGE_CLASSIFY_TIMEOUT_S` | 60 | Wall-clock cap per image classify (`call_llm` multimodal JSON) |
| `RULES_VISION_TIMEOUT_S` | 120 | Wall-clock cap per non-document image vision describe |
| `OCR_MAX_PAGES_PER_REQUEST` | 30 | Upstream Mistral OCR limit per request; longer PDFs are split automatically (``pdf_ocr.py``) |

Internal HTTP (R2 fetch, OCR) is not separately capped beyond size/timeout. **`match_trace`** (JSONB on `rule_execution_logs`) records per-step metadata (`llm_request`, `llm_finish`, `tool_call`, `tool_result`, `match_parse`, `limit_hit`) — not full OCR text, but includes **`content_preview`** (truncated excerpt) on `tool_result` and final `llm_finish` assistant messages for debugging. `llm_raw_response` still stores only the final structured `RuleMatchResult` JSON. The rules log UI expands rows with trace steps when present.

**`llm_request` step fields** (stored internally) — besides `message_count`: `is_initial`, `role_counts`, `context_chars`, `body_chars` (round 1), `tools_enabled`, `tool_reads_so_far`, `readable_asset_count`, `readable_assets` (index/kind/filename/size).

**API / UI display** — Execution log and replay APIs do **not** return raw step JSON. ``rules/observability/trace_display.py`` converts stored `match_trace` to **`MatchTraceDisplay`**: each step has a one-line `summary` and `blocks` (`heading`, `kv`, `list`, `preview` with plain text only). The Web UI renders blocks with React + CSS (no `innerHTML`, no `JSON.stringify`).

Emails **without** readable assets use a single structured LLM call (no tools); `match_trace` has `attachments_enabled: false`.

### Actions

- **`nop`** — log only when matched.
- **`reply`** — LLM may return `reply_text`; sent via Resend with `In-Reply-To` / `References` and header `X-Hysp-Rule-Reply: hysp-mail`; an **outbound `mail_messages`** row is stored (same as manual reply).
- **`forward`** — Resend to `forward_to` with the **original** inbound subject and body from the source `.eml` (HTML keeps `cid:` refs; inline images sent as Resend `content_id` attachments; downloadable files attached). Header `X-Hysp-Rule-Forward: hysp-mail`; `Reply-To` set to the original sender; an **outbound `mail_messages`** row is stored on the same thread (same persistence model as `reply` / compose). Implementation: `features/mailing/forward_bodies.py` (`prepare_mime_forward`).
- **`sendto`** — Resend to `forward_to` with LLM-generated plain-text body (`sendto_text`) and subject (`sendto_subject`, falling back to the inbound subject if empty), guided by optional `sendto_prompt`; header `X-Hysp-Rule-Sendto: hysp-mail`; same outbound persistence as `forward`.

Idempotency: at most one successful action per `(mail_message_id, rule_id)` (partial unique index on logs).

### Loop guard (inbound)

If a message was already sent by hysp-mail as **user forward**, **rule forward**, or **rule sendto**, re-ingestion must not re-trigger automation:

| Outbound kind | Resend header | On re-ingest |
| --- | --- | --- |
| User forward (ingestion) | `X-Hysp-User-Forward` (legacy `X-Auto-Forward`) | Skip user forward; do not publish rule-eval |
| Rule reply (rule engine) | `X-Hysp-Rule-Reply` | Skip user forward; do not publish rule-eval |
| Rule forward (rule engine) | `X-Hysp-Rule-Forward` | Skip user forward; do not publish rule-eval |
| Rule sendto (rule engine) | `X-Hysp-Rule-Sendto` | Skip user forward; do not publish rule-eval |

Detection is via `.eml` parse (`parse_eml` → `ParsedEmail.is_auto_forwarded`). The inbound row is still stored (visible in UI); only side effects are suppressed.

### HTTP API

Prefix **`/api/v1/settings/email-rules`**: list/create/update/delete/reorder rules; **`GET /logs`** with `owner_filter=all|personal|group` (optional `group_id`), merged timeline **newest first**; optional `thread_id` for UI links. Personal rules use the effective user (including impersonation). Group rules require **owner or manager**.

**`POST /logs/{log_id}/replay`** — **site admin only** (not available under impersonation). Dry-run: re-runs LLM rule matching for the log’s `mail_message_id` and **current** `email_rules` row (`rule_id` on the log). Returns `matched`, `reasoning`, optional `reply_text` / `sendto_*`, `match_trace`, `llm_raw_response`, and `elapsed_ms`. Does **not** write `rule_execution_logs` or execute actions. May take up to `RULES_MATCH_TIMEOUT_S` (default 300s). Returns **409** if the rule was deleted (`rule_id` null).

### CLI

`hysp-mail dev publish-rule-eval <mail_message_id>` — publish a rule-eval job for an existing inbound row (local debugging).
