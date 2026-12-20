# Maintenance limits

- The API entry point, agent assessment, and thread review page still combine
  several responsibilities. Split them when a concrete behavior change needs
  it, keeping route, assessment, and UI contracts separately tested.
- The standalone evaluator and scorer under `claret-outreach/` are outside the
  configured Ruff and mypy paths. CI still executes `make eval` and the Python
  tests exercise both tools; that is not a lint or type-check guarantee.
- The locked FastAPI/Starlette test stack still emits a deprecation warning for
  using `httpx` with `TestClient`. Moving to a compatible test transport is a
  separate dependency upgrade; the warning is not suppressed.
- The standalone Reset test checks storage cleanup and the browser reload
  request. jsdom cannot perform the reload, so the test substitutes only the
  navigation boundary. Production still requests a full browser reload.
