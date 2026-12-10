# PKM Telegram Bot

Send a text message to the bot and keep it as a Markdown note in a local
folder or Obsidian vault. PostgreSQL saves the message and its task before the
bot acknowledges it. A background worker processes the task via Redis, and
interrupted work can retry. Repeated delivery of the same message leaves one
note.

## Demo on Ubuntu

From a copy of the project, run this with Bash, Docker Engine and Docker
Compose v2 with support for the [`!reset` tag](https://docs.docker.com/reference/compose-file/merge/#reset-value).

```bash
bash scripts/demo.sh
```

The demo chooses a temporary notes folder, starts an isolated PostgreSQL and
Redis, and submits synthetic text through the app's ingestion code. The
dispatcher queues the real task, and the worker writes Markdown to the
temporary `inbox/`. The script repeats both the input and the queue delivery
and checks that one task and one unchanged note remain. It prints the
Markdown, then removes its temporary folder, database and Compose resources.

Telegram polling is off during the demo. For a live run with a token, see
[Telegram polling](#telegram-polling). To keep notes between runs, use the
[notes folder wizard](#set-up-a-notes-folder-on-ubuntu-or-macos) and
[launcher](#start-with-the-saved-notes-folder).

## Project scope

PKM Telegram Bot remains a local tool for capturing text notes. Search and
analysis of the knowledge base through Telegram are outside this project,
including AI/RAG and [manual AI enrichment in PR #6](https://github.com/tyrysh-malay/pkm-telegram-bot/pull/6).
Telegram linking wizards, additional operating systems, and installers are
also outside the project scope.

## Set up a notes folder on Ubuntu or macOS

Open a terminal in the project folder and run this command with Python 3.11
or later. The macOS setup and launcher are included. End-to-end verification
was performed on Ubuntu.

```bash
python3 -m app.setup_notes
```

The wizard checks for Docker, the `docker compose` plugin, and a running
Docker Engine your user can access. It shows instructions for your operating
system if a check fails.

* Choose a standalone folder such as `~/PKM Notes`, or enter the path to the
  root of an existing Obsidian vault and name a new subfolder inside it.
* Enter paths with spaces directly at the prompts. The parent folder must
  already exist. The wizard creates one new folder and preserves existing
  notes. A Git repository is optional.
* Review both absolute paths. Enter `y` to create the folder and save the
  configuration, or press Enter to cancel.

The wizard saves the absolute notes path in `setup.json` under
`~/.config/pkm-telegram-bot/` on Ubuntu (or under an absolute
`$XDG_CONFIG_HOME/pkm-telegram-bot/` when set) and under
`~/Library/Application Support/pkm-telegram-bot/` on macOS.

## Start with the saved notes folder

From the project folder, run the launcher after completing the wizard.

```bash
python3 -m app.start_notes
```

The launcher reads the saved folder on every start. It checks write access
from your terminal and from Docker, initializes its local database, and starts
the app and worker in the separate `pkm-notes` Compose project. Use Docker
Compose v2 with support for the [`!reset` tag](https://docs.docker.com/reference/compose-file/merge/#reset-value).

New Markdown files appear under `inbox/` inside the selected folder. If that
folder is in an Obsidian vault, the files appear there directly. Git is
optional and Telegram polling is disabled by default.

If setup is missing, run the wizard first. If the saved folder has moved,
restore it or run the wizard to choose a new folder. If the launcher reports a
permission error, restore write access for your user and Docker, then rerun it.

To stop the project while retaining its database and notes, run this from the
project folder.

```bash
docker compose --env-file /dev/null --project-name pkm-notes down
```

## Development requirements

* Python 3.11+
* Docker Compose, optional but recommended
* Git (installed in the shared app/worker development image)

## Local setup

Create a local environment file:

```bash
cp .env.example .env
```

Install dependencies for development:

```bash
python3 -m pip install -e ".[dev]"
```

Run the app locally:

```bash
python3 -m uvicorn app.main:app --reload
```

Check the health endpoint:

```bash
curl http://localhost:8000/health
```

Run tests:

```bash
DATABASE_URL=postgresql+asyncpg://pkm:pkm@localhost:5432/pkm \
TEST_DATABASE_URL=postgresql+asyncpg://pkm:pkm@localhost:5432/pkm_test \
python3 -m pytest
```

Pytest requires `TEST_DATABASE_URL` and refuses to run against the same
database named by `DATABASE_URL`. Host-side pytest uses `localhost` because the
Docker-only hostname `postgres` is available only inside the Compose network.

## Docker Compose

Start the app with Compose:

```bash
docker compose up -d --build
```

The app listens on `http://localhost:8000`.

PostgreSQL and Redis are started by Compose with safe development defaults.
Compose also starts one Dramatiq worker process with one thread. The app waits
for PostgreSQL but does not wait for Redis, so broker downtime does not block
FastAPI startup or Telegram persistence.

Apply database migrations:

```bash
docker compose exec app alembic upgrade head
```

The app and worker share the same image and bind-mount `./knowledge-base` at
`/app/knowledge-base`, so generated notes remain visible on the host.

Run tests inside the development container:

```bash
docker compose exec app python -m pytest
```

The Compose development container sets `TEST_DATABASE_URL` to a separate
`pkm_test` database. Pytest creates that database if needed and initializes its
schema with Alembic migrations.

Check the database readiness endpoint:

```bash
curl http://localhost:8000/ready
```

## Continuous integration

GitHub Actions runs one workflow and job for every pull request targeting
`main` and every push to `main`. The observed pull-request check context is
`CI / Test`. It validates the committed patch, builds the development app image
through Docker Compose, starts only PostgreSQL, and runs the complete pytest
suite in a one-off app container.

CI uses separate disposable `pkm` and `pkm_test` databases. Pytest creates the
test database and applies the committed Alembic migrations. Telegram polling,
the task dispatcher, and AI-provider access are disabled, so the job requires
no Telegram or AI secrets. Compose resources and the CI database volume are
removed after every run.

For local parity, use the isolated environment and command sequence in
[Task 010](tasks/010-github-actions-ci.md#local-ci-parity-verification). Branch
protection is not configured; adding it remains separate future work.

## Contributing through pull requests

Repository-owned task specifications remain the review contract. For each
authorized task:

1. synchronize the local default branch with its remote;
2. create the task's dedicated branch;
3. commit the accepted task contract and open a draft pull request;
4. confirm connected review access;
5. implement and verify locally;
6. commit and push only the authorized task branch;
7. require the available CI check to pass for the exact pushed head;
8. review the exact pushed pull-request head;
9. merge only after approval and separate explicit authorization.

Uncommitted local work is not visible through GitHub and cannot be included in
pull-request review. See `docs/WORKFLOW.md` for authority boundaries, evidence
precedence, correction handling, and documentation responsibilities.

## Telegram polling

Telegram polling is disabled by default so local development and automated tests do not need a bot token.

For a local run with a BotFather token, follow the [live smoke test](docs/SMOKE_TESTS.md#check-live-telegram-and-redis-delivery).

Set the allowlist to a JSON array of positive numeric sender user IDs.
The allowlist matches the update's `from_user.id` field.
Enabled polling requires at least one ID. The bot accepts commands and text
from allowlisted senders in private chats. Unknown,
missing-sender, group, supergroup, and channel updates are silently ignored
before any response or database write.

Use one app process per token in polling mode. Run Uvicorn with one worker.
Allowlist changes are loaded only at startup, so recreate or restart the app
after changing the value. There is no runtime owner-management command or
database-backed permission model.

## Background Markdown processing

New Telegram text Messages are committed atomically with a pending
`generate_note` ProcessingTask. The app dispatcher publishes task UUIDs to
Redis, and the worker reloads and claims PostgreSQL state before calling the
deterministic processor. PostgreSQL owns attempts, fixed retry backoff, leases,
and terminal state; Redis is delivery transport only.

Inspect current state with the existing database conventions, for example:

```bash
docker compose exec postgres psql -U pkm -d pkm \
  -c 'select id, message_id, status, attempts, max_attempts, available_at, lease_expires_at from processing_tasks order by created_at;'
```

Redis downtime leaves tasks pending or queued for lease recovery and does not
block ingestion. `/health` remains process liveness and `/ready` remains
database-only readiness.

The worker processes tasks that are already durable in PostgreSQL without
rechecking the Telegram allowlist. Removing an owner therefore blocks new
updates after app restart but does not cancel existing tasks.

The manual Task 006 command remains available for existing Messages without a
ProcessingTask. After migrations are current, process one Message UUID with:

```bash
docker compose exec app \
  python -m app.knowledge.cli --message-id <uuid>
```

Success prints exactly:

```text
artifact_id: <artifact-uuid>
file_path: inbox/YYYY-MM-DD--<message-uuid>.md
```

The command creates or reconciles a deterministic format-version-1 note and
its Artifact row, then marks the Message `done`. Repeating it returns the same
Artifact. It does not contact Telegram, start polling, enqueue work, or commit
the note to Git.

Telegram's `Saved for processing.` acknowledgement means that the Message and
task were durably persisted, not that processing completed. There is no
worker-to-Telegram completion notification or AI processing.
See `docs/MARKDOWN_ARTIFACTS.md` for rendering and recovery behavior.

Set `GIT_PUBLICATION_ENABLED=true` to make each future successful
`generate_note` finalization atomically establish a durable
`publish_artifact` task. The default is false. Disabling creation later does
not abandon existing publication tasks, and no historical Message or Artifact
is backfilled. Publication retries independently: a failed Git stage does not
invalidate the note, its `Message.status = "done"`, or the succeeded generation
task.

## Manual Git publication

Git publication is a separate developer action. Initialize the configured
knowledge-base root explicitly and set a repository-local identity; the
application never initializes a repository or changes branches:

```bash
git -C knowledge-base init
git -C knowledge-base config --local user.name "<desired commit author>"
git -C knowledge-base config --local user.email "<desired commit email>"
```

`KNOWLEDGE_BASE_PATH` must resolve to that repository's exact top-level and
must not be the application repository itself. A distinct nested
`knowledge-base/` repository is supported; discovering only the application or
another parent repository is rejected. The current branch must be attached (an
unborn named branch is allowed), repository-local author values must be
nonblank, and the Git index must have no staged, unmerged, or intent-to-add
entries. Unrelated unstaged and untracked files are allowed and preserved.

After migrations are current and an Artifact's deterministic file already
exists, publish one Artifact UUID:

```bash
docker compose exec app \
  python -m app.knowledge.git_cli --artifact-id <artifact-uuid>
```

Success prints exactly:

```text
artifact_id: <artifact-uuid>
file_path: <repository-relative-path>
git_commit_sha: <full-commit-sha>
outcome: created|reconciled|existing
```

The command validates Task 006 metadata and bytes, stages only the selected
path, creates one local commit, and stores its SHA. It disables repository
hooks and performs no clone, fetch, pull, push, remote configuration, or
ingestion integration. If the Git commit succeeds but the database update
fails, the commit is retained; rerunning reconciles its stable Artifact
trailers without creating a second commit. The automatic worker path calls this
same local publisher without weakening the repository or index rules and
performs no remote Git or GitHub operation. See `docs/GIT_PUBLICATION.md` for
the complete safety and recovery boundary.

## Environment variables

The app uses:

* `APP_NAME`
* `ENVIRONMENT`
* `DATABASE_URL`
* `TEST_DATABASE_URL`
* `TELEGRAM_BOT_ENABLED`
* `TELEGRAM_BOT_TOKEN`
* `TELEGRAM_ALLOWED_USER_IDS` (JSON array; required and non-empty when polling is enabled)
* `KNOWLEDGE_BASE_PATH` (defaults to `knowledge-base`)
* `REDIS_URL` (defaults to `redis://redis:6379/0`)
* `TASK_DISPATCHER_ENABLED` (defaults to `false`; Compose enables it for app)
* `GIT_PUBLICATION_ENABLED` (defaults to `false`; gates new publication-task creation only)

Leave `OPENAI_API_KEY` empty for text capture and the demo.
