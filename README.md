# clip2md

Offline clipboard HTML-to-Markdown converter for macOS—with **intact LaTeX** (inline `$...$` and display `$$...$$`), code blocks, Mermaid diagrams, tables, and Google Docs formatting. Zero external Python dependencies.

## Why?

Online HTML-to-Markdown converters require opening a browser tab, send your copied text to a third-party server, and mangle KaTeX/MathJax math into duplicated layers:

- **Typical converter output:** `Watch out for whether Wnet,cycleWnet,cycle is *per cylinder*...`
- **`clip2md` output:** ``Watch out for whether $W_{\text{net,cycle}}$ is *per cylinder*...``

## Features

- **100% offline & zero dependencies:** Runs on macOS's built-in `/usr/bin/python3`.
- **Clean LaTeX extraction:** Deduplicates KaTeX (`.katex` / `.katex-display` via `<annotation encoding="application/x-tex">`), Gemini `data-math` / `data-latex` / `data-tex`, MathJax v2 (`<script type="math/tex">`), and MathJax v3 (`mjx-container`).
- **Code & Mermaid blocks:** Preserves fenced code blocks, language tags (including GitHub's `highlight-source-*` wrappers), Mermaid blocks (`language-mermaid` / `<div class="mermaid">`), and strips UI copy-button noise.
- **Rich text & Google Docs:** Converts bold, italic, and strikethrough inline CSS, headings, nested lists, blockquotes, pipe tables, and unwraps `https://www.google.com/url?q=...` redirect links.

## macOS Setup (Automator + Global Shortcuts)

### 1. Download the script
```bash
mkdir -p ~/.local/bin
curl -fsSL https://raw.githubusercontent.com/5i1vi3/clip2md/main/clip2md.py -o ~/.local/bin/clip2md.py
chmod +x ~/.local/bin/clip2md.py
```

### 2. Create two Automator Quick Actions
Open **Automator → New Document → Quick Action** and create each as its own file:

**Action 1 — `Paste as Markdown`**
- At the top: **Workflow receives `no input` in `any application`**
- Add **Run Shell Script** (Shell: `/bin/zsh`, Pass input: `to stdin`):
  ```bash
  /usr/bin/python3 "$HOME/.local/bin/clip2md.py" paste
  ```
- Save as **Paste as Markdown**.

**Action 2 — `Copy as Markdown`**
- Same settings (**no input** in **any application**)
- Add **Run Shell Script** (Shell: `/bin/zsh`, Pass input: `to stdin`):
  ```bash
  /usr/bin/python3 "$HOME/.local/bin/clip2md.py" copy
  ```
- Save as **Copy as Markdown**.

### 3. Assign keyboard shortcuts
1. Open **System Settings → Keyboard → Keyboard Shortcuts → Services → General**.
2. Assign:
   - **Paste as Markdown** → `Cmd + Shift + V`
   - **Copy as Markdown** → `Cmd + Shift + C`
3. When prompted on first use, grant **Accessibility** permission (**System Settings → Privacy & Security → Accessibility**) so `System Events` can trigger `Cmd+C` / `Cmd+V`.

> **Note:** On stock macOS, "Paste and Match Style" is `Cmd + Option + Shift + V`, so `Cmd + Shift + V` is usually free. A few specific apps (e.g., Chrome DevTools or VS Code) may still capture `Cmd + Shift + C` or `Cmd + Shift + V` locally—if so, remap that app's shortcut or pick another combo in System Settings.

## CLI Usage

```bash
python3 clip2md.py stdout             # print converted clipboard Markdown (default)
python3 clip2md.py paste              # convert clipboard HTML -> Markdown and Cmd+V paste
python3 clip2md.py copy               # Cmd+C selection and replace clipboard with Markdown
python3 clip2md.py convert-clipboard  # overwrite clipboard with Markdown
python3 clip2md.py stdin < page.html  # cross-platform: read HTML from stdin, print Markdown
```

## Platform Support

- **macOS:** Full clipboard + shortcut integration via `osascript`, `pbpaste`, `pbcopy`, and Automator Quick Actions.
- **Windows / Linux:** The HTML-to-Markdown engine (`stdin` mode and `html_to_markdown()`) is pure standard-library Python and works cross-platform, but automatic clipboard reading/writing and hotkeys currently use macOS APIs. Windows hotkey/clipboard integration (e.g., PowerShell or AutoHotkey) is not built in yet—contributions welcome!

## License

MIT — see [LICENSE](https://www.google.com/search?q=LICENSE).
