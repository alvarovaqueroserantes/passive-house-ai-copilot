"""One module per tool group; importing this package registers every spec.

**Why discovery instead of a list of imports.** Five agents write into this
package in the same cycle, and CLAUDE.md's parallelisation rule is one writer per
file. An ``__init__`` carrying twenty-six import lines would be a file all five
have to edit, which is the one thing the rule forbids — and a forgotten import
line would be a tool whose spec exists, is never registered, and is therefore
reported as a gap by ``tool_spec.missing_specs`` for a reason that has nothing to
do with the tool. So the package finds its own modules: add
``app/tool_specs/<group>.py``, call ``tool_spec.register`` in it, and nothing
shared is touched.

Modules are imported in sorted order so that a duplicate-name collision fails the
same way on every machine, and an import error is allowed to propagate: a spec
module that does not import is a broken contract, and the fast suite must go red
rather than the service starting with a quiet hole in its validation.

Names beginning with ``_`` are skipped, so a shared helper can live here without
being taken for a group.
"""
from __future__ import annotations

import importlib
import pkgutil
from typing import Iterable

__all__ = ["GROUPS", "load_group_modules"]


def load_group_modules(search_path: Iterable[str], package: str) -> tuple[str, ...]:
    """Import every non-underscore module found on ``search_path``, sorted.

    Takes its path and package rather than reading this module's globals so the
    behaviour is testable against a throwaway package instead of against the real
    one — a discovery mechanism that can only be exercised by adding files to the
    source tree is a mechanism nobody exercises.
    """
    names = sorted(m.name for m in pkgutil.iter_modules(list(search_path))
                   if not m.name.startswith("_"))
    for name in names:
        importlib.import_module(f"{package}.{name}")
    return tuple(names)


#: The group modules this package imported, in the order it imported them.
GROUPS: tuple[str, ...] = load_group_modules(__path__, __name__)
