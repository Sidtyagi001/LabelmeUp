"""Built-in Batch features for labelme (ported from the user's reference app).

- ``core``: Qt-free pure logic over labelme-schema JSON dicts and file paths.
- ``ui``: Qt actions, dialogs and crash-safe wrappers (imported by
  ``labelme.app`` through the minimal hook in ``MainWindow.__init__``).
"""

__all__ = ["core", "ui"]
