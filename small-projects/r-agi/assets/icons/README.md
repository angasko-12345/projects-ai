# Icons

R-AGI's icon set is defined in code, not as raster assets, so every glyph can be
re-tinted for the active theme and stays sharp at any scale.

- Source of truth: `design/icons.py` (24×24 stroke SVG paths)
- Renderer: QtSvg, drawn at 2× and tagged with a device pixel ratio
- Usage: `design.theme_manager.get_theme_manager().icon("send", "accent", 18)`
- Application icon: generated at runtime by `design.icons.app_icon()`

The interface uses **no emoji as icons**. To add a glyph, append a path to the
`_PATHS` dictionary in `design/icons.py`; it becomes available everywhere by
name.
