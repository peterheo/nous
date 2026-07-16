# Phase 4 Reminder Provider Pilot — Vikunja

- **Verified:** 2026-07-16
- **Provider:** self-hosted Vikunja v2.3.0
- **Verdict:** deployment foundation passed; Nous adapter not yet implemented
- **Governance:** post-M16 operational validation, not M17 or a Phase 4 Part II activation

## Deployment

- The independent private repository is `peterheo/nous-reminders`, pinned in Nous as the
  `deploy/nous-reminders` Git submodule.
- Vikunja runs through Docker Compose on a separate Ubuntu machine.
- The container publishes only `127.0.0.1:3456`; Tailscale Serve provides tailnet-only HTTPS at
  `https://peter-sys.tail8078de.ts.net/`.
- Runtime data uses persistent SQLite bind mounts. The deployment pins
  `vikunja/vikunja:2.3.0` rather than a floating image tag.
- The initial user selected `America/New_York`, enabled email reminders, created the
  `Nous Reminders` project, and disabled public registration after setup.
- A Vikunja API token was created with project read and task read/write access. The token, Gmail
  address, Gmail app password, Vikunja secret, and all runtime data remain outside Git.
- Gmail SMTP uses `smtp.gmail.com:587` with STARTTLS and a Google app password. Vikunja's
  `testmail` command succeeded.

## Diagnostic Evidence

The running container reported `vikunja/vikunja:2.3.0`, `Up`, and the loopback-only port mapping
`127.0.0.1:3456->3456/tcp`. `vikunja doctor` reported:

- API version v2.3.0;
- the expected Tailscale public URL and CORS origin;
- a healthy SQLite connection at `/db/vikunja.db`;
- writable local file storage; and
- no configuration file, as expected for environment-based Docker configuration.

Doctor also reported that the files directory's group ownership did not match process group
membership. The directory was writable and no file operation failed, so this is retained as an
operations warning rather than a pilot blocker.

## Functional Evidence

1. The first API pilot created task ID 1, titled `Nous API pilot reminder`, with due time and
   absolute reminder `2026-07-16T03:41:18Z`. The returned reminder object preserved the exact UTC
   time with `relative_period: 0` and no relative target.
2. With the mailer disabled, neither email nor an in-app notification appeared. Inspection of
   Vikunja v2.3.0's reminder scheduler showed that its notification path is entered only when the
   mailer or webhooks are enabled. This corrected the initial assumption that the database bell
   notification was independent of mailer enablement.
3. After Gmail SMTP was enabled, `testmail` succeeded. A subsequent API reminder produced both a
   Gmail message and the Vikunja in-app bell notification.
4. An initial UI-created reminder for 00:21 did not fire after Vikunja was restarted approximately
   two minutes before its scheduled time. No cause was established.
5. A controlled API-created reminder ten minutes in the future was followed immediately by
   `docker compose restart vikunja`. The container returned to `Up`, and both Gmail and the Vikunja
   bell notification arrived. This passes the restart-before-delivery pilot while retaining the
   unexplained UI-created miss as an anomaly.
6. `scripts/backup.sh` completed successfully and created the expected dump in the ignored
   `backups/` directory.

## Reliability Boundary

Vikunja v2.3.0 runs its reminder cron once per minute and selects reminders only from the current
instant through the following minute. It does not scan an overdue interval after startup. A reminder
that becomes due while Vikunja is stopped can therefore be missed. The planned Nous adapter must
retain a durable idempotency ledger and reconcile provider state before retrying; production
hardening should also add an explicit missed-reminder auditor rather than treating Vikunja's
scheduler as a durable delivery queue.

The pilot proves provider task creation, exact stored timestamps, SMTP delivery, in-app delivery,
restart-before-due behavior, SQLite persistence, and backup creation. It does not yet prove backup
restore, off-host backup retention, delivery for a reminder due during downtime, or the Nous
`POST /reminders` and `GET /reminders/by-idempotency/<key>` adapter contract.
