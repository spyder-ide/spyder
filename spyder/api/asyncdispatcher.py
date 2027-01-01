# -----------------------------------------------------------------------------
# Copyright (c) 2024- Spyder Project Contributors
#
# Released under the terms of the MIT License
# (see LICENSE.txt in the project root directory for details)
# -----------------------------------------------------------------------------

"""
Class decorator and helpers for running code in async loops within Spyder.

This module provides a class decorator :class:`AsyncDispatcher` to run
coroutines in dedicated async loops, as well as including utilities for
patching loops, managing concurrency tasks, and executing callbacks safely
within Qt applications.
"""

from __future__ import annotations

# Standard library imports
import asyncio
import asyncio.events
import atexit
import collections.abc
import contextlib
import functools
import logging
import os
import sys
import threading
import typing
from typing import ParamSpec, TypeAlias
from asyncio.futures import (
    _chain_future,  # type: ignore[attr-defined] # noqa: PLC2701
)
from asyncio.tasks import (
    _current_tasks,  # type: ignore[attr-defined] # noqa: PLC2701
)
from concurrent.futures import Future
from heapq import heappop

# Third party imports
from qtpy.QtCore import QCoreApplication, QEvent, QObject


_logger = logging.getLogger(__name__)

LoopID: TypeAlias = typing.Union[typing.Hashable, asyncio.AbstractEventLoop]
"""Type alias, the union of a loop itself or the ID of one.

Either an existing :class:`asyncio.AbstractEventLoop` or a
:class:`~collections.abc.Hashable` to identify an existing or new one.
"""

_P = ParamSpec("_P")
"""The parameter types of a given async callable."""

_RT = typing.TypeVar("_RT")
"""The return type of a given async callable."""

_T = typing.TypeVar("_T")
"""An arbirary type parameter."""


class AsyncDispatcher(typing.Generic[_RT]):
    """Decorator to run a coroutine in a specific event loop."""

    __rlock = threading.RLock()

    __closed = False
    __running_threads: typing.ClassVar[dict[typing.Hashable, _LoopRunner]] = {}
    _running_tasks: typing.ClassVar[list[Future]] = []

    @typing.overload
    def __init__(
        self: AsyncDispatcher[DispatcherFuture[_T]],
        *,
        loop: LoopID | None = ...,
        early_return: typing.Literal[True] = ...,
        return_awaitable: typing.Literal[False] = ...,
    ) -> None: ...

    @typing.overload
    def __init__(
        self: AsyncDispatcher[typing.Awaitable[_T]],
        *,
        loop: LoopID | None = ...,
        early_return: typing.Literal[True] = ...,
        return_awaitable: typing.Literal[True] = ...,
    ) -> None: ...

    @typing.overload
    def __init__(
        self: AsyncDispatcher[_T],
        *,
        loop: LoopID | None = ...,
        early_return: typing.Literal[False] = ...,
        return_awaitable: typing.Literal[False] = ...,
        timeout: float | None = ...,
    ) -> None: ...

    @typing.overload
    def __init__(
        self: AsyncDispatcher[collections.abc.Awaitable[_T]],
        *,
        loop: LoopID | None = ...,
        early_return: typing.Literal[False] = ...,
        return_awaitable: typing.Literal[True] = ...,
    ) -> None: ...

    def __init__(
        self,
        *,
        loop: LoopID | None = None,
        early_return: bool = True,
        return_awaitable: bool = False,
        timeout: float | None = None,
    ) -> None:
        """
        Decorate a coroutine to run in a specific event loop.

        The ``loop`` parameter can be an existing
        :class:`asyncio.AbstractEventLoop` or a
        :class:`~collections.abc.Hashable` to identify an existing or new one
        created by the :class:`!AsyncDispatcher`. If the loop is not running,
        it will be started in a new thread and managed by the
        :class:`!AsyncDispatcher`.

        This instance can be called with the same arguments as the coroutine it
        wraps and will return a :class:`concurrent.futures.Future` object,
        or an awaitable :class:`asyncio.Future` for the current running event
        loop or the result of the coroutine depending on the ``early_return``
        and ``return_awaitable`` parameters.

        Parameters
        ----------
        loop : LoopID | None, optional
            The event loop to be used, by default the current event loop.
        early_return : bool, optional
            Return the coroutine as a :class:`concurrent.futures.Future`
            before it is done. ``True`` by default.
        return_awaitable : bool, optional
            Return the coroutine as an awaitable :class:`asyncio.Future`
            instead of a :class:`concurrent.futures.Future`, independent of
            the value of ``early_return``. ``False`` by default.
        timeout : float | None, optional
            Maximum number of seconds to wait for the result when blocking
            (i.e. when ``early_return`` and ``return_awaitable`` are both
            ``False``). ``None`` (the default) waits indefinitely. If the
            timeout elapses, :exc:`concurrent.futures.TimeoutError` is raised.


        Examples
        --------

        Non-blocking usage (returns a :class:`concurrent.futures.Future`):

        .. code-block:: python

            @AsyncDispatcher()
            async def my_coroutine(...):
                ...

            future = my_coroutine(...)  # Non-blocking call

            result = future.result()  # Blocking call


        Blocking usage (returns the result):

        .. code-block:: python

            @AsyncDispatcher(early_return=False)
            async def my_coroutine(...):
                ...

            result = my_coroutine(...)  # Blocking call

        Coroutine usage (returns an awaitable :class:`asyncio.Future`):

        .. code-block:: python

            @AsyncDispatcher(return_awaitable=True)
            async def my_coroutine(...):
                ...

            result = await my_coroutine(...)  # Wait for the result to be ready
        """
        self._loop = self.get_event_loop(loop)
        self._early_return = early_return
        self._return_awaitable = return_awaitable
        self._timeout = timeout

    @typing.overload
    def __call__(
        self: AsyncDispatcher[collections.abc.Awaitable[_T]],
        async_func: collections.abc.Callable[
            _P, collections.abc.Awaitable[_T]
        ],
    ) -> collections.abc.Callable[_P, collections.abc.Awaitable[_T]]: ...

    @typing.overload
    def __call__(
        self: AsyncDispatcher[DispatcherFuture[_T]],
        async_func: collections.abc.Callable[
            _P, collections.abc.Awaitable[_T]
        ],
    ) -> collections.abc.Callable[_P, DispatcherFuture[_T]]: ...

    @typing.overload
    def __call__(
        self: AsyncDispatcher[_T],
        async_func: collections.abc.Callable[
            _P, collections.abc.Awaitable[_T]
        ],
    ) -> collections.abc.Callable[_P, _T]: ...

    def __call__(
        self,
        async_func: collections.abc.Callable[
            _P, collections.abc.Awaitable[_T]
        ],
    ) -> collections.abc.Callable[
        _P,
        _T | DispatcherFuture[_T] | collections.abc.Awaitable[_T],
    ]:
        """
        Run the coroutine in the event loop.

        Parameters
        ----------
        *args : tuple
            The positional arguments to be passed to the coroutine.
        **kwargs : dict
            The keyword arguments to be passed to the coroutine.

        Returns
        -------
        concurrent.futures.Future or asyncio.Future or _T

        Raises
        ------
        TypeError
            If ``async_func`` is not a coroutine function.
        """
        if not asyncio.iscoroutinefunction(async_func):
            msg = f"{async_func} is not a coroutine function"
            raise TypeError(msg)

        @functools.wraps(async_func)
        def wrapper(
            *args: _P.args,
            **kwargs: _P.kwargs,
        ) -> _T | DispatcherFuture[_T] | collections.abc.Awaitable[_T]:
            task = run_coroutine_threadsafe(
                async_func(*args, **kwargs),
                loop=self._loop,
            )
            if self._return_awaitable:
                return asyncio.wrap_future(
                    task,
                    loop=asyncio.get_running_loop(),
                )

            if self._early_return:
                AsyncDispatcher._running_tasks.append(task)
                task.add_done_callback(self._callback_task_done)
                return task

            # ``self._timeout`` is None by default, i.e. block indefinitely
            # (the historical behavior). Callers that can't afford to hang
            # forever (e.g. test fixtures closing a possibly-dead remote
            # connection) can pass a timeout to fail fast instead.
            return task.result(timeout=self._timeout)

        return wrapper

    @staticmethod
    def _callback_task_done(future: Future):
        AsyncDispatcher._running_tasks.remove(future)

    @classmethod
    def get_event_loop(
        cls,
        loop_id: LoopID | None = None,
    ) -> asyncio.AbstractEventLoop:
        """Get the event loop to run the coroutine.

        If the loop is not running, it will be started in a new thread and
        managed by the :class:`!AsyncDispatcher`.

        Parameters
        ----------
        loop_id : LoopID | None, optional
            The event loop to use, by default the current thread event loop.

            .. note::

                * If a :class:`~collections.abc.Hashable` is provided, it will
                  be used to identify the loop in the
                  :class:`!AsyncDispatcher`.
                * If an event loop is provided, it will be used as the event
                  loop in the :class:`!AsyncDispatcher`.

        Returns
        -------
        asyncio.AbstractEventLoop
            The event loop to be used.
        """
        loop, loop_id = cls._fetch_event_loop(loop_id)

        try:
            if loop.is_running():
                return loop
        except RuntimeError:
            _logger.exception(
                "Failed to check if the loop is running, defaulting to the "
                "current loop.",
            )
            return asyncio.get_event_loop()

        with cls.__rlock:
            # Re-check, perhaps it was created in the meantime...
            if loop_id not in cls.__running_threads:
                cls.__run_loop(loop_id, loop)
                if loop_id is None:
                    asyncio.set_event_loop(loop)

        return loop

    @classmethod
    def _fetch_event_loop(
        cls,
        loop_id: LoopID | None = None,
    ) -> tuple[asyncio.AbstractEventLoop, typing.Hashable | None]:
        """Get the event loop and its hashable id."""
        if loop_id is None:
            with contextlib.suppress(RuntimeError):
                return asyncio.get_running_loop(), None
        elif isinstance(loop_id, asyncio.AbstractEventLoop):
            return loop_id, hash(loop_id)

        running_thread = cls.__running_threads.get(loop_id)
        if running_thread is not None:
            return running_thread.loop, loop_id

        return asyncio.new_event_loop(), loop_id

    @classmethod
    def __run_loop(
        cls,
        loop_id: typing.Hashable,
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        if loop_id not in cls.__running_threads:
            with cls.__rlock:
                if loop_id not in cls.__running_threads:
                    _patch_loop_as_reentrant(loop)  # ipykernel compatibility
                    cls.__running_threads[loop_id] = _LoopRunner(loop_id, loop)
                    cls.__running_threads[loop_id].start()

    @staticmethod
    @atexit.register
    def close() -> None:
        """Close the thread pool.

        Returns
        -------
        None
        """
        if AsyncDispatcher.__closed:
            return
        AsyncDispatcher.cancel_all()
        AsyncDispatcher.join()
        AsyncDispatcher.__closed = True

    @classmethod
    def cancel_all(cls) -> None:
        """Cancel all running tasks.

        Returns
        -------
        None
        """
        for task in cls._running_tasks:
            task.cancel()

    @classmethod
    def join(cls, timeout: float | None = None) -> None:
        """Close all running loops and join the threads.

        Parameters
        ----------
        timeout : float | None, optional
            Seconds to wait for loops to exit and their threads to be joined.
            By default, waits indefinitely.

        Returns
        -------
        None
        """
        for loop_id in list(cls.__running_threads.keys()):
            cls._stop_running_loop(loop_id, timeout)

    @classmethod
    def _stop_running_loop(cls, loop_id: LoopID, timeout: float | None = None):
        runner = cls.__running_threads.pop(loop_id, None)

        if runner is None:
            return

        runner.join(timeout)

    @staticmethod
    def QtSlot(
        func: collections.abc.Callable[_P, None],
    ) -> collections.abc.Callable[_P, None]:  # noqa: N802
        """Mark a function to be executed inside the main Qt loop.

        Sets the :attr:`DispatcherFuture.QT_SLOT_ATTRIBUTE` attribute on the
        function to mark it as a slot to be executed in the main Qt loop.

        Parameters
        ----------
        func : Callable
            The function to be marked.

        Returns
        -------
        Callable
            The marked function.
        """
        setattr(func, DispatcherFuture.QT_SLOT_ATTRIBUTE, True)
        return func


class _LoopRunner(threading.Thread):
    """A task runner that runs an asyncio event loop on a background thread."""

    def __init__(
        self,
        loop_id: typing.Hashable,
        loop: asyncio.AbstractEventLoop,
    ):
        super().__init__(daemon=True, name=f"AsyncDispatcher-{loop_id}")
        self.__loop = loop
        self.__loop_stopped = threading.Event()

    @property
    def loop(self):
        return self.__loop

    def run(self):
        asyncio.set_event_loop(self.__loop)
        try:
            self.__loop.run_forever()
        finally:
            self.__loop.close()
            self.__loop_stopped.set()

    def stop(self):
        self.__loop.call_soon_threadsafe(self.__loop.stop)

    def join(self, timeout: float | None = None):
        if not self.__loop_stopped.is_set():
            self.stop()
            self.__loop_stopped.wait(timeout)
        super().join(timeout)


# ruff: noqa: SLF001
# TODO(hlouzada): refactor this function to reduce its complexity
def _patch_loop_as_reentrant(loop):  # noqa: C901, PLR0915
    """
    Patch an event loop in order to make it reentrant.

    This is a simplified version of the 'nest_asyncio'.

    Parameters
    ----------
    loop : asyncio.AbstractEventLoop
        The event loop to be patched.

    Raises
    ------
    TypeError
        If the loop is not an instance of `asyncio.BaseEventLoop`.
    """
    if hasattr(loop, "_nest_patched"):
        """Use same check as asyncio to avoid re-patching."""
        return

    def run_forever(self):
        with manage_run(self), manage_asyncgens(self):
            while True:
                self._run_once()
                if self._stopping:
                    break
        self._stopping = False

    def run_until_complete(self, future):
        with manage_run(self):
            f = asyncio.ensure_future(future, loop=self)
            if f is not future:
                f._log_destroy_pending = False
            while not f.done():
                self._run_once()
                if self._stopping:
                    break
            if not f.done():
                msg = "Event loop stopped before Future completed."
                raise RuntimeError(msg)
            return f.result()

    def _run_once(self):
        """Run handles as they become ready.

        Simplified re-implementation of asyncio's _run_once
        """
        ready = self._ready
        scheduled = self._scheduled
        while scheduled and scheduled[0]._cancelled:
            heappop(scheduled)

        timeout = (
            0
            if ready or self._stopping
            else (
                min(max(scheduled[0]._when - self.time(), 0), 86400)
                if scheduled
                else None
            )
        )
        event_list = self._selector.select(timeout)
        self._process_events(event_list)

        end_time = self.time() + self._clock_resolution
        while scheduled and scheduled[0]._when < end_time:
            handle = heappop(scheduled)
            ready.append(handle)

        for __ in range(len(ready)):
            if not ready:
                break
            handle = ready.popleft()
            if not handle._cancelled:
                # preempt the current task so that that checks in
                # Task.__step do not raise
                curr_task = _current_tasks.pop(self, None)

                try:
                    handle._run()
                finally:
                    # restore the current task
                    if curr_task is not None:
                        _current_tasks[self] = curr_task

        handle = None

    @contextlib.contextmanager
    def manage_run(self):
        """Set up the loop for running."""
        self._check_closed()
        old_thread_id = self._thread_id
        old_running_loop = asyncio.events._get_running_loop()
        try:
            self._thread_id = threading.get_ident()
            asyncio.events._set_running_loop(self)
            self._num_runs_pending += 1
            if self._is_proactorloop and self._self_reading_future is None:
                self.call_soon(self._loop_self_reading)
            yield
        finally:
            self._thread_id = old_thread_id
            asyncio.events._set_running_loop(old_running_loop)
            self._num_runs_pending -= 1
            if (
                self._is_proactorloop
                and self._num_runs_pending == 0
                and self._self_reading_future is not None
            ):
                ov = self._self_reading_future._ov
                self._self_reading_future.cancel()
                if ov is not None:
                    self._proactor._unregister(ov)
                self._self_reading_future = None

    @contextlib.contextmanager
    def manage_asyncgens(self):
        if not hasattr(sys, "get_asyncgen_hooks"):
            # Python version is too old.
            return
        old_agen_hooks = sys.get_asyncgen_hooks()
        try:
            self._set_coroutine_origin_tracking(self._debug)
            if self._asyncgens is not None:
                sys.set_asyncgen_hooks(
                    firstiter=self._asyncgen_firstiter_hook,
                    finalizer=self._asyncgen_finalizer_hook,
                )
            yield
        finally:
            self._set_coroutine_origin_tracking(False)
            if self._asyncgens is not None:
                sys.set_asyncgen_hooks(*old_agen_hooks)

    def _check_running(self):
        """Do not throw exception if loop is already running."""

    if not isinstance(loop, asyncio.BaseEventLoop):
        msg = f"Can't patch loop of type {type(loop)}"
        raise TypeError(msg)

    cls = loop.__class__
    cls.run_forever = run_forever
    cls.run_until_complete = run_until_complete
    cls._run_once = _run_once
    cls._check_running = _check_running
    cls._num_runs_pending = 1 if loop.is_running() else 0
    cls._is_proactorloop = os.name == "nt" and issubclass(
        cls, asyncio.ProactorEventLoop
    )
    cls._nest_patched = True


class _QCallbackEvent(QEvent):
    """Event to execute a callback in the main Qt loop."""

    def __init__(self, func: collections.abc.Callable):
        super().__init__(QEvent.Type.User)
        self.func = func


class _QCallbackExecutor(QObject):
    """Executor to run callbacks in the main Qt loop."""

    def customEvent(self, e: _QCallbackEvent):  # noqa: N802, PLR6301
        e.func()


class DispatcherFuture(Future, typing.Generic[_T]):
    """Represents the result of an asynchronous computation.

    This class is a subclass of :class:`concurrent.futures.Future` that adds
    a :meth:`connect` method to allow attaching callbacks to be executed
    in the main Qt loop.
    """

    QT_SLOT_ATTRIBUTE: str = "__dispatch_qt_slot__"
    """Attribute set on functions to be used as slots in the event loop.

    Normally set by by the :meth:`AsyncDispatcher.QtSlot` decorator.
    """

    _callback_executor = _QCallbackExecutor()

    def result(self, timeout: float | None = None) -> _T:
        """
        Return the result of the call that the future represents.

        Parameters
        ----------
        timeout: float | None, optional
            The number of seconds to wait for the result. If None, then wait
            indefinitely.

        Returns
        -------
        DispatchedFuture@_T
            The result of the call that the future represents.

        Raises
        ------
        asyncio.CancelledError
            If the future was cancelled.

        TimeoutError
            If the future didn't finish executing before the given timeout.

        Exception
            Exception raised by the call that the future represents.
        """  # noqa: DOC502
        return super().result(timeout=timeout)

    def connect(
        self, fn: collections.abc.Callable[[DispatcherFuture[_T]], None]
    ) -> None:
        """Attaches a callable that will be called when the future finishes.

        The callable will be called by a thread in the same process in which
        it was added if the it was not marked with
        :attr:`DispatcherFuture.QT_SLOT_ATTRIBUTE`.

        If the future has already been cancelld or completed then the callable
        will be executed immediately. These callables are called in the order
        that they were added.

        Parameters
        ----------
        fn: Callable
            A callable that will be executed with this future as its argument
            once the future completes or is cancelled.

        Returns
        -------
        None
        """
        if getattr(fn, self.QT_SLOT_ATTRIBUTE, False):

            def callback(future: DispatcherFuture[_T]):
                e = _QCallbackEvent(lambda: fn(future))
                QCoreApplication.postEvent(self._callback_executor, e)

            self.add_done_callback(callback)  # type: ignore[arg-type]
        else:
            self.add_done_callback(fn)  # type: ignore[arg-type]


def run_coroutine_threadsafe(
    coro: collections.abc.Coroutine[_T, None, _RT],
    loop: asyncio.AbstractEventLoop,
) -> DispatcherFuture[_RT]:
    """Submit a coroutine object to run in the given event loop.

    Arguments
    ---------
    coro: Coroutine
        The coroutine object to be submitted.
    loop: asyncio.AbstractEventLoop
        The event loop in which to run the coroutine.

    Returns
    -------
    DispatcherFuture
        A future object representing the result of the coroutine.

    Raises
    ------
    TypeError
        If the object is not a coroutine.
    """
    if not asyncio.iscoroutine(coro):
        msg = "A coroutine object is required"
        raise TypeError(msg)
    future = DispatcherFuture()

    def callback():
        try:
            _chain_future(asyncio.ensure_future(coro, loop=loop), future)
        except (SystemExit, KeyboardInterrupt):
            raise
        except BaseException as exc:
            if future.set_running_or_notify_cancel():
                future.set_exception(exc)
            raise

    loop.call_soon_threadsafe(callback)
    return future


def wrap_to_qt_loop(
    func: collections.abc.Callable[_P, _T],
) -> collections.abc.Callable[
    _P, collections.abc.Coroutine[typing.Any, typing.Any, _T]
]:
    """Wrap `func` as a coroutine that waits for the main Qt loop to execute it.

    The Qt loop must be processing events. A call is skipped when its
    coroutine is cancelled before it starts.

    Parameters
    ----------
    func: Callable
        Function to run in the main Qt loop.

    Returns
    -------
    Callable
        Coroutine function with the parameters of ``func``. It returns what
        ``func`` returns and raises its exceptions.
    """

    @functools.wraps(func)
    async def wrapper(*args: _P.args, **kwargs: _P.kwargs):
        future: Future[_T] = Future()

        def _call():
            if not future.set_running_or_notify_cancel():
                return

            try:
                result = func(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - raised in the coroutine
                future.set_exception(exc)
            else:
                future.set_result(result)

        QCoreApplication.postEvent(
            DispatcherFuture._callback_executor, _QCallbackEvent(_call)
        )
        return await asyncio.wrap_future(future)

    return wrapper


class AsyncDebounce:
    """
    Rate-limit an async function so repeated calls collapse onto shared tasks.

    Each unique call (see ``consider_args``) has a debounce window of ``time``
    seconds, starting when its function begins executing, and the function
    starts at most once per window. Subsequent calls will either share the
    current execution and its result, replace it, or be enqueued, depending on
    the ``leading``, ``replace`` and ``enqueue`` params:

    - ``leading`` selects the edge. True runs the function immediately on the
      first call, while False waits ``time`` before running it (trailing edge).
    - ``replace`` (ignored when ``enqueue`` is True) runs the latest call
      instead of the first one, and shares its result with every call that is
      still waiting. A call arriving before the execution started just takes
      the place of the previous one. A call arriving after it started cancels
      the execution if it is still running. Then, if ``leading`` is True, the
      call runs when the window is over, while if ``leading`` is False it
      starts a new window and waits ``time`` before running.
    - ``enqueue``: in-window calls are serialized rather than collapsed, each
      runs in turn, at least ``time`` apart. With ``leading`` False the first
      call waits ``time`` before starting.

    Parameters
    ----------
    time : float
        The debounce interval in seconds.
    leading : bool, optional
        Run on the first call instead of after ``time``. Defaults to False.
    enqueue : bool, optional
        Serialize in-window calls, each spaced by ``time``. Defaults to
        False.
    replace : bool, optional
        Run the latest call of the window instead of the first one. Ignored
        when ``enqueue`` is True. Defaults to False.
    consider_args : bool, optional
        If True, different arguments will be treated as different calls.
        Defaults to False.
    typed_args : bool, optional
        If True, arguments of different types will be treated as different
        calls. Defaults to False. Ex: fnc(1) and fnc(1.0).
    ignore_type : tuple[type] | None, optional
        A tuple of types to ignore when creating the cache key. Defaults to
        None.

    Examples
    --------
    .. code-block:: python
        @AsyncDebounce(time=0.5)
        async def my_function():
            # when called wait 0.5 seconds before executing,
            # subsequent calls will share the last execution
            # result
            ...

        @AsyncDebounce(time=1.0, leading=True)
        async def my_function():
            # start execution immediately on the first
            # call, subsequent ones will share the first
            # execution result until the time window
            # is over.
            ...

        @AsyncDebounce(time=1.0, replace=True)
        async def my_function():
            # execute only once every 1.0 second, if
            # called multiple times within the time
            # window, only the last one will be executed,
            # the rest will be cancelled and the last
            # result will be shared with all calls.
            ...

        @AsyncDebounce(time=1.0, leading=True, replace=True)
        async def my_function():
            # start execution immediately on the first
            # call, subsequent ones within the time
            # window will cancel it if it is still
            # running, and only the last one will be
            # executed when the window is over.
            ...

        @AsyncDebounce(time=1.0, enqueue=True)
        async def my_function():
            # execute only once every 1.0 second,
            # subsequent calls will be serialized
            # and executed in order, each spaced
            # by at least 1.0 second.
            ...
    """

    MAX_SIZE = 1024
    """The maximum number of unique calls to store in the debounce cache."""

    def __init__(
        self,
        *,
        time: float,
        leading: bool = False,
        enqueue: bool = False,
        replace: bool = False,
        consider_args: bool = False,
        typed_args: bool = False,
        ignore_type: tuple[type] | None = None,
    ):
        self.time = time
        self.leading = leading
        self.enqueue = enqueue
        self.replace = replace
        self.consider_args = consider_args
        self.typed_args = typed_args
        self.ignore_type = ignore_type
        self.__waiters: dict[collections.abc.Hashable, _Debounced] = {}
        self.__locks: dict[collections.abc.Hashable, asyncio.Lock] = {}

    def _make_key(
        self, args: tuple[typing.Any, ...], kwargs: dict[str, typing.Any]
    ) -> collections.abc.Hashable:
        if not self.consider_args:
            return None

        return functools._make_key(
            (
                tuple(
                    arg
                    for arg in args
                    if not isinstance(arg, self.ignore_type)
                )
                if self.ignore_type
                else args
            ),
            (
                {
                    k: v
                    for k, v in kwargs.items()
                    if not isinstance(v, self.ignore_type)
                }
                if self.ignore_type
                else kwargs
            ),
            typed=self.typed_args,
        )

    def _create_waiter(
        self,
        key: collections.abc.Hashable,
        func: collections.abc.Callable[..., collections.abc.Awaitable[_RT]],
        args: tuple[typing.Any, ...],
        kwargs: dict[str, typing.Any],
        *,
        delay: float | None = None,
    ) -> _Debounced:
        """
        Store a new cycle for ``key`` that runs ``func`` after ``delay``.

        Without ``delay`` the function runs at the edge that ``leading``
        selects.
        """
        if key not in self.__waiters and len(self.__waiters) >= self.MAX_SIZE:
            self._evict_one()

        if delay is None:
            delay = 0.0 if self.leading else self.time
        self.__waiters[key] = waiter = _Debounced(delay, func, args, kwargs)
        return waiter

    def _evict_one(self) -> None:
        for key, waiter in self.__waiters.items():
            if waiter.elapsed_time >= self.time:
                del self.__waiters[key]
                return

        del self.__waiters[next(iter(self.__waiters))]

    def _get_waiter(self, key: collections.abc.Hashable) -> _Debounced | None:
        return self.__waiters.get(key)

    def _get_lock(self, key: collections.abc.Hashable) -> asyncio.Lock:
        lock = self.__locks.get(key)
        if lock is None:
            if len(self.__locks) >= self.MAX_SIZE:
                for stale in [
                    k for k, lk in self.__locks.items() if not lk.locked()
                ]:
                    del self.__locks[stale]
            lock = self.__locks[key] = asyncio.Lock()

        return lock

    def _clear_waiter(self, key: collections.abc.Hashable) -> None:
        self.__waiters.pop(key, None)

    def _clear_waiters(self) -> None:
        self.__waiters.clear()

    def __call__(
        self,
        func: collections.abc.Callable[
            _P, collections.abc.Coroutine[typing.Any, typing.Any, _RT]
        ],
    ) -> collections.abc.Callable[
        _P, collections.abc.Coroutine[typing.Any, typing.Any, _RT]
    ]:
        @functools.wraps(func)
        async def debouncer(
            *args: _P.args,
            **kwargs: _P.kwargs,
        ) -> _RT:
            key = self._make_key(args, kwargs)

            if self.enqueue:
                async with self._get_lock(key):
                    waiter = self._get_waiter(key)
                    if waiter is None:
                        if not self.leading:
                            await asyncio.sleep(self.time)
                    else:
                        if not waiter.done():
                            await waiter
                        await asyncio.sleep(max(0, self.time - waiter.elapsed_time))

                    return await self._create_waiter(
                        key, func, args, kwargs, delay=0.0
                    )

            waiter = self._get_waiter(key)
            if waiter is None:
                return await self._create_waiter(key, func, args, kwargs)

            if not self.replace:
                if waiter.elapsed_time >= self.time:
                    return await self._create_waiter(key, func, args, kwargs)
                return await waiter

            # A leading call runs when the window of the previous start ends.
            delay = (
                max(0.0, self.time - waiter.elapsed_time)
                if self.leading
                else self.time
            )
            if waiter.done():
                return await self._create_waiter(
                    key, func, args, kwargs, delay=delay
                )

            waiter.replace(func, args, kwargs, delay)
            return await waiter

        return debouncer


class _Debounced(collections.abc.Awaitable[_RT]):
    """A debounce cycle: run ``func`` after ``delay`` and deliver its result.

    ``start_time`` marks when the wrapped function begins executing, so
    ``elapsed_time`` is negative while a trailing call is still waiting for its
    delay and reaches ``time`` once the debounce window has passed.
    """

    def __init__(
        self,
        delay: float,
        func: collections.abc.Callable[..., collections.abc.Awaitable[_RT]],
        args: tuple[typing.Any, ...],
        kwargs: dict[str, typing.Any],
    ):
        self._loop = asyncio.get_running_loop()
        self._start_time = self._loop.time() + delay
        self._future: asyncio.Future[_RT] = self._loop.create_future()
        self._payload = (func, args, kwargs)
        self._executing = False
        self._task = self._loop.create_task(self._run(delay))
        self._task.add_done_callback(self._on_task_done)

    @property
    def start_time(self) -> float:
        return self._start_time

    @property
    def elapsed_time(self) -> float:
        return self._loop.time() - self._start_time

    def __await__(self):
        return self._future.__await__()

    def done(self) -> bool:
        return self._future.done()

    async def _run(self, delay: float) -> _RT:
        if delay > 0:
            await asyncio.sleep(delay)
        self._executing = True
        func, args, kwargs = self._payload
        return await func(*args, **kwargs)

    def replace(
        self,
        func: collections.abc.Callable[..., collections.abc.Awaitable[_RT]],
        args: tuple[typing.Any, ...],
        kwargs: dict[str, typing.Any],
        delay: float,
    ) -> None:
        """
        Run ``func`` instead of the call this cycle holds.

        A call that has not started keeps its start time. A call that is
        executing is cancelled and ``func`` runs after ``delay``.
        """
        self._payload = (func, args, kwargs)
        if not self._executing:
            return
        self._task.remove_done_callback(self._on_task_done)
        self._task.cancel()
        self._executing = False
        self._start_time = self._loop.time() + delay
        self._task = self._loop.create_task(self._run(delay))
        self._task.add_done_callback(self._on_task_done)

    def add_done_callback(
        self,
        callback: collections.abc.Callable[[asyncio.Future[_RT]], typing.Any],
    ):
        self._future.add_done_callback(callback)

    def _on_task_done(self, task: asyncio.Task[_RT]):
        # A task that finished right before it was replaced still reports here.
        if task is not self._task or self._future.done():
            return
        if task.cancelled():
            self._future.cancel()
        else:
            exception = task.exception()
            if exception is not None:
                self._future.set_exception(exception)
            else:
                result = task.result()
                self._future.set_result(result)
