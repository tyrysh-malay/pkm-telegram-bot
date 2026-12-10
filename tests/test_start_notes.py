import errno
import json
import os
import subprocess
from pathlib import Path

import pytest

from app import start_notes


@pytest.fixture
def notes_launch(tmp_path, monkeypatch):
    folder = tmp_path / "Личный vault" / "Заметки бота"
    folder.mkdir(parents=True)
    config = tmp_path / "setup.json"
    config.write_text(json.dumps({"knowledge_base_path": str(folder)}), encoding="utf-8")
    monkeypatch.setattr(start_notes.platform, "system", lambda: "Linux")
    monkeypatch.setattr(start_notes, "local_config_path", lambda _system: config)
    monkeypatch.setattr(start_notes, "check_docker", lambda _system: True)
    calls = []

    def run(command, *, cwd, env, check):
        calls.append((command, env))
        if command[-3:-1] == ["python", "-c"]:
            assert (folder / command[-1]).is_file()

    monkeypatch.setattr(start_notes.subprocess, "run", run)
    return folder, config, calls


def test_launch_reuses_saved_path_and_starts_workloads_after_migration(
    notes_launch, monkeypatch, capsys
):
    folder, config, calls = notes_launch
    old_note = folder / "Existing note.md"
    old_note.write_text("Keep this", encoding="utf-8")
    saved_config = config.read_bytes()
    monkeypatch.setenv("KNOWLEDGE_BASE_PATH", "/another/notes")
    monkeypatch.setenv("DATABASE_URL", "postgresql://example.invalid/development")
    monkeypatch.setenv("PKM_NOTES_HOST_PATH", "/wrong/host/folder")

    assert start_notes.main() == start_notes.main() == 0

    expected_steps = ["build", "run", "up", "run", "up"]
    assert [command[10] for command, _env in calls] == expected_steps * 2
    assert calls[3][0][-3:] == ["alembic", "upgrade", "head"]
    assert calls[4][0][-2:] == ["app", "worker"]
    for command, env in calls:
        assert command[:10] == [
            "docker", "compose", "--env-file", os.devnull, "--project-name", "pkm-notes",
            "-f", "docker-compose.yml", "-f", "docker-compose.notes.yml",
        ]
        assert env["PKM_NOTES_HOST_PATH"] == str(folder)
        assert env["PKM_NOTES_UID"] == str(os.getuid())
        assert env["PKM_NOTES_GID"] == str(os.getgid())
        assert "DATABASE_URL" not in env
    assert str(folder / "inbox") in capsys.readouterr().out
    assert config.read_bytes() == saved_config
    assert old_note.read_text(encoding="utf-8") == "Keep this"
    assert list(folder.iterdir()) == [old_note]


@pytest.mark.parametrize("data", [None, "{", "[]", '{"knowledge_base_path":"relative"}'])
def test_missing_or_invalid_setup_stops_before_compose(notes_launch, capsys, data):
    folder, config, calls = notes_launch
    if data is None:
        config.unlink()
    else:
        config.write_text(data, encoding="utf-8")

    assert start_notes.main() == 1

    assert "python3 -m app.setup_notes" in capsys.readouterr().err
    assert calls == []
    assert list(folder.iterdir()) == []


def test_missing_notes_folder_is_not_recreated(notes_launch, capsys):
    folder, config, calls = notes_launch
    folder.rmdir()
    original = config.read_bytes()

    assert start_notes.main() == 1

    error = capsys.readouterr().err
    assert str(folder) in error and "no longer exists" in error
    assert calls == []
    assert not folder.exists()
    assert config.read_bytes() == original


@pytest.mark.parametrize("location", [".", "inbox"])
def test_unwritable_folder_stops_before_compose(notes_launch, monkeypatch, capsys, location):
    folder, _config, calls = notes_launch
    blocked = folder / location
    blocked.mkdir(exist_ok=True)
    temporary_file = start_notes.tempfile.TemporaryFile

    def temp_file(*, dir):
        if dir == blocked:
            raise PermissionError(errno.EACCES, "Permission denied")
        return temporary_file(dir=dir)

    monkeypatch.setattr(start_notes.tempfile, "TemporaryFile", temp_file)

    assert start_notes.main() == 1

    error = capsys.readouterr().err
    assert str(blocked) in error and "Cannot write" in error
    assert calls == []


def test_symlink_replacing_saved_folder_cannot_redirect_notes(notes_launch, tmp_path, capsys):
    folder, _config, calls = notes_launch
    folder.rmdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    folder.symlink_to(elsewhere, target_is_directory=True)

    assert start_notes.main() == 1

    assert "without symlinks" in capsys.readouterr().err
    assert calls == []
    assert list(elsewhere.iterdir()) == []


def test_docker_mount_failure_never_starts_services(notes_launch, monkeypatch, capsys):
    folder, _config, calls = notes_launch
    run = start_notes.subprocess.run

    def fail_mount(command, **kwargs):
        run(command, **kwargs)
        if command[10] == "run":
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(start_notes.subprocess, "run", fail_mount)

    assert start_notes.main() == 1

    assert f"Could not verify Docker can write to {folder}" in capsys.readouterr().err
    assert [command[10] for command, _env in calls] == ["build", "run"]
    assert list(folder.iterdir()) == []


def test_container_requires_the_local_folder_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(start_notes, "CONTAINER_NOTES", tmp_path)

    with pytest.raises(SystemExit, match="did not see the selected local notes folder"):
        start_notes.verify_container_mount(".pkm-mount-absent")

    marker = tmp_path / ".pkm-mount-present"
    marker.touch()
    start_notes.verify_container_mount(marker.name)
    assert list(tmp_path.iterdir()) == [marker]
