# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for the project watcher."""

# Standard library imports
import os

# Third party imports
from lsprotocol.types import FileChangeType
import pytest
from watchdog.utils.dirsnapshot import DirectorySnapshot

# Local imports
from spyder.plugins.projects.utils.watcher import (
    ScandirFilter,
    WorkspaceWatcher,
)


def snapshot_paths(project, **kwargs):
    scandir_filter = ScandirFilter(str(project), **kwargs)
    return DirectorySnapshot(str(project), listdir=scandir_filter).paths


def relative_paths(project, paths):
    return {
        p.relative_to(project).as_posix() for p in map(type(project), paths)
    }


def test_filter_scandir(tmp_path):
    """Hidden and ignored folders are pruned, only editable files are kept."""
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "module.py").touch()
    (tmp_path / "pkg" / "data.bin").touch()
    (tmp_path / "pkg" / "__pycache__").mkdir()
    (tmp_path / "pkg" / "__pycache__" / "module.pyc").touch()
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "lib.py").touch()
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").touch()
    (tmp_path / ".hidden.py").touch()
    (tmp_path / "README.md").touch()

    paths = snapshot_paths(tmp_path, follow_gitignore=False)

    assert relative_paths(tmp_path, paths) == {
        ".",
        "pkg",
        "pkg/module.py",
        "README.md",
    }


@pytest.mark.parametrize("parent", ["build", ".hidden", "__pycache__"])
def test_filter_ignores_names_only_inside_project(tmp_path, parent):
    """
    Entries are filtered by their own name, so a project whose path contains
    an ignored name above its root is still tracked.
    """
    project = tmp_path / parent / "project"
    (project / "pkg").mkdir(parents=True)
    (project / "pkg" / "module.py").touch()
    (project / "pkg" / "data.bin").touch()

    for ignored in [".git", "build", "__pycache__"]:
        (project / ignored).mkdir()
        (project / ignored / "ignored.py").touch()

    paths = snapshot_paths(project, follow_gitignore=False)

    assert paths == {
        str(project),
        str(project / "pkg"),
        str(project / "pkg" / "module.py"),
    }


def test_filter_extra_folders_to_ignore(tmp_path):
    project = tmp_path / "project"
    for folder in ["vendor", "src"]:
        (project / folder).mkdir(parents=True)
        (project / folder / "module.py").touch()

    paths = snapshot_paths(
        project, follow_gitignore=False, folders_to_ignore=["vendor"]
    )

    assert relative_paths(project, paths) == {".", "src", "src/module.py"}


@pytest.mark.skipif(os.name == "nt", reason="Needs symlinks")
def test_filter_symlinked_project_uses_target_repository(tmp_path):
    """
    As git does, a project reached through a symlink follows the gitignore
    files of the repository its target is in.
    """
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".gitignore").write_text("ignored.py\n")
    (repo / "sub").mkdir()

    for name in ["kept.py", "ignored.py"]:
        (repo / "sub" / name).touch()

    project = tmp_path / "link"
    project.symlink_to(repo / "sub")

    paths = snapshot_paths(project)

    assert relative_paths(project, paths) == {".", "kept.py"}


@pytest.mark.skipif(os.name == "nt", reason="Needs symlinks")
def test_filter_project_under_symlinked_folder(tmp_path):
    """
    Anchored patterns in the repository's info/exclude apply, while gitignore
    files outside the repository don't when the path to the project goes
    through a symlink.
    """
    repo = tmp_path / "real" / "repo"
    (repo / ".git" / "info").mkdir(parents=True)
    (repo / ".git" / "info" / "exclude").write_text("/sub/ignored.py\n")
    (tmp_path / ".gitignore").write_text("kept.py\n")
    (repo / "sub").mkdir()

    for name in ["kept.py", "ignored.py"]:
        (repo / "sub" / name).touch()

    (tmp_path / "link").symlink_to(tmp_path / "real")
    project = tmp_path / "link" / "repo" / "sub"

    paths = snapshot_paths(project)

    assert relative_paths(project, paths) == {".", "kept.py"}


def test_changes_are_sent_together_in_order(qtbot):
    """Only repetitions of the last change of a path are dropped."""
    watcher = WorkspaceWatcher()
    handler = watcher.event_handler
    sent = []
    watcher.sig_files_changed.connect(sent.append)

    with qtbot.waitSignal(watcher.sig_files_changed):
        handler.sig_file_created.emit("a.py", False)
        handler.sig_file_modified.emit("a.py", False)
        handler.sig_file_modified.emit("a.py", False)
        handler.sig_file_moved.emit("a.py", "b.py", False)
        handler.sig_file_created.emit("a.py", False)
        handler.sig_file_deleted.emit("folder", True)

    assert sent == [
        [
            ("a.py", FileChangeType.Created, False),
            ("a.py", FileChangeType.Changed, False),
            ("b.py", FileChangeType.Created, False),
            ("a.py", FileChangeType.Deleted, False),
            ("a.py", FileChangeType.Created, False),
            ("folder", FileChangeType.Deleted, True),
        ]
    ]


def test_stop_sends_the_collected_changes(qapp):
    watcher = WorkspaceWatcher()
    sent = []
    watcher.sig_files_changed.connect(sent.append)
    watcher.event_handler.sig_file_deleted.emit("a.py", False)
    assert sent == []

    watcher.stop()
    assert sent == [[("a.py", FileChangeType.Deleted, False)]]
