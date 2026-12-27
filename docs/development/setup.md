# Development Setup

## Environment

```sh
uv sync
```

## Tests and linting

```sh
uv run pytest                 # test suite (runs headless)
uv run ruff check app tests   # lint
```

## Building distributions

```sh
uv build
```

Produces a wheel and a source distribution under `dist/`.
