"""Measure what in the cognitive layer is built and reachable.

Each public top-level definition is keyed by its repository-relative module and name.
That matters: modules often define the same name (`close`, `route`, `report`), and a
bare-name index silently collapses distinct definitions. References are resolved
through local imports, package re-exports, dotted dispatch strings, direct uses and
declared return types. The report classifies definitions instead of treating every
name with no ordinary caller as dead.

The five classes are `production`, `returned`, `internal`, `test_only`, and
`unreferenced`. Reader and audit surfaces may intentionally be test-only; the
unreferenced bucket is the actionable finding. `tests/test_reachability.py` checks
both the findings and an independent AST inventory of the population.

This is a static analysis, not a Python interpreter: runtime-generated imports and
reflective attribute access are outside its model. Package exports and module aliases
are resolved explicitly so they do not create false findings or false reachability.
"""
from __future__ import annotations

import ast
import pathlib
from dataclasses import dataclass, field

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP = ROOT / "app"
TESTS = ROOT / "tests"

#: The packages this analysis covers. The cognitive layer, which is what twenty-three
#: phases built and what an indexing pass will ask about first.
PACKAGES: tuple[str, ...] = ("cognition", "decision_models")

CLASSES: tuple[str, ...] = (
    "production", "returned", "internal", "test_only", "unreferenced")

SymbolRef = tuple[str, str]  # (`package/module.py`, public name)
ModuleRef = str              # dotted path below `app`, without `.py`


@dataclass(frozen=True)
class Symbol:
    """One public top-level name, and how the codebase reaches it."""

    name: str
    module: str
    kind: str          # "function" | "class"
    reachability: str  # one of CLASSES

    @property
    def qualified_name(self) -> str:
        return f"{self.module}::{self.name}"


@dataclass
class Report:
    symbols: tuple[Symbol, ...] = ()
    counts: dict[str, int] = field(default_factory=dict)

    def of(self, reachability: str) -> tuple[Symbol, ...]:
        return tuple(s for s in self.symbols if s.reachability == reachability)

    def reachability_of(self, module: str, name: str) -> str:
        """Look up one definition without collapsing same-named symbols."""
        for symbol in self.symbols:
            if symbol.module == module and symbol.name == name:
                return symbol.reachability
        raise KeyError(f"no public definition {module}::{name}")


def _module_ref(path: pathlib.Path) -> ModuleRef:
    return path.relative_to(APP).with_suffix("").as_posix().replace("/", ".")


def _module_file(module: ModuleRef) -> pathlib.Path:
    return APP.joinpath(*module.split(".")).with_suffix(".py")


def _module_exists(module: ModuleRef) -> bool:
    if not module:
        return True  # the `app` package itself
    file = _module_file(module)
    package = APP.joinpath(*module.split(".")) / "__init__.py"
    return file.is_file() or package.is_file()


def _definition_ref(module: ModuleRef, name: str) -> SymbolRef:
    return (module.replace(".", "/") + ".py", name) if module else ("", name)


def _public_definitions() -> dict[SymbolRef, str]:
    """Every covered public top-level definition, keyed by module and name."""
    out: dict[SymbolRef, str] = {}
    for package in PACKAGES:
        for path in sorted((APP / package).glob("*.py")):
            if path.name == "__init__.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            module = _module_ref(path).replace(".", "/") + ".py"
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                     ast.ClassDef)) and not node.name.startswith("_"):
                    kind = "class" if isinstance(node, ast.ClassDef) else "function"
                    out[(module, node.name)] = kind
    return out


def _from_module(path: pathlib.Path, node: ast.ImportFrom) -> ModuleRef | None:
    if node.level:
        try:
            if path.name == "__init__.py":
                current_package = list(path.parent.relative_to(APP).parts)
            else:
                current_package = _module_ref(path).split(".")[:-1]
        except ValueError:  # relative imports from tests are outside the app graph
            return None
        keep = max(0, len(current_package) - (node.level - 1))
        parts = current_package[:keep]
        if node.module:
            parts.extend(node.module.split("."))
        return ".".join(parts)
    if not node.module:
        return ""
    if node.module == "app":
        return ""
    if node.module.startswith("app."):
        return node.module[len("app."):]
    return None


def _package_exports(defined: dict[SymbolRef, str]
                     ) -> dict[ModuleRef, dict[str, SymbolRef | ModuleRef]]:
    """Resolve package re-exports without counting the re-export itself as use."""
    exports: dict[ModuleRef, dict[str, SymbolRef | ModuleRef]] = {}
    for path in sorted(APP.rglob("__init__.py")):
        package = path.parent.relative_to(APP).as_posix().replace("/", ".")
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        package_exports: dict[str, SymbolRef | ModuleRef] = {}
        for node in tree.body:
            if not isinstance(node, ast.ImportFrom):
                continue
            base = _from_module(path, node)
            if base is None:
                continue
            for alias in node.names:
                if alias.name == "*":
                    source_module = base.replace(".", "/") + ".py"
                    for ref in defined:
                        if ref[0] == source_module:
                            package_exports[ref[1]] = ref
                    continue
                bound = alias.asname or alias.name
                target = _definition_ref(base, alias.name)
                if target in defined:
                    package_exports[bound] = target
                    continue
                child = ".".join(filter(None, (base, alias.name)))
                if _module_exists(child):
                    package_exports[bound] = child
        exports[package] = package_exports
    return exports


def _scope_nodes(tree: ast.AST):
    """Walk one lexical scope without entering a nested function or class."""
    if isinstance(tree, ast.Module):
        roots = tree.body
    elif isinstance(tree, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        roots = tree.body
    elif isinstance(tree, ast.Lambda):
        roots = (tree.body,)
    else:
        roots = (tree,)
    stack = list(reversed(roots))
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef, ast.Lambda)):
            continue
        stack.extend(reversed(list(ast.iter_child_nodes(node))))


def _bindings(tree: ast.AST, path: pathlib.Path, defined: dict[SymbolRef, str],
              exports: dict[ModuleRef, dict[str, SymbolRef | ModuleRef]]
              ) -> tuple[dict[str, SymbolRef], dict[str, ModuleRef]]:
    """Resolve imported symbol aliases and module aliases within one source file."""
    names: dict[str, SymbolRef] = {}
    modules: dict[str, ModuleRef] = {}
    for node in _scope_nodes(tree):
        if isinstance(node, ast.ImportFrom):
            base = _from_module(path, node)
            if base is None:
                continue
            for alias in node.names:
                bound = alias.asname or alias.name
                target = _definition_ref(base, alias.name)
                if target in defined:
                    names[bound] = target
                    continue
                exported = exports.get(base, {}).get(alias.name)
                if isinstance(exported, tuple):
                    names[bound] = exported
                    continue
                if isinstance(exported, str):
                    modules[bound] = exported
                    continue
                child = ".".join(filter(None, (base, alias.name)))
                if _module_exists(child):
                    modules[bound] = child
        elif isinstance(node, ast.Import):
            for alias in node.names:
                full = alias.name
                if full == "app":
                    stem = ""
                elif full.startswith("app."):
                    stem = full[len("app."):]
                else:
                    continue
                # `import app.foo` binds `app`; `import app.foo as foo` binds `foo`.
                bound = alias.asname or full.split(".", 1)[0]
                modules[bound] = stem if alias.asname else ""
    return names, modules


def _attribute_parts(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        return [*_attribute_parts(node.value), node.attr]
    return []


def _resolve_attribute(parts: list[str], modules: dict[str, ModuleRef],
                       defined: dict[SymbolRef, str],
                       exports: dict[ModuleRef, dict[str, SymbolRef | ModuleRef]]
                       ) -> SymbolRef | None:
    """Resolve a module-qualified symbol, including package re-exports.

    `from app import decision_models as D; D.LLMDecisionModel` names a symbol
    exported by a package, not a definition in `decision_models/LLMDecisionModel.py`.
    Walking only concrete module files silently misses that reference.
    """
    if len(parts) < 2 or parts[0] not in modules:
        return None
    module = modules[parts[0]]
    for index, part in enumerate(parts[1:], start=1):
        final = index == len(parts) - 1
        exported = exports.get(module, {}).get(part)
        direct = _definition_ref(module, part)
        if final:
            if isinstance(exported, tuple):
                return exported
            return direct if direct in defined else None
        if isinstance(exported, str):
            module = exported
            continue
        child = ".".join(filter(None, (module, part)))
        if not _module_exists(child):
            return None
        module = child
    return None


def _docstring_constants(tree: ast.AST) -> set[int]:
    """Constant-node identities for module, class and function docstrings."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)):
                found.add(id(first.value))
    return found


def _referenced_symbols(tree: ast.AST, path: pathlib.Path,
                        defined: dict[SymbolRef, str],
                        exports: dict[ModuleRef, dict[str, SymbolRef | ModuleRef]],
                        *, binding_tree: ast.AST | None = None
                        ) -> set[SymbolRef]:
    """Exact app definitions referenced by code, imports, aliases or dotted values."""
    module_tree = binding_tree or tree
    names, modules = _bindings(module_tree, path, defined, exports)
    try:
        current = _module_ref(path).replace(".", "/") + ".py"
    except ValueError:  # test files live outside `app/`
        current = ""
    docstrings = _docstring_constants(tree)
    found: set[SymbolRef] = set()

    def _scope_frame(scope: ast.AST, kind: str) -> dict[str, object]:
        local: set[str] = set()
        global_names: set[str] = set()
        nonlocal_names: set[str] = set()
        if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            args = scope.args
            local.update(arg.arg for arg in (
                *args.posonlyargs, *args.args, *args.kwonlyargs,
                *((args.vararg,) if args.vararg else ()),
                *((args.kwarg,) if args.kwarg else ())))
        for child in _scope_nodes(scope):
            if isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
                local.add(child.id)
            elif isinstance(child, ast.Global):
                global_names.update(child.names)
            elif isinstance(child, ast.Nonlocal):
                nonlocal_names.update(child.names)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef,
                                    ast.ClassDef)):
                local.add(child.name)
            elif isinstance(child, ast.ExceptHandler) and child.name:
                local.add(child.name)
            elif isinstance(child, (ast.MatchAs, ast.MatchStar)) and child.name:
                local.add(child.name)
            elif isinstance(child, ast.MatchMapping) and child.rest:
                local.add(child.rest)
        imported_names, imported_modules = _bindings(scope, path, defined, exports)
        local.update(imported_names)
        local.update(imported_modules)
        local.difference_update(global_names | nonlocal_names)
        return {"kind": kind, "local": local, "globals": global_names,
                "names": imported_names, "modules": imported_modules}

    def _module_symbol(name: str) -> SymbolRef | None:
        if name in names:
            return names[name]
        ref = (current, name)
        return ref if ref in defined else None

    frames: list[dict[str, object]] = [{
        "kind": "module", "local": set(), "globals": set(),
        "names": names, "modules": modules,
    }]

    def _resolve_name(name: str) -> SymbolRef | None:
        for index in range(len(frames) - 1, -1, -1):
            frame = frames[index]
            kind = frame["kind"]
            if kind == "class" and any(f["kind"] == "function"
                                        for f in frames[index + 1:]):
                # Methods do not close over names in the class namespace.
                continue
            if name in frame["globals"]:
                return _module_symbol(name)
            if kind == "module":
                return _module_symbol(name)
            if name in frame["local"]:
                return frame["names"].get(name)
            if name in frame["names"]:
                return frame["names"][name]
        return None

    def _resolve_module_name(name: str) -> ModuleRef | None:
        for index in range(len(frames) - 1, -1, -1):
            frame = frames[index]
            kind = frame["kind"]
            if kind == "class" and any(f["kind"] == "function"
                                        for f in frames[index + 1:]):
                continue
            if name in frame["globals"]:
                return modules.get(name)
            if kind == "module":
                return modules.get(name)
            if name in frame["local"]:
                return frame["modules"].get(name)
            if name in frame["modules"]:
                return frame["modules"][name]
        return None

    class References(ast.NodeVisitor):
        def visit_Name(self, node: ast.Name) -> None:
            if isinstance(node.ctx, ast.Load):
                target = _resolve_name(node.id)
                if target is not None:
                    found.add(target)

        def visit_Attribute(self, node: ast.Attribute) -> None:
            parts = _attribute_parts(node)
            module = _resolve_module_name(parts[0]) if parts else None
            if module is not None:
                target = _resolve_attribute(
                    ["__module_root__", *parts[1:]],
                    {"__module_root__": module}, defined, exports)
                if target is not None:
                    found.add(target)
            self.generic_visit(node)

        def visit_Constant(self, node: ast.Constant) -> None:
            if (isinstance(node.value, str) and id(node) not in docstrings
                    and "." in node.value):
                # Runtime indirection such as `cognition.pure.op_filter`. Resolve
                # the module prefix too; a matching last segment is ambiguous.
                parts = node.value.removeprefix("app.").split(".")
                if len(parts) >= 2:
                    target = _definition_ref(".".join(parts[:-1]), parts[-1])
                    if target in defined:
                        found.add(target)

        def _visit_header(self, node: ast.FunctionDef | ast.AsyncFunctionDef
                          ) -> None:
            for child in (*node.decorator_list, *node.args.defaults,
                          *(value for value in node.args.kw_defaults if value),
                          *(arg.annotation for arg in (
                              *node.args.posonlyargs, *node.args.args,
                              *node.args.kwonlyargs,
                              *((node.args.vararg,) if node.args.vararg else ()),
                              *((node.args.kwarg,) if node.args.kwarg else ()))
                            if arg.annotation),
                          *((node.returns,) if node.returns else ())):
                self.visit(child)

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self._visit_header(node)
            frames.append(_scope_frame(node, "function"))
            for child in node.body:
                self.visit(child)
            frames.pop()

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self._visit_header(node)
            frames.append(_scope_frame(node, "function"))
            for child in node.body:
                self.visit(child)
            frames.pop()

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            for child in (*node.decorator_list, *node.bases,
                          *(keyword.value for keyword in node.keywords)):
                self.visit(child)
            frames.append(_scope_frame(node, "class"))
            for child in node.body:
                self.visit(child)
            frames.pop()

        def visit_Lambda(self, node: ast.Lambda) -> None:
            for child in (*node.args.defaults,
                          *(value for value in node.args.kw_defaults if value)):
                self.visit(child)
            frames.append(_scope_frame(node, "function"))
            self.visit(node.body)
            frames.pop()

        def _visit_comprehension(self, node: ast.AST,
                                 values: tuple[ast.AST, ...]) -> None:
            generators = node.generators  # type: ignore[attr-defined]
            if generators:
                self.visit(generators[0].iter)
            local = {n.id for generator in generators
                     for n in ast.walk(generator.target)
                     if isinstance(n, ast.Name)}
            frames.append({"kind": "comprehension", "local": local,
                           "globals": set(), "names": {}, "modules": {}})
            for index, generator in enumerate(generators):
                if index:
                    self.visit(generator.iter)
                for condition in generator.ifs:
                    self.visit(condition)
            for value in values:
                self.visit(value)
            frames.pop()

        def visit_ListComp(self, node: ast.ListComp) -> None:
            self._visit_comprehension(node, (node.elt,))

        def visit_SetComp(self, node: ast.SetComp) -> None:
            self._visit_comprehension(node, (node.elt,))

        def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
            self._visit_comprehension(node, (node.elt,))

        def visit_DictComp(self, node: ast.DictComp) -> None:
            self._visit_comprehension(node, (node.key, node.value))

    References().visit(tree)
    return found


def _return_types(defined: dict[SymbolRef, str],
                  exports: dict[ModuleRef, dict[str, SymbolRef | ModuleRef]]
                  ) -> dict[SymbolRef, set[SymbolRef]]:
    """Which public types each public function declares it returns.

    The indirection a call graph cannot see: `claims.verify` returns a
    `Verification` and nothing ever writes that word. Read off the annotation, which
    survives `from __future__ import annotations` because this parses source rather
    than importing.
    """
    out: dict[SymbolRef, set[SymbolRef]] = {}
    for package in PACKAGES:
        for path in sorted((APP / package).glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in tree.body:
                if (not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        or node.name.startswith("_") or node.returns is None):
                    continue
                named = {ref for ref in _referenced_symbols(
                    node.returns, path, defined, exports, binding_tree=tree)
                    if defined[ref] == "class"}
                if named:
                    function = (_module_ref(path).replace(".", "/") + ".py",
                                node.name)
                    out.setdefault(function, set()).update(named)
    return out


def analyse() -> Report:
    """Classify every public name in the covered packages. Pure; touches no store."""
    defined = _public_definitions()
    exports = _package_exports(defined)

    production: set[SymbolRef] = set()
    internal: set[SymbolRef] = set()
    for path in sorted(APP.rglob("*.py")):
        if path.name == "__init__.py":
            # A re-export is not a use. `decision_models/__init__.py` names every
            # public symbol in the package, so counting it would make the whole
            # analysis return "everything is wired".
            continue
        home = _module_ref(path).replace(".", "/") + ".py"
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for ref in _referenced_symbols(tree, path, defined, exports):
            (production if ref[0] != home else internal).add(ref)

    from_tests: set[SymbolRef] = set()
    for path in sorted(TESTS.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        from_tests |= _referenced_symbols(tree, path, defined, exports)

    # A type is reachable if a reachable function returns it. Applied after the
    # direct pass and iterated once, which is enough here: this repository returns
    # records, it does not return factories that return records.
    returned: set[SymbolRef] = set()
    for function, types in _return_types(defined, exports).items():
        if function in production or function in from_tests:
            returned |= types - production

    symbols: list[Symbol] = []
    for (module, name), kind in sorted(defined.items()):
        ref = (module, name)
        if ref in production:
            where = "production"
        elif ref in returned:
            where = "returned"
        elif ref in from_tests:
            where = "test_only"
        elif ref in internal:
            where = "internal"
        else:
            where = "unreferenced"
        symbols.append(Symbol(name=name, module=module, kind=kind,
                              reachability=where))

    counts = {c: sum(1 for s in symbols if s.reachability == c) for c in CLASSES}
    return Report(symbols=tuple(symbols), counts=counts)
