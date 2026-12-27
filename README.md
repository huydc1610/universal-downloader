# downloadeverythingformat

## Project Layout

- `src/downloadeverythingformat/`: Application package source (`src/` layout)
- `tests/`: Automated test suite
- `docs/AGENTS.md`: Project-specific agent instructions
- `agentlog/`: Major update logs

## Development Commands

Install dependencies and sync the virtual environment:

```bash
uv sync
```

Run the CLI entrypoint:

```bash
uv run downloadeverythingformat
```

Run tests:

```bash
uv run pytest
```

Run linter checks:

```bash
uv run ruff check .
```
