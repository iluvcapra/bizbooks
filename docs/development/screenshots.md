# Generating Screenshots

The UI screenshots under `docs/screenshots/` are generated from a temporary
demo document:

```sh
uv run python scripts/screenshots.py
```

The script runs headless on Qt's offscreen platform by default. Set
`QT_QPA_PLATFORM=cocoa` (or another platform) to capture with the native
window style. Use `--only NAME` to regenerate a subset, `--list` to list
the available shots, and `--keep-workdir` to keep the demo `.books` file.
