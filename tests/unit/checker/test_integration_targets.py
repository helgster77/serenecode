"""Declared calls are resolved against the imports visible at the call site."""

from types import SimpleNamespace

import pytest

from serenecode.checker.compositional_integration import _call_integration_is_satisfied


@pytest.mark.parametrize(("imports", "call", "expected"), [
    ("from rates import units", "units(x)", True),
    ("from rates import units as price", "price(x)", True),
    ("import rates as r", "r.units(x)", True),
    ("import legacy as rates", "rates.units(x)", False),
    ("from legacy import units", "units(x)", False),
    ("from legacy import other as units", "units(x)", False),
    ("from rates import units as x", "x(1)", False),
    ("from rates import units as u", "isinstance(x, (int, u))", True),
    ("import legacy", "legacy.units(x)", False),
    ("import rates", "rates.units(x)", True),
])
def test_qualified_target_requires_resolved_identity(imports: str, call: str, expected: bool) -> None:
    """Verifies: REQ-080"""
    source = f"{imports}\ndef quote(x):\n    return {call}"
    point = SimpleNamespace(source="checkout.quote", target="rates.units")
    assert _call_integration_is_satisfied(point, [("m", "quote", 2)], {"m": source}) is expected


@pytest.mark.parametrize(("body", "expected"), [
    ("from .rates import units as price\n    return price(x)", True),
    ("def unused():\n        return rates.units(x)\n    return x", False),
    ("price = legacy.units\n    return price(x)", False),
])
def test_local_bindings_and_nested_definitions(body: str, expected: bool) -> None:
    source = f"from .rates import units as price\ndef quote(x):\n    {body}"
    point = SimpleNamespace(source="checkout.quote", target="app.rates.units")
    assert _call_integration_is_satisfied(
        point, [("m", "quote", 2)], {"m": source}, {"m": "src/app/checkout.py"},
    ) is expected


def test_declared_source_and_body_are_required() -> None:
    point = SimpleNamespace(source="checkout.quote", target="units")
    refs = [("file", "quote", 1)]
    body = {"file": "def quote(x):\n    return units(x)"}
    assert not _call_integration_is_satisfied(point, refs, body, {"file": "different.py"})
    for source in ["def quote(x=units()):\n    return x", "def quote(x):\n    def inner(): return units(x)"]:
        assert not _call_integration_is_satisfied(point, refs, {"file": source}, {"file": "checkout.py"})


@pytest.mark.parametrize(("body", "expected"), [
    ("job = Worker()\n    return job.run(x)", True),
    ("job: Worker = Worker()\n    return job.run(x)", True),
    ("return Worker().run(x)", True),
    ("job = tasks.Engine()\n    return job.run(x)", True),
    ("job = legacy.Engine()\n    return job.run(x)", False),
    ("job = Worker()\n    job = legacy.Engine()\n    return job.run(x)", False),
    ("job = legacy.Engine()\n    value = job.run(x)\n    job = Worker()\n    return value", False),
    ("job = Worker()\n    value = job.run(x)\n    job = legacy.Engine()\n    return value", True),
    ("job = Worker()\n    job = x\n    return job.run(x)", False),
    ("job = Worker()\n    return job.stop(x)", False),
    ("job, other = Worker()\n    return job.run(x)", False),
    ("return legacy.Engine().run(x)", False),
    ("return x.run(x)", False),
])
def test_receiver_must_resolve_to_the_declared_import_at_the_call(body: str, expected: bool) -> None:
    """Verifies: REQ-080"""
    source = ("from library.jobs import Engine as Worker\nimport library.jobs as tasks\n"
              f"import legacy\ndef execute(x):\n    {body}")
    point = SimpleNamespace(source="cli.execute", target="library.jobs.Engine.run")
    assert _call_integration_is_satisfied(point, [("cli.py", "execute", 4)], {"cli.py": source}) is expected


def test_class_tag_uses_module_imports() -> None:
    """Verifies: REQ-080"""
    source = "from library.jobs import Engine as Worker\nclass Job:\n    engine = Worker()"
    point = SimpleNamespace(source="cli.Job", target="library.jobs.Engine")
    assert _call_integration_is_satisfied(point, [("cli.py", "Job", 2)], {"cli.py": source})
