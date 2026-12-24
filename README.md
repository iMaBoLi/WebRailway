# WebRailway

Railway Agent chat and project management in the browser.

## Features

- Accounts dashboard: several accounts, remaining credits and agent usage, auto switch on limits.
- At a limit the next account continues the unfinished work instead of starting it again.
- Chats run in parallel, each on its own account; history and progress are handed over when the account changes.
- Enter sends (on phones it adds a new line), Persian text is shown right to left, English interface, light and dark theme.
- Attach images (up to 4) and text files to a message.
- Approvals, stop, check result, reply quoting, rename, delete, search, export.
- New project wizard: workspace, environment, databases, GitHub app, variables, domain.
- Services: deployments, logs, redeploy, restart, stop, rollback, variables, domains.

## Variables

| Variable | Required | Description |
|---|---|---|
| `WEB_PASSWORD` | Yes | Password of the site |
| `DATABASE_URL` | Production | PostgreSQL URL; without it a local SQLite file is used |
| `PORT` | No | Default 8080 |

Run one replica only.
