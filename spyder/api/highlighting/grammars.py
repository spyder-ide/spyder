# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Tree-sitter grammars and their highlight queries.

Grammars are looked up by LSP ``languageId``. They come from
``tree-sitter-language-pack``. That package downloads one bundle with the
compiled grammars of all its languages and keeps it in the ``grammars``
folder of Spyder's configuration directory. A grammar is unpacked from the
bundle the first time it is needed. A build of the package with built-in
grammars, such as the one of conda-forge, has no bundle and downloads nothing.

Spyder downloads the bundle, and unpacks the grammars of
:data:`CORE_GRAMMARS`, when it starts if the bundle is missing or damaged. It
does the same when the first use of a grammar finds the bundle in that state.
Grammars are unpacked, and the bundle downloaded, on another thread. Until a
grammar is unpacked the grammar of a close language is used if it is unpacked
(see :data:`FALLBACK_GRAMMARS`). Without one the text has no grammar.

The highlight query of a grammar is the file ``queries/<grammar>.scm`` of this
package if there is one. Otherwise it is the query of the language pack.

A grammar can also have an extend query, ``queries/<grammar>.extend.scm``. It
colors text that the parser could not make a node of, such as a string that
is not closed. Each of its patterns sets the ``extend`` property to ``line``
or ``text``. The capture then runs from the start of its node to the end of
the line or of the whole text, over any other capture. The query only runs on
texts with syntax errors.
"""

from __future__ import annotations

# Standard library imports
import hashlib
import inspect
import json
import logging
import os
import os.path as osp
import platform
import re
import sys
import threading
import weakref
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

# Third party imports
import psutil
import tree_sitter
import tree_sitter_language_pack as language_pack

# Local imports
from spyder.api.highlighting.tokens import get_capture_kind
from spyder.config.base import get_conf_path


logger = logging.getLogger(__name__)

QUERIES_PATH = osp.join(osp.dirname(osp.realpath(__file__)), "queries")

CORE_GRAMMARS: tuple[str, ...] = (
    "bash",
    "c",
    "cpp",
    "fortran",
    "javascript",
    "json",
    "markdown",
    "python",
    "yaml",
)
"""Names of the grammars that are unpacked when the bundle is downloaded at
startup."""

DOWNLOAD_DEADLINE = 600
"""Seconds the download of the bundle can take. The pack's own limit of 60 s
is too short for its 25 MB on links slower than about 3.3 Mbit/s."""

PACK_ERRORS = (
    language_pack.DownloadError,
    language_pack.ChecksumMismatchError,
    language_pack.CacheLockError,
    language_pack.AcquisitionTimeoutError,
    language_pack.UntrustedBundleError,
)
"""Errors of the language pack that mean getting a grammar failed."""

_PARTIAL_DOWNLOAD = re.compile(r"\..+\.tar\.zst\.tmp\.(\d+)\.\d+")
"""File name of a bundle while a process, whose id it holds, downloads it."""

GRAMMAR_NAMES: dict[str, str] = {
    "shellscript": "bash",
    "gettext": "po",
}
"""LSP ``languageId`` -> grammar name, where they differ."""

FALLBACK_GRAMMARS: dict[str, str] = {
    "cython": "python",
    "enaml": "python",
    "fortran77": "fortran",
    "opencl": "c",
}
"""
Grammar name -> grammar of a close language. It is used when the language
pack does not have the grammar or could not download it.
"""

EXTENSION_LANGUAGE_IDS: dict[str, str] = {
    ".toml": "toml",
    ".ipynb": "json",
    ".m": "matlab",
    ".xml": "xml",
    ".sql": "sql",
    ".lua": "lua",
    ".rb": "ruby",
    ".tex": "latex",
    ".ini": "ini",
    ".cfg": "ini",
    ".cnf": "ini",
    ".properties": "ini",
    ".session": "ini",
    ".inf": "ini",
    ".reg": "ini",
    ".url": "ini",
    ".aut": "ini",
    ".iss": "ini",
}
"""File extension -> grammar name, for files of no language Spyder knows."""

INHERITED_QUERIES: dict[str, tuple[str, ...]] = {
    "cpp": ("c",),
}
"""Grammars whose query in the pack extends the queries of other grammars."""

EXTEND_SCOPES = ("line", "text")


@dataclass(frozen=True)
class Grammar:
    """A tree-sitter language with its compiled highlight query."""

    name: str
    language: tree_sitter.Language
    highlights: tree_sitter.Query

    capture_kinds: dict[str, int | None]
    """Capture name -> ``TokenKind`` value. ``None`` captures are ignored."""

    extend: tree_sitter.Query | None = None
    """Extend query, if the grammar has one."""

    extend_scopes: tuple[str, ...] = ()
    """``line`` or ``text`` for every pattern of :attr:`extend`."""


def get_grammar_name(language_id: str) -> str:
    """Name of the grammar that parses the LSP ``language_id``."""
    return GRAMMAR_NAMES.get(language_id, language_id)


def get_language_id_for_filename(filename: str) -> str | None:
    """LSP ``languageId`` of a file whose language Spyder does not know."""
    extension = osp.splitext(filename)[1].lower()
    return EXTENSION_LANGUAGE_IDS.get(extension)


def _read_spyder_query(name: str, suffix: str = "") -> str | None:
    """Query that this package has for a grammar, if any.

    Raises
    ------
    FileNotFoundError
        If the folder of the queries is missing, as in an installation
        without the package data.
    """
    if not osp.isdir(QUERIES_PATH):
        raise FileNotFoundError(f"Highlight queries not found: {QUERIES_PATH}")

    path = osp.join(QUERIES_PATH, f"{name}{suffix}.scm")
    if not osp.isfile(path):
        return None

    with open(path, encoding="utf-8") as file:
        return file.read()


def _get_pack_query(name: str) -> str | None:
    """Query of the language pack for a grammar, after the ones it extends."""
    parts = []
    for parent in INHERITED_QUERIES.get(name, ()):
        parts.append(_get_pack_query(parent))

    parts.append(language_pack.get_highlights_query(name))
    if any(part is None for part in parts):
        return None

    return "\n".join(parts)


def get_grammars_path() -> str:
    """Folder that holds the unpacked grammars."""
    return get_conf_path("grammars")


def _make_pack() -> language_pack.Pack:
    # A Pack only works on the thread that made it.
    config = language_pack.PackConfig(cache_dir=get_grammars_path())
    return language_pack.pack_with_config(config)


def _load_grammar(name: str) -> Grammar | None:
    """Make a grammar from the folder of unpacked grammars.

    The result is ``None`` if the pack does not have the grammar or there is
    no usable highlight query for it. A grammar that is not in the folder
    raises ``CacheMissError``.
    """
    pack = _make_pack()
    if not pack.has_language(name):
        return None

    language = pack.language_cache_only(name)
    own = _read_spyder_query(name)
    source = own or _get_pack_query(name)
    if not source:
        logger.warning("No highlight query for the %r grammar", name)
        return None

    try:
        highlights = tree_sitter.Query(language, source)
    except tree_sitter.QueryError as error:
        if own:
            raise
        # Queries of the language pack are written for other tools and can
        # use predicates that tree-sitter's Python bindings reject.
        logger.warning(
            "The highlight query for the %r grammar is not usable: %s",
            name,
            error,
        )
        return None

    extend = None
    extend_scopes = []
    extend_source = _read_spyder_query(name, ".extend")
    if extend_source is not None:
        extend = tree_sitter.Query(language, extend_source)
        for index in range(extend.pattern_count):
            scope = extend.pattern_settings(index).get("extend")
            if scope not in EXTEND_SCOPES:
                raise ValueError(
                    f"Pattern {index} of the extend query for {name!r} sets "
                    f"extend to {scope!r} instead of one of {EXTEND_SCOPES}"
                )
            extend_scopes.append(scope)

    capture_kinds = {}
    for query in (highlights, extend):
        if query is None:
            continue
        for index in range(query.capture_count):
            capture = query.capture_name(index)
            kind = get_capture_kind(capture)
            capture_kinds[capture] = None if kind is None else int(kind)

    return Grammar(
        name, language, highlights, capture_kinds, extend, tuple(extend_scopes)
    )


def _has_built_in_grammars() -> bool:
    """Whether grammars are compiled into the pack. It has no bundle then."""
    pack = _make_pack()
    return bool(
        set(pack.available_languages()) - set(pack.downloaded_languages())
    )


def _get_pack_folder() -> str:
    # The pack keeps its manifest and its bundles next to the folder of
    # unpacked grammars.
    return osp.dirname(_make_pack().cache_dir())


def _get_platform_names() -> set[str]:
    """Names that the manifest of the pack can give this platform."""
    system = {"linux": "linux", "darwin": "macos", "win32": "windows"}.get(
        sys.platform, sys.platform
    )
    machine = platform.machine().lower()
    for names in ({"x86_64", "amd64"}, {"aarch64", "arm64"}):
        if machine in names:
            return {f"{system}-{name}" for name in names}

    return {f"{system}-{machine}"}


def _read_manifest() -> dict | None:
    """Manifest of the pack. ``None`` if it is missing or is not valid JSON."""
    path = osp.join(_get_pack_folder(), "manifest.json")
    if not osp.isfile(path):
        return None

    try:
        with open(path, encoding="utf-8") as file:
            return json.load(file)
    except json.JSONDecodeError:
        return None


_verified_bundle: tuple[str, int, int] | None = None
"""Path, size and modification time of the bundle whose checksum matched."""


def _is_bundle_usable() -> bool:
    """Whether the pack unpacks grammars from the bundle without network.

    It does if it has a manifest that is valid JSON and the bundle of this
    platform with the checksum that the manifest gives. Otherwise it downloads
    them.
    """
    global _verified_bundle

    manifest = _read_manifest()
    if manifest is None:
        return False

    folder = _get_pack_folder()
    platforms = manifest["platforms"]
    for name in _get_platform_names() & platforms.keys():
        sha256 = platforms[name]["sha256"]
        path = osp.join(folder, "bundles", f"{name}-{sha256}.tar.zst")
        if not osp.isfile(path):
            return False

        stat = os.stat(path)
        bundle = (path, stat.st_size, stat.st_mtime_ns)
        if bundle != _verified_bundle:
            with open(path, "rb") as file:
                if hashlib.file_digest(file, "sha256").hexdigest() != sha256:
                    return False

            _verified_bundle = bundle

        return True

    return False


def _remove_broken_downloads() -> None:
    """Remove the downloaded files that the pack can neither use nor replace.

    They are a manifest that is not valid JSON and the files of bundle
    downloads whose process ended.
    """
    manifest = osp.join(_get_pack_folder(), "manifest.json")
    if osp.isfile(manifest) and _read_manifest() is None:
        os.remove(manifest)

    folder = osp.join(_get_pack_folder(), "bundles")
    if not osp.isdir(folder):
        return

    for name in os.listdir(folder):
        match = _PARTIAL_DOWNLOAD.fullmatch(name)
        if match is None:
            continue

        pid = int(match[1])
        # This process is not downloading when it calls this.
        if pid == os.getpid() or not psutil.pid_exists(pid):
            os.remove(osp.join(folder, name))


_grammars: dict[str, Grammar | None] = {}

_locks: dict[str, threading.Lock] = {}
_lock = threading.Lock()

_waiting_calls: dict[str, list[Callable[[], None]]] = {}
"""Grammar name -> calls to make when it is unpacked."""

_failed_calls: dict[str, list[Callable[[], Callable[[], None] | None]]] = {}
"""Grammar name -> references to the calls that waited when getting it failed.

They are made when the grammar is unpacked later. A reference gives ``None``
when the object of its call is gone.
"""

_jobs: deque[Callable[[], None]] = deque()
"""Work with the bundle, done in order on the thread ``_worker``."""

_worker: threading.Thread | None = None


def _get_cached_grammar(name: str) -> Grammar | None:
    """The grammar ``name``, made once. It fails like :func:`_load_grammar`."""
    with _lock:
        lock = _locks.setdefault(name, threading.Lock())

    with lock:
        if name not in _grammars:
            _grammars[name] = _load_grammar(name)

        return _grammars[name]


def _start_worker() -> None:
    """Start the thread that does the jobs. The caller holds ``_lock``."""
    global _worker

    _worker = threading.Thread(target=_run_jobs, name="grammars", daemon=True)
    _worker.start()


def _run_jobs() -> None:
    global _worker

    try:
        while True:
            with _lock:
                if not _jobs:
                    return
                job = _jobs.popleft()

            job()
    finally:
        with _lock:
            _worker = None
            # A job that raised ended this thread with jobs left.
            if _jobs:
                _start_worker()


def _submit_job(job: Callable[[], None]) -> None:
    """Do ``job`` after the other jobs, on a thread that is not this one."""
    with _lock:
        _jobs.append(job)
        if _worker is None:
            _start_worker()


def _make_call_reference(call: Callable[[], None]):
    """Reference to ``call`` that does not keep the object of a method."""
    if inspect.ismethod(call):
        return weakref.WeakMethod(call)

    return lambda: call


def _unpack_grammar(name: str) -> None:
    """Unpack a grammar and make the calls that wait for it.

    The bundle is downloaded first if the pack cannot use the one it has.
    After an unpack that worked, the grammars whose unpacks failed before
    are unpacked again. After one that failed, the calls wait for a later
    unpack.
    """
    failed = False
    try:
        if _is_bundle_usable():
            _make_pack().language(name)
        else:
            _remove_broken_downloads()
            _make_pack().language_with_deadline(name, DOWNLOAD_DEADLINE)
    except PACK_ERRORS as error:
        failed = True
        logger.warning(
            "Could not unpack the tree-sitter grammar for %r: %s", name, error
        )
    finally:
        with _lock:
            calls = _waiting_calls.pop(name)
            if failed:
                _failed_calls.setdefault(name, []).extend(
                    map(_make_call_reference, calls)
                )

    if failed:
        return

    for call in calls:
        call()

    _retry_failed_unpacks()


def _retry_failed_unpacks() -> None:
    """Unpack the grammars whose unpacks failed. The bundle is usable now."""
    with _lock:
        for name, references in list(_failed_calls.items()):
            if all(reference() is None for reference in references):
                del _failed_calls[name]

        failed = list(_failed_calls)

    for name in failed:
        _request_grammar(name, None)


def _request_grammar(name: str, unpacked: Callable[[], None] | None) -> None:
    """Unpack a grammar on another thread, after a download of the bundle if
    the pack cannot use the one it has.

    ``unpacked`` is called on that thread when it is done. If the grammar
    could not be unpacked, it is called when a later request for the grammar
    or a download of the bundle gets it unpacked.
    """
    with _lock:
        calls = _waiting_calls.get(name)
        new = calls is None
        if new:
            calls = _waiting_calls[name] = [
                call
                for reference in _failed_calls.pop(name, ())
                if (call := reference()) is not None
            ]
        if unpacked is not None:
            calls.append(unpacked)

    if new:
        _submit_job(partial(_unpack_grammar, name))


def get_grammar(
    language_id: str, unpacked: Callable[[], None] | None = None
) -> Grammar | None:
    """Grammar for the LSP ``language_id``, or ``None`` if there is none.

    Only unpacked grammars are used. A grammar that is not unpacked is
    unpacked from the bundle on another thread, after a download of the
    bundle if it is missing or damaged. The grammar of a close language is
    used meanwhile if it is unpacked. ``unpacked`` is called on the thread
    that unpacked the grammar. A new call then returns it.
    """
    name = get_grammar_name(language_id)
    fallback = FALLBACK_GRAMMARS.get(name)
    try:
        grammar = _get_cached_grammar(name)
    except language_pack.CacheMissError:
        _request_grammar(name, unpacked)
    else:
        if grammar is not None or fallback is None:
            return grammar

        # The pack has no grammar of its own for the language.
        try:
            return _get_cached_grammar(fallback)
        except language_pack.CacheMissError:
            _request_grammar(fallback, unpacked)
            return None

    if fallback is None:
        return None

    try:
        return _get_cached_grammar(fallback)
    except language_pack.CacheMissError:
        return None


def get_core_grammars() -> None:
    """Download the bundle and unpack the grammars of :data:`CORE_GRAMMARS`.

    The bundle is only downloaded if the pack needs it. Raises
    ``DownloadError`` or another of :data:`PACK_ERRORS` when the download
    fails.
    """
    pack = _make_pack()
    for name in CORE_GRAMMARS:
        pack.language_with_deadline(name, DOWNLOAD_DEADLINE)


def _ensure_bundle() -> None:
    """Download the bundle if the one that is there is not usable.

    The files of interrupted downloads and a manifest that is not valid JSON
    are removed first. The download also
    unpacks the grammars of :data:`CORE_GRAMMARS`. Then the grammars that
    could not be unpacked before are unpacked. Nothing is done for a pack
    with built-in grammars.
    """
    if _has_built_in_grammars():
        return

    try:
        _remove_broken_downloads()
        if not _is_bundle_usable():
            get_core_grammars()
            if not _is_bundle_usable():
                logger.warning(
                    "The tree-sitter grammars were downloaded, but not as "
                    "the bundle expected for %s",
                    " or ".join(sorted(_get_platform_names())),
                )
    except PACK_ERRORS as error:
        logger.warning(
            "Could not download the tree-sitter grammars: %s", error
        )
    else:
        _retry_failed_unpacks()


def start_bundle_check() -> None:
    """Check the bundle on another thread and download it if it is not usable.

    The files of interrupted downloads and a manifest that is not valid JSON
    are removed first. A failed download
    is logged. A pack with built-in grammars has no bundle to check.
    """
    _submit_job(_ensure_bundle)
