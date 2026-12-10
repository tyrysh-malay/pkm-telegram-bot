# PKM Telegram Bot

A small Python backend for turning Telegram inputs into Git-backed Markdown knowledge artifacts.

The current foundation includes a FastAPI app, Telegram text persistence,
deterministic Markdown note generation, Artifact persistence, Alembic
migrations, durable PostgreSQL-backed processing, Redis/Dramatiq delivery,
Docker Compose, and tests.

## Set up a notes folder on Ubuntu or macOS

Open a terminal in the project folder and run this command with Python 3.11
or later.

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

## Isolated smoke tests on Ubuntu

### Prepare a clean copy

Use Bash, Git, Docker Engine and Docker Compose v2 with support for the
[Compose override tags](https://docs.docker.com/reference/compose-file/merge/).
Run the setup in a fresh Bash session for each smoke test. The demo has a
separate Compose project, image tag, PostgreSQL volume and note volume. It
publishes no host ports.

```bash
demo_root=$(mktemp -d /tmp/pkm-demo.XXXXXXXX)
demo_project="pkm-demo-${demo_root##*.}"
demo_project=${demo_project,,}
demo_image="pkm-telegram-bot:$demo_project"
demo_env=/dev/null
git clone --depth 1 --branch main --single-branch \
  https://github.com/tyrysh-malay/pkm-telegram-bot.git "$demo_root/bot"
cd "$demo_root/bot"

unset DATABASE_URL TEST_DATABASE_URL POSTGRES_USER POSTGRES_PASSWORD POSTGRES_DB \
  REDIS_URL KNOWLEDGE_BASE_PATH TELEGRAM_BOT_ENABLED TELEGRAM_BOT_TOKEN \
  TELEGRAM_ALLOWED_USER_IDS GIT_PUBLICATION_ENABLED OPENAI_API_KEY

cat > "$demo_root/compose.demo.yml" <<'YAML'
services:
  app:
    image: ${PKM_DEMO_IMAGE:?}
    ports: !reset []
    volumes: !override [demo-notes:/app/knowledge-base]
  worker:
    image: ${PKM_DEMO_IMAGE:?}
    volumes: !override [demo-notes:/app/knowledge-base]
  postgres:
    ports: !reset []
volumes:
  demo-notes:
YAML

dc() {
  PKM_DEMO_IMAGE="$demo_image" docker compose --env-file "$demo_env" \
    -p "$demo_project" -f "$demo_root/bot/docker-compose.yml" \
    -f "$demo_root/compose.demo.yml" "$@"
}

dc config --quiet
```

### Check Markdown and local Git without tokens

```bash
dc build app
dc up -d --wait --wait-timeout 90 postgres
dc run --rm -T --no-deps -e TASK_DISPATCHER_ENABLED=false app \
  python -m pytest -q \
  tests/test_task_worker.py::test_enabled_generation_to_git_publication_is_end_to_end_idempotent
```

Expect `1 passed`. The test creates and migrates `pkm_test`, processes a
synthetic input with publication enabled, and compares the Markdown bytes
with the one local commit in a temporary Git repository. Reprocessing the
same publication task leaves one commit and one attempt. The test calls the
task runner directly. Follow [Clean up](#clean-up) when it finishes.

### Check live Telegram and Redis delivery

The no-token commands above were checked from a clean clone. A separate live
smoke verified Telegram delivery, Redis, the worker, and a local Git commit
with a temporary filter that admitted only the synthetic test message. The
steps below use the standard app and have not had a separate live run.

Create a test bot with BotFather and use one polling instance for its token.
Send only the generated demo text in its private chat. The normal app
accepts authorized private text from every sender in the configured allowlist.

Start with the clean setup above, while `demo_env` still points to
`/dev/null`. Migrate the demo database and check Redis before starting polling.

```bash
dc build app
dc up -d --wait --wait-timeout 90 postgres redis
dc run --rm -T --no-deps app alembic upgrade head
dc exec -T redis redis-cli ping
```

Expect `PONG`. Set `publish` on the first line below to choose whether the
worker creates a local Git commit.

```bash
publish=false  # change to true to include a local Git commit
if [ "$publish" = true ]; then
  dc run --rm -T --no-deps app sh -ec '
    git -C knowledge-base init -b demo
    git -C knowledge-base config --local user.name "PKM Demo"
    git -C knowledge-base config --local user.email pkm-demo@example.invalid
  '
fi

set +x
umask 077
mkdir -m 700 "$demo_root/private"
demo_env="$demo_root/private/telegram.env"
read -rsp 'BotFather token: ' demo_token
printf '\n'
read -rsp 'Telegram sender user ID: ' demo_sender
printf '\n'
printf 'TELEGRAM_BOT_ENABLED=true\nTELEGRAM_BOT_TOKEN=%s\nTELEGRAM_ALLOWED_USER_IDS=[%s]\nGIT_PUBLICATION_ENABLED=%s\n' \
  "$demo_token" "$demo_sender" "$publish" > "$demo_env"
unset demo_token demo_sender

dc up -d --no-deps app
marker="PKM demo $(date +%s)-$$"
printf 'Send this exact message to your test bot: %s\n' "$marker"
```

The secret file is outside the checkout. Keep it private and avoid printing
the resolved Compose configuration. The sender ID is the numeric
`from_user.id` of your Telegram account. See [Telegram polling](#telegram-polling)
for authorization rules.

The bot replies `Saved for processing.` after persisting the message and
task. With the worker still stopped, run `demo_status` until `generate_note`
shows `queued` and `0` attempts.

```bash
demo_status() {
  dc exec -T postgres psql -X -U pkm -d pkm -v ON_ERROR_STOP=1 \
    -c "SELECT m.status AS message_status, t.task_type, t.status, t.attempts,
               a.file_path, a.git_commit_sha
        FROM messages m JOIN processing_tasks t ON t.message_id = m.id
        LEFT JOIN artifacts a ON a.message_id = m.id
        WHERE m.raw_text = '$marker' ORDER BY t.task_type"
}

demo_status
```

Once the task is queued with zero attempts, start the worker.

```bash
dc up -d --no-deps worker
demo_status
```

Repeat `demo_status` until the message is `done` and `generate_note` is
`succeeded`. The file path should point to one Markdown note in the demo
volume.

```bash
dc exec -T app find knowledge-base/inbox -maxdepth 1 -type f -name '*.md'
```

With publication enabled, also expect `publish_artifact` to succeed and
`git_commit_sha` to be populated. Paste that SHA and the file path from
`demo_status`, separated by one space, when prompted.

```bash
read -rp 'Commit SHA and file path: ' sha note
dc exec -T app sh -ec '
  test "$(git -C knowledge-base rev-list --count HEAD)" = 1
  git -C knowledge-base show "$1:$2" | cmp - "knowledge-base/$2"
  printf "%s\n" "1 local commit, Markdown bytes match"
' demo "$sha" "$note"
```

### Clean up

From the same Bash session, remove the demo containers, network, volumes,
image tag and temporary copy. The temporary copy includes the secret file
if you ran the live test.

```bash
dc down --volumes --remove-orphans
docker image rm "$demo_image"
cd /tmp
rm -r -- "${demo_root:?}"
```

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

For a local run with a BotFather token, follow the [live smoke test](#check-live-telegram-and-redis-delivery).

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

The following variable is documented for later milestones and can remain empty:

* `OPENAI_API_KEY`
