import { ReactNode } from "react";
import { getApiUrl } from "../config";

const BIZS_LOGO = "https://res.bizs.app/web/icon/webp/main.webp";
const PREFIX = "/api/v1/ext/inbox";

type Method = "GET" | "POST" | "PATCH";

function MethodBadge({ method }: { method: Method }) {
  const styles: Record<Method, string> = {
    GET: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400",
    POST: "bg-blue-500/15 text-blue-600 dark:text-blue-400",
    PATCH: "bg-amber-500/15 text-amber-600 dark:text-amber-400",
  };
  return (
    <span
      className={`inline-block min-w-[3.4rem] text-center rounded-md px-2 py-0.5 text-xs font-bold font-mono tracking-wide ${styles[method]}`}
    >
      {method}
    </span>
  );
}

function Code({ children }: { children: ReactNode }) {
  return (
    <code className="rounded bg-secondary px-1.5 py-0.5 font-mono text-[0.85em] text-foreground">
      {children}
    </code>
  );
}

function CodeBlock({ label, children }: { label: string; children: string }) {
  return (
    <div className="my-4 overflow-hidden rounded-xl border border-border bg-card">
      <div className="border-b border-border bg-secondary/50 px-4 py-2 text-[0.7rem] font-semibold uppercase tracking-wide text-label">
        {label}
      </div>
      <pre className="overflow-x-auto p-4 text-[0.82rem] leading-relaxed">
        <code className="font-mono text-foreground">{children}</code>
      </pre>
    </div>
  );
}

function Table({ head, rows }: { head: string[]; rows: ReactNode[][] }) {
  return (
    <div className="my-4 overflow-x-auto rounded-xl border border-border">
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b border-border bg-secondary/50 text-left text-label">
            {head.map((h) => (
              <th
                key={h}
                className="whitespace-nowrap px-4 py-2.5 font-semibold"
              >
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((cells, i) => (
            <tr
              key={i}
              className="border-b border-border/60 last:border-b-0 align-top"
            >
              {cells.map((c, j) => (
                <td key={j} className="px-4 py-2.5 text-foreground">
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Section({
  id,
  title,
  children,
}: {
  id?: string;
  title: string;
  children: ReactNode;
}) {
  return (
    <section id={id} className="mt-12 scroll-mt-24">
      <h2 className="font-display text-xl font-bold text-heading">{title}</h2>
      <div className="mt-3">{children}</div>
    </section>
  );
}

function Endpoint({
  id,
  method,
  path,
  children,
}: {
  id: string;
  method: Method;
  path: string;
  children: ReactNode;
}) {
  return (
    <section
      id={id}
      className="mt-10 scroll-mt-24 border-t border-border pt-8 first:border-t-0"
    >
      <div className="flex items-center gap-3">
        <MethodBadge method={method} />
        <code className="font-mono text-base text-heading">{path}</code>
      </div>
      <div className="mt-3">{children}</div>
    </section>
  );
}

export default function DocsPage() {
  const base = getApiUrl();
  const fullBase = `${base}${PREFIX}`;

  return (
    <div className="min-h-screen bg-background text-foreground">
      {/* Header */}
      <header className="sticky top-0 z-10 border-b border-border bg-header/80 backdrop-blur">
        <div className="mx-auto flex max-w-4xl items-center gap-3 px-6 py-4">
          <img
            src={BIZS_LOGO}
            alt="Bizs"
            className="h-8 w-8 rounded-lg shadow-sm"
          />
          <div className="flex flex-col leading-tight">
            <span className="font-display text-base font-extrabold text-heading">
              <span className="text-primary">Bizs</span> Agent Mail
            </span>
            <span className="text-xs font-medium text-label">
              API reference
            </span>
          </div>
          <a
            href="/login"
            className="ml-auto rounded-lg px-3 py-1.5 text-sm font-semibold text-link hover:text-link-hover"
          >
            Sign in →
          </a>
        </div>
      </header>

      <main className="mx-auto max-w-4xl px-6 pb-24 pt-8">
        {/* Hero */}
        <span className="inline-block rounded-full bg-nav-active px-3 py-1 text-xs font-semibold text-nav-active-fg">
          Agent Mail · API
        </span>
        <h1 className="mt-4 font-display text-3xl font-extrabold tracking-tight text-heading sm:text-4xl">
          Inbox API — read, send, and reply from your agent
        </h1>
        <p className="mt-4 max-w-2xl text-base leading-relaxed text-muted-foreground">
          A small REST API scoped to a single mailbox. Authenticate with a{" "}
          <Code>bk_</Code> key, then list inbound mail, fetch threads, send new
          email, reply in-thread, and download attachments — all as JSON.
        </p>

        {/* Quick facts */}
        <div className="mt-8 grid gap-3 sm:grid-cols-2">
          {[
            ["Base URL", base],
            ["Prefix", PREFIX],
            ["Auth header", "X-API-Key: bk_…"],
            ["Format", "application/json"],
          ].map(([label, value]) => (
            <div
              key={label}
              className="rounded-xl border border-border bg-card px-4 py-3"
            >
              <div className="text-[0.7rem] font-semibold uppercase tracking-wide text-label">
                {label}
              </div>
              <code className="mt-1 block break-all font-mono text-sm text-foreground">
                {value}
              </code>
            </div>
          ))}
        </div>

        {/* Authentication */}
        <Section id="auth" title="Authentication">
          <p className="text-muted-foreground">
            Every request carries your mailbox key in the <Code>X-API-Key</Code>{" "}
            header. Keys start with <Code>bk_</Code>. Create one in Settings, on
            the Account tab, under Personal API keys. Leave send off for a
            read-only key, or turn send on for <Code>email:write</Code>. A key
            belongs to exactly one mailbox and only ever sees that mailbox's
            mail.
          </p>
          <CodeBlock label="Request header">
            {`X-API-Key: bk_xxxxxxxxxxxxxxxxxxxxxxxx`}
          </CodeBlock>

          <h3 className="mt-6 font-display text-base font-semibold text-heading">
            Scopes
          </h3>
          <p className="mt-1 text-muted-foreground">
            Each key carries scopes. Read endpoints require{" "}
            <Code>email:read</Code>; sending, replying, and status changes
            require <Code>email:write</Code>. A missing scope returns{" "}
            <Code>403</Code>.
          </p>
          <Table
            head={["Scope", "Grants"]}
            rows={[
              [
                <Code>email:read</Code>,
                "List & fetch inbound mail, threads, and attachments",
              ],
              [
                <Code>email:write</Code>,
                "Send new mail, reply, update message status",
              ],
            ]}
          />

          <h3 className="mt-6 font-display text-base font-semibold text-heading">
            Errors
          </h3>
          <Table
            head={["Status", "Meaning"]}
            rows={[
              [
                <Code>400</Code>,
                "Bad request — invalid body, attachment, or from_handle",
              ],
              [<Code>401</Code>, "Missing or invalid API key"],
              [<Code>403</Code>, "Key is valid but missing the required scope"],
              [<Code>404</Code>, "Email or thread not found in this mailbox"],
            ]}
          />
        </Section>

        {/* Endpoint index */}
        <Section id="endpoints" title="Endpoints">
          <p className="text-muted-foreground">
            All paths are relative to <Code>{fullBase}</Code>.
          </p>
          <div className="mt-4 overflow-hidden rounded-xl border border-border">
            {(
              [
                ["GET", "/", "List inbound emails", "list-inbox"],
                ["GET", "/{email_id}", "Get one inbound email", "get-email"],
                ["PATCH", "/{email_id}", "Update email status", "patch-status"],
                ["GET", "/threads", "List threads", "list-threads"],
                [
                  "GET",
                  "/threads/{thread_id}",
                  "Get a thread with messages",
                  "get-thread",
                ],
                ["POST", "/send", "Send a new email", "send"],
                ["POST", "/{email_id}/reply", "Reply in-thread", "reply"],
                [
                  "GET",
                  "/{email_id}/attachments/{index}",
                  "Download an attachment",
                  "attachment",
                ],
              ] as [Method, string, string, string][]
            ).map(([method, path, desc, anchor]) => (
              <a
                key={anchor}
                href={`#${anchor}`}
                className="flex items-center gap-3 border-b border-border/60 px-4 py-2.5 last:border-b-0 hover:bg-nav-hover-bg"
              >
                <MethodBadge method={method} />
                <code className="font-mono text-sm text-foreground">
                  {path}
                </code>
                <span className="ml-auto hidden text-sm text-muted-foreground sm:block">
                  {desc}
                </span>
              </a>
            ))}
          </div>
        </Section>

        {/* GET / */}
        <Endpoint id="list-inbox" method="GET" path="/">
          <p className="text-muted-foreground">
            List inbound emails, newest first. Returns lightweight briefs.
          </p>
          <h3 className="mt-5 font-display text-base font-semibold text-heading">
            Query parameters
          </h3>
          <Table
            head={["Param", "Type", "Default", "Notes"]}
            rows={[
              [
                <Code>status</Code>,
                "string",
                "—",
                <>
                  Filter by <Code>unread</Code>, <Code>read</Code>,{" "}
                  <Code>replied</Code>, <Code>archived</Code>
                </>,
              ],
              [
                <Code>handle</Code>,
                "string",
                "—",
                "Filter by recipient handle (alias / local-part)",
              ],
              [
                <Code>include_spam</Code>,
                "bool",
                <Code>false</Code>,
                "Include messages flagged as spam",
              ],
              [
                <Code>offset</Code>,
                "int",
                <Code>0</Code>,
                "Pagination offset (≥ 0)",
              ],
              [<Code>limit</Code>, "int", <Code>20</Code>, "Page size, 1–100"],
            ]}
          />
          <CodeBlock label="Request">
            {`curl "${fullBase}/?status=unread&limit=20" \\
  -H "X-API-Key: bk_xxxxxxxxxxxx"`}
          </CodeBlock>
          <CodeBlock label="Response 200">
            {`{
  "emails": [
    {
      "id": "1842713005194842112",
      "email_handle": "support",
      "from_address": "customer@acme.com",
      "subject": "Refund on order #10482",
      "status": "unread",
      "is_spam": false,
      "has_attachments": true,
      "received_at": "2026-07-10T14:03:11Z"
    }
  ]
}`}
          </CodeBlock>
        </Endpoint>

        {/* GET /{email_id} */}
        <Endpoint id="get-email" method="GET" path="/{email_id}">
          <p className="text-muted-foreground">
            Fetch a single inbound email with its full body and attachment
            metadata.
          </p>
          <CodeBlock label="Request">
            {`curl "${fullBase}/1842713005194842112" \\
  -H "X-API-Key: bk_xxxxxxxxxxxx"`}
          </CodeBlock>
          <CodeBlock label="Response 200">
            {`{
  "email": {
    "id": "1842713005194842112",
    "business_id": "990233417",
    "thread_id": "1842713005190000000",
    "email_handle": "support",
    "from_address": "customer@acme.com",
    "to_address": "support@yourco.bizs.dev",
    "subject": "Refund on order #10482",
    "message_id": "<abc@acme.com>",
    "text_body": "Hi, I'd like a refund…",
    "has_attachments": true,
    "attachment_meta": [
      { "filename": "receipt.pdf", "content_type": "application/pdf", "size": 84213 }
    ],
    "status": "unread",
    "is_spam": false,
    "spam_reason": null,
    "received_at": "2026-07-10T14:03:11Z",
    "created_at": "2026-07-10T14:03:12Z"
  }
}`}
          </CodeBlock>
        </Endpoint>

        {/* PATCH /{email_id} */}
        <Endpoint id="patch-status" method="PATCH" path="/{email_id}">
          <p className="text-muted-foreground">
            Update the read/workflow status of an inbound email. Requires{" "}
            <Code>email:write</Code>.
          </p>
          <CodeBlock label="Request">
            {`curl -X PATCH "${fullBase}/1842713005194842112" \\
  -H "X-API-Key: bk_xxxxxxxxxxxx" \\
  -H "Content-Type: application/json" \\
  -d '{ "status": "read" }'`}
          </CodeBlock>
          <p className="text-sm text-muted-foreground">
            Allowed values: <Code>unread</Code>, <Code>read</Code>,{" "}
            <Code>replied</Code>, <Code>archived</Code>. Returns{" "}
            <Code>{`{"email": …}`}</Code> — the same inbound shape as GET{" "}
            <Code>{"/{email_id}"}</Code>.
          </p>
        </Endpoint>

        {/* GET /threads */}
        <Endpoint id="list-threads" method="GET" path="/threads">
          <p className="text-muted-foreground">
            List conversation threads, most recent activity first.
          </p>
          <h3 className="mt-5 font-display text-base font-semibold text-heading">
            Query parameters
          </h3>
          <Table
            head={["Param", "Type", "Default", "Notes"]}
            rows={[
              [
                <Code>handle</Code>,
                "string",
                "—",
                "Filter by recipient handle",
              ],
              [
                <Code>offset</Code>,
                "int",
                <Code>0</Code>,
                "Pagination offset (≥ 0)",
              ],
              [<Code>limit</Code>, "int", <Code>20</Code>, "Page size, 1–100"],
            ]}
          />
          <CodeBlock label="Response 200">
            {`{
  "threads": [
    {
      "id": "1842713005190000000",
      "business_id": "990233417",
      "subject": "Refund on order #10482",
      "participants": ["customer@acme.com", "support@yourco.bizs.dev"],
      "last_activity_at": "2026-07-10T14:05:52Z",
      "message_count": 3,
      "status": "active"
    }
  ]
}`}
          </CodeBlock>
        </Endpoint>

        {/* GET /threads/{thread_id} */}
        <Endpoint id="get-thread" method="GET" path="/threads/{thread_id}">
          <p className="text-muted-foreground">
            Fetch a thread and its messages in order. Each message is tagged{" "}
            <Code>inbound</Code> or <Code>outbound</Code>.
          </p>
          <CodeBlock label="Response 200">
            {`{
  "thread": {
    "id": "1842713005190000000",
    "business_id": "990233417",
    "subject": "Refund on order #10482",
    "participants": ["customer@acme.com", "support@yourco.bizs.dev"],
    "last_activity_at": "2026-07-10T14:05:52Z",
    "message_count": 3,
    "status": "active"
  },
  "messages": [
    { "direction": "inbound",  "message": { "id": "…", "from_address": "customer@acme.com", "text_body": "…" } },
    { "direction": "outbound", "message": { "id": "…", "to_address": "customer@acme.com", "sent_by": "agent:acme_slug", "text_body": "…" } }
  ]
}`}
          </CodeBlock>
        </Endpoint>

        {/* POST /send */}
        <Endpoint id="send" method="POST" path="/send">
          <p className="text-muted-foreground">
            Send a brand-new email (starts a new thread). Requires{" "}
            <Code>email:write</Code>. Responds <Code>201</Code>.
          </p>
          <h3 className="mt-5 font-display text-base font-semibold text-heading">
            Body
          </h3>
          <Table
            head={["Field", "Type", "Required", "Notes"]}
            rows={[
              [<Code>to</Code>, "string", "yes", "Recipient address"],
              [<Code>subject</Code>, "string", "yes", "Subject line"],
              [<Code>text_body</Code>, "string", "yes", "Plain-text body"],
              [<Code>html_body</Code>, "string", "no", "Optional HTML body"],
              [
                <Code>from_handle</Code>,
                "string",
                "no",
                <>
                  Send as an alias/handle you own (e.g. <Code>support</Code>).
                  Unknown handle → <Code>400</Code>
                </>,
              ],
              [
                <Code>attachments</Code>,
                "array",
                "no",
                <>
                  See{" "}
                  <a
                    className="text-link hover:text-link-hover"
                    href="#attachments-fmt"
                  >
                    attachments
                  </a>
                  . Up to 20 files, 20&nbsp;MB total
                </>,
              ],
            ]}
          />
          <CodeBlock label="Request">
            {`curl -X POST "${fullBase}/send" \\
  -H "X-API-Key: bk_xxxxxxxxxxxx" \\
  -H "Content-Type: application/json" \\
  -d '{
    "to": "customer@acme.com",
    "subject": "Your refund is on the way",
    "text_body": "Hi — we processed your refund for order #10482.",
    "from_handle": "support"
  }'`}
          </CodeBlock>
          <CodeBlock label="Response 201">
            {`{
  "email": {
    "id": "1842713119480000512",
    "business_id": "990233417",
    "thread_id": "1842713119470000000",
    "email_handle": "support",
    "from_address": "support@yourco.bizs.dev",
    "to_address": "customer@acme.com",
    "subject": "Your refund is on the way",
    "text_body": "Hi — we processed your refund for order #10482.",
    "html_body": null,
    "has_attachments": false,
    "attachment_meta": null,
    "status": "sent",
    "sent_by": "agent:acme_slug",
    "sent_at": "2026-07-10T14:20:03Z",
    "created_at": "2026-07-10T14:20:03Z"
  }
}`}
          </CodeBlock>
          <p className="text-sm text-muted-foreground">
            <Code>sent_by</Code> is <Code>agent:{"{external_ref}"}</Code>, or
            the primary mailbox local-part when no external ref is set — not the{" "}
            <Code>from_handle</Code>.
          </p>
        </Endpoint>

        {/* POST /{email_id}/reply */}
        <Endpoint id="reply" method="POST" path="/{email_id}/reply">
          <p className="text-muted-foreground">
            Reply to an inbound email in the same thread. From-address and
            subject are derived from the original. Requires{" "}
            <Code>email:write</Code>. Responds <Code>201</Code> with{" "}
            <Code>{`{"email": …}`}</Code> (same outbound shape as send). Marks
            the original inbound as <Code>replied</Code>.
          </p>
          <h3 className="mt-5 font-display text-base font-semibold text-heading">
            Body
          </h3>
          <Table
            head={["Field", "Type", "Required", "Notes"]}
            rows={[
              [
                <Code>text_body</Code>,
                "string",
                "yes",
                "Plain-text reply body",
              ],
              [<Code>html_body</Code>, "string", "no", "Optional HTML body"],
              [
                <Code>attachments</Code>,
                "array",
                "no",
                <>
                  See{" "}
                  <a
                    className="text-link hover:text-link-hover"
                    href="#attachments-fmt"
                  >
                    attachments
                  </a>
                </>,
              ],
            ]}
          />
          <CodeBlock label="Request">
            {`curl -X POST "${fullBase}/1842713005194842112/reply" \\
  -H "X-API-Key: bk_xxxxxxxxxxxx" \\
  -H "Content-Type: application/json" \\
  -d '{ "text_body": "Thanks for reaching out — your refund is processed." }'`}
          </CodeBlock>
        </Endpoint>

        {/* GET attachment */}
        <Endpoint
          id="attachment"
          method="GET"
          path="/{email_id}/attachments/{index}"
        >
          <p className="text-muted-foreground">
            Download a single attachment by its zero-based index. Content is
            returned base64-encoded in JSON.
          </p>
          <CodeBlock label="Response 200">
            {`{
  "filename": "receipt.pdf",
  "content_type": "application/pdf",
  "content_base64": "JVBERi0xLjcNCiXi48/T…"
}`}
          </CodeBlock>
        </Endpoint>

        {/* Attachments format */}
        <Section id="attachments-fmt" title="Sending attachments">
          <p className="text-muted-foreground">
            On <Code>send</Code> and <Code>reply</Code>, pass an{" "}
            <Code>attachments</Code> array. Each item is base64-encoded. Limits:
            up to <strong>20 files</strong> and <strong>20&nbsp;MB</strong>{" "}
            total per message.
          </p>
          <CodeBlock label="attachments item">
            {`{
  "filename": "invoice.pdf",
  "content_type": "application/pdf",
  "content_base64": "JVBERi0xLjcN…"
}`}
          </CodeBlock>
        </Section>

        <footer className="mt-16 border-t border-border pt-6 text-sm text-muted-foreground">
          Part of{" "}
          <a
            href="https://bizs.dev"
            target="_blank"
            rel="noopener noreferrer"
            className="text-link hover:text-link-hover"
          >
            Bizs.dev
          </a>
        </footer>
      </main>
    </div>
  );
}
