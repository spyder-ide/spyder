# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Tests for grammars.py."""

# Standard library imports
import gc
import json
import logging
import os
import os.path as osp
import shutil
import subprocess
import sys
import threading
import weakref
from collections import deque

# Third party imports
import pytest
import tree_sitter_language_pack as language_pack

# Local imports
from spyder.api.highlighting import grammars
from spyder.api.highlighting.grammars import (
    CORE_GRAMMARS,
    DOWNLOAD_DEADLINE,
    PACK_ERRORS,
    Grammar,
    get_core_grammars,
    get_grammar,
    start_bundle_check,
)
from spyder.config.base import get_conf_path


real_pack = grammars._make_pack

WAIT = 30
"""Seconds a test waits for a thread of grammars.py."""


class FakePack:
    """Pack with chosen sets of unpacked and built-in grammars and a bundle.

    The grammars come from the real pack, which the test session downloaded.
    """

    def __init__(
        self, folder, unpacked=(), bundle=True, online=True, built_in=()
    ):
        self.folder = folder
        self.unpacked = set(unpacked)
        self.built_in = set(built_in)
        self.bundle = bundle
        self.online = online
        self.downloads = []
        self.unpacks = []
        self.deadlines = []
        self.error = None
        self.threads = []

    def cache_dir(self):
        return osp.join(self.folder, "libs")

    def has_language(self, name):
        return real_pack().has_language(name)

    def available_languages(self):
        return sorted(self.unpacked | self.built_in)

    def downloaded_languages(self):
        return sorted(self.unpacked)

    def language_with_deadline(self, name, deadline_secs):
        self.deadlines.append(deadline_secs)
        return self.language(name)

    def language(self, name):
        self.threads.append(threading.current_thread())
        if self.error is not None:
            raise self.error

        if not self.bundle:
            if not self.online:
                raise language_pack.DownloadError("The network is down")
            self.downloads.append(name)
            self.bundle = True

        if name not in self.unpacked:
            self.unpacks.append(name)
            self.unpacked.add(name)

        return real_pack().language(name)

    def language_cache_only(self, name):
        if name not in self.unpacked | self.built_in:
            raise language_pack.CacheMissError(name)

        return real_pack().language(name)


@pytest.fixture
def fresh_state(monkeypatch):
    """Forget the grammars made and the bundle checked before."""
    monkeypatch.setattr(grammars, "_grammars", {})
    monkeypatch.setattr(grammars, "_locks", {})
    monkeypatch.setattr(grammars, "_waiting_calls", {})
    monkeypatch.setattr(grammars, "_failed_calls", {})
    monkeypatch.setattr(grammars, "_jobs", deque())
    monkeypatch.setattr(grammars, "_verified_bundle", None)
    yield
    wait_for_jobs()


@pytest.fixture
def make_pack(fresh_state, monkeypatch, tmp_path):
    """Use a :class:`FakePack`."""

    def make(**kwargs):
        pack = FakePack(str(tmp_path), **kwargs)
        monkeypatch.setattr(grammars, "_make_pack", lambda: pack)
        monkeypatch.setattr(grammars, "_is_bundle_usable", lambda: pack.bundle)
        return pack

    return make


@pytest.fixture
def thread_errors(monkeypatch):
    """Call it in a test to get the errors that end a thread from then on."""
    errors = []

    def record():
        # pytest sets its own hook for the call of a test.
        monkeypatch.setattr(
            threading,
            "excepthook",
            lambda args: errors.append(args.exc_value),
        )
        return errors

    return record


@pytest.fixture
def bundle_path():
    """The bundle that the test session downloaded."""
    if grammars._has_built_in_grammars():
        pytest.skip("The language pack has built-in grammars and no bundle")

    folder = osp.join(grammars._get_pack_folder(), "bundles")
    (name,) = os.listdir(folder)
    return osp.join(folder, name)


@pytest.fixture
def pack_folder(fresh_state, bundle_path, monkeypatch, tmp_path):
    """Folder of the real pack with its manifest and no bundle."""
    source = grammars._get_pack_folder()
    folder = tmp_path / "tree-sitter-language-pack" / osp.basename(source)
    (folder / "bundles").mkdir(parents=True)
    shutil.copy(osp.join(source, "manifest.json"), folder)
    monkeypatch.setattr(grammars, "get_grammars_path", lambda: str(tmp_path))
    return folder


def wait_for_jobs():
    """Wait until the thread of grammars.py has done its jobs."""
    while (worker := grammars._worker) is not None:
        worker.join(WAIT)
        assert not worker.is_alive()


def test_unpacked_grammar_is_used(make_pack):
    pack = make_pack(unpacked={"python"})

    grammar = get_grammar("python")

    assert isinstance(grammar, Grammar)
    assert grammar.name == "python"
    assert pack.unpacks == []


def test_grammar_is_unpacked_from_the_bundle_on_another_thread(make_pack):
    pack = make_pack()
    unpacked = threading.Event()

    assert get_grammar("json", unpacked.set) is None
    assert unpacked.wait(WAIT)

    assert get_grammar("json").name == "json"
    assert pack.unpacks == ["json"]
    assert pack.downloads == []
    assert pack.deadlines == []
    assert threading.current_thread() not in pack.threads
    assert all(thread.daemon for thread in pack.threads)


def test_grammar_is_unpacked_once_for_several_requests(
    make_pack, monkeypatch
):
    pack = make_pack()
    release = threading.Event()
    language = pack.language

    def slow_language(name):
        release.wait(WAIT)
        return language(name)

    monkeypatch.setattr(pack, "language", slow_language)
    calls = []

    get_grammar("json", lambda: calls.append(1))
    get_grammar("json", lambda: calls.append(2))
    release.set()
    wait_for_jobs()

    assert pack.unpacks == ["json"]
    assert sorted(calls) == [1, 2]


def test_related_grammar_is_used_until_the_grammar_is_unpacked(make_pack):
    make_pack(unpacked={"python"})
    unpacked = threading.Event()

    assert get_grammar("cython", unpacked.set).name == "python"
    assert unpacked.wait(WAIT)

    assert get_grammar("cython").name == "cython"


def test_bundle_that_is_not_usable_is_downloaded_at_an_unpack(make_pack):
    pack = make_pack(bundle=False)
    unpacked = threading.Event()

    assert get_grammar("toml", unpacked.set) is None
    assert unpacked.wait(WAIT)

    assert get_grammar("toml").name == "toml"
    assert pack.downloads == ["toml"]
    assert pack.deadlines == [DOWNLOAD_DEADLINE]
    assert threading.current_thread() not in pack.threads

    start_bundle_check()
    wait_for_jobs()
    assert pack.downloads == ["toml"]


def test_unpacked_grammar_replaces_the_related_grammar(make_pack):
    pack = make_pack(unpacked={"python"}, bundle=False)
    unpacked = threading.Event()

    assert get_grammar("cython", unpacked.set).name == "python"
    assert unpacked.wait(WAIT)

    assert get_grammar("cython").name == "cython"
    assert pack.downloads == ["cython"]


def test_failed_download_at_an_unpack_is_tried_again(make_pack, caplog):
    pack = make_pack(unpacked={"python"}, bundle=False, online=False)
    calls = []

    with caplog.at_level(logging.WARNING, logger=grammars.__name__):
        assert get_grammar("cython", lambda: calls.append(1)).name == "python"
        wait_for_jobs()

    assert "Could not unpack the tree-sitter grammar for 'cython'" in (
        caplog.text
    )
    assert calls == []
    assert grammars._waiting_calls == {}
    assert get_grammar("cython").name == "python"
    wait_for_jobs()

    pack.online = True
    unpacked = threading.Event()
    assert get_grammar("cython", unpacked.set).name == "python"
    assert unpacked.wait(WAIT)
    assert get_grammar("cython").name == "cython"
    # The request that failed is answered too.
    assert calls == [1]


def test_download_for_a_grammar_unpacks_the_grammars_that_failed(make_pack):
    pack = make_pack(bundle=False, online=False)
    calls = []
    get_grammar("toml", lambda: calls.append("toml"))
    get_grammar("json", lambda: calls.append("json"))
    wait_for_jobs()
    assert calls == []

    pack.online = True
    get_grammar("lua", lambda: calls.append("lua"))
    wait_for_jobs()

    assert sorted(calls) == ["json", "lua", "toml"]
    assert get_grammar("toml").name == "toml"
    assert get_grammar("json").name == "json"
    assert pack.downloads == ["lua"]
    assert grammars._failed_calls == {}


def test_bundle_download_unpacks_the_grammars_that_failed(make_pack):
    pack = make_pack(bundle=False, online=False)
    unpacked = threading.Event()
    get_grammar("toml", unpacked.set)
    wait_for_jobs()

    pack.online = True
    start_bundle_check()

    assert unpacked.wait(WAIT)
    assert get_grammar("toml").name == "toml"


def test_failed_unpack_does_not_keep_the_object_of_its_call(
    make_pack, monkeypatch
):
    class Session:
        calls = 0

        def unpacked(self):
            Session.calls += 1

    # pytest keeps the log records. The record of the failure holds the
    # error, and with its traceback the calls of the unpack.
    monkeypatch.setattr(grammars.logger, "warning", lambda *args: None)
    pack = make_pack(bundle=False, online=False)
    session = Session()
    get_grammar("toml", session.unpacked)
    wait_for_jobs()
    reference = weakref.ref(session)
    del session
    gc.collect()

    assert reference() is None

    pack.online = True
    get_grammar("json")
    wait_for_jobs()

    assert Session.calls == 0
    assert pack.unpacks == ["json"]
    assert grammars._failed_calls == {}


def test_error_in_an_unpack_does_not_stop_later_ones(
    make_pack, thread_errors
):
    pack = make_pack()
    pack.error = RuntimeError("unexpected")
    errors = thread_errors()

    get_grammar("json")
    wait_for_jobs()

    assert errors == [pack.error]
    assert grammars._waiting_calls == {}

    pack.error = None
    unpacked = threading.Event()
    get_grammar("json", unpacked.set)
    assert unpacked.wait(WAIT)


def test_error_in_the_bundle_download_does_not_stop_unpacks(
    make_pack, monkeypatch, thread_errors
):
    pack = make_pack(bundle=False)
    error = RuntimeError("unexpected")
    release = threading.Event()

    def download():
        release.wait(WAIT)
        raise error

    monkeypatch.setattr(grammars, "get_core_grammars", download)
    errors = thread_errors()
    start_bundle_check()
    unpacked = threading.Event()
    get_grammar("toml", unpacked.set)
    release.set()

    assert unpacked.wait(WAIT)
    wait_for_jobs()
    assert errors == [error]
    assert grammars._waiting_calls == {}
    assert pack.downloads == ["toml"]


@pytest.mark.parametrize("error_class", PACK_ERRORS)
def test_failed_unpack_is_logged(make_pack, caplog, error_class):
    pack = make_pack()
    pack.error = error_class("The bundle is damaged")
    calls = []

    with caplog.at_level(logging.WARNING, logger=grammars.__name__):
        get_grammar("json", lambda: calls.append(1))
        wait_for_jobs()

    assert "Could not unpack the tree-sitter grammar for 'json'" in (
        caplog.text
    )
    assert calls == []

    pack.error = None
    unpacked = threading.Event()
    get_grammar("json", unpacked.set)
    assert unpacked.wait(WAIT)
    assert get_grammar("json").name == "json"


def test_language_outside_the_pack_uses_related_grammar(make_pack):
    make_pack(unpacked={"python"})

    assert get_grammar("enaml").name == "python"


def test_language_outside_the_pack_unpacks_related_grammar(make_pack):
    make_pack()
    unpacked = threading.Event()

    assert get_grammar("enaml", unpacked.set) is None
    assert unpacked.wait(WAIT)

    assert get_grammar("enaml").name == "python"


def test_unknown_language_has_no_grammar(make_pack):
    pack = make_pack()

    assert get_grammar("not-a-language") is None
    wait_for_jobs()
    assert pack.unpacks == []


def test_language_id_is_mapped_to_its_grammar(make_pack):
    make_pack(unpacked={"bash"})

    assert get_grammar("shellscript").name == "bash"


def test_get_core_grammars_uses_the_deadline(make_pack):
    pack = make_pack(unpacked={"python", "json"}, bundle=False)

    get_core_grammars()

    assert pack.downloads == [CORE_GRAMMARS[0]]
    assert sorted(pack.unpacks) == sorted(
        set(CORE_GRAMMARS) - {"python", "json"}
    )
    assert pack.deadlines == [DOWNLOAD_DEADLINE] * len(CORE_GRAMMARS)


def test_get_core_grammars_raises_when_download_fails(make_pack):
    make_pack(bundle=False, online=False)

    with pytest.raises(language_pack.DownloadError, match="network is down"):
        get_core_grammars()


def test_start_bundle_check_skips_the_download_of_a_usable_bundle(make_pack):
    pack = make_pack()

    start_bundle_check()
    wait_for_jobs()

    assert pack.threads == []


def test_start_bundle_check_downloads_a_missing_bundle(make_pack):
    pack = make_pack(bundle=False)

    start_bundle_check()
    wait_for_jobs()

    assert pack.downloads == [CORE_GRAMMARS[0]]
    assert threading.current_thread() not in pack.threads
    assert all(thread.daemon for thread in pack.threads)


def test_grammars_asked_for_during_the_bundle_download_are_unpacked(
    make_pack, monkeypatch
):
    pack = make_pack(bundle=False)
    release = threading.Event()
    language = pack.language

    def slow_language(name):
        release.wait(WAIT)
        return language(name)

    monkeypatch.setattr(pack, "language", slow_language)
    start_bundle_check()
    unpacked = threading.Event()

    assert get_grammar("toml", unpacked.set) is None
    release.set()

    assert unpacked.wait(WAIT)
    assert get_grammar("toml").name == "toml"


def test_failed_bundle_download_is_logged(make_pack, caplog):
    make_pack(bundle=False, online=False)

    with caplog.at_level(logging.WARNING, logger=grammars.__name__):
        start_bundle_check()
        wait_for_jobs()

    assert "Could not download the tree-sitter grammars" in caplog.text


def test_start_bundle_check_downloads_nothing_with_built_in_grammars(
    make_pack, caplog
):
    pack = make_pack(bundle=False, built_in={"python"})

    with caplog.at_level(logging.WARNING, logger=grammars.__name__):
        start_bundle_check()
        wait_for_jobs()

    assert pack.threads == []
    assert caplog.text == ""
    assert get_grammar("python").name == "python"


def test_pack_with_only_unpacked_grammars_has_no_built_in_grammars(make_pack):
    make_pack(unpacked={"python"})

    assert not grammars._has_built_in_grammars()


def test_grammars_are_kept_in_the_configuration_directory():
    folder = get_conf_path("grammars")

    cache = grammars._make_pack().cache_dir()
    assert osp.commonpath([cache, folder]) == folder
    assert grammars._has_built_in_grammars() or grammars._is_bundle_usable()


def test_bundle_with_the_checksum_of_the_manifest_is_usable(
    pack_folder, bundle_path
):
    assert not grammars._is_bundle_usable()

    shutil.copy(bundle_path, pack_folder / "bundles")

    assert grammars._is_bundle_usable()

    os.remove(pack_folder / "manifest.json")
    assert not grammars._is_bundle_usable()


def damaged(data):
    return data[:-1] + bytes([data[-1] ^ 1])


def truncated(data):
    return data[: len(data) // 2]


@pytest.mark.parametrize("change", [damaged, truncated])
def test_changed_bundle_is_downloaded_at_an_unpack(
    pack_folder, bundle_path, change, monkeypatch
):
    name = osp.basename(bundle_path)
    bundles = pack_folder / "bundles"
    with open(bundle_path, "rb") as file:
        (bundles / name).write_bytes(change(file.read()))
    partial_download = bundles / f".{name}.tmp.{os.getpid()}.0"
    partial_download.write_bytes(b"partial")
    pack = FakePack(str(pack_folder))
    monkeypatch.setattr(grammars, "_make_pack", lambda: pack)
    unpacked = threading.Event()

    assert get_grammar("lua", unpacked.set) is None
    assert unpacked.wait(WAIT)

    assert pack.deadlines == [DOWNLOAD_DEADLINE]
    assert not partial_download.exists()


def test_manifest_that_is_not_json_is_downloaded_again_at_an_unpack(
    pack_folder, bundle_path, monkeypatch
):
    shutil.copy(bundle_path, pack_folder / "bundles")
    manifest = pack_folder / "manifest.json"
    manifest.write_bytes(truncated(manifest.read_bytes()))
    pack = FakePack(str(pack_folder))
    monkeypatch.setattr(grammars, "_make_pack", lambda: pack)
    unpacked = threading.Event()

    assert not grammars._is_bundle_usable()
    assert get_grammar("lua", unpacked.set) is None
    assert unpacked.wait(WAIT)

    assert pack.deadlines == [DOWNLOAD_DEADLINE]
    # The real pack, which unpacks for the fake one, wrote a new manifest.
    assert grammars._is_bundle_usable()


def test_bundle_with_its_checksum_is_unpacked_without_a_download(
    pack_folder, bundle_path, monkeypatch
):
    shutil.copy(bundle_path, pack_folder / "bundles")
    pack = FakePack(str(pack_folder))
    monkeypatch.setattr(grammars, "_make_pack", lambda: pack)
    unpacked = threading.Event()

    assert get_grammar("lua", unpacked.set) is None
    assert unpacked.wait(WAIT)

    assert pack.unpacks == ["lua"]
    assert pack.deadlines == []


def test_bundle_of_another_platform_is_not_usable(pack_folder, bundle_path):
    names = grammars._get_platform_names()
    with open(pack_folder / "manifest.json", encoding="utf-8") as file:
        platforms = json.load(file)["platforms"]
    other = next(name for name in platforms if name not in names)
    sha256 = platforms[other]["sha256"]

    shutil.copy(
        bundle_path, pack_folder / "bundles" / f"{other}-{sha256}.tar.zst"
    )

    assert not grammars._is_bundle_usable()


def test_partial_downloads_of_ended_processes_are_removed(
    pack_folder, bundle_path
):
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    bundles = pack_folder / "bundles"
    name = osp.basename(bundle_path)
    shutil.copy(bundle_path, bundles)
    for pid in (ended.pid, os.getpid(), os.getppid()):
        (bundles / f".{name}.tmp.{pid}.0").write_bytes(b"partial")

    start_bundle_check()
    wait_for_jobs()

    # The parent of this process runs, so it can still be downloading.
    assert sorted(os.listdir(bundles)) == sorted(
        [name, f".{name}.tmp.{os.getppid()}.0"]
    )


@pytest.mark.parametrize("name", CORE_GRAMMARS)
def test_core_grammar_of_the_pack_has_a_highlight_query(name):
    grammar = get_grammar(name)

    assert grammar.name == name
    assert grammar.highlights.pattern_count > 0


def test_cpp_query_includes_the_c_query():
    assert (
        get_grammar("cpp").highlights.pattern_count
        > get_grammar("c").highlights.pattern_count
    )


def test_get_grammar_on_several_threads(monkeypatch):
    monkeypatch.setattr(grammars, "_grammars", {})
    results = []

    def load(name):
        try:
            results.append(get_grammar(name).name)
        except BaseException as error:
            results.append(error)

    threads = [
        threading.Thread(target=load, args=(name,))
        for name in ("python", "json", "python")
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    assert sorted(results) == ["json", "python", "python"]


def test_missing_queries_folder_raises(monkeypatch, tmp_path):
    """An installation without the query files fails instead of using
    the queries of the pack."""
    monkeypatch.setattr(grammars, "QUERIES_PATH", str(tmp_path / "queries"))

    with pytest.raises(FileNotFoundError, match="Highlight queries not found"):
        grammars._read_spyder_query("python")
