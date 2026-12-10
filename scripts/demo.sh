#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

if ! docker compose version >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
  printf '%s\n' 'Start Docker Engine and make sure docker compose and docker info work.' >&2
  exit 1
fi

demo_root=$(mktemp -d "${TMPDIR:-/tmp}/pkm-demo.XXXXXXXX")
demo_suffix=${demo_root##*.}
demo_project="pkm-demo-${demo_suffix,,}"
export PKM_DEMO_IMAGE="pkm-telegram-bot:$demo_project"
export PKM_NOTES_HOST_PATH="$demo_root/notes"
export PKM_NOTES_UID="$(id -u)" PKM_NOTES_GID="$(id -g)"
unset DATABASE_URL TEST_DATABASE_URL POSTGRES_USER POSTGRES_PASSWORD POSTGRES_DB
unset REDIS_URL TELEGRAM_BOT_ENABLED TELEGRAM_BOT_TOKEN TELEGRAM_ALLOWED_USER_IDS
unset KNOWLEDGE_BASE_PATH GIT_PUBLICATION_ENABLED OPENAI_API_KEY

compose() {
  docker compose --env-file /dev/null --project-name "$demo_project" \
    -f docker-compose.yml -f docker-compose.notes.yml -f "$demo_root/compose.yml" "$@"
}

cleanup() {
  local status=$?
  trap - EXIT
  if [[ -s "$demo_root/compose.yml" ]]; then
    if (( status != 0 )); then
      compose logs --tail 30 app worker >&2 || true
    fi
    compose down --volumes --remove-orphans || status=1
    if docker image inspect "$PKM_DEMO_IMAGE" >/dev/null 2>&1; then
      docker image rm "$PKM_DEMO_IMAGE" >/dev/null || status=1
    fi
  fi
  rm -r -- "$demo_root" || status=1
  if (( status == 0 )); then
    printf '\n%s\n' 'Demo complete. The temporary notes, database and Compose project were removed.'
  fi
  exit "$status"
}

trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir -- "$PKM_NOTES_HOST_PATH"
cat > "$demo_root/compose.yml" <<'YAML'
services:
  app:
    image: ${PKM_DEMO_IMAGE:?}
    environment:
      TELEGRAM_BOT_ENABLED: "false"
      TELEGRAM_BOT_TOKEN: ""
      TELEGRAM_ALLOWED_USER_IDS: "[]"
  worker:
    image: ${PKM_DEMO_IMAGE:?}
networks:
  default:
    internal: true
YAML

printf 'Starting an isolated Compose project %s.\n' "$demo_project"
compose build app
compose up -d --wait --wait-timeout 90 postgres redis
compose run --rm --no-deps -T app alembic upgrade head
compose up -d --no-build --wait --wait-timeout 90 app worker

note_path=$(compose exec -T app python - <<'PY'
import asyncio
from pathlib import Path

from sqlalchemy import select

from app.bot.ingestion import TelegramTextInput
from app.bot.ingestion import persist_text_message
from app.db.models import Artifact, Message, ProcessingTask
from app.db.session import dispose_engine, get_session_factory
from app.settings import get_settings
from app.worker.tasks import broker, process_processing_task


async def completed_note(message_id):
    async with get_session_factory()() as session:
        message = (await session.scalars(select(Message))).one()
        task = (await session.scalars(select(ProcessingTask))).one()
        artifact = (await session.scalars(select(Artifact))).one()
    assert message.id == task.message_id == artifact.message_id == message_id
    assert message.status == "done" and task.status == "succeeded" and task.attempts == 1
    assert task.task_type == "generate_note" and artifact.artifact_type == "note"
    assert artifact.git_commit_sha is None
    return task.id, artifact.id, Path(artifact.file_path)


async def demo():
    message = TelegramTextInput(
        telegram_user_id=10001,
        telegram_chat_id=10001,
        telegram_message_id=1,
        text="Capture an idea\n\nSave the idea as a local Markdown note.",
    )
    try:
        first = await persist_text_message(message)
        assert first.inserted and first.message_id is not None
        async with asyncio.timeout(45):
            while True:
                async with get_session_factory()() as session:
                    task = (await session.scalars(select(ProcessingTask))).one()
                if task.status == "succeeded":
                    break
                if task.status == "failed":
                    raise RuntimeError(f"Note task failed. {task.last_error}")
                await asyncio.sleep(0.25)

        original = await completed_note(first.message_id)
        relative_path = original[2]
        assert relative_path.parent == Path("inbox") and relative_path.suffix == ".md"
        note = get_settings().knowledge_base_path / relative_path
        original_bytes = note.read_bytes()
        original_mtime = note.stat().st_mtime_ns
        title = message.text.splitlines()[0]
        assert original_bytes.endswith(f"# {title}\n\n{message.text}\n".encode())

        duplicate = await persist_text_message(message)
        assert not duplicate.inserted and duplicate.idempotency_key == first.idempotency_key
        delivery = process_processing_task.send(str(original[0]))
        await asyncio.to_thread(broker.join, delivery.queue_name, timeout=30_000)

        assert await completed_note(first.message_id) == original
        assert list(note.parent.glob("*.md")) == [note]
        assert (note.read_bytes(), note.stat().st_mtime_ns) == (original_bytes, original_mtime)
        print(relative_path)
    finally:
        await dispose_engine()


asyncio.run(demo())
PY
)

printf '\nVerified one note and one completed task after repeated delivery.\n'
printf 'Temporary note %s\n\n' "$PKM_NOTES_HOST_PATH/$note_path"
cat -- "$PKM_NOTES_HOST_PATH/$note_path"
