"""Start the Compose project that writes to the notes folder saved by setup."""

import json
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

from app.setup_notes import DOCKER_HELP
from app.setup_notes import check_docker
from app.setup_notes import local_config_path


CONTAINER_NOTES = Path("/app/knowledge-base")


def load_notes_folder(config: Path) -> Path:
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"Could not read setup at {config}. Run 'python3 -m app.setup_notes'."
        ) from exc

    value = data.get("knowledge_base_path") if isinstance(data, dict) else None
    if not isinstance(value, str) or "\0" in value or not Path(value).is_absolute():
        raise ValueError(
            f"Setup at {config} needs an absolute notes path. Run 'python3 -m app.setup_notes'."
        )
    return Path(value)


def check_writable_folder(folder: Path) -> None:
    try:
        resolved = folder.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ValueError(
            f"The notes folder no longer exists at {folder}. Restore it or run "
            "'python3 -m app.setup_notes' to choose a new folder."
        ) from exc

    if resolved != folder or not folder.is_dir():
        raise ValueError(f"The saved notes path must be a directory without symlinks. {folder}")

    inbox = folder / "inbox"
    if inbox.is_symlink() or (inbox.exists() and not inbox.is_dir()):
        raise ValueError(f"The notes inbox must be a real directory. {inbox}")

    for directory in (folder, inbox) if inbox.is_dir() else (folder,):
        try:
            with tempfile.TemporaryFile(dir=directory):
                pass
        except OSError as exc:
            raise ValueError(f"Cannot write to the notes directory {directory}. {exc.strerror}") from exc


def verify_container_mount(marker_name: str) -> None:
    if not (CONTAINER_NOTES / marker_name).is_file():
        raise SystemExit("Docker did not see the selected local notes folder.")
    try:
        check_writable_folder(CONTAINER_NOTES)
    except (OSError, RuntimeError, ValueError) as exc:
        raise SystemExit(str(exc)) from None


def main() -> int:
    system = platform.system()
    if system not in DOCKER_HELP:
        print("This launcher supports Ubuntu and macOS.", file=sys.stderr)
        return 1

    try:
        folder = load_notes_folder(local_config_path(system))
        check_writable_folder(folder)
        if not check_docker(system):
            return 1
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Could not start PKM Telegram Bot. {exc}", file=sys.stderr)
        return 1

    env = os.environ.copy()
    for key in (
        "DATABASE_URL", "TEST_DATABASE_URL", "POSTGRES_USER", "POSTGRES_PASSWORD",
        "POSTGRES_DB", "REDIS_URL",
    ):
        env.pop(key, None)
    env.update(
        PKM_NOTES_HOST_PATH=str(folder),
        PKM_NOTES_UID=str(os.getuid()),
        PKM_NOTES_GID=str(os.getgid()),
    )
    project = Path(__file__).resolve().parents[1]
    command = [
        "docker", "compose", "--env-file", os.devnull, "--project-name", "pkm-notes",
        "-f", "docker-compose.yml", "-f", "docker-compose.notes.yml",
    ]

    def compose(*args: str) -> None:
        subprocess.run([*command, *args], cwd=project, env=env, check=True)

    print(f"Using notes folder {folder}", flush=True)
    step = "build the app image"
    try:
        compose("build", "app")
        step = f"verify Docker can write to {folder}"
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".pkm-mount-") as marker:
            compose(
                "run", "--rm", "--no-deps", "-T", "app", "python", "-c",
                "import sys\nfrom app.start_notes import verify_container_mount\n"
                "verify_container_mount(sys.argv[1])",
                Path(marker.name).name,
            )
        step = "start PostgreSQL and Redis"
        compose("up", "-d", "--wait", "--wait-timeout", "90", "postgres", "redis")
        step = "migrate the local database"
        compose("run", "--rm", "--no-deps", "-T", "app", "alembic", "upgrade", "head")
        step = "start the app and worker"
        compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "90", "app", "worker")
    except subprocess.CalledProcessError:
        print(f"Could not {step}. See the Docker output above.", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Could not {step}. {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStartup interrupted.", file=sys.stderr)
        return 130

    print(f"PKM Telegram Bot is running. New notes will appear in {folder / 'inbox'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
