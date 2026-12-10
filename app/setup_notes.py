"""Interactive preparation of a local notes folder."""

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


DOCKER_HELP = {
    "Linux": (
        "On Ubuntu, install Docker Engine with the Compose plugin. Start Docker "
        "and make sure your user can run 'docker info'.\n"
        "https://docs.docker.com/engine/install/ubuntu/"
    ),
    "Darwin": (
        "On macOS, install and open Docker Desktop, then wait for it to start.\n"
        "https://docs.docker.com/desktop/setup/install/mac-install/"
    ),
}


def docker_works(docker: str, *args: str) -> bool:
    try:
        result = subprocess.run(
            [docker, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def check_docker(system: str) -> bool:
    docker = shutil.which("docker")
    if docker is None:
        problem = "Docker was not found in your terminal."
    elif not docker_works(docker, "compose", "version"):
        problem = "Docker Compose is unavailable. Check that 'docker compose version' works."
    elif not docker_works(docker, "info", "--format", "{{.ServerVersion}}"):
        problem = "Cannot reach the Docker engine. Run 'docker info' to see the error."
    else:
        print("Docker and Docker Compose are ready.")
        return True

    print(problem, DOCKER_HELP[system], "Then run setup again.", sep="\n", file=sys.stderr)
    return False


def choose_notes_folder() -> Path | None:
    print(
        "\n1. Create a standalone notes folder\n"
        "2. Create a notes subfolder in an existing Obsidian vault\n"
        "0. Cancel"
    )
    choice = input("Choose an option [0] ").strip()
    if choice in {"", "0"}:
        return None
    if choice not in {"1", "2"}:
        raise ValueError("Choose 1 for a standalone folder, 2 for Obsidian, or 0 to cancel.")

    if choice == "1":
        entered_path = input("Path for the new notes folder [~/PKM Notes] ")
        path = Path(entered_path or "~/PKM Notes").expanduser()
        folder = path.parent.resolve() / path.name
        if not folder.parent.is_dir():
            raise ValueError(f"The parent folder must exist. Create it first.\n{folder.parent}")
    else:
        entered_path = input("Path to your Obsidian vault ")
        if not entered_path.strip():
            raise ValueError("Enter the path to your Obsidian vault.")
        vault = Path(entered_path).expanduser().resolve()
        if not vault.is_dir():
            raise ValueError(f"Choose an existing Obsidian vault folder.\n{vault}")
        name = input("Name for the new subfolder [PKM Telegram] ").strip() or "PKM Telegram"
        if name.startswith(".") or "/" in name or "\\" in name:
            raise ValueError("Enter a single visible folder name inside the vault.")
        folder = vault / name

    if folder.exists() or folder.is_symlink():
        raise ValueError(f"That path already exists. Choose a new folder name.\n{folder}")
    return folder


def local_config_path(system: str) -> Path:
    if system == "Darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", ""))
        root = xdg_config if xdg_config.is_absolute() else Path.home() / ".config"

    directory = (root / "pkm-telegram-bot").resolve()
    checkout = Path(__file__).resolve().parents[1]
    if directory.is_relative_to(checkout):
        raise ValueError("Choose a user configuration directory outside the project checkout.")
    return directory / "setup.json"


def save_config(config: Path, folder: Path) -> None:
    config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=config.parent, delete=False
        ) as file:
            temporary_path = Path(file.name)
            json.dump({"knowledge_base_path": str(folder)}, file, indent=2)
            file.write("\n")
        os.replace(temporary_path, config)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def main() -> int:
    system = platform.system()
    if system not in DOCKER_HELP:
        print("This setup wizard supports Ubuntu and macOS.", file=sys.stderr)
        return 1

    print("PKM Telegram Bot notes setup")
    try:
        if not check_docker(system):
            return 1
        folder = choose_notes_folder()
        if folder is None:
            print("Setup cancelled.")
            return 0
        config = local_config_path(system)
        if config.is_relative_to(folder):
            raise ValueError("Choose a notes folder separate from the local configuration.")
        print(f"\nNotes folder\n  {folder}\nLocal configuration\n  {config}")
        answer = input("Create this folder and save this configuration? [y/N] ")
        if answer.strip().lower() not in {"y", "yes"}:
            print("Setup cancelled.")
            return 0
    except (EOFError, KeyboardInterrupt) as exc:
        print("\nSetup cancelled.")
        return 130 if isinstance(exc, KeyboardInterrupt) else 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Setup could not finish. {exc}", file=sys.stderr)
        return 1

    try:
        folder.mkdir()
        try:
            save_config(config, folder)
        except OSError:
            try:
                folder.rmdir()
            except OSError as exc:
                print(f"Could not remove the newly created folder. {exc}", file=sys.stderr)
            raise
    except OSError as exc:
        print(f"Setup could not finish. {exc}", file=sys.stderr)
        return 1

    print(f"Created notes folder {folder}")
    print(f"Saved local configuration to {config}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
