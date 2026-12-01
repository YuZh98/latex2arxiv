# `--collapse` — put project files at the ZIP root

Pass `--collapse` to move files from subfolders to the root of the converted
ZIP. The option is off by default.

```bash
latex2arxiv paper.zip --collapse
```

Files keep their original names when possible. If two files have the same
name, the nested file receives a unique name based on its parent folders.
References in UTF-8 text files are updated to the resulting root-level paths,
including LaTeX file references and graphics search paths.

Collapse is applied only while writing the converted ZIP. The input archive
and its extracted source files are not modified. To use the option with the
GitHub Action, set `collapse: 'true'`; it can also be combined with `flatten`.

The option changes the ZIP only; it does not inline LaTeX source files. Use
`--flatten` separately if you want all included TeX content merged into one
file.
