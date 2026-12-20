"""Discover locally defined contracted methods without evaluating descriptors."""

from __future__ import annotations

import dataclasses
import inspect
from operator import attrgetter
from types import ModuleType
from typing import Callable, TYPE_CHECKING, get_type_hints

if TYPE_CHECKING:
    from hypothesis.strategies import SearchStrategy

import icontract

from serenecode.adapters.hypothesis_strategies import _get_strategy_for_annotation, _parameter_strategies

_Method = tuple[str, Callable[..., object], str | None]


@icontract.require(lambda module: isinstance(module, ModuleType), "inspect a loaded module")
@icontract.ensure(lambda result: all("." in name for name, _, _ in result), "methods are qualified")
def contracted_methods(module: ModuleType) -> list[_Method]:
    """Find public methods defined directly on this module's public classes.

    Implements: REQ-078
    """
    targets: list[_Method] = []
    for name, cls in sorted(vars(module).items()):
        if (name.startswith("_") or not inspect.isclass(cls)
                or cls.__module__ != module.__name__ or cls.__name__ != name):
            continue
        for member, descriptor in sorted(vars(cls).items()):
            if member.startswith("_"):
                continue
            func = descriptor
            if isinstance(descriptor, (staticmethod, classmethod)):
                func = descriptor.__func__
            elif isinstance(descriptor, property):
                func = descriptor.fget
            if not inspect.isfunction(func) or func.__module__ != module.__name__:
                continue
            if not (getattr(func, "__postconditions__", None) or getattr(func, "__preconditions__", None)):
                continue
            targets.append((f"{name}.{member}", func, _exclusion(cls, descriptor, func)))
    return targets


@icontract.require(lambda cls: inspect.isclass(cls), "the receiver must have a defining class")
@icontract.ensure(lambda result: result is None or bool(result), "exclusions include a reason")
def _exclusion(cls: type, descriptor: object, func: Callable[..., object]) -> str | None:
    """Limit automatic receiver construction to immutable data records."""
    if isinstance(descriptor, staticmethod):
        return None
    if isinstance(descriptor, (classmethod, property)):
        return "class methods and properties require a descriptor-aware strategy"
    if getattr(cls, "_is_protocol", False) or inspect.isabstract(cls):
        return "abstract or protocol receiver"
    if not dataclasses.is_dataclass(cls) or not getattr(cls, "__dataclass_params__").frozen:
        return "automatic receiver generation requires a frozen dataclass"
    if next(iter(inspect.signature(func).parameters), None) != "self":
        return "unrecognized instance receiver"
    if inspect.unwrap(func).__globals__.get(cls.__name__) is not cls:
        return "cannot resolve the defining class"
    return None


@icontract.require(lambda func: callable(func), "a method is required")
@icontract.ensure(lambda result: isinstance(result, bool), "report whether a receiver is available")
def add_receiver(func: Callable[..., object], strategies: dict[str, SearchStrategy]) -> bool:
    """Draw one instance per call and include integer field values as possible boundaries."""
    from hypothesis import strategies as st

    original = inspect.unwrap(func)
    owner, _, member = original.__qualname__.partition(".")
    cls = original.__globals__.get(owner)
    if not inspect.isclass(cls) or isinstance(vars(cls).get(member), staticmethod):
        return True
    receiver = _get_strategy_for_annotation(cls)
    if receiver is None:
        return False
    shared = st.shared(receiver)
    strategies["self"] = shared
    try:
        fields = get_type_hints(cls)
        params = get_type_hints(func)
    except (NameError, TypeError):
        return True
    names = [f.name for f in dataclasses.fields(cls) if fields.get(f.name) is int and f.init]
    if names:
        overrides = _parameter_strategies(func)
        edges = [shared.map(attrgetter(name)) for name in names]
        for arg, strategy in list(strategies.items()):
            if params.get(arg) is int and arg not in overrides:
                strategies[arg] = st.one_of(strategy, *edges)
    return True
