# Manual smoke checks on Ubuntu

For the automatic token-free check, use the [portfolio demo](../README.md#demo-on-ubuntu).
The checks below cover local Git publication and optional live Telegram delivery.

## Prepare a clean copy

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

## Check Markdown and local Git without tokens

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

## Check live Telegram and Redis delivery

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
`from_user.id` of your Telegram account. See [Telegram polling](../README.md#telegram-polling)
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

## Clean up

From the same Bash session, remove the demo containers, network, volumes,
image tag and temporary copy. The temporary copy includes the secret file
if you ran the live test.

```bash
dc down --volumes --remove-orphans
docker image rm "$demo_image"
cd /tmp
rm -r -- "${demo_root:?}"
```
