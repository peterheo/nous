# CLAUDE.md — `tests/recovery/`

Backup and restore.

> A backup that has never been restored is still an assumption.

So this directory tests **restore**, not backup creation. Creating a file
proves nothing; booting the harness against that file proves the thing we
actually care about.

## Invariants

1. **A restored snapshot passes `integrity_check` and contains the rows it
   had at snapshot time** — not the rows the live database has now.
2. **The harness boots against a restored copy** and can retrieve.
3. **A task pending at snapshot time resumes after restore**, rather than
   being stranded or silently re-executed.
4. **Mutating the live database after a snapshot does not alter the
   snapshot.** WAL mode makes this a real question, not a theoretical one.
5. **Migrations apply cleanly to a restored older database**, forward only.

## What to test

The drill, end to end, as one sequence:

```text
write a known database → take a snapshot → mutate the live DB →
restore the snapshot elsewhere → integrity_check → compare expected rows →
boot the harness against the restored copy → retrieve → resume a pending task
```

Automate as much of that as is practical; the parts that cannot be automated
belong in the operations plan, not in a comment.

Separately: migration against a copy of *live-shaped* data — a database at an
older schema version, migrated forward, with its content intact afterwards.

## What not to test

- That a backup file exists or is non-empty. That is not a restore.
- SQLite's `VACUUM INTO` or `.backup` implementation.
- Backup scheduling and retention. Operational concerns, verified on the
  deployment, not here.
- Restoring at every schema version. Oldest supported and current is the
  claim.
- Filesystem permissions and disk-full behavior.

## Budget

**~8 test functions.** The drill is one long, honest test rather than eight
fragments of one — splitting a sequence whose value is its ordering makes
each piece prove less than the whole.

Real: SQLite, the migration runner, the store, and the harness boot path.
Faked: the model, and the clock where a timestamp is compared.
