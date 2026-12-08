# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""Module checking Spyder runtime dependencies"""

# Standard library imports
import os
import os.path as osp
import subprocess
import sys

# Local imports
from spyder.api.translations import _
from spyder.config.base import running_in_ci, is_conda_based_app
from spyder.utils import programs


HERE = osp.dirname(osp.abspath(__file__))

# =============================================================================
# Kind of dependency
# =============================================================================
MANDATORY = 'mandatory'
OPTIONAL = 'optional'
PLUGIN = 'spyder plugins'


# =============================================================================
# Versions
# =============================================================================
# Hard dependencies
AIOHTTP_REQVER = '>=3.11.2'
APPLAUNCHSERVICES_REQVER = '>=0.3.0'
ASYNCSSH_REQVER = '>=2.14.0,<3.0.0'
BCRYPT_REQVER = ">=4.3.0"
BLACK_REQVER = '>=24.1.0,<27.0.0'
CHARDET_REQVER = '>=5.2.0,<8.0.0'
CLOUDPICKLE_REQVER = '>=0.5.0'
COOKIECUTTER_REQVER = '>=1.6.0'
INTERVALTREE_REQVER = '>=3.0.2'
IPYTHON_REQVER = ">=9.15.0,<10.0.0"
IPYTHON_PYGMENTS_LEXERS_REQVER = ">=1.0"
JEDI_REQVER = '>=0.17.2,<0.21.0'
JELLYFISH_REQVER = '>=0.7'
JSONSCHEMA_REQVER = '>=3.2.0'
KEYRING_REQVER = '>=17.0.0'
LSPROTOCOL_REQVER = '>=2025.0.0,<2026.0.0'
LXML_REQVER = ">=4.9.0"
MARKDOWN_IT_REQVER = ">=3.0.0"
NBCONVERT_REQVER = '>=4.0'
NUMPYDOC_REQVER = '>=0.6.0'
OPENPYXL_REQVER = '>=3.0.0'
PACKAGING_REQVER = '>=20.0'
PARSO_REQVER = '>=0.7.0,<0.9.0'
PICKLESHARE_REQVER = '>=0.4'
PSUTIL_REQVER = '>=5.3'
PYGITHUB_REQVER = '>=2.3.0'
PYGLS_REQVER = '>=2.0.0'
PYGMENTS_REQVER = '>=2.0'
PYLINT_REQVER = '>=3.1,<5'
PYLINT_VENV_REQVER = '>=3.0.2'
PYLSP_REQVER = '>=1.14.0,<1.15.0'
PYLSP_BLACK_REQVER = '>=2.0.0,<3.0.0'
PYLSP_RUFF_REQVER = '>=2.3.0,<3.0.0'
PYLS_SPYDER_REQVER = '>=0.4.0'
PYREFLY_REQVER = '>=1.4.0,<2.0.0'
PYUCA_REQVER = '>=1.2'
PYXDG_REQVER = '>=0.26'
PYZMQ_REQVER = '>=24.0.0'
QSTYLIZER_REQVER = '>=0.2.2'
RUFF_REQVER = '>=0.9.8,<1.0.0'
QTAWESOME_REQVER = '>=1.4.1,<1.5.0'
QTCONSOLE_REQVER = '>=5.7.2,<5.8.0'
QTPY_REQVER = '>=2.4.0'
RTFUNICODE = '>=2.2,<3'
RTREE_REQVER = '>=0.9.7'
SPHINX_REQVER = '>=7.2.0'
SPYDER_KERNELS_REQVER = '>=3.2.0a3,<3.2.0a4'
SPYDER_THEMES_REQVER = '>=1.0.16,<1.1.0'
SUPERQT_REQVER = '>=0.6.2,<1.0.0'
TEXTDISTANCE_REQVER = '>=4.2.0'
TREE_SITTER_REQVER = '>=0.27.0,<0.28.0'
TREE_SITTER_LANGUAGE_PACK_REQVER = '>=2.0.0,<2.1.0'
WATCHDOG_REQVER = '>=0.10.3'
YARL_REQVER = '>=1.9.4'

# Optional dependencies
CYTHON_REQVER = '>=0.21'
MATPLOTLIB_REQVER = '>=3.0.0'
NUMPY_REQVER = '>=1.7'
PANDAS_REQVER = '>=1.1.1'
SCIPY_REQVER = '>=0.17.0'
SYMPY_REQVER = '>=0.7.3'


# =============================================================================
# Descriptions
# NOTE: We declare our dependencies in **alphabetical** order
# If some dependencies are limited to some systems only, add a 'display' key.
# See 'applaunchservices' for an example.
# =============================================================================
# List of descriptions
DESCRIPTIONS = [
    {'modname': 'aiohttp',
     'package_name': 'aiohttp',
     'features': _('Async http client/server'),
     'required_version': AIOHTTP_REQVER},
    {'modname': "applaunchservices",
     'package_name': "applaunchservices",
     'features': _("Notify macOS that Spyder can open Python files"),
     'required_version': APPLAUNCHSERVICES_REQVER,
     'display': sys.platform == "darwin" and not is_conda_based_app()},
    {'modname': 'asyncssh',
     'package_name': 'asyncssh',
     'features': _('Connect to remote kernels through SSH'),
     'required_version': ASYNCSSH_REQVER},
    {'modname': "bcrypt",
     'package_name': "bcrypt",
     'features': _("Decrypt passphrase of SSH key files"),
     'required_version': BCRYPT_REQVER},
    {'modname': "black",
     'package_name': "black",
     'features': _("Formatting of Python files in the Editor"),
     'required_version': BLACK_REQVER},
    {'modname': "chardet",
     'package_name': "chardet",
     'features': _("Character encoding auto-detection for the Editor"),
     'required_version': CHARDET_REQVER},
    {'modname': "cloudpickle",
     'package_name': "cloudpickle",
     'features': _("Handle communications between kernel and frontend"),
     'required_version': CLOUDPICKLE_REQVER},
    {'modname': "cookiecutter",
     'package_name': "cookiecutter",
     'features': _("Create projects from cookiecutter templates"),
     'required_version': COOKIECUTTER_REQVER},
    {'modname': "intervaltree",
     'package_name': "intervaltree",
     'features': _("Compute folding range nesting levels"),
     'required_version': INTERVALTREE_REQVER},
    {'modname': "IPython",
     'package_name': "IPython",
     'features': _("IPython interactive python environment"),
     'required_version': IPYTHON_REQVER},
    {'modname': "ipython_pygments_lexers",
     'package_name': "ipython_pygments_lexers",
     'features': _("IPython lexers for syntax highlighting"),
     'required_version': IPYTHON_PYGMENTS_LEXERS_REQVER},
    {'modname': "jedi",
     'package_name': "jedi",
     'features': _("Main backend for the Python Language Server"),
     'required_version': JEDI_REQVER},
    {'modname': "jellyfish",
     'package_name': "jellyfish",
     'features': _("Optimize algorithms for folding"),
     'required_version': JELLYFISH_REQVER},
    {'modname': 'jsonschema',
     'package_name': 'jsonschema',
     'features': _('Verify if snippets files are valid'),
     'required_version': JSONSCHEMA_REQVER},
    {'modname': "keyring",
     'package_name': "keyring",
     'features': _("Save Github credentials to report internal "
                   "errors securely"),
     'required_version': KEYRING_REQVER},
    {'modname': "lsprotocol",
     'package_name': "lsprotocol",
     'features': _("Python types for the Language Server Protocol specification"),
     'required_version': LSPROTOCOL_REQVER},
    {'modname': "lxml",
     'package_name': "lxml",
     'features': _("Colorize SVG icons according to the interface theme"),
     'required_version': LXML_REQVER},
    {'modname': "markdown_it",
     'package_name': "markdown-it-py",
     'features': _("Render markdown content to HTML"),
     'required_version': MARKDOWN_IT_REQVER},
    {'modname': "nbconvert",
     'package_name': "nbconvert",
     'features': _("Manipulate Jupyter notebooks in the Editor"),
     'required_version': NBCONVERT_REQVER},
    {'modname': "numpydoc",
     'package_name': "numpydoc",
     'features': _("Improve code completion for objects that use Numpy docstrings"),
     'required_version': NUMPYDOC_REQVER},
    {'modname': "openpyxl",
     'package_name': "openpyxl",
     'features': _("Export DataFrames to Excel files in the Variable Explorer"),
     'required_version': OPENPYXL_REQVER},
    {'modname': "packaging",
     'package_name': "packaging",
     'features': _("Compare version numbers of Python packages"),
     'required_version': PACKAGING_REQVER},
    {'modname': "parso",
     'package_name': "parso",
     'features': _("Python parser that supports error recovery and "
                   "round-trip parsing"),
     'required_version': PARSO_REQVER},
    {'modname': "pickleshare",
     'package_name': "pickleshare",
     'features': _("Cache the list of installed Python modules"),
     'required_version': PICKLESHARE_REQVER},
    {'modname': "psutil",
     'package_name': "psutil",
     'features': _("CPU and memory usage info in the status bar"),
     'required_version': PSUTIL_REQVER},
    {'modname': "github",
     'package_name': "pygithub",
     'features': _("Python API for Github REST API"),
     'required_version': PYGITHUB_REQVER},
    {'modname': "pygls",
     'package_name': "pygls",
     'features': _("Python implementation of the Language Server Protocol"),
     'required_version': PYGLS_REQVER},
    {'modname': "pygments",
     'package_name': "pygments",
     'features': _("Syntax highlighting for a lot of file types in the Editor"),
     'required_version': PYGMENTS_REQVER},
    {'modname': "pylint",
     'package_name': "pylint",
     'features': _("Static code analysis"),
     'required_version': PYLINT_REQVER},
    {'modname': "pylint_venv",
     'package_name': "pylint-venv",
     'features': _("Use the same Pylint installation with different virtual"
                   " environments"),
     'required_version': PYLINT_VENV_REQVER},
    {'modname': 'pylsp',
     'package_name': 'python-lsp-server',
     'features': _("Code completion and linting for the Editor (deprecated "
                   "in favor of Pyrefly and Ruff)"),
     'required_version': PYLSP_REQVER},
    {'modname': 'pylsp_black',
     'package_name': 'python-lsp-black',
     'features': _("Autoformat Python files in the Editor with the Black "
                   "package"),
     'required_version': PYLSP_BLACK_REQVER},
    {'modname': 'pylsp_ruff',
     'package_name': 'python-lsp-ruff',
     'features': _("Provide linting with the Ruff package"),
     'required_version': PYLSP_RUFF_REQVER},
    {'modname': 'pyls_spyder',
     'package_name': 'pyls-spyder',
     'features': _('Spyder plugin for the Python LSP Server'),
     'required_version': PYLS_SPYDER_REQVER},
    {'modname': 'pyrefly',
     'package_name': 'pyrefly',
     'features': _("Code completion, type checking and symbols for Python "
                   "files in the Editor"),
     'required_version': PYREFLY_REQVER,
     'binary': True},
    {'modname': 'ruff',
     'package_name': 'ruff',
     'features': _("Linting and formatting of Python files in the Editor"),
     'required_version': RUFF_REQVER,
     'binary': True},
    {'modname': 'pyuca',
     'package_name': 'pyuca',
     'features': _('Properly sort lists of non-English strings'),
     'required_version': PYUCA_REQVER},
    {'modname': "xdg",
     'package_name': "pyxdg",
     'features': _("Parse desktop files on Linux"),
     'required_version': PYXDG_REQVER,
     'display': sys.platform.startswith('linux')},
    {'modname': "zmq",
     'package_name': "pyzmq",
     'features': _("Client for the language server protocol (LSP)"),
     'required_version': PYZMQ_REQVER},
    {'modname': "qstylizer",
     'package_name': "qstylizer",
     'features': _("Customize Qt stylesheets"),
     'required_version': QSTYLIZER_REQVER},
    {'modname': "qtawesome",
     'package_name': "qtawesome",
     'features': _("Icon theme based on FontAwesome and Material Design icons"),
     'required_version': QTAWESOME_REQVER},
    {'modname': "qtconsole",
     'package_name': "qtconsole",
     'features': _("Main package for the IPython console"),
     'required_version': QTCONSOLE_REQVER},
    {'modname': "qtpy",
     'package_name': "qtpy",
     'features': _("Abstraction layer for Python Qt bindings."),
     'required_version': QTPY_REQVER},
    {'modname': "rtree",
     'package_name': "rtree",
     'features': _("Fast access to code snippet regions"),
     'required_version': RTREE_REQVER},
    {'modname': "rtfunicode",
     'package_name': "rtfunicode",
     'features': _("Copy and export files as rich text in the Editor"),
     'required_version': RTFUNICODE},
    {'modname': "sphinx",
     'package_name': "sphinx",
     'features': _("Show help for objects in the Editor and Consoles in a dedicated pane"),
     'required_version': SPHINX_REQVER},
    {'modname': "spyder_kernels",
     'package_name': "spyder-kernels",
     'features': _("Jupyter kernels for the Spyder console"),
     'required_version': SPYDER_KERNELS_REQVER},
    {'modname': "spyder_themes",
     'package_name': "spyder-themes",
     'features': _("Graphical themes for the entire application"),
     'required_version': SPYDER_THEMES_REQVER},
     {'modname': "superqt",
     'package_name': "superqt",
     'features': _("Special widgets and utilities for PyQt applications"),
     'required_version': SUPERQT_REQVER},
    {'modname': 'textdistance',
     'package_name': "textdistance",
     'features': _('Compute distances between strings'),
     'required_version': TEXTDISTANCE_REQVER},
    {'modname': "tree_sitter",
     'package_name': "tree-sitter",
     'features': _("Parser for syntax highlighting"),
     'required_version': TREE_SITTER_REQVER},
    {'modname': "tree_sitter_language_pack",
     'package_name': "tree-sitter-language-pack",
     'features': _("Grammars for syntax highlighting"),
     'required_version': TREE_SITTER_LANGUAGE_PACK_REQVER},
    {'modname': "watchdog",
     'package_name': "watchdog",
     'features': _("Watch file changes on project directories"),
     'required_version': WATCHDOG_REQVER},
     {'modname': "yarl",
     'package_name': "yarl",
     'features': _("URL parsing and changing"),
     'required_version': YARL_REQVER},
]


# Optional dependencies
DESCRIPTIONS += [
    {'modname': "cython",
     'package_name': "cython",
     'features': _("Run Cython files in the IPython Console"),
     'required_version': CYTHON_REQVER,
     'kind': OPTIONAL},
    {'modname': "matplotlib",
     'package_name': "matplotlib",
     'features': _("2D/3D plotting in the IPython console"),
     'required_version': MATPLOTLIB_REQVER,
     'kind': OPTIONAL},
    {'modname': "numpy",
     'package_name': "numpy",
     'features': _("View and edit two and three dimensional arrays in the Variable Explorer"),
     'required_version': NUMPY_REQVER,
     'kind': OPTIONAL},
    {'modname': 'pandas',
     'package_name':  'pandas',
     'features': _("View and edit DataFrames and Series in the Variable Explorer"),
     'required_version': PANDAS_REQVER,
     'kind': OPTIONAL},
    {'modname': "scipy",
     'package_name': "scipy",
     'features': _("Import Matlab workspace files in the Variable Explorer"),
     'required_version': SCIPY_REQVER,
     'kind': OPTIONAL},
    {'modname': "sympy",
     'package_name': "sympy",
     'features': _("Symbolic mathematics in the IPython Console"),
     'required_version': SYMPY_REQVER,
     'kind': OPTIONAL}
]


# =============================================================================
# Code
# =============================================================================
class Dependency(object):
    """
    Spyder's dependency

    Version may starts with =, >=, > or < to specify the exact requirement;
    multiple conditions may be separated by ',' (e.g. '>=0.13,<1.0')

    A ``binary`` dependency is the executable of the same name as its
    package. Its version is the one the executable reports, because some
    packages (e.g. ruff on conda-forge) install it without a Python module.
    """

    OK = 'OK'
    NOK = 'NOK'

    def __init__(self, modname, package_name, features, required_version,
                 installed_version=None, kind=MANDATORY, binary=False):
        self.modname = modname
        self.package_name = package_name
        self.features = features
        self.required_version = required_version
        self.kind = kind
        self.binary_name = package_name if binary else None

        # Although this is not necessarily the case, it's customary that a
        # package's distribution name be it's name on PyPI with hyphens
        # replaced by underscores.
        # Example:
        # * Package name: python-lsp-black.
        # * Distribution name: python_lsp_black
        self.distribution_name = self.package_name.replace('-', '_')

        if installed_version is None and self.binary_name:
            try:
                self.installed_version = programs.get_binary_version(
                    self.binary_name
                )
            except (OSError, subprocess.SubprocessError, ValueError):
                self.installed_version = None
        elif installed_version is None:
            try:
                self.installed_version = programs.get_module_version(modname)
                if not self.installed_version:
                    # Use get_package_version and the distribution name
                    # because there are cases for which the version can't
                    # be obtained from the module (e.g. pylsp_black).
                    self.installed_version = programs.get_package_version(
                        self.distribution_name)
            except Exception:
                # NOTE: Don't add any exception type here!
                # Modules can fail to import in several ways besides
                # ImportError
                self.installed_version = None
        else:
            self.installed_version = installed_version

    def check(self):
        """Check if dependency is installed"""
        if self.modname == 'spyder_kernels':
            # TODO: Remove when spyder-kernels 3 is released!
            return True

        if self.required_version and self.binary_name:
            return (
                self.installed_version is not None
                and programs.check_version_range(
                    self.installed_version, self.required_version)
            )

        if self.required_version:
            installed = programs.is_module_installed(
                self.modname,
                self.required_version,
                distribution_name=self.distribution_name
            )
            return installed
        else:
            return True

    def get_installed_version(self):
        """Return dependency status (string)"""
        if self.check():
            return '%s (%s)' % (self.installed_version, self.OK)
        else:
            return '%s (%s)' % (self.installed_version, self.NOK)

    def get_status(self):
        """Return dependency status (string)"""
        if self.check():
            return self.OK
        else:
            return self.NOK


DEPENDENCIES = []


def add(modname, package_name, features, required_version,
        installed_version=None, kind=MANDATORY, binary=False):
    """Add Spyder dependency"""
    global DEPENDENCIES
    for dependency in DEPENDENCIES:
        # Avoid showing an unnecessary error when running our tests.
        if running_in_ci() and 'spyder_boilerplate' in modname:
            continue

        if dependency.modname == modname:
            raise ValueError(
                f"Dependency has already been registered: {modname}")

    DEPENDENCIES += [Dependency(modname, package_name, features,
                                required_version,
                                installed_version, kind, binary)]


def check(modname):
    """Check if required dependency is installed"""
    for dependency in DEPENDENCIES:
        if dependency.modname == modname:
            return dependency.check()
    else:
        raise RuntimeError("Unknown dependency %s" % modname)


def status(deps=DEPENDENCIES, linesep=os.linesep):
    """Return a status of dependencies."""
    maxwidth = 0
    data = []

    # Find maximum width
    for dep in deps:
        title = dep.modname
        if dep.required_version is not None:
            title += ' ' + dep.required_version

        maxwidth = max([maxwidth, len(title)])
        dep_order = {MANDATORY: '0', OPTIONAL: '1', PLUGIN: '2'}
        order_dep = {'0': MANDATORY, '1': OPTIONAL, '2': PLUGIN}
        data.append([dep_order[dep.kind], title, dep.get_installed_version()])

    # Construct text and sort by kind and name
    maxwidth += 1
    text = ""
    prev_order = '-1'
    for order, title, version in sorted(
            data, key=lambda x: x[0] + x[1].lower()):
        if order != prev_order:
            name = order_dep[order]
            if name == MANDATORY:
                text += f'# {name.capitalize()}:{linesep}'
            else:
                text += f'{linesep}# {name.capitalize()}:{linesep}'
            prev_order = order

        text += f'{title.ljust(maxwidth)}:  {version}{linesep}'

    # Remove spurious linesep when reporting deps to Github
    if not linesep == '<br>':
        text = text[:-1]

    return text


def missing_dependencies():
    """Return the status of missing dependencies (if any)"""
    missing_deps = []
    for dependency in DEPENDENCIES:
        if dependency.kind != OPTIONAL and not dependency.check():
            missing_deps.append(dependency)

    if missing_deps:
        return status(deps=missing_deps, linesep='<br>')
    else:
        return ""


def declare_dependencies():
    for dep in DESCRIPTIONS:
        if dep.get('display', True):
            add(dep['modname'], dep['package_name'],
                dep['features'], dep['required_version'],
                kind=dep.get('kind', MANDATORY),
                binary=dep.get('binary', False))
