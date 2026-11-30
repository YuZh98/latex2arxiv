# latex2arxiv

[![PyPI](https://img.shields.io/pypi/v/latex2arxiv.svg)](https://pypi.org/project/latex2arxiv/)
[![Downloads](https://static.pepy.tech/badge/latex2arxiv)](https://pepy.tech/project/latex2arxiv)
[![Tests](https://github.com/YuZh98/latex2arxiv/actions/workflows/test.yml/badge.svg)](https://github.com/YuZh98/latex2arxiv/actions/workflows/test.yml)
[![Coverage](https://img.shields.io/badge/coverage-%E2%89%A585%25-brightgreen)](https://github.com/YuZh98/latex2arxiv/actions/workflows/test.yml)
[![Homebrew](https://img.shields.io/badge/homebrew-tap-orange?logo=homebrew&logoColor=white)](https://github.com/YuZh98/homebrew-latex2arxiv)
[![VS Code](https://vsmarketplacebadges.dev/version-short/YuZh98.latex2arxiv.svg?label=VS%20Code&logo=visualstudiocode)](https://marketplace.visualstudio.com/items?itemName=YuZh98.latex2arxiv)
[![MCP](https://img.shields.io/badge/MCP-server-8A2BE2)](materials/mcp.md)
[![Chrome Web Store](https://img.shields.io/chrome-web-store/v/oeaoajmhcmlgdbeacnpkcofodekkpeab?label=Chrome&logo=googlechrome&logoColor=white)](https://chromewebstore.google.com/detail/latex2arxiv-for-overleaf/oeaoajmhcmlgdbeacnpkcofodekkpeab)

**Submit to arXiv without the headache. One command cleans your project, catches rejection-causing errors, and walks you through the upload.**

Tested in CI on Ubuntu and macOS across Python 3.10 to 3.13: 680+ tests, an enforced 85% coverage gate, and a live pdflatex+biber compile check.

**In a terminal:** `pip install latex2arxiv`, one command. **In Overleaf:** the [Chrome extension](https://chromewebstore.google.com/detail/latex2arxiv-for-overleaf/oeaoajmhcmlgdbeacnpkcofodekkpeab) adds a "Clean for arXiv" button inside the editor ([privacy](browser-extension/PRIVACY.md)).

A paper that compiles fine locally can still be rejected for reasons nobody warned you about: shell-escape packages, a missing `.bbl`, oversized figures. latex2arxiv catches those *before* you upload and writes a copy-paste-ready walkthrough of the submission form.

> Your original project is never modified — all output goes to a new `_arxiv.zip`.

## Quickstart

1. **In Overleaf:** **Menu → Download → Source** saves `my_project.zip`.
2. **Clean and verify:**
   ```bash
   pip install latex2arxiv
   latex2arxiv my_project.zip --compile --guide
   ```
3. **Upload:** a new `my_project_arxiv.zip` appears next to the input — upload it at [arxiv.org/submit](https://arxiv.org/submit). The `--guide` text file walks you through every field on the form.

New to the terminal? The [step-by-step Overleaf → arXiv guide](materials/overleaf.md) covers opening a terminal, `PATH` fixes, and git-synced projects.

**Also useful for:** gating a paper repo in CI (`latex2arxiv paper.zip --dry-run` exits non-zero on errors) and stripping revision markup like `\added{}` / `\textcolor{red}{}` ([custom rules →](#custom-removal-rules---config)).

### Try the demo first

```bash
latex2arxiv --demo --compile --guide
```

No file needed. The bundled demo project is itself the tutorial: it compiles to a short PDF that documents every feature by demonstrating it on its own source, and the run writes a sample upload guide alongside.

## Before / After

On a real statistics paper ([arXiv:2504.11630](https://arxiv.org/abs/2504.11630)): **934 → 40 files, 80.6 MB → 3.1 MB**.

<img src="materials/demo.gif" width="700" alt="latex2arxiv demo">

| Before (Overleaf export) | After (latex2arxiv output) |
|---|---|
| 📁 Images/ | 📁 Images/ |
| 📄 JASA_main.tex | 📄 JASA_main.tex |
| 📄 JASA_main_backup.tex | 📄 ref.bib |
| 📄 main_bak_svm.tex | 📄 Supplementary_Materials.tex |
| 📄 cover_letter.md | |
| 📄 response.tex | |
| 📄 ref.bib | |
| 📄 JASA_main.aux/.log/.bbl/.pdf | |
| 📁 jasa_comments/, jasa_revision/ | |
| ... (and ~930 more) | |
| **934 files, 80.6 MB** | **40 files, 3.1 MB** |

## What it does

|| Feature | What it does |
|---|---|---|
| 📦 | **One command, any input** | Accepts a `.zip`, directory, or git URL; outputs an arXiv-ready `.zip`; optionally compiles and opens the PDF for review |
| ✂️ | **Prunes your project to submission-ready** | Keeps files reachable from your main `.tex` plus arXiv's `anc/` and `00README`; removes build artifacts, editor files, cover letters, unused figures |
| 🧹 | **Cleans your `.tex`** | Strips comments, removes `\todo{}` / `\hl{}` / draft packages; [config rules](#custom-removal-rules---config) handle nested braces correctly (`\deleted{see \cite{x}}` works) |
| 🚨 | **Catches submission blockers before you upload** | `[error]` for shell-escape packages that will fail on arXiv (`pythontex`, `minted` without its `_minted` cache); `[warn]` for biblatex `.bbl` version mismatches, missing index files, oversized output, undefined citations, problematic filenames — [full list](#pre-flight-checks) |
| 🗺️ | **Guides you through upload** | `--guide` extracts title, authors, abstract, page/figure/table counts and writes a step-by-step arXiv upload walkthrough |

Also: `--flatten` (single-file output, [docs](materials/flatten.md)), `--collapse` (move files to the ZIP root, [docs](materials/collapse.md)), `--json` (CI integration, [schema](materials/json-schema.md)), `--resize` (image downscaling), `--dry-run` (preview without writing), BibTeX normalization.

Dependency tracking respects `\input`, `\include`, `\subfile`, `\includegraphics`, `\graphicspath`, `\bibliography`, and biblatex's `\addbibresource` (optional arguments included). Citation analysis understands natbib and the biblatex families (`\autocite`, `\parencite`, `\textcite`, multicite forms) and reads both BibTeX and biblatex `.bbl` formats. Commented-out commands are ignored.

## How it works

1. Extract the input (zip, directory, or a shallow git clone) into a temporary workspace.
2. Resolve the dependency graph from the main `.tex`; anything unreachable is dropped, except `anc/`, `00README*` and, when minted is loaded, a `_minted` cache.
3. Clean the kept sources: comments, draft markup, config rules, BibTeX normalization.
4. Run the pre-flight checks against arXiv's submission rules.
5. Repack as `_arxiv.zip`; optionally compile the result and write the upload guide.

## Upload guide (`--guide`)

Pass `--guide` and latex2arxiv writes a plain-text file alongside your output zip with everything you need for the arXiv upload form:

```text
── arXiv Upload Guide ──

📋 Your metadata (copy-paste ready):

  Title:
    Statistical Modeling of Combinatorial Response Data

  Authors:
    Yu Zheng, Malay Ghosh, Leo Duan

  Abstract:
    There is a rich literature for modeling binary and polychotomous responses...

  Comments:
    53 pages, 13 figures, 6 tables

📌 Step 1: Start a new submission or replace an existing one
📌 Step 2: Choose license
📌 Step 3: Select category
📌 Step 4: Upload files (arXiv may warn about .sty — ignore it)
📌 Step 5: Check processing
📌 Step 6: Fill in metadata (paste from above)
📌 Step 7: Preview and submit

📁 Files in your zip:
    JASA_main.tex ← main file
    ref.bib
    Supplementary_Materials.tex
    Images/
    ...
```

No more guessing what goes where.

## Same engine, five surfaces

The same Python pipeline runs in all five. Pick what fits.

### Terminal — `latex2arxiv`
Full flag surface, fastest path. `latex2arxiv paper.zip --compile --guide`. Installs via `pip` or `brew` ([details below](#installation)).

### Chrome extension — Overleaf
"Clean for arXiv" button inside the editor. The full Python pipeline runs in your browser through Pyodide (WebAssembly); project bytes never leave the machine. Get it on the [Chrome Web Store](https://chromewebstore.google.com/detail/latex2arxiv-for-overleaf/oeaoajmhcmlgdbeacnpkcofodekkpeab). Source: [`browser-extension/`](browser-extension/).

| Validate | Clean for arXiv | Collapse |
|---|---|---|
| ![Validate run listing arXiv diagnostics](browser-extension/screenshots/cws/setup1-1280.png) | ![Clean run with the upload guide ready](browser-extension/screenshots/cws/setup2-1280.png) | ![Panel collapsed to a pill on the editor edge](browser-extension/screenshots/cws/setup3-1280.png) |

### MCP — Claude, Cursor, Copilot, Windsurf, Zed
```bash
pip install "latex2arxiv[mcp]"
```
```json
{"mcpServers": {"latex2arxiv": {"command": "latex2arxiv-mcp"}}}
```
Per-editor paths: [materials/mcp.md](materials/mcp.md).

### GitHub Action — CI gate
```yaml
- uses: YuZh98/latex2arxiv@v1.3.2
  with:
    input: paper/
```
Fails the build on `[error]` issues. Also ships as a [`pre-commit` hook](materials/ci.md) (`latex2arxiv-dryrun`). [Action inputs and details](materials/ci.md).

### VS Code
[`ext install YuZh98.latex2arxiv`](https://marketplace.visualstudio.com/items?itemName=YuZh98.latex2arxiv). Status-bar action on the active `.tex` file.

## Installation

```bash
pip install latex2arxiv
```

> If you get an `externally-managed-environment` error from `pip`, use [`pipx`](https://pipx.pypa.io/):

```bash
brew install pipx
pipx install latex2arxiv
```

On macOS, install via Homebrew (no Python toolchain required):

```bash
brew tap YuZh98/latex2arxiv
brew install latex2arxiv
```

> First `brew install` builds Pillow from source. To avoid 5+ min silence, add `--verbose` to monitor installation progress.

Or from source:

```bash
git clone https://github.com/YuZh98/latex2arxiv
cd latex2arxiv
pip install .
```

`pdflatex` is required only for `--compile` (install via [TeX Live](https://tug.org/texlive/) or [MacTeX](https://tug.org/mactex/)).

## Usage

```bash
latex2arxiv input [output.zip] [options]
```

`input` can be a `.zip` file, a directory of LaTeX sources, or a git URL (https or ssh). Directories are zipped internally; git URLs are cloned with `--depth 1`. If no file or directory named `input` exists, `input.zip` is tried.

`output` defaults to `<input>_arxiv.zip`. `.zip` is appended if you leave it off, and an existing directory receives the default-named zip. An output path that points at the input file is refused.

| Flag | Description |
|---|---|
| `--main FILENAME` | Specify the main `.tex` file (e.g. `JASA_main.tex`). Auto-detected via `\documentclass` if omitted. |
| `--resize PX` | Resize images so longest side ≤ PX pixels (e.g. `--resize 1600`); `anc/` is left alone. Requires `Pillow`. |
| `--config FILE` | YAML config file for custom removal rules (see below). |
| `--compile` | Run `pdflatex` on the output and open the resulting PDF. |
| `--guide` | Write a detailed arXiv upload guide (metadata + step-by-step instructions) to a text file alongside the output. |
| `--dry-run` | Preview what would be removed/processed without writing any output. |
| `--flatten` | Inline every `\input` / `\include` / `\subfile` into the main `.tex` for single-file output. [Details](materials/flatten.md). |
| `--json` | Emit a machine-readable JSON summary on stdout; route progress to stderr. [Schema](materials/json-schema.md). |
| `--demo` | Run the built-in demo project (no input file needed). |
| `--clean-demo` | Remove demo output files (`demo_project_arxiv*`). |
| `--version` | Print version and exit. |

**Examples**

```bash
latex2arxiv paper.zip                                  # zip input
latex2arxiv paper/                                     # directory input
latex2arxiv https://github.com/user/paper.git          # git URL input
latex2arxiv paper.zip out.zip --main main.tex --compile
latex2arxiv paper.zip --resize 1600 --compile          # shrink images
latex2arxiv paper.zip --config arxiv_config.yaml       # custom rules
latex2arxiv paper.zip --compile --guide                # full pipeline + upload guide
latex2arxiv paper.zip --dry-run                        # preview without writing
latex2arxiv --demo --compile --guide                   # run the built-in demo
```

## Pre-flight checks

Before producing the output zip, latex2arxiv validates the project against [arXiv's LaTeX submission guide](https://info.arxiv.org/help/submit_tex.html). `[error]` lines block submission (the tool exits non-zero, useful for CI gating); `[warn]` lines are advisory and do not affect the exit code.

```text
$ latex2arxiv paper.zip --dry-run
  [warn] \today used in \date — arXiv may rebuild the PDF and the date will change
  [warn] .eps image found: photo.eps — pdflatex does not support .eps; convert to .pdf or .png, or use latex+dvips via 00README
  [error] \usepackage{minted} requires shell-escape — arXiv compiles without it; this submission will fail to build
  [error] \usepackage{psfig} — arXiv no longer supports the psfig package; convert figure inclusions to \includegraphics from graphicx
  [warn] \printindex used but no .ind file at root — arXiv does not run makeindex; build locally and re-run latex2arxiv (the .ind will be included automatically)

Summary: 0 removed, 2 kept | 2 errors, 3 warnings
```

Either `[error]` line would have caused arXiv to reject the submission after upload. The exit code is non-zero on errors, so a CI step like `latex2arxiv paper.zip --dry-run` fails the build before the bad submission ever leaves the repo.

See [materials/pre-flight.md](materials/pre-flight.md) for the full list of checks and silent fixes.

## Custom removal rules (`--config`)

For revision markup and other project-specific cleanup, create a YAML config file. A template is in [`arxiv_config.yaml`](arxiv_config.yaml).

> If your project root contains `arxiv_config.yaml`, it is applied automatically — no need to pass `--config`.

```yaml
# Remove command AND its argument (text is lost)
commands_to_delete:
  - \deleted
  - \revision

# Remove command but KEEP its argument text
commands_to_unwrap:
  - \color{red}       # \color{red}text → text
  - \textcolor{red}   # \textcolor{red}{text} → text
  - \added            # \added{new text} → new text

# Remove entire environments
environments_to_delete:
  - response

# Raw regex (last resort — prefer the verbs above when they fit).
replacements:
  - pattern: '\\textcolor\{[^}]*\}\{([^}]*)\}'
    replacement: '\1'
```

The brace-balanced matcher correctly handles nested commands like `\deleted{see \cite{x}}`. Unknown top-level keys warn — typos like `command_to_delete` (singular) no longer silently no-op.

## Image size reduction

latex2arxiv covers cleaning, pre-flight validation, and producing the upload-ready `.zip`. For aggressive image transcoding it pairs cleanly with [`arxiv_latex_cleaner`](https://github.com/google-research/arxiv-latex-cleaner), which adds PDF compression (Ghostscript) and PNG → JPG conversion — run it first, then latex2arxiv. Or stay in one tool with the built-in `latex2arxiv --resize PX`.

## Known limitations

**Dynamically constructed filenames** — `\includegraphics{\figpath/fig1}` cannot be resolved statically and the image will be deleted. Expand path macros before running.

**`\subfile` vs `\input` path resolution** — `\input`/`\include` paths resolve relative to the project root; `\subfile` paths resolve relative to the subfile's own directory. Unusual nested setups may cause images to be incorrectly pruned; use `--compile` to verify.

**`--compile` is a local sanity check** — a successful local compile doesn't guarantee arXiv will compile it. arXiv pins specific TeX Live versions. Always check the [arXiv submission preview](https://arxiv.org/submit) after uploading.

## FAQ

**1. arXiv rejected my submission even though latex2arxiv said it was clean.**
Pre-flight catches the documented submission-blocking patterns. arXiv pins specific TeX Live versions and occasionally surfaces new edge cases — always run the [arXiv submission preview](https://arxiv.org/submit) after upload. If you hit a reproducible miss, [file an issue](https://github.com/YuZh98/latex2arxiv/issues) with your project zip.

**2. What's the difference between `[error]` and `[warn]`?**
Errors block submission and exit the tool non-zero — use them to gate CI. Warnings are advisory: the build will likely succeed on arXiv but a human should look. Example: an `.eps` figure is a warn (pdflatex can't read it, but a `00README` can select latex+dvips); `\usepackage{pythontex}` is an error (shell-escape isn't allowed).

**3. My main `.tex` isn't being auto-detected correctly.**
Auto-detection ranks files containing `\documentclass` by `\input` reference count. For ambiguous projects (response letters next to the paper, multiple `\documentclass` files), pass `--main paper.tex` explicitly.

**4. Will this modify my original files?**
No. All output goes to a new `_arxiv.zip` (or whatever path you pass). The source project is read-only.

**5. My CI step keeps failing on what I thought were just warnings.**
Warnings don't fail CI. If your build is failing, it's an `[error]` — read the message. Use `--json` for a machine-readable summary.

**6. Why does `brew install` hang for 5+ minutes?**
Homebrew compiles Pillow's C extensions from source and suppresses progress output. Add `--verbose` to see what's happening.

---

⭐ **Found this useful?** [Star on GitHub](https://github.com/YuZh98/latex2arxiv) — it helps others find the tool.

🐛 **Issues or feature requests:** [github.com/YuZh98/latex2arxiv/issues](https://github.com/YuZh98/latex2arxiv/issues)

📦 **Install:** `pip install latex2arxiv` · `brew install latex2arxiv` (after `brew tap YuZh98/latex2arxiv`)

🎬 **Try the demo:** `latex2arxiv --demo --compile --guide`

Made by [Hugh Zheng](https://yuzh98.github.io) ([GitHub](https://github.com/YuZh98)) · MIT License
