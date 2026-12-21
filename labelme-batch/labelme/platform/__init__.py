"""Labelme integration for the centralized annotation platform.

The menu and dialogs live in :mod:`labelme.platform.ui`; the Qt-free HTTP
client is in :mod:`labelme.platform.api`; frame extraction / zipping / offline
queue helpers are in :mod:`labelme.platform.workflow`.
"""
from .ui import attach_platform_menu  # noqa: F401
