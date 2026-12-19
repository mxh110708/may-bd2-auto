"""Release Qt descriptors in both task-only and desktop processes."""

import sys


def release_qt_properties() -> None:
    """Detach Qt descriptors before CPython tears down their getter modules.

    PySide6.Property has a native finalizer. If the descriptor still links its
    owning class to a getter's module globals at shutdown, cyclic GC cannot
    finalize that graph. Only touch classes defined by the shell and its widget
    libraries, after application code has finished. Never import Qt on exit.
    """
    prop = getattr(sys.modules.get("PySide6.QtCore"), "Property", None)
    if prop is None:
        return
    prefixes = ("src.ui.", "qfluentwidgets.", "qframelesswindow.")
    for name, module in tuple(sys.modules.items()):
        if module is None or not name.startswith(prefixes):
            continue
        for cls in tuple(vars(module).values()):
            if not isinstance(cls, type) or cls.__module__ != name:
                continue
            for attr, descriptor in tuple(vars(cls).items()):
                if type(descriptor) is prop:
                    delattr(cls, attr)
