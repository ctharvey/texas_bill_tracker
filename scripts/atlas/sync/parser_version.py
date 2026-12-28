"""PARSER_VERSION: a fingerprint of only the code that turns a bill-history XML file into a stored record.

A history read by another parser version is re-read (plan_fetches class 1), about 1,600 files and 15 minutes instead
of about 75 s. Hashing whole files moved the version on every edit to them, even ones that never touch parsing (the
text download, comments). This hashes the source of parse_bill_xml and pop_history and of everything they reach:
the helpers they call, the constants and patterns they read, in any atlas module. The set is found by walking the
names each function's code uses, so a new helper is covered the moment a parse function calls it, with no list to
keep by hand. A change to stdlib or third-party code is not covered; neither is it today.
"""
from __future__ import annotations

import hashlib
import inspect
import re
import types

OWN_PACKAGES = ("atlas.", "sync_ftp")


def _own(module_name: str | None) -> bool:
    return bool(module_name) and (module_name.startswith(OWN_PACKAGES) or module_name == "atlas")


def _code_objects(code: types.CodeType):
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _code_objects(const)


class UnhashableConstant(TypeError):
    """A value the parse reads whose repr is not stable across runs (it would move the version every process)."""


def canonical(value) -> str:
    """A repr that is the same in every process: sets are sorted (string hashing is randomized per process)."""
    if value is None or isinstance(value, (bool, int, float, str, bytes)):
        return repr(value)
    if isinstance(value, re.Pattern):
        return f"re.compile({value.pattern!r}, {value.flags})"
    if isinstance(value, (set, frozenset)):
        return f"{type(value).__name__}({{{', '.join(sorted(canonical(v) for v in value))}}})"
    if isinstance(value, (list, tuple)):
        return f"{type(value).__name__}([{', '.join(canonical(v) for v in value)}])"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{canonical(k)}: {canonical(v)}" for k, v in value.items()) + "}"
    raise UnhashableConstant(f"{type(value).__qualname__}: {value!r:.80}")


def _resolve(namespace: dict, names: set[str], modules: list[types.ModuleType]):
    """(qualified name, object) for each name the code uses that is defined in one of our own modules."""
    for name in sorted(names):
        if name in namespace:
            yield name, namespace[name]
        for module in modules:  # attribute access on an imported module of ours: `_files._atomic_write`
            if name in vars(module):
                yield f"{module.__name__}.{name}", vars(module)[name]


def covered(roots) -> dict[str, str]:
    """{qualified name: source or canonical value} for the roots and everything of ours they reach."""
    seen: dict[str, str] = {}
    queue = list(roots)
    while queue:
        func = inspect.unwrap(queue.pop())
        if isinstance(func, type):
            key = f"{func.__module__}.{func.__qualname__}"
            if key in seen:
                continue
            seen[key] = inspect.getsource(func)
            queue.extend(v for v in vars(func).values() if isinstance(v, (types.FunctionType, staticmethod,
                                                                             classmethod, property)))
            continue
        if isinstance(func, (staticmethod, classmethod)):
            func = func.__func__
        if isinstance(func, property):
            queue.extend(f for f in (func.fget, func.fset, func.fdel) if f)
            continue
        key = f"{func.__module__}.{func.__qualname__}"
        if key in seen:
            continue
        seen[key] = inspect.getsource(func)
        names = {n for code in _code_objects(func.__code__) for n in code.co_names}
        namespace = func.__globals__
        modules = [m for m in namespace.values() if isinstance(m, types.ModuleType) and _own(m.__name__)]
        for name, value in _resolve(namespace, names, modules):
            if isinstance(value, types.ModuleType):
                continue
            if isinstance(value, (types.FunctionType, type)):
                if _own(value.__module__):
                    queue.append(value)
                continue
            if callable(value) and not isinstance(value, re.Pattern):
                wrapped = inspect.unwrap(value)
                if isinstance(wrapped, types.FunctionType) and _own(wrapped.__module__):
                    queue.append(wrapped)
                continue
            seen.setdefault(name if "." in name else f"{func.__module__}.{name}", canonical(value))
    return seen


def parser_version(roots) -> str:
    parts = covered(roots)
    digest = hashlib.sha256()
    for key in sorted(parts):
        digest.update(key.encode() + b"\0" + parts[key].encode() + b"\0")
    return digest.hexdigest()[:16]


def roots():
    """What a read runs on the raw XML: the parse, then the split of events/documents into history.json."""
    from atlas.sync.history import pop_history
    from atlas.sync.parse import parse_bill_xml
    return (parse_bill_xml, pop_history)
