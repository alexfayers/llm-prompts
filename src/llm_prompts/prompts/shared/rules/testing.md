---
roles: reasoner, worker, reviewer
description: Guidelines for writing and changing tests
paths: '**/test_*.py, **/conftest.py, **/*_test.*, **/*.test.*, **/*.spec.*, **/tests/**, **/test/**'
---

# Test authoring guidelines

- Unit tests SHOULD mock at system boundaries: the filesystem, subprocesses, git, the network, the clock, external services and third-party libraries.
- Integration tests MUST use the real dependencies.
- MAY use the real thing where a mock costs more than it buys. MAY also use it where the project's existing tests do not mock, to match them.
- MUST NOT mock our own modules.
- Tests cover our code only - MUST NOT test a built-in or external library.
- Test behaviour, not syntax; e.g. do not test that a config has specific defaults. A test MUST fail when the behaviour it covers is reverted.
  MUST NOT delete or weaken a test unless an equal one replaces it.
- MUST NOT duplicate behaviour in a test definition - always test the live code.
- MUST NOT couple a test to dynamic external state (live service status, registries, dates) - derive expectations from the same source of truth the code reads, and assert the invariant,
  not a snapshot.
- Keep the real-world case that motivated a change OUT of the test suite - reproduce it with a generic synthetic fixture the test builds itself (neutral names, a temp directory).
- MUST add one test per new user-facing goal or bug fix, through the public entry point. MUST NOT test internal helpers or layers the goal test already runs.
  MUST extend existing tests where possible, otherwise follow existing patterns.
- MUST NOT write one test per item. Cover a repeated case once, and parametrise only when cases differ.
- MUST NOT copy a production mapping or config table into a test. Assert one representative case.
- Tests SHOULD be as few and as small as the behaviour allows.
- Tests MUST cover the states the code meets in real use, not only a fresh setup.
