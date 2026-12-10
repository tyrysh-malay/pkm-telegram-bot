import io
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest

from app import setup_notes


PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def wizard_environment(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    docker = bin_directory / "docker"
    docker.write_text(
        """#!/bin/sh
case "$*" in
    "compose version") test -z "$PKM_TEST_NO_COMPOSE" ;;
    "info --format {{.ServerVersion}}") test -z "$PKM_TEST_NO_ENGINE" ;;
    *) exit 2 ;;
esac
""",
        encoding="utf-8",
    )
    docker.chmod(0o700)
    env = {
        **os.environ,
        "HOME": str(home),
        "PATH": str(bin_directory),
        "XDG_CONFIG_HOME": str(tmp_path / "local config"),
        "PKM_TEST_NO_COMPOSE": "",
        "PKM_TEST_NO_ENGINE": "",
    }
    config_root = (
        home / "Library" / "Application Support"
        if platform.system() == "Darwin"
        else Path(env["XDG_CONFIG_HOME"])
    )
    return env, config_root / "pkm-telegram-bot" / "setup.json"


def run_wizard(env, answers):
    return subprocess.run(
        [sys.executable, "-m", "app.setup_notes"],
        input=answers,
        text=True,
        capture_output=True,
        cwd=PROJECT_ROOT,
        env=env,
        timeout=15,
    )


def test_creates_a_standalone_notes_folder_without_git(wizard_environment):
    env, config = wizard_environment
    result = run_wizard(env, "1\n\ny\n")
    folder = Path(env["HOME"]) / "PKM Notes"

    assert result.returncode == 0, result.stderr
    assert folder.is_dir()
    assert list(folder.iterdir()) == []
    assert json.loads(config.read_text(encoding="utf-8")) == {
        "knowledge_base_path": str(folder)
    }
    assert f"Created notes folder {folder}" in result.stdout
    assert f"Saved local configuration to {config}" in result.stdout


def test_creates_a_subfolder_in_a_vault_with_spaces_and_preserves_notes(
    tmp_path, wizard_environment
):
    env, config = wizard_environment
    vault = tmp_path / "Личный vault"
    vault.mkdir()
    (vault / ".obsidian").mkdir()
    note = vault / "Existing note.md"
    note.write_bytes(b"# Existing note\n")
    expected = vault / "Bot notes"

    result = run_wizard(env, f"2\n{vault}\nBot notes\nyes\n")

    assert result.returncode == 0, result.stderr
    assert expected.is_dir()
    assert json.loads(config.read_text(encoding="utf-8"))["knowledge_base_path"] == str(expected)
    assert f"Created notes folder {expected}" in result.stdout
    assert note.read_bytes() == b"# Existing note\n"
    assert sorted(path.name for path in vault.iterdir()) == [
        ".obsidian",
        "Bot notes",
        "Existing note.md",
    ]


@pytest.mark.parametrize("answer", ["", "\n", "n\n"])
def test_cancellation_at_confirmation_preserves_existing_config(
    tmp_path, wizard_environment, answer
):
    env, config = wizard_environment
    config.parent.mkdir(parents=True)
    old_config = b'{"knowledge_base_path":"/old/notes"}\n'
    config.write_bytes(old_config)
    folder = tmp_path / "Cancelled"

    result = run_wizard(env, f"1\n{folder}\n{answer}")

    assert result.returncode == 0, result.stderr
    assert "Setup cancelled." in result.stdout
    assert not folder.exists()
    assert config.read_bytes() == old_config


def test_refuses_to_reuse_an_existing_vault_subfolder(tmp_path, wizard_environment):
    env, config = wizard_environment
    folder = tmp_path / "PKM Telegram"
    folder.mkdir()
    note = folder / "note.md"
    note.write_text("Keep this", encoding="utf-8")

    result = run_wizard(env, f"2\n{tmp_path}\n\ny\n")

    assert result.returncode == 1
    assert "That path already exists." in result.stderr
    assert note.read_text(encoding="utf-8") == "Keep this"
    assert not config.exists()


def test_failed_config_write_removes_the_new_empty_folder(tmp_path, wizard_environment):
    env, config = wizard_environment
    config.mkdir(parents=True)
    folder = tmp_path / "New notes"

    result = run_wizard(env, f"1\n{folder}\ny\n")

    assert result.returncode == 1
    assert "Setup could not finish." in result.stderr
    assert not folder.exists()
    assert list(config.parent.iterdir()) == [config]


@pytest.mark.parametrize(
    ("unavailable", "message"),
    [
        ("binary", "Docker was not found"),
        ("compose", "Docker Compose is unavailable"),
        ("engine", "Cannot reach the Docker engine"),
    ],
)
def test_docker_failures_give_os_specific_help_before_any_writes(
    tmp_path, wizard_environment, unavailable, message
):
    env, config = wizard_environment
    if unavailable == "binary":
        env["PATH"] = str(tmp_path / "no-docker")
    else:
        env[f"PKM_TEST_NO_{unavailable.upper()}"] = "1"
    folder = tmp_path / "New notes"

    result = run_wizard(env, f"1\n{folder}\ny\n")

    assert result.returncode == 1
    assert message in result.stderr
    guidance = "open Docker Desktop" if platform.system() == "Darwin" else "On Ubuntu"
    assert guidance in result.stderr
    assert not folder.exists()
    assert not config.parent.exists()


def test_macos_uses_the_same_flow_and_saves_to_application_support(
    monkeypatch, capsys, wizard_environment
):
    env, _ = wizard_environment
    for variable in ("PATH", "HOME", "XDG_CONFIG_HOME", "PKM_TEST_NO_COMPOSE", "PKM_TEST_NO_ENGINE"):
        monkeypatch.setenv(variable, env[variable])
    monkeypatch.setattr(setup_notes.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(sys, "stdin", io.StringIO("1\n\ny\n"))
    home = Path(env["HOME"])
    config = home / "Library" / "Application Support" / "pkm-telegram-bot" / "setup.json"

    assert setup_notes.main() == 0
    assert json.loads(config.read_text(encoding="utf-8"))["knowledge_base_path"] == str(
        home / "PKM Notes"
    )
    assert not Path(env["XDG_CONFIG_HOME"]).exists()

    monkeypatch.setenv("PKM_TEST_NO_ENGINE", "1")
    assert setup_notes.main() == 1
    assert "open Docker Desktop" in capsys.readouterr().err
