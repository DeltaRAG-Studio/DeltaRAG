"""Built-in synthetic documents and relevance judgments."""

from typing import Any

# A small, self-contained suite so the page works offline and on a fresh install.
# Documents deliberately overlap in vocabulary and one answer needs two sections.
CORE_DOCS: list[dict[str, Any]] = [
    {
        "external_id": "handbook/rollout.md",
        "title": "Release rollout handbook",
        "content": (
            "# Release rollout handbook\n\n"
            "## Blue-green cutover\n\n"
            "We deploy to the green fleet, shift 10% of traffic for fifteen minutes, then "
            "complete the cutover once error budgets hold. Rollback is a single DNS weight change.\n\n"
            "## Rollback drill\n\n"
            "Every quarter the on-call engineer reverts the release tag, drains the embedding "
            "queue and replays the migration. The drill must finish inside 30 minutes.\n"
        ),
    },
    {
        "external_id": "handbook/oncall.md",
        "title": "On-call rotation",
        "content": (
            "# On-call rotation\n\n"
            "Primary rotation is one week, starting Tuesday 10:00 local time. Handover notes "
            "live in the incident channel. Escalation after 15 minutes goes to the platform lead.\n\n"
            "## Paging policy\n\n"
            "Sev-1 pages immediately, Sev-2 waits ten minutes, Sev-3 is a ticket. Never page "
            "for a single failed health check.\n"
        ),
    },
    {
        "external_id": "finance/pricing.md",
        "title": "Enterprise pricing",
        "content": (
            "# Enterprise pricing\n\n"
            "## Seats\n\n"
            "The enterprise plan includes 250 seats; additional seats are billed annually at "
            "the contracted rate. Seats are counted per active workspace member.\n\n"
            "## Overage\n\n"
            "Overage is billed monthly. The 2026 rate card replaces the 2025 rate card on "
            "January 1st; contracts signed earlier keep the old rate until renewal.\n"
        ),
    },
    {
        "external_id": "finance/refunds.md",
        "title": "Refund policy",
        "content": (
            "# Refund policy\n\n"
            "Annual plans can be refunded pro rata within 30 days of purchase. Monthly plans "
            "are not refundable. Overage charges are exempt from refunds.\n"
        ),
    },
    {
        "external_id": "security/data-retention.md",
        "title": "Data retention",
        "content": (
            "# Data retention\n\n"
            "Deleted documents move to cold history for 90 days before purge. Audit logs are "
            "kept for 400 days. Customer-managed keys rotate every 180 days.\n"
        ),
    },
    {
        "external_id": "security/access.md",
        "title": "Access control model",
        "content": (
            "# Access control model\n\n"
            "Three roles exist: admin, member and viewer. Knowledge bases additionally grant "
            "per-collection read or write. API keys carry explicit scopes and are bound to one "
            "workspace; they never inherit administrator rights.\n"
        ),
    },
    {
        "external_id": "product/prism.md",
        "title": "Prism login",
        "content": (
            "# Prism login\n\n"
            "The sign-in screen renders a triangular glass prism and an ASCII light beam. "
            "Sign-in and sign-up share one form: an unknown email is offered account creation "
            "after the terms are accepted.\n"
        ),
    },
    {
        "external_id": "product/editor.md",
        "title": "Document editor",
        "content": (
            "# Document editor\n\n"
            "Markdown and plain-text documents can be edited in the browser. Drafts autosave "
            "locally every 20 seconds; submitting writes a new version into the knowledge base. "
            "AI assist can polish, expand, translate or outline the selection.\n"
        ),
    },
    {
        "external_id": "product/sharing.md",
        "title": "Conversation sharing",
        "content": (
            "# Conversation sharing\n\n"
            "A conversation can be shared with the current workspace, with selected workspaces, "
            "or publicly. Public links are read-only. Workspace links can allow the visitor to "
            "clone the transcript into their own account.\n"
        ),
    },
    {
        "external_id": "ops/queue.md",
        "title": "Embedding queue",
        "content": (
            "# Embedding queue\n\n"
            "Embedding jobs are persisted before they run, retried with exponential backoff and "
            "recovered on restart. A job is claimed with a lease token so two workers never "
            "process the same batch.\n"
        ),
    },
]

CORE_QUERIES: list[dict[str, Any]] = [
    {"query": "how long do we keep deleted documents", "qrels": {"security/data-retention.md": 2}},
    {"query": "refund window for annual plans", "qrels": {"finance/refunds.md": 2}},
    {"query": "when does the new pricing rate card take effect", "qrels": {"finance/pricing.md": 2}},
    {
        "query": "who do I escalate to after fifteen minutes on call",
        "qrels": {"handbook/oncall.md": 2},
    },
    {
        "query": "blue green cutover traffic percentage and rollback",
        "qrels": {"handbook/rollout.md": 2},
    },
    {
        "query": "sign in and sign up merged form prism",
        "qrels": {"product/prism.md": 2},
    },
    {
        "query": "autosave drafts and submit a new version",
        "qrels": {"product/editor.md": 2},
    },
    {
        "query": "public link read only clone transcript",
        "qrels": {"product/sharing.md": 2},
    },
    {
        "query": "which roles exist and what do API keys inherit",
        "qrels": {"security/access.md": 2},
    },
    {
        "query": "how are embedding jobs retried after a crash",
        "qrels": {"ops/queue.md": 2},
    },
    {
        "query": "annual seat count and overage billing",
        "qrels": {"finance/pricing.md": 1},
    },
    {
        "query": "audit log retention period",
        "qrels": {"security/data-retention.md": 1},
    },
]
