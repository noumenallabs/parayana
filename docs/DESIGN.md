# Design principles

Points marked (assumed) were inferred from the code and need the owner to confirm them.

- A dark studio look. Use the `mandapa` colours in `frontend/tailwind.config.js`: near-black surfaces, gold for the main action, copper for warnings. (assumed)
- The screen follows the work: text in, verse queue, voices and mixer, export.
- Every long task shows its progress and can be paused.
- Verses show their own state, and one verse can be redone without touching the rest.
- Devanagari is large and never clipped.
- Controls that change sound show their value and unit.
