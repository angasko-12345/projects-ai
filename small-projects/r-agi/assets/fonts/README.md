# Fonts

R-AGI ships no font binaries. It uses the operating system's UI font stack for
smaller downloads and native text rendering.

Preferred faces, in order (see `design/tokens.py`):

1. Segoe UI Variable Text
2. Segoe UI
3. Inter
4. SF Pro Text
5. Helvetica Neue
6. Arial

Monospace content (formulas, code, paths) uses Cascadia Code, JetBrains Mono,
Consolas or a system monospace fallback.

If you want to bundle a font, place the `.ttf`/`.otf` files here and register
them with `QFontDatabase.addApplicationFont()` during startup. No other code
needs to change because typography sizes and weights come from the design
tokens.
