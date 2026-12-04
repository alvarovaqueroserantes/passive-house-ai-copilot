"""Fixtures for the platform's own suite (``ai-svc/tests/``).

**The production-isolation fixture no longer lives here.** It moved up one level
to ``ai-svc/conftest.py`` on 2026-08-24, because a conftest under ``tests/`` is
loaded only for tests under ``tests/`` — and ``pytest.ini`` now collects
``phpp-graph/tests`` as well. Half of ``testpaths`` was outside the fixture's
reach, as is any ad-hoc ``pytest <path>`` aimed elsewhere in the tree. At the
rootdir it covers everything pytest collects here, which is a property rather
than a directory coincidence. Read the reasoning there; it is the same fixture.

**And nothing else lives here now.** What stayed was one autouse fixture that
reset the circuit-breaker singleton before every test, deleted on 2026-09-08 with
the module it reset (A3.6).

Measured before removing it: 0.35 ms per test, 1.8 s across the suite — small, and
not the reason. The reason is that `app/circuit_breaker.py` had exactly one importer,
`app/routing.py`, and `routing.py` had none at all. A fixture that resets state
nothing in production produces is a cost with no subject, and an autouse fixture is
the most expensive place to keep one: it runs for every test in the suite whether or
not the test has anything to do with it.

The file is kept rather than deleted so this note has somewhere to live, and so the
next person to reach for a suite-wide fixture finds the reasoning about autouse
first.
"""
