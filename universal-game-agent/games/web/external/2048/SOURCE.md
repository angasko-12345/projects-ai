# 2048 mirror: source and licence

This directory is a vendored, text-only mirror of the classic web game
**2048** by Gabriele Cirulli, kept so the game can be played and tested
offline over a local HTTP server. Only the files needed to run the game
(`index.html`, `style/main.css`, and the `js/*.js` files referenced by
`index.html`) are vendored here. No binary assets are included.

## Source

- Repository: <https://github.com/gabrielecirulli/2048>
- Raw base URL: <https://raw.githubusercontent.com/gabrielecirulli/2048/master/>
- Fetch date: 2026-12-15

Files fetched from that base URL:

- `index.html`
- `style/main.css`
- `js/animframe_polyfill.js`
- `js/application.js`
- `js/bind_polyfill.js`
- `js/classlist_polyfill.js`
- `js/game_manager.js`
- `js/grid.js`
- `js/html_actuator.js`
- `js/keyboard_input_manager.js`
- `js/local_storage_manager.js`
- `js/tile.js`
- `LICENSE.txt` (fetched to reproduce the licence text below; not vendored
  as a separate file)

## Licence

The upstream project is MIT-licensed. The upstream `LICENSE.txt` text is:

> The MIT License (MIT)
>
> Copyright (c) 2014 Gabriele Cirulli
>
> Permission is hereby granted, free of charge, to any person obtaining a copy
> of this software and associated documentation files (the "Software"), to deal
> in the Software without restriction, including without limitation the rights
> to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
> copies of the Software, and to permit persons to whom the Software is
> furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in
> all copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
> IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
> FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
> LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
> OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
> THE SOFTWARE.

## Omitted binary assets

The following binary (or font) assets from the upstream tree were
intentionally not vendored, so that no file in this directory is binary and
nothing 404s when served offline:

- `favicon.ico`
- `meta/apple-touch-icon.png`
- `meta/apple-touch-startup-image-640x1096.png`
- `meta/apple-touch-startup-image-640x920.png`
- `style/fonts/ClearSans-Bold-webfont.eot`
- `style/fonts/ClearSans-Bold-webfont.svg`
- `style/fonts/ClearSans-Bold-webfont.woff`
- `style/fonts/ClearSans-Light-webfont.eot`
- `style/fonts/ClearSans-Light-webfont.svg`
- `style/fonts/ClearSans-Light-webfont.woff`
- `style/fonts/ClearSans-Regular-webfont.eot`
- `style/fonts/ClearSans-Regular-webfont.svg`
- `style/fonts/ClearSans-Regular-webfont.woff`

`style/fonts/clear-sans.css` (which declares the `@font-face` rules for the
font files above) was likewise not vendored; see the stripped reference to
it below.

Upstream non-runtime files were also not vendored (`.gitignore`,
`.jshintrc`, `CONTRIBUTING.md`, `README.md`, `Rakefile`,
`style/helpers.scss`, `style/main.scss`). The compiled `style/main.css` is
vendored instead of the SCSS sources.

## References stripped for offline use

### `index.html`

These `<link>` elements, each pointing at an omitted binary asset, were
removed from `<head>` in `index.html`. The upstream file contained no
`og:image` or other Open Graph meta tags, so there was no og-image
reference to strip.

```html
<link rel="shortcut icon" href="favicon.ico">
<link rel="apple-touch-icon" href="meta/apple-touch-icon.png">
<link rel="apple-touch-startup-image" href="meta/apple-touch-startup-image-640x1096.png" media="(device-width: 320px) and (device-height: 568px) and (-webkit-device-pixel-ratio: 2)">
<link rel="apple-touch-startup-image" href="meta/apple-touch-startup-image-640x920.png" media="(device-width: 320px) and (device-height: 480px) and (-webkit-device-pixel-ratio: 2)">
```

No other references in `index.html` were changed: the stylesheet link
(`style/main.css`) and the ten `<script src="js/...">` tags all point at
files vendored in this directory, and the game still responds to the arrow
keys.

### `style/main.css`

The opening line importing the bundled webfont stylesheet was removed:

```css
@import url(fonts/clear-sans.css);
```

and the body font stack was changed from the webfont-dependent stack

```css
font-family: "Clear Sans", "Helvetica Neue", Arial, sans-serif;
```

to a system font stack, so text still renders without the omitted font
files:

```css
font-family: system-ui, "Helvetica Neue", Arial, sans-serif;
```

No other `url(...)`, `@import`, or `@font-face` references remain in
`style/main.css`.
