# -*- coding: utf-8 -*-
# -----------------------------------------------------------------------------
# Copyright (c) 2009- Spyder Project Contributors
#
# Distributed under the terms of the MIT License
# (see spyder/__init__.py for details)
# -----------------------------------------------------------------------------

import os
import sys

# Remove PYTHONPATH paths from sys.path before other imports to protect against
# shadowed standard libraries.
if os.environ.get('PYTHONPATH'):
    for path in os.environ['PYTHONPATH'].split(os.pathsep):
        try:
            sys.path.remove(path.rstrip(os.sep))
        except ValueError:
            pass

# Remove PYTHONEXECUTABLE. See spyder-ide/spyder#24743
os.environ.pop("PYTHONEXECUTABLE", None)

# Standard library imports
import contextlib
import ctypes
import logging
import os.path as osp
import random
import socket
import time
import warnings

# Prevent showing internal logging errors
# Fixes spyder-ide/spyder#15768
logging.raiseExceptions = False

# Prevent that our dependencies display warnings when not in debug mode.
# Some of them are reported in the console and others through our
# report error dialog.
# Note: The log level when debugging is set on the main window.
# Fixes spyder-ide/spyder#15163
root_logger = logging.getLogger()
root_logger.setLevel(logging.ERROR)

# Prevent a race condition with ZMQ
# See spyder-ide/spyder#5324.
import zmq  # noqa

# Load GL library to prevent segmentation faults on some Linux systems
# See spyder-ide/spyder#3226 and spyder-ide/spyder#3332.
try:
    ctypes.CDLL("libGL.so.1", mode=ctypes.RTLD_GLOBAL)
except:
    pass

# Third-party imports
from spyder_kernels.utils.pythonenv import is_conda_env

# Local imports
from spyder.app.cli_options import get_options
from spyder.config.base import (get_conf_path, reset_config_files,
                                running_under_pytest, is_conda_based_app)
from spyder.utils.conda import get_conda_root_prefix
from spyder.utils.external import lockfile

# Enforce correct CONDA_EXE environment variable
# Do not rely on CONDA_PYTHON_EXE or CONDA_PREFIX in case Spyder is started
# from the commandline
if is_conda_based_app():
    conda_root = get_conda_root_prefix()
    if os.name == 'nt':
        os.environ['CONDA_EXE'] = conda_root + r'\Scripts\conda.exe'
        os.environ["MAMBA_EXE"] = conda_root + r"\condabin\mamba.bat"
    else:
        os.environ['CONDA_EXE'] = conda_root + '/bin/conda'
        os.environ["MAMBA_EXE"] = conda_root + "/bin/mamba"

# Qt needs to find libraries in Library\bin to render splash screen properly.
# If running in a conda environment that is not activated, then we need to add
# this path to PATH. See spyder-ide/spyder#22374
if os.name == 'nt' and is_conda_env(pyexec=sys.executable):
    bin_path = osp.join(sys.prefix, r'Library\bin')
    if bin_path not in os.getenv('PATH'):
        os.environ['PATH'] = bin_path + osp.pathsep + os.getenv('PATH')

# Get argv
if running_under_pytest():
    sys_argv = [sys.argv[0]]
    CLI_OPTIONS, CLI_ARGS = get_options(sys_argv)
else:
    CLI_OPTIONS, CLI_ARGS = get_options()

# Start Spyder with a clean configuration directory for testing purposes
if CLI_OPTIONS.safe_mode:
    os.environ['SPYDER_SAFE_MODE'] = 'True'

if CLI_OPTIONS.conf_dir:
    os.environ['SPYDER_CONFDIR'] = CLI_OPTIONS.conf_dir

# -- Ignore useless warnings
# From the cryptography module
warnings.filterwarnings("ignore", message="ARC4 has been moved")
warnings.filterwarnings("ignore", message="TripleDES has been moved")

# Options that control high DPI scaling. A wrong custom scale factor can make
# Spyder's interface too big or broken to change it back from Preferences, so
# these are reset by the --reset-hdpi-settings command line option.
# See spyder-ide/spyder#5396
HDPI_OPTIONS = [
    'normal_screen_resolution',
    'high_dpi_scaling',
    'high_dpi_custom_scale_factor',
    'high_dpi_custom_scale_factors',
]

# File created in the configuration directory by --reset-hdpi-settings to
# apply the reset again the next time Spyder starts. That's necessary because
# a running Spyder instance restores its own settings when it saves them.
HDPI_RESET_FILE = 'reset_hdpi_settings'


def send_args_to_spyder(args):
    """
    Simple socket client used to send the args passed to the Spyder
    executable to an already running instance.

    Args can be Python scripts or files with these extensions: .spydata, .mat,
    .npy, or .h5, which can be imported by the Variable Explorer.
    """
    from spyder.config.manager import CONF
    port = CONF.get('main', 'open_files_port')
    print_warning = True

    # Wait ~50 secs for the server to be up
    # Taken from https://stackoverflow.com/a/4766598/438386
    for __ in range(200):
        try:
            for arg in args:
                client = socket.socket(socket.AF_INET, socket.SOCK_STREAM,
                                       socket.IPPROTO_TCP)
                client.connect(("127.0.0.1", port))
                if isinstance(arg, str):
                    arg = arg.encode('utf-8')
                client.send(osp.abspath(arg))
                client.close()
        except socket.error:
            # Print informative warning to let users know what Spyder is doing
            if print_warning:
                print("Waiting for the server to open files and directories "
                      "to be up (perhaps it failed to be started).")
                print_warning = False

            # Wait 250 ms before trying again
            time.sleep(0.25)
            continue
        break


def show_message(text):
    """
    Print a message to the terminal or show it in a dialog.

    The dialog is used when there is no console to print to, e.g. when Spyder
    is started on Windows through a launcher or shortcut without a console.
    That way users can know if the command line option they used worked.

    Parameters
    ----------
    text : str
        The message to show.
    """
    if sys.stdout is not None:
        print(text)  # spyder: test-skip
        return

    # Show the dialog with Qt's default scaling, so it can be read even if a
    # wrong scale factor was set in the environment.
    os.environ.pop('QT_SCALE_FACTOR', None)
    os.environ.pop('QT_SCREEN_SCALE_FACTORS', None)

    from qtpy.QtWidgets import QApplication, QMessageBox

    app = QApplication.instance() or QApplication(['Spyder'])  # noqa
    QMessageBox.information(None, "Spyder", text)


def set_hdpi_defaults():
    """Set the high DPI scaling settings to their default values."""
    from spyder.config.manager import CONF

    for option in HDPI_OPTIONS:
        CONF.set('main', option, CONF.get_default('main', option))


def reset_hdpi_settings():
    """
    Reset the high DPI scaling settings to their default values.

    This allows users to recover from a scale factor that makes Spyder
    unusable without having to reset all their preferences with ``--reset``.
    Spyder is not started afterwards, so this is not done again when Spyder
    restarts itself with its initial command line options.

    Returns
    -------
    int
        Exit code, which is always 0.

    Notes
    -----
    Spyder could be running with the wrong scale factor while this is done,
    and it would restore that value when it saves its configuration (e.g. when
    it's closed). That's why the reset is also requested for the next time
    Spyder starts, which is handled by ``apply_pending_hdpi_reset``.

    If another Spyder instance is started before the one with the wrong scale
    factor is closed, the reset is applied by that new instance instead. In
    that case, it needs to be done again after closing all Spyder windows.
    """
    set_hdpi_defaults()

    with open(get_conf_path(HDPI_RESET_FILE), 'w'):
        pass

    show_message(
        "High DPI settings were reset to their defaults. If Spyder is open, "
        "please close all its windows and start it again."
    )
    return 0


def apply_pending_hdpi_reset():
    """
    Apply a high DPI settings reset requested with ``--reset-hdpi-settings``.

    The reset is applied if it was requested since Spyder was last started.
    This needs to be called before the scale factor is applied at startup.
    """
    reset_file = get_conf_path(HDPI_RESET_FILE)
    if osp.isfile(reset_file):
        set_hdpi_defaults()

        # Another instance started at the same time could have removed it
        with contextlib.suppress(FileNotFoundError):
            os.remove(reset_file)


def main():
    """
    Start Spyder application.

    If single instance mode is turned on (default behavior) and an instance of
    Spyder is already running, this will just parse and send command line
    options to the application.
    """
    # Parse command line options
    options, args = (CLI_OPTIONS, CLI_ARGS)

    # This is to allow reset without reading our conf file
    if options.reset_config_files:
        # <!> Remove all configuration files!
        reset_config_files()
        return

    # Reset high DPI settings and exit. This needs to be done before the args
    # are saved for restarts and the scale factor is set below.
    # See spyder-ide/spyder#5396
    if options.reset_hdpi_settings:
        if options.safe_mode:
            show_message(
                "--reset-hdpi-settings has no effect with --safe-mode "
                "because it uses a temporary configuration directory."
            )
            return 1
        return reset_hdpi_settings()

    from spyder.config.manager import CONF
    from spyder.utils.theme_manager import THEME_MANAGER

    # Apply a high DPI settings reset requested while Spyder was open. This
    # needs to be done before the scale factor is set below.
    # See spyder-ide/spyder#5396
    apply_pending_hdpi_reset()

    # Store variable to be used in self.restart (restart spyder instance)
    os.environ['SPYDER_ARGS'] = str(sys.argv[1:])

    # Export only the selected theme to config early to ensure colors are
    # available before any editor widgets are created (fixes first-run color
    # issues).
    # Don't export all themes at startup as it loads all theme resources
    # unnecessarily.
    try:
        # Get the selected theme and export only that one
        selected = CONF.get(
            'appearance', 'selected', default='spyder_themes.spyder/dark'
        )
        resolved = THEME_MANAGER.canonical_theme_variant_id(selected)
        if resolved != selected:
            CONF.set('appearance', 'selected', resolved)

        selected = resolved
        if '/' in selected:
            theme_name, ui_mode = selected.rsplit('/', 1)
            # Only fill missing syntax keys; do not overwrite user overrides
            THEME_MANAGER.export_theme_to_config(
                theme_name, ui_mode, replace=False
            )
    except Exception as e:
        # Don't fail startup if theme export fails, but print message
        print(
            f"Failed to export selected theme to config during startup: {e}"
        )

    #==========================================================================
    # Proper high DPI scaling is available in Qt >= 5.6.0. This attribute must
    # be set before creating the application.
    #==========================================================================
    if CONF.get('main', 'high_dpi_custom_scale_factor'):
        factors = str(CONF.get('main', 'high_dpi_custom_scale_factors'))
        f = list(filter(None, factors.split(';')))
        if len(f) == 1:
            os.environ['QT_SCALE_FACTOR'] = f[0]
        else:
            os.environ['QT_SCREEN_SCALE_FACTORS'] = factors
    else:
        os.environ['QT_SCALE_FACTOR'] = ''
        os.environ['QT_SCREEN_SCALE_FACTORS'] = ''

    # Don't print Chromium logging messages to the console
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = '--log-level=3'

    if sys.platform == 'darwin':
        # Fixes launching issues with Big Sur (spyder-ide/spyder#14222)
        os.environ['QT_MAC_WANTS_LAYER'] = '1'
        # Prevent Spyder from crashing in macOS if locale is not defined
        LANG = os.environ.get('LANG')
        LC_ALL = os.environ.get('LC_ALL')
        if bool(LANG) and not bool(LC_ALL):
            LC_ALL = LANG
        elif not bool(LANG) and bool(LC_ALL):
            LANG = LC_ALL
        else:
            LANG = LC_ALL = 'en_US.UTF-8'

        os.environ['LANG'] = LANG
        os.environ['LC_ALL'] = LC_ALL

        # Don't show useless warning in the terminal where Spyder
        # was started.
        # See spyder-ide/spyder#3730.
        os.environ['EVENT_NOKQUEUE'] = '1'
    else:
        # Prevent our kernels to crash when Python fails to identify
        # the system locale.
        # Fixes spyder-ide/spyder#7051.
        try:
            from locale import getlocale
            getlocale()
        except ValueError:
            # This can fail on Windows. See spyder-ide/spyder#6886.
            try:
                os.environ['LANG'] = 'C'
                os.environ['LC_ALL'] = 'C'
            except Exception:
                pass

    if options.debug_info:
        levels = {'minimal': '2', 'verbose': '3'}
        os.environ['SPYDER_DEBUG'] = levels[options.debug_info]

    _filename = 'spyder-debug.log'
    if options.debug_output == 'file':
        _filepath = osp.realpath(_filename)
    else:
        _filepath = get_conf_path(_filename)
    os.environ['SPYDER_DEBUG_FILE'] = _filepath

    if options.paths:
        from spyder.config.base import get_conf_paths
        sys.stdout.write('\nconfig:' + '\n')
        for path in reversed(get_conf_paths()):
            sys.stdout.write('\t' + path + '\n')
        sys.stdout.write('\n')
        return

    if (CONF.get('main', 'single_instance') and not options.new_instance
            and not options.reset_config_files):
        # Minimal delay (0.1-0.2 secs) to avoid that several
        # instances started at the same time step in their
        # own foots while trying to create the lock file
        time.sleep(random.randrange(1000, 2000, 90) / 10000.)

        # Lock file creation
        lock_file = get_conf_path('spyder.lock')
        lock = lockfile.FilesystemLock(lock_file)

        # Try to lock spyder.lock. If it's *possible* to do it, then
        # there is no previous instance running and we can start a
        # new one. If *not*, then there is an instance already
        # running, which is locking that file
        try:
            lock_created = lock.lock()
        except:
            # If locking fails because of errors in the lockfile
            # module, try to remove a possibly stale spyder.lock.
            # This is reported to solve all problems with lockfile.
            # See spyder-ide/spyder#2363.
            try:
                if os.name == 'nt':
                    if osp.isdir(lock_file):
                        import shutil
                        shutil.rmtree(lock_file, ignore_errors=True)
                else:
                    if osp.islink(lock_file):
                        os.unlink(lock_file)
            except:
                pass

            # Then start Spyder as usual and *don't* continue
            # executing this script because it doesn't make
            # sense
            from spyder.app import mainwindow
            if running_under_pytest():
                return mainwindow.main(options, args)
            else:
                mainwindow.main(options, args)
                return

        if lock_created:
            # Start a new instance
            from spyder.app import mainwindow
            if running_under_pytest():
                return mainwindow.main(options, args)
            else:
                mainwindow.main(options, args)
        else:
            # Pass args to Spyder or print an informative
            # message
            if args:
                send_args_to_spyder(args)
            else:
                print("Spyder is already running. If you want to open a new \n"
                      "instance, please use the --new-instance option")
    else:
        from spyder.app import mainwindow
        if running_under_pytest():
            return mainwindow.main(options, args)
        else:
            mainwindow.main(options, args)


if __name__ == "__main__":
    sys.exit(main())
