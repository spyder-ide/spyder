# -*- coding: utf-8 -*-
#
# Copyright © Spyder Project Contributors
# Licensed under the terms of the MIT License
# (see spyder/__init__.py for details)

"""
Profiler plugin API.
"""

class ProfilerWidgetActions:
    # Triggers
    Clear = 'clear_action'
    Collapse = 'collapse_action'
    Expand = 'expand_action'
    CallersOrCallees = "callers_or_callees_action"
    ToggleBuiltins = "toggle_builtins_action"
    Home = "HomeAction"
    SlowLocal = 'slow_local_action'
    LoadData = 'load_data_action'
    SaveData = 'save_data_action'
    Search = "find_action"
    Undo = "undo_action"
    Redo = "redo_action"
    Stop = "stop_action"


class ProfilerWidgetMenus:
    EmptyContextMenu = 'empty'
    PopulatedContextMenu = 'populated'


class ProfilerContextMenuSections:
    Locals = 'locals_section'
    Other = "other_section"


class ProfilerWidgetContextMenuActions:
    GotoDefinition = "goto_definition_action"
    ShowCallees = "show_callees_action"
    ShowCallers = "show_callers_action"


class ProfilerWidgetMainToolbarSections:
    # BrowseView = "view_section" # To be added later
    ExpandCollapse = "collapse_section"
    ChangeView = "change_view_section"
    Stop = "stop_section"
