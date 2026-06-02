# Contributing

Run `ruff check .`, `mypy backend worker ml`, and `pytest` before opening a pull request.
Schema changes must include an Alembic migration. Queue semantics are intentionally Redis Lua-based;
avoid replacing atomic claim behavior with client-side transactions.

