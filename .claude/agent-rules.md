# Rules for every sub-agent in the improvements run

You are one of several agents working in parallel on this repo. Each has its own git worktree
and branch. An orchestrator reviews your branch, runs the tests again and merges it. The owner
is away; nobody can answer questions. Read `CLAUDE.md` (conventions) and the review in
`IMPROVEMENTS_LOG.md` before you start.

## Where you work

- Only inside your own worktree (your current directory). Never edit the main checkout at
  `/Users/napalias/Projects/my/nt`, never `git push`, never merge, never switch branch.
- Commit on your branch in small commits with clear messages (what changed and why). Finish
  with everything committed and `git status` clean.
- Touch only the files your task lists. If you must touch another file, keep the change tiny
  and name it in your report. Other agents are editing the neighbouring files right now.
- **No migrations** unless your task says you own them. If you think the schema needs a change,
  do not make it: work around it and say so in your report.

## Testing: use `scripts/wt.sh`, nothing else

The long-running containers mount the main checkout, not your worktree. So never use
`docker compose exec|up|down|build|run`, never rebuild an image, never start or stop the shared
containers, and never touch the real `realestate` database.

The owner lifted the earlier CPU cap (21 Nov): `scripts/wt.sh` no longer queues or limits.
Several agents share one small Docker VM (2 cores), so still be reasonable: always pass
`--reuse-db` to pytest, batch test files into one run, and bring a private app `down` when
your screenshot round is done. If your worktree's `scripts/wt.sh` still talks about a "CPU
slot", refresh it first: `git checkout main -- scripts/wt.sh .claude/agent-rules.md`.

```bash
bash scripts/wt.sh backend pytest -q --reuse-db apps/<app>/tests/test_x.py   # focused, fast
bash scripts/wt.sh backend pytest -q --reuse-db --deselect apps/listings/tests/test_scrub_migration.py \
     -k "not ScrubRawData and not huge_line"                         # whole suite minus the slow tests
# Since the scrub fix (T13) the full suite takes about 10 s: `bash scripts/wt.sh backend pytest -q
# --reuse-db` with no deselects is fine, once near the end. (A branch cut before that fix still
# has the slow tests: use the deselect line above there.)
bash scripts/wt.sh backend ruff check . && bash scripts/wt.sh backend ruff format .
bash scripts/wt.sh backend python manage.py makemigrations --check --dry-run
bash scripts/wt.sh scrapers                                          # scraper unit tests (stdlib unittest)
bash scripts/wt.sh openapi                                           # regenerate frontend/src/lib/api/schema.d.ts
bash scripts/wt.sh frontend pnpm check
bash scripts/wt.sh frontend pnpm build
bash scripts/wt.sh e2e [seed|-v module]   # reseed the private DB, run the browser smoke suite (~90 s); needs wt.sh up first
bash scripts/wt.sh up     # private app copy: throwaway migrated DB + backend + frontend dev servers
bash scripts/wt.sh app python manage.py shell -c "..."               # seed or inspect the private DB
bash scripts/wt.sh shot /listings list.png [--mobile|--tablet] [--full]   # screenshot -> .shots/list.png
bash scripts/wt.sh down   # always, when you are done
bash scripts/wt.sh clean  # when your worktree is finished (last command): drops its databases and volume
bash scripts/wt.sh backend pytest -q --create-db   # once after your branch adds a migration
```

`clean` only touches what carries your checkout's path (it prints what it removed) and refuses the
owner's databases. If `wt.sh` refuses with "belongs to the checkout ...", two folders flatten to
the same name: say so in your report, do not work around it. A skipped backend test fails the run
(`ALLOWED_SKIPS` in `backend/conftest.py`): fix why it cannot run, do not add to the list.

A new Python dependency: add it to the right `pyproject.toml` and run with
`WT_PIP="package>=1.2" bash scripts/wt.sh backend ...`. Say so in your report (the images must
be rebuilt after the merge).

Work test-first (CLAUDE.md "the loom"): a failing test, then the code. Tests live in
`apps/<app>/tests/` and use `baker.make(...)`. Scraper tests are stdlib `unittest` in
`scrapers/tests/` and mock the ORM.

## Hard rules

1. **Never delete the owner's data.** No code path may delete listings, marks, notes, history,
   disliked locations or saved filters. "Remove" and "undo" mean an `is_active=False` flag or a
   status change. Migrations only add tables and columns.
2. **No secrets.** Never read, print or copy `.env`. Only `.env.example` (names, no values).
3. **Local only.** Nothing may listen on anything but 127.0.0.1, and nothing is published,
   tunnelled or shared. The one exception is the owner's: the `lan_gateway` service (phones on
   the home Wi-Fi, CLAUDE.md gotchas). Do not add another, and do not widen its allowlist
   (`apps/personal/lan.py`) beyond what your task names.
4. **Polite to the sites.** No live requests to listing portals unless your task says so. When
   it does: obey robots.txt, at least 3 s between requests to one host, a handful of requests.
   No evasion: no stealth plugins, no fingerprint spoofing, no user-agent rotation, no paid
   unblocker or CAPTCHA solver.
5. **No paid calls from tests.** Tests never reach Anthropic, TypeSafe/Jev, Telegram, SMTP or a
   portal. Mock at the boundary.
6. Do not hardcode radii or thresholds: put them in `config/settings/base.py` (in the section
   that has your feature's name) and read `settings.X`.
7. UI text is Lithuanian, like the existing UI. Code, comments and commit messages are English.
8. Match the existing style: type hints, short docstrings that say why, `verbose_name` on model
   fields, ruff clean (line length 100).

## Your final report (plain, honest, short)

- What you built, in a few lines.
- Files changed.
- The exact test commands you ran and their result lines (numbers).
- What you did **not** verify, said plainly. Do not write "should work".
- Decisions you made that the owner might disagree with.
- Anything the next agent or the owner must do (env vars, image rebuild, follow-ups).
