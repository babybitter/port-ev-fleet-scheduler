"""The lookouts read the source of a package as Python sees it.

Two packages promise to be pure (the domain kernel and the simulation kernel),
and each is held to it by its own tests. What the tests look for in the source
is the same for both, so it is written once here.
"""

from __future__ import annotations

import ast


def imports_of(source: str) -> set[str]:
    """The top-level names a piece of code imports from outside its own package."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


def calls_out(source: str, reaching: frozenset[str]) -> set[str]:
    """The calls a piece of code makes to what reaches outside, by the name it is called by."""
    called: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            target = node.func
            if isinstance(target, ast.Name):
                called.add(target.id)
            elif isinstance(target, ast.Attribute):
                called.add(target.attr)
    return called & reaching


def imports_under(source: str, package: str) -> set[str]:
    """What a piece of code imports under ``package``, by module."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module == package or node.module.startswith(package + "."):
                found.add(node.module)
        elif isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names if alias.name.startswith(package))
    return found


def attribute_reads(source: str, name: str) -> set[str]:
    """The attributes a piece of code reads off whatever is called `name`."""
    return {
        node.attr
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == name
    }


def calls_of(source: str, name: str, attribute: str) -> list[ast.Call]:
    """The calls in a piece of code written as ``name.attribute(...)``."""
    return [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == attribute
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == name
    ]
