# WebRailway

Railway Agent chat and project management in the browser.

## Features

- Several Railway accounts, project and environment selection.
- Agent chat with approvals, stop, check result, quoting, handoff between conversations.
- Conversations: rename, delete, search, export as HTML or Markdown.
- Saved prompts and browser notification when an answer is ready.
- Services: status, deployments, build and deploy logs, redeploy, restart, stop, rollback.
- Variables, domains, new service from GitHub, connect a repository.
- Send logs to the agent. Persian and English interface, dark and light theme.

## Variables

| Variable | Required | Description |
|---|---|---|
| `WEB_PASSWORD` | Yes | Password of the site |
| `DATABASE_URL` | Production | PostgreSQL URL; without it a local SQLite file is used |
| `PORT` | No | Default 8080 |

Run one replica only.
