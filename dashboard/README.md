# Ouroboros Memory Dashboard

Read-only dashboard over the live Hermes memory DB.

## Live dashboard (read-only)

```bash
python dashboard/live_server.py
# ledger: http://127.0.0.1:8777/
# atlas:  http://127.0.0.1:8777/dir-1
# index:  http://127.0.0.1:8777/dir-2
```

The page polls `/api/memory` every 3 seconds. Every request opens the DB with
`mode=ro`; the server has no write path. `--port` and `--db` are available.

## Static snapshot

```bash
python dashboard/extract_memory.py
python dashboard/build.py
```

`extract_memory.py` opens `$HERMES_HOME/memories/ouroboros_mem.db` with
`mode=ro`; `build.py` injects the JSON into the direction templates.

## Design directions

- `design-demos/dir-1.html` — Memory Atlas (dark cartographic timeline)
- `design-demos/dir-2.html` — Memory Index (warm archival card catalog)
- `design-demos/dir-3.html` — Memory Ledger (blueprint ledger + inspector)

The currently selected direction will become `memory-dashboard.html` and be
the only one wired into the refresh workflow.
