"""
Test suite for latex2arxiv.
Run with: python3.13 -m pytest tests/ -v
"""

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from pipeline.tex import (
    strip_comments,
    remove_draft_annotations,
    remove_comment_environments,
    remove_draft_packages,
)
from pipeline.deps import find_used_images, find_used_style_files, find_used_bib_files
from pipeline.config import apply_config, load_config, _parse_simple_yaml, HAS_YAML
from pipeline.bibtex import normalize_bibtex


# ── tex.py ────────────────────────────────────────────────────────────────────


class TestStripComments:
    def test_removes_line_comment(self):
        assert strip_comments("hello % world\nnext") == "hello \nnext"

    def test_preserves_escaped_percent(self):
        assert "100\\%" in strip_comments("100\\% done % comment")

    def test_preserves_verbatim(self):
        src = "\\begin{verbatim}\n% keep this\n\\end{verbatim}"
        assert "% keep this" in strip_comments(src)

    def test_preserves_verb_inline(self):
        src = r"Use \verb|%foo| for percent"
        result = strip_comments(src)
        assert r"\verb|%foo|" in result

    def test_preserves_verb_with_other_delimiter(self):
        src = r"Use \verb+\todo{x}+ here"
        result = strip_comments(src)
        assert r"\verb+\todo{x}+" in result

    def test_preserves_verb_star(self):
        src = r"Use \verb*|%foo| for percent"
        result = strip_comments(src)
        assert r"\verb*|%foo|" in result

    def test_preserves_lstinline(self):
        src = r"Use \lstinline|%foo| for code"
        result = strip_comments(src)
        assert r"\lstinline|%foo|" in result

    def test_preserves_mintinline(self):
        src = r"Use \mintinline{python}|%foo| for code"
        result = strip_comments(src)
        assert r"\mintinline{python}|%foo|" in result

    def test_preserves_lstinline_braces(self):
        src = r"Use \lstinline{%foo} for code"
        result = strip_comments(src)
        assert "%foo" in result

    def test_preserves_mintinline_braces(self):
        src = r"Use \mintinline{python}{%foo} for code"
        result = strip_comments(src)
        assert "%foo" in result

    def test_removes_full_comment_line(self):
        result = strip_comments("% entire line\ncode")
        assert "entire line" not in result
        assert "code" in result

    def test_no_spurious_paragraph_break(self):
        """A comment-only line should not become a blank line (paragraph break)."""
        result = strip_comments("First.\n% comment\nSecond.")
        assert "\n\n" not in result
        assert "First." in result and "Second." in result

    def test_multiple_comment_lines_no_break(self):
        result = strip_comments("a\n% c1\n% c2\nb")
        assert "\n\n" not in result

    def test_keeps_trailing_percent_that_suppresses_line_break(self):
        src = "\\newcommand{\\x}{%\n  a%\n}\n"
        assert strip_comments(src) == src

    def test_comment_after_text_keeps_bare_percent(self):
        assert strip_comments("\\newcommand{\\x}{% body follows\n  a\n}") == "\\newcommand{\\x}{%\n  a\n}"

    def test_comment_after_space_keeps_line_break(self):
        assert strip_comments("a % c\nb") == "a \nb"

    def test_comment_before_blank_line_keeps_paragraph_break(self):
        assert strip_comments("First. % note\n\nSecond.\n") == "First. \n\nSecond.\n"

    def test_trailing_percent_after_verb(self):
        assert strip_comments("\\verb|x|% c\ny") == "\\verb|x|%\ny"

    def test_trailing_percent_keeps_crlf(self):
        assert strip_comments("a% c\r\nb") == "a%\r\nb"

    def test_comment_on_last_line_without_newline(self):
        assert strip_comments("a% c") == "a%"


class TestRemoveDraftAnnotations:
    def test_removes_todo(self):
        assert remove_draft_annotations(r"\todo{fix this}") == ""

    def test_removes_todo_with_option(self):
        assert remove_draft_annotations(r"\todo[inline]{fix}") == ""

    def test_removes_hl(self):
        assert remove_draft_annotations(r"\hl{highlighted}") == ""

    def test_removes_note(self):
        assert remove_draft_annotations(r"\note{a note}") == ""

    def test_preserves_surrounding_text(self):
        result = remove_draft_annotations(r"before \todo{x} after")
        assert "before" in result and "after" in result

    def test_removes_todo_with_nested_braces(self):
        assert remove_draft_annotations(r"\todo{fix \textbf{this}}") == ""

    def test_removes_todo_with_cite(self):
        assert remove_draft_annotations(r"\todo{see \cite{smith2020}}") == ""

    def test_removes_hl_with_nested_braces(self):
        assert remove_draft_annotations(r"\hl{some \emph{important} text}") == ""

    def test_preserves_verb_containing_todo(self):
        src = r"Use \verb|\todo{x}| in code"
        result = remove_draft_annotations(src)
        assert r"\verb|\todo{x}|" in result

    def test_preserves_lstinline_braces_containing_todo(self):
        src = r"Use \lstinline{\todo{x}} in code"
        result = remove_draft_annotations(src)
        assert r"\todo{x}" in result

    def test_preserves_mintinline_braces_containing_hl(self):
        src = r"Use \mintinline{python}{\hl{x}} in code"
        result = remove_draft_annotations(src)
        assert r"\hl{x}" in result


class TestRemoveCommentEnvironments:
    def test_removes_comment_block(self):
        src = "before\n\\begin{comment}\nhidden\n\\end{comment}\nafter"
        result = remove_comment_environments(src)
        assert "hidden" not in result
        assert "before" in result and "after" in result

    def test_removes_iffalse_block(self):
        src = "before\n\\iffalse\nhidden\n\\fi\nafter"
        result = remove_comment_environments(src)
        assert "hidden" not in result
        assert "before" in result and "after" in result


class TestRemoveDraftPackages:
    def test_removes_todonotes(self):
        src = "\\usepackage{todonotes}\n\\usepackage{amsmath}"
        result = remove_draft_packages(src)
        assert "todonotes" not in result
        assert "amsmath" in result

    def test_removes_comment_package(self):
        src = "\\usepackage{comment}"
        assert "comment" not in remove_draft_packages(src)


# ── deps.py ───────────────────────────────────────────────────────────────────


class TestFindUsedImages:
    def _run(self, src, tmp_path):
        img = tmp_path / "fig.png"
        img.write_bytes(b"PNG")
        return find_used_images([src], [tmp_path], tmp_path)

    def test_finds_includegraphics(self, tmp_path):
        paths, refs = self._run(r"\includegraphics{fig}", tmp_path)
        assert any("fig" in str(p) for p in paths)

    def test_finds_overpic(self, tmp_path):
        paths, refs = self._run(r"\begin{overpic}{fig}\end{overpic}", tmp_path)
        assert any("fig" in str(p) for p in paths)

    def test_ignores_commented_out(self, tmp_path):
        paths, refs = self._run(r"% \includegraphics{fig}", tmp_path)
        assert len(paths) == 0

    def test_graphicspath(self, tmp_path):
        fig_dir = tmp_path / "figures"
        fig_dir.mkdir()
        (fig_dir / "fig.png").write_bytes(b"PNG")
        src = r"\graphicspath{{figures/}}" + "\n" + r"\includegraphics{fig}"
        paths, refs = find_used_images([src], [tmp_path], tmp_path)
        assert any("fig.png" in str(p) for p in paths)


class TestFindUsedStyleFiles:
    def test_finds_usepackage(self):
        used = find_used_style_files([r"\usepackage{imsart}"])
        assert "imsart.sty" in used

    def test_finds_documentclass(self):
        used = find_used_style_files([r"\documentclass{imsart}"])
        assert "imsart.cls" in used
        assert "imsart.sty" in used  # both extensions tried

    def test_ignores_commented(self):
        used = find_used_style_files([r"% \usepackage{imsart}"])
        assert "imsart.sty" not in used


class TestFindUsedBibFiles:
    def test_finds_bibliography(self):
        used = find_used_bib_files([r"\bibliography{refs}"])
        assert "refs.bib" in used

    def test_finds_addbibresource(self):
        used = find_used_bib_files([r"\addbibresource{refs.bib}"])
        assert "refs.bib" in used

    def test_addbibresource_strips_subdirectory(self):
        used = find_used_bib_files([r"\addbibresource{bib/refs.bib}"])
        assert used == {"refs.bib"}

    def test_bibliography_strips_subdirectory(self):
        used = find_used_bib_files([r"\bibliography{bib/refs}"])
        assert used == {"refs.bib"}

    def test_ignores_commented(self):
        used = find_used_bib_files([r"% \addbibresource{refs.bib}"])
        assert used == set()


# ── config.py ─────────────────────────────────────────────────────────────────


class TestLoadConfig:
    def _write(self, tmp_path, content: str):
        p = tmp_path / "config.yaml"
        p.write_text(content)
        return p

    def test_known_keys_no_warning(self, tmp_path, capsys):
        p = self._write(tmp_path, "commands_to_delete:\n  - revision\n")
        load_config(p)
        out = capsys.readouterr().err
        assert "unknown config key" not in out

    def test_unknown_key_warns(self, tmp_path, capsys):
        # Singular form is a common typo and should not silently no-op.
        p = self._write(tmp_path, "command_to_delete:\n  - revision\n")
        load_config(p)
        out = capsys.readouterr().err
        assert "unknown config key" in out
        assert "command_to_delete" in out

    def test_warning_lists_expected_keys(self, tmp_path, capsys):
        p = self._write(tmp_path, "typo_key:\n  - x\n")
        load_config(p)
        out = capsys.readouterr().err
        assert "commands_to_delete" in out
        assert "commands_to_unwrap" in out
        assert "environments_to_delete" in out
        assert "replacements" in out

    def test_empty_config_no_warning(self, tmp_path, capsys):
        p = self._write(tmp_path, "")
        load_config(p)
        assert "unknown config key" not in capsys.readouterr().err

    @pytest.mark.skipif(not HAS_YAML, reason="fallback parser silently drops non-dict roots")
    def test_top_level_list_warns_and_returns_empty(self, tmp_path, capsys):
        # User wrote a list at the root instead of a mapping. Only PyYAML's safe_load
        # actually returns a list here; the fallback parser ignores non-mapping syntax.
        p = self._write(tmp_path, "- foo\n- bar\n")
        result = load_config(p)
        assert result == {}
        assert "config root must be a mapping" in capsys.readouterr().err

    @pytest.mark.skipif(not HAS_YAML, reason="fallback parser silently drops non-dict roots")
    def test_top_level_string_warns_and_returns_empty(self, tmp_path, capsys):
        p = self._write(tmp_path, "just_a_string\n")
        result = load_config(p)
        assert result == {}
        assert "config root must be a mapping" in capsys.readouterr().err

    def test_fallback_parser_handles_bundled_template(self):
        # The bundled template ships with everything commented out, so both the
        # PyYAML and the fallback parser should produce {}. Guards against
        # template syntax that only PyYAML accepts.
        template = Path(__file__).parent.parent / "arxiv_config.yaml"
        result = _parse_simple_yaml(template.read_text(encoding="utf-8"))
        assert result == {}


class TestApplyConfig:
    def test_commands_to_delete(self):
        result = apply_config(r"\revision{old text}", {"commands_to_delete": ["revision"]})
        assert "old text" not in result

    def test_commands_to_delete_nested_braces(self):
        result = apply_config(
            r"before \deleted{see \cite{smith2020} too} after",
            {"commands_to_delete": ["deleted"]},
        )
        assert "before  after" in result
        assert "smith2020" not in result
        assert r"\deleted" not in result
        assert r"\cite" not in result

    def test_commands_to_delete_nested_textbf(self):
        result = apply_config(
            r"\deleted{remove \textbf{this} too}",
            {"commands_to_delete": ["deleted"]},
        )
        assert result.strip() == ""

    def test_commands_to_delete_with_optional_arg(self):
        result = apply_config(
            r"\revision[v2]{old} kept",
            {"commands_to_delete": ["revision"]},
        )
        assert "old" not in result
        assert "kept" in result

    def test_commands_to_delete_bare_switch(self):
        result = apply_config(r"a \deprecated b", {"commands_to_delete": ["deprecated"]})
        assert r"\deprecated" not in result
        assert "a " in result and " b" in result

    def test_commands_to_delete_multiple_occurrences(self):
        result = apply_config(
            r"\del{first} middle \del{second}",
            {"commands_to_delete": ["del"]},
        )
        assert "first" not in result
        assert "second" not in result
        assert "middle" in result

    def test_commands_to_delete_does_not_match_longer_command(self):
        result = apply_config(r"\notes{stay} \note{go}", {"commands_to_delete": ["note"]})
        assert r"\notes{stay}" in result
        assert "go" not in result

    def test_commands_to_unwrap_does_not_match_longer_command(self):
        result = apply_config(r"\hline stays \hl{keep}", {"commands_to_unwrap": ["hl"]})
        assert r"\hline stays" in result
        assert "keep" in result
        assert r"\hl{" not in result

    def test_commands_to_unwrap_brace_embedded_no_space(self):
        result = apply_config(r"{\color{red}important}", {"commands_to_unwrap": ["color{red}"]})
        assert "important" in result
        assert r"\color" not in result

    def test_commands_to_unwrap(self):
        result = apply_config(r"{\color{red} keep this}", {"commands_to_unwrap": ["color{red}"]})
        assert "keep this" in result
        assert r"\color{red}" not in result

    def test_commands_to_unwrap_with_braces(self):
        result = apply_config(r"\textcolor{red}{keep this}", {"commands_to_unwrap": ["textcolor{red}"]})
        assert "keep this" in result
        assert r"\textcolor" not in result

    def test_commands_to_unwrap_nested_braces(self):
        result = apply_config(
            r"\added{see \cite{smith2020}}",
            {"commands_to_unwrap": ["added"]},
        )
        assert r"see \cite{smith2020}" in result
        assert r"\added" not in result

    def test_commands_to_unwrap_with_emph_inside(self):
        result = apply_config(
            r"before \added{some \emph{important} text} after",
            {"commands_to_unwrap": ["added"]},
        )
        assert r"some \emph{important} text" in result
        assert r"\added" not in result

    def test_commands_to_unwrap_no_arg(self):
        result = apply_config(r"a \added b", {"commands_to_unwrap": ["added"]})
        assert r"\added" not in result
        assert "a " in result and " b" in result

    def test_environments_to_delete(self):
        src = "before\n\\begin{response}\nhidden\n\\end{response}\nafter"
        result = apply_config(src, {"environments_to_delete": ["response"]})
        assert "hidden" not in result
        assert "before" in result

    def test_replacements(self):
        result = apply_config(
            r"\added{new text}", {"replacements": [{"pattern": r"\\added\{([^}]*)\}", "replacement": r"\1"}]}
        )
        assert result == "new text"

    def test_replacements_bad_regex_does_not_crash(self, capsys):
        # Unbalanced bracket — should warn and skip, not raise.
        result = apply_config(r"\added{new text}", {"replacements": [{"pattern": r"[unclosed", "replacement": ""}]})
        assert result == r"\added{new text}"
        out = capsys.readouterr().err
        assert "invalid regex" in out
        assert "[unclosed" in out

    def test_replacements_bad_rule_does_not_block_subsequent(self, capsys):
        # First rule is malformed; second should still apply.
        result = apply_config(
            r"\added{new text}",
            {
                "replacements": [
                    {"pattern": r"[unclosed", "replacement": ""},
                    {"pattern": r"\\added\{([^}]*)\}", "replacement": r"\1"},
                ]
            },
        )
        assert result == "new text"
        out = capsys.readouterr().err
        assert "rule #0" in out

    def test_replacements_bad_rule_index_in_warning(self, capsys):
        # Second rule (index 1) is bad; warning should name index 1.
        apply_config(
            "text",
            {
                "replacements": [
                    {"pattern": r"x", "replacement": "y"},
                    {"pattern": r"(?P<", "replacement": ""},
                ]
            },
        )
        out = capsys.readouterr().err
        assert "rule #1" in out

    def test_none_value_for_known_keys_does_not_crash(self):
        # YAML "commands_to_delete:" with no value parses to None.
        result = apply_config(
            r"\added{x}",
            {
                "commands_to_delete": None,
                "commands_to_unwrap": None,
                "environments_to_delete": None,
                "replacements": None,
            },
        )
        assert result == r"\added{x}"

    def test_replacements_non_dict_rule_skipped(self, capsys):
        # YAML list with a string item where a mapping was expected.
        result = apply_config(
            "hello",
            {"replacements": ["just a string", {"pattern": "h", "replacement": "H"}]},
        )
        assert result == "Hello"
        out = capsys.readouterr().err
        assert "rule #0" in out
        assert "expected a mapping" in out
        assert "str" in out

    def test_replacements_none_rule_skipped(self, capsys):
        result = apply_config(
            "hello",
            {"replacements": [None, {"pattern": "h", "replacement": "H"}]},
        )
        assert result == "Hello"
        out = capsys.readouterr().err
        assert "rule #0" in out
        assert "NoneType" in out

    def test_replacements_missing_pattern_skipped(self, capsys):
        # Without the empty-pattern guard, re.sub('', 'X', 'hi') corrupts the source.
        result = apply_config(
            "hi",
            {"replacements": [{"replacement": "X"}]},
        )
        assert result == "hi"
        out = capsys.readouterr().err
        assert "rule #0" in out
        assert "missing or empty 'pattern'" in out

    def test_replacements_empty_pattern_skipped(self, capsys):
        result = apply_config(
            "hi",
            {"replacements": [{"pattern": "", "replacement": "X"}]},
        )
        assert result == "hi"
        assert "missing or empty 'pattern'" in capsys.readouterr().err

    # ── Definition-context skip ───────────────────────────────────────────────
    # When a command rule matches the command's name inside its own
    # definition (\newcommand{\foo}{...}, \def\foo, \let\foo\bar, etc.), we
    # leave the match alone so the definition isn't mangled. Body usages of
    # the same command should still be transformed normally.

    def test_unwrap_skips_newcommand_definition(self):
        src = (
            r"\newcommand{\added}[1]{\textcolor{blue}{#1}}"
            "\n"
            r"\added{body usage}"
        )
        result = apply_config(src, {"commands_to_unwrap": ["\\added"]})
        # Definition preserved verbatim
        assert r"\newcommand{\added}[1]{\textcolor{blue}{#1}}" in result
        # Body usage unwrapped
        assert "body usage" in result and r"\added{body usage}" not in result

    def test_unwrap_skips_renewcommand_definition(self):
        src = r"\renewcommand{\added}[1]{#1}" "\n" r"\added{x}"
        result = apply_config(src, {"commands_to_unwrap": ["\\added"]})
        assert r"\renewcommand{\added}[1]{#1}" in result
        assert "\nx" in result

    def test_unwrap_skips_providecommand_definition(self):
        src = r"\providecommand{\added}[1]{#1}" "\n" r"\added{x}"
        result = apply_config(src, {"commands_to_unwrap": ["\\added"]})
        assert r"\providecommand{\added}[1]{#1}" in result
        assert "\nx" in result

    def test_unwrap_skips_def_definition(self):
        src = r"\def\added#1{\textcolor{blue}{#1}}" "\n" r"\added{x}"
        result = apply_config(src, {"commands_to_unwrap": ["\\added"]})
        assert r"\def\added#1{\textcolor{blue}{#1}}" in result
        assert "\nx" in result

    def test_unwrap_skips_protected_def_definition(self):
        src = r"\protected\def\added#1{#1}" "\n" r"\added{x}"
        result = apply_config(src, {"commands_to_unwrap": ["\\added"]})
        assert r"\protected\def\added#1{#1}" in result
        assert "\nx" in result

    def test_unwrap_skips_let_definition(self):
        src = r"\let\added\foo" "\n" r"\added{x}"
        result = apply_config(src, {"commands_to_unwrap": ["\\added"]})
        assert r"\let\added\foo" in result
        assert "\nx" in result

    def test_unwrap_skips_declarerobustcommand(self):
        src = r"\DeclareRobustCommand\added[1]{#1}" "\n" r"\added{x}"
        result = apply_config(src, {"commands_to_unwrap": ["\\added"]})
        assert r"\DeclareRobustCommand\added[1]{#1}" in result
        assert "\nx" in result

    def test_delete_skips_newcommand_definition(self):
        # Same protection for commands_to_delete (uses remove_cmd internally).
        src = r"\newcommand{\deleted}[1]{}" "\n" r"\deleted{old text}"
        result = apply_config(src, {"commands_to_delete": ["\\deleted"]})
        assert r"\newcommand{\deleted}[1]{}" in result
        # Body usage was deleted (text gone)
        assert "old text" not in result

    def test_unwrap_handles_whitespace_in_def_form(self):
        # \def\added (no space) and \def \added (with space) both common.
        src = r"\def \added #1{#1}" "\n" r"\added{x}"
        result = apply_config(src, {"commands_to_unwrap": ["\\added"]})
        assert r"\def \added #1{#1}" in result
        assert "\nx" in result

    def test_unwrap_does_not_skip_when_prefix_too_far_back(self):
        # If the definition prefix is more than ~40 chars before the match,
        # it's likely unrelated context and we transform normally.
        src = "\\newcommand{\\foo}{x}" + " " * 60 + "\\added{y}"
        result = apply_config(src, {"commands_to_unwrap": ["\\added"]})
        assert "y" in result and r"\added{y}" not in result


# ── bibtex.py ─────────────────────────────────────────────────────────────────

try:
    import importlib.util

    HAS_BIBTEXPARSER = importlib.util.find_spec("bibtexparser") is not None
except Exception:
    HAS_BIBTEXPARSER = False


@pytest.mark.skipif(not HAS_BIBTEXPARSER, reason="bibtexparser not installed")
class TestNormalizeBibtex:
    BIB = """@article{smith2020,
  author = {Smith, John},
  title = {A Paper},
  journal = {Journal},
  year = {2020},
  abstract = {private},
  file = {smith.pdf},
}"""

    def test_removes_private_fields(self):
        result = normalize_bibtex(self.BIB)
        assert "abstract" not in result
        assert "file" not in result

    def test_preserves_required_fields(self):
        result = normalize_bibtex(self.BIB)
        assert "Smith, John" in result
        assert "A Paper" in result

    def test_no_key_entry_private_fields_stripped(self):
        src = "@misc{orphan,\n  note = {kept},\n  abstract = {should be stripped},\n}\n"
        out = normalize_bibtex(src)
        assert "orphan" in out
        assert "kept" in out
        assert "should be stripped" not in out


# ── Full pipeline integration test ────────────────────────────────────────────


class TestFullPipeline:
    def _make_zip(self, files: dict) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)
        return buf.getvalue()

    def _run(self, files: dict, **kwargs) -> list[str]:
        import tempfile
        from converter import convert

        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            f.write(self._make_zip(files))
            inp = Path(f.name)
        out = inp.with_stem("out")
        convert(inp, out, **kwargs)
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
        inp.unlink()
        out.unlink()
        return names

    def test_keeps_main_and_used_image(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\includegraphics{fig}\end{document}",
            "fig.png": b"PNG",
            "unused.png": b"PNG",
        }
        names = self._run(files)
        assert "main.tex" in names
        assert "fig.png" in names
        assert "unused.png" not in names

    def test_keeps_nested_input_referenced_from_subdirectory_file(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\input{sections/a}\end{document}",
            "sections/a.tex": r"A\input{sections/b}",
            "sections/b.tex": "B",
        }
        names = self._run(files)
        assert "sections/b.tex" in names

    def test_keeps_subfile_target_relative_to_including_file(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{subfiles}\begin{document}\input{parts/outer}\end{document}",
            "parts/outer.tex": r"\subfile{inner}",
            "parts/inner.tex": r"\documentclass[../main]{subfiles}\begin{document}inner\end{document}",
        }
        names = self._run(files)
        assert "parts/inner.tex" in names

    def test_keeps_non_tex_input_target(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\input{fig.pgf}\end{document}",
            "fig.pgf": r"\pgfimage{embedded}",
        }
        names = self._run(files)
        assert "fig.pgf" in names

    def test_removes_unused_tex(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hello\end{document}",
            "unused.tex": r"\section{unused}",
        }
        names = self._run(files)
        assert "main.tex" in names
        assert "unused.tex" not in names

    def test_removes_junk_files(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hello\end{document}",
            "main.aux": "aux",
            "main.log": "log",
            ".DS_Store": "junk",
        }
        names = self._run(files)
        assert "main.aux" not in names
        assert ".DS_Store" not in names

    def test_removes_hidden_files(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hello\end{document}",
            ".hidden": "secret",
        }
        names = self._run(files)
        assert ".hidden" not in names

    def test_subfile_included(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{subfiles}\begin{document}\subfile{sub}\end{document}",
            "sub.tex": r"\documentclass[main]{subfiles}\begin{document}sub content\end{document}",
        }
        names = self._run(files)
        assert "sub.tex" in names

    def test_commented_subfile_excluded(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}% \subfile{sub}\end{document}",
            "sub.tex": r"\documentclass[main]{subfiles}\begin{document}sub\end{document}",
        }
        names = self._run(files, main_hint="main.tex")
        assert "sub.tex" not in names

    def test_biblatex_addbibresource_in_subdirectory(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{biblatex}"
            r"\addbibresource{bib/refs.bib}"
            r"\begin{document}\cite{x}\printbibliography\end{document}",
            "bib/refs.bib": "@misc{x, title={t}}",
        }
        names = self._run(files)
        assert "main.tex" in names
        assert "bib/refs.bib" in names

    def test_00readme_preserved_at_root(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
            "00README": "arxiv processor hints",
            "00README.XXX": "aux file list",
        }
        names = self._run(files)
        assert "00README" in names
        assert "00README.XXX" in names

    def test_00readme_in_subdir_not_preserved(self):
        # 00README is only meaningful at root; subdirectory copies are not arXiv-recognized
        # and can be safely pruned along with other non-whitelisted files.
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
            "sub/00README": "not at root",
        }
        names = self._run(files)
        assert "sub/00README" not in names

    def test_pdfoutput_left_as_written(self):
        import tempfile
        from converter import convert

        files = {
            "main.tex": "\\pdfoutput=0\n\\documentclass{article}\n\\begin{document}hi\\end{document}",
        }
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            f.write(self._make_zip(files))
            inp = Path(f.name)
        out = inp.with_stem("pdfoutput_out")
        convert(inp, out)
        with zipfile.ZipFile(out) as zf:
            converted = zf.read("main.tex").decode("utf-8")
        inp.unlink()
        out.unlink()
        assert converted.count("\\pdfoutput") == 1
        assert "\\pdfoutput=0" in converted


class TestPreflightChecks:
    """Pre-flight compliance checks added in Direction 4."""

    def _make_zip(self, files: dict) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content if isinstance(content, str) else content)
        return buf.getvalue()

    def _run(self, files: dict, **kwargs):
        import tempfile
        from converter import convert

        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            f.write(self._make_zip(files))
            inp = Path(f.name)
        out = inp.with_stem("preflight_out")
        captured = io.StringIO()
        sys.stdout = captured
        try:
            issues = convert(inp, out, **kwargs)
        finally:
            sys.stdout = sys.__stdout__
        inp.unlink()
        if out.exists():
            out.unlink()
        return issues, captured.getvalue()

    def test_minted_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{minted}\begin{document}hi\end{document}",
        }
        issues, output = self._run(files)
        assert any("minted" in e for e in issues.errors)
        assert "[error]" in output

    def test_pythontex_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{pythontex}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("pythontex" in e for e in issues.errors)

    def test_psfig_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{psfig}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("psfig" in e for e in issues.errors)

    def test_commented_psfig_not_flagged(self):
        files = {
            "main.tex": "\\documentclass{article}\n% \\usepackage{psfig}\n\\begin{document}hi\\end{document}",
        }
        issues, _ = self._run(files)
        assert not any("psfig" in e for e in issues.errors)

    def test_psfig_with_options_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage[draft]{psfig}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("psfig" in e for e in issues.errors)

    def test_psfig_co_listed_with_other_packages_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{graphicx,psfig}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("psfig" in e for e in issues.errors)

    def test_fontspec_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{fontspec}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("fontspec" in e for e in issues.errors)

    def test_unicode_math_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{unicode-math}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("unicode-math" in e for e in issues.errors)

    def test_xr_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{xr}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("\\usepackage{xr}" in w for w in issues.warnings)

    def test_xr_hyper_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{xr-hyper}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        # Message must name xr-hyper specifically, not just "xr",
        # so the user doesn't dismiss it thinking it's about a different package.
        assert any("\\usepackage{xr-hyper}" in w for w in issues.warnings)

    def test_xrcolor_not_flagged(self):
        # \b xr \b should not match unrelated packages whose names start with "xr".
        files = {
            "main.tex": r"\documentclass{article}\usepackage{xcolor}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert not any("xr" in w and "arXiv" in w for w in issues.warnings)

    def test_printindex_without_ind_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{makeidx}\makeindex"
            r"\begin{document}hi\printindex\end{document}",
        }
        issues, _ = self._run(files)
        assert any("\\printindex" in w and ".ind" in w for w in issues.warnings)

    def test_printindex_with_ind_silent(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{makeidx}\makeindex"
            r"\begin{document}hi\printindex\end{document}",
            "main.ind": r"\begin{theindex}\end{theindex}",
        }
        issues, _ = self._run(files)
        assert not any("\\printindex" in w and ".ind" in w for w in issues.warnings)

    def test_printglossary_without_gls_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{glossaries}\makeglossaries"
            r"\begin{document}hi\printglossary\end{document}",
        }
        issues, _ = self._run(files)
        assert any("\\printglossary" in w and ".gls" in w for w in issues.warnings)

    def test_printglossaries_plural_form(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{glossaries}\makeglossaries"
            r"\begin{document}hi\printglossaries\end{document}",
        }
        issues, _ = self._run(files)
        assert any("\\printglossaries used" in w and ".gls" in w for w in issues.warnings)

    def test_printnomenclature_without_nls_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{nomencl}\makenomenclature"
            r"\begin{document}hi\printnomenclature\end{document}",
        }
        issues, _ = self._run(files)
        assert any("\\printnomenclature" in w and ".nls" in w for w in issues.warnings)

    def test_main_in_subdirectory_warns(self):
        # Two top-level entries in the zip prevent the unwrap, leaving main in 'paper/'.
        files = {
            "paper/main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
            "figures/.keep": "",
        }
        issues, _ = self._run(files)
        assert any("not at the submission root" in w for w in issues.warnings)

    def test_main_at_root_no_warn(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert not any("not at the submission root" in w for w in issues.warnings)

    def test_single_top_level_dir_unwraps_cleanly(self):
        # Single 'project/' directory at top should be unwrapped, leaving main at root.
        files = {
            "project/main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert not any("not at the submission root" in w for w in issues.warnings)

    def test_macosx_metadata_sibling_does_not_block_unwrap(self):
        # macOS-created zips contain a __MACOSX/ metadata sibling alongside
        # the project directory. The unwrap heuristic should ignore it so
        # main.tex still resolves to the submission root.
        files = {
            "project/main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
            "__MACOSX/project/._main.tex": "macos resource fork garbage",
        }
        issues, _ = self._run(files)
        assert not any("not at the submission root" in w for w in issues.warnings)

    def test_ds_store_sibling_does_not_block_unwrap(self):
        files = {
            "project/main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
            ".DS_Store": "finder metadata",
        }
        issues, _ = self._run(files)
        assert not any("not at the submission root" in w for w in issues.warnings)

    def test_non_utf8_tex_emits_warning(self):
        # Latin-1 encoded byte 0xE9 (é) is invalid UTF-8; the strict bytes
        # decoder raises UnicodeDecodeError and we surface a per-file warning
        # so users know which source needs re-saving.
        files = {
            "main.tex": "\\documentclass{article}\\begin{document}café\\end{document}".encode("latin-1"),
        }
        issues, _ = self._run(files)
        assert any("not valid UTF-8" in w for w in issues.warnings)
        assert any("main.tex" in w for w in issues.warnings)

    def test_utf8_tex_does_not_emit_encoding_warning(self):
        # Same accented content but encoded as UTF-8 — no warning should fire.
        files = {
            "main.tex": "\\documentclass{article}\\begin{document}café\\end{document}".encode("utf-8"),
        }
        issues, _ = self._run(files)
        assert not any("not valid UTF-8" in w for w in issues.warnings)

    def test_zip_slip_member_aborts_extraction(self, tmp_path):
        # Build a zip with a member whose path tries to escape via '..'.
        # The pre-extraction validation must abort before anything is written.
        from converter import convert, ConverterError

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("main.tex", r"\documentclass{article}\begin{document}hi\end{document}")
            zf.writestr("../escape.txt", "malicious content trying to land outside root")
        inp = tmp_path / "malicious.zip"
        inp.write_bytes(buf.getvalue())
        out = tmp_path / "out.zip"
        with pytest.raises(ConverterError) as excinfo:
            convert(inp, out)
        assert "escapes the extraction root" in str(excinfo.value)
        assert "'../escape.txt'" in str(excinfo.value)
        # Output zip must not have been created.
        assert not out.exists()

    def test_zip_slip_absolute_path_aborts_extraction(self, tmp_path):
        # Same protection should catch a member with an absolute path. Python's
        # zipfile would otherwise sanitize the leading slash and write under
        # root, but our pre-validation is stricter — defensive is good.
        from converter import convert, ConverterError

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("main.tex", r"\documentclass{article}\begin{document}hi\end{document}")
            zf.writestr("/etc/passwd", "malicious absolute-path member")
        inp = tmp_path / "malicious_abs.zip"
        inp.write_bytes(buf.getvalue())
        out = tmp_path / "out.zip"
        with pytest.raises(ConverterError) as excinfo:
            convert(inp, out)
        assert "escapes the extraction root" in str(excinfo.value)
        assert not out.exists()

    def test_zip_with_no_tex_exits_with_clear_message(self, tmp_path):
        # A zip containing files but no .tex should raise ConverterError with a
        # clear message, not a Python traceback. main() catches and exits 1.
        from converter import convert, ConverterError

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("README.md", "# This is not a TeX project")
            zf.writestr("image.png", b"PNG")
        inp = tmp_path / "no_tex.zip"
        inp.write_bytes(buf.getvalue())
        out = tmp_path / "out.zip"
        with pytest.raises(ConverterError) as excinfo:
            convert(inp, out)
        assert "no .tex file found" in str(excinfo.value)
        assert not out.exists()

    def test_commented_minted_not_flagged(self):
        files = {
            "main.tex": "\\documentclass{article}\n% \\usepackage{minted}\n\\begin{document}hi\\end{document}",
        }
        issues, _ = self._run(files)
        assert not any("minted" in e for e in issues.errors)

    def test_biblatex_with_bib_without_bbl_does_not_warn(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{biblatex}\addbibresource{refs.bib}"
            r"\begin{document}hi\end{document}",
            "refs.bib": "@misc{x, title={t}}",
        }
        issues, _ = self._run(files)
        assert not any("biblatex" in w and ".bbl" in w for w in issues.warnings)

    def test_biblatex_with_bbl_does_not_warn(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{biblatex}\addbibresource{refs.bib}"
            r"\begin{document}hi\end{document}",
            "refs.bib": "@misc{x, title={t}}",
            "main.bbl": r"\begin{thebibliography}{1}\end{thebibliography}",
        }
        issues, _ = self._run(files)
        assert not any("biblatex" in w and ".bbl" in w for w in issues.warnings)

    def test_filename_with_spaces_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\includegraphics{my fig}\end{document}",
            "my fig.png": b"PNG",
        }
        issues, _ = self._run(files)
        assert any("spaces" in w for w in issues.warnings)

    def test_filename_with_non_ascii_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\includegraphics{café}\end{document}",
            "café.png": b"PNG",
        }
        issues, _ = self._run(files)
        assert any("non-ASCII" in w for w in issues.warnings)

    def test_clean_project_has_no_errors(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hello\end{document}",
        }
        issues, _ = self._run(files)
        assert issues.errors == []

    # ── New error checks ──────────────────────────────────────────────────────

    def test_svg_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{svg}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("svg" in e for e in issues.errors)

    def test_svg_with_options_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage[inkscapelatex=false]{svg}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("svg" in e for e in issues.errors)

    def test_commented_svg_not_flagged(self):
        files = {
            "main.tex": "\\documentclass{article}\n% \\usepackage{svg}\n\\begin{document}hi\\end{document}",
        }
        issues, _ = self._run(files)
        assert not any("svg" in e for e in issues.errors)

    def test_svg_substring_in_other_package_not_flagged(self):
        # 'svg' as a substring of an unrelated package name must not trigger
        # the Inkscape-specific error.
        files = {
            "main.tex": r"\documentclass{article}\usepackage{notsvgpkg}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert not any("Inkscape" in e for e in issues.errors)

    def test_pst_pdf_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{pst-pdf}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("pst-pdf" in e for e in issues.errors)

    def test_auto_pst_pdf_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{auto-pst-pdf}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("auto-pst-pdf" in e for e in issues.errors)

    def test_auto_pst_pdf_does_not_double_flag(self):
        # 'pst-pdf' is a substring of 'auto-pst-pdf'. Longest-first alternation
        # in the regex must match auto-pst-pdf as a single error, not both.
        files = {
            "main.tex": r"\documentclass{article}\usepackage{auto-pst-pdf}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        pst_errors = [e for e in issues.errors if "pst-pdf" in e]
        assert len(pst_errors) == 1

    def test_tikz_externalize_without_figures_is_error(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{tikz}\usetikzlibrary{external}"
            r"\tikzexternalize\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("tikzexternalize" in e for e in issues.errors)

    def test_tikz_externalize_with_prebuilt_figures_no_error(self):
        # Pre-externalized PDF with the standard '*-figure*.pdf' name is shipped at root.
        # The image is referenced via \includegraphics so it survives whitelisting.
        files = {
            "main.tex": r"\documentclass{article}\usepackage{tikz}\usetikzlibrary{external}"
            r"\tikzexternalize\begin{document}\includegraphics{main-figure0}\end{document}",
            "main-figure0.pdf": b"%PDF-1.4 fake",
        }
        issues, _ = self._run(files)
        assert not any("tikzexternalize" in e for e in issues.errors)

    def test_tikz_without_externalize_no_error(self):
        # Plain tikz usage without externalization — no error.
        files = {
            "main.tex": r"\documentclass{article}\usepackage{tikz}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert not any("tikzexternalize" in e for e in issues.errors)

    # ── Absolute-path warnings ────────────────────────────────────────────────

    def test_absolute_path_in_input_warns(self):
        files = {
            "main.tex": "\\documentclass{article}\n\\input{/abs/extra}\n\\begin{document}hi\\end{document}",
        }
        issues, _ = self._run(files)
        assert any("absolute path" in w for w in issues.warnings)

    def test_absolute_path_in_includegraphics_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\includegraphics{/abs/fig}\end{document}",
        }
        issues, _ = self._run(files)
        assert any("absolute path" in w for w in issues.warnings)

    def test_absolute_path_with_options_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\includegraphics[width=5cm]{/abs/fig}\end{document}",
        }
        issues, _ = self._run(files)
        assert any("absolute path" in w for w in issues.warnings)

    def test_windows_drive_path_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\includegraphics{C:/figs/x}\end{document}",
        }
        issues, _ = self._run(files)
        assert any("absolute path" in w for w in issues.warnings)

    def test_relative_path_does_not_warn(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\includegraphics{figs/x}\end{document}",
            "figs/x.png": b"PNG",
        }
        issues, _ = self._run(files)
        assert not any("absolute path" in w for w in issues.warnings)

    def test_commented_absolute_path_not_flagged(self):
        files = {
            "main.tex": "\\documentclass{article}\n% \\input{/abs/extra}\n\\begin{document}hi\\end{document}",
        }
        issues, _ = self._run(files)
        assert not any("absolute path" in w for w in issues.warnings)

    # ── Directory-name checks ─────────────────────────────────────────────────

    def test_directory_with_spaces_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\includegraphics{my dir/fig}\end{document}",
            "my dir/fig.png": b"PNG",
        }
        issues, _ = self._run(files)
        assert any("directory" in w and "spaces" in w for w in issues.warnings)

    def test_directory_with_non_ascii_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\includegraphics{café/fig}\end{document}",
            "café/fig.png": b"PNG",
        }
        issues, _ = self._run(files)
        assert any("directory" in w and "non-ASCII" in w for w in issues.warnings)

    def test_clean_directory_names_no_warn(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\includegraphics{figures/fig}\end{document}",
            "figures/fig.png": b"PNG",
        }
        issues, _ = self._run(files)
        assert not any("directory name" in w for w in issues.warnings)

    def test_directory_warning_deduped(self):
        # Multiple files inside the same bad directory should only emit one
        # directory warning, not one per file.
        files = {
            "main.tex": r"\documentclass{article}\begin{document}"
            r"\includegraphics{my dir/a}\includegraphics{my dir/b}"
            r"\end{document}",
            "my dir/a.png": b"PNG",
            "my dir/b.png": b"PNG",
        }
        issues, _ = self._run(files)
        dir_space_warns = [w for w in issues.warnings if "directory" in w and "spaces" in w]
        assert len(dir_space_warns) == 1

    # ── Uncompressed total-size warning ───────────────────────────────────────

    def test_uncompressed_size_warns(self, monkeypatch):
        # SIZE_WARN_MB lives in pipeline.preflight (the only consumer); the
        # re-export at `converter.SIZE_WARN_MB` is a backward-compat shim and
        # is not the live attribute the threshold check reads.
        import pipeline.preflight

        monkeypatch.setattr(pipeline.preflight, "SIZE_WARN_MB", 0)
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert any("uncompressed project size" in w for w in issues.warnings)

    def test_uncompressed_size_silent_when_under_threshold(self):
        # The default 50 MB threshold is far above this tiny fixture.
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
        }
        issues, _ = self._run(files)
        assert not any("uncompressed project size" in w for w in issues.warnings)

    # ── Stricter non-UTF-8 detection ──────────────────────────────────────────

    def test_non_utf8_detected_via_strict_decode(self):
        # 0xFF is invalid UTF-8 anywhere; strict decode must catch it.
        files = {
            "main.tex": b"\\documentclass{article}\n\\begin{document}\xffhi\\end{document}",
        }
        issues, _ = self._run(files)
        assert any("not valid UTF-8" in w for w in issues.warnings)

    def test_utf8_with_bom_does_not_warn(self):
        # BOM-prefixed UTF-8 is technically valid UTF-8 (decodes to U+FEFF).
        files = {
            "main.tex": b"\xef\xbb\xbf\\documentclass{article}\n\\begin{document}hi\\end{document}",
        }
        issues, _ = self._run(files)
        assert not any("not valid UTF-8" in w for w in issues.warnings)

    def test_undefined_citation_warns(self):
        files = {
            "main.tex": r"\documentclass{article}\bibliography{refs}\begin{document}\cite{exists}\cite{missing}\end{document}",
            "refs.bib": "@misc{exists, title={Yes}}",
        }
        issues, _ = self._run(files)
        assert any("undefined citation" in w and "missing" in w for w in issues.warnings)

    def test_all_citations_defined_no_warn(self):
        files = {
            "main.tex": r"\documentclass{article}\bibliography{refs}\begin{document}\cite{x}\end{document}",
            "refs.bib": "@misc{x, title={X}}",
        }
        issues, _ = self._run(files)
        assert not any("undefined citation" in w for w in issues.warnings)

    def test_citation_defined_in_bbl_no_warn(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\cite{x}\end{document}",
            "main.bbl": r"\begin{thebibliography}{1}\bibitem{x} Author.\end{thebibliography}",
        }
        issues, _ = self._run(files)
        assert not any("undefined citation" in w for w in issues.warnings)

    def test_duplicate_bib_in_subdirectory_not_kept(self):
        """Only the root-level .bib should be kept when the same filename exists in a subdirectory."""
        files = {
            "main.tex": r"\documentclass{article}\bibliography{refs}\begin{document}\cite{x}\end{document}",
            "refs.bib": "@misc{x, title={Root}}",
            "subdir/refs.bib": "@misc{x, title={Subdir duplicate}}",
        }
        issues, output = self._run(files)
        assert "remove: subdir/refs.bib" in output
        # Root-level refs.bib should NOT be removed
        assert "remove: refs.bib" not in output


class TestDryRun:
    def _make_zip(self, files: dict) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content if isinstance(content, str) else content)
        return buf.getvalue()

    def _run_dry(self, files: dict) -> tuple[list[str], str]:
        """Run convert with dry_run=True; return (output_zip_names_or_empty, stdout)."""
        import tempfile
        from converter import convert

        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            f.write(self._make_zip(files))
            inp = Path(f.name)
        out = inp.with_stem("out_dry")
        captured = io.StringIO()
        sys.stdout = captured
        try:
            convert(inp, out, dry_run=True)
        finally:
            sys.stdout = sys.__stdout__
        inp.unlink()
        names = []
        if out.exists():
            with zipfile.ZipFile(out) as zf:
                names = zf.namelist()
            out.unlink()
        return names, captured.getvalue()

    def test_no_output_zip_created(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hello\end{document}",
            "unused.png": b"PNG",
        }
        names, _ = self._run_dry(files)
        assert names == []

    def test_reports_files_to_remove(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hello\end{document}",
            "unused.png": b"PNG",
        }
        _, output = self._run_dry(files)
        assert "remove" in output
        assert "unused.png" in output

    def test_reports_tex_to_process(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hello\end{document}",
        }
        _, output = self._run_dry(files)
        assert "would process (tex)" in output
        assert "main.tex" in output

    def test_dry_run_summary_line(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hello\end{document}",
        }
        _, output = self._run_dry(files)
        assert "[dry-run]" in output
        assert "No output written" in output


class TestSummary:
    def _make_zip(self, files: dict) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content if isinstance(content, str) else content)
        return buf.getvalue()

    def _run(self, files: dict, dry_run: bool = False) -> str:
        import tempfile
        from converter import convert

        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            f.write(self._make_zip(files))
            inp = Path(f.name)
        out = inp.with_stem("summary_out")
        captured = io.StringIO()
        sys.stdout = captured
        try:
            convert(inp, out, dry_run=dry_run)
        finally:
            sys.stdout = sys.__stdout__
        inp.unlink()
        if out.exists():
            out.unlink()
        return captured.getvalue()

    def test_summary_line_counts_match(self):
        # Kept: main.tex, fig.png. Removed: unused.tex, unused.png, .DS_Store, main.aux. = 4 removed, 2 kept.
        files = {
            "main.tex": r"\documentclass{article}\begin{document}\includegraphics{fig}\end{document}",
            "fig.png": b"PNG",
            "unused.tex": r"\section{x}",
            "unused.png": b"PNG",
            ".DS_Store": b"junk",
            "main.aux": "aux",
        }
        output = self._run(files)
        assert "Summary: 4 removed, 2 kept" in output
        assert "MB →" in output
        assert "0 errors" in output

    def test_summary_dry_run_skips_size(self):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
            "unused.tex": r"\section{x}",
        }
        output = self._run(files, dry_run=True)
        assert "Summary: 1 removed, 1 kept" in output
        # Dry-run has no output zip; size segment is omitted.
        assert "MB →" not in output

    def test_summary_pluralization(self):
        files = {
            "main.tex": r"\documentclass{article}\usepackage{minted}\begin{document}hi\end{document}",
        }
        output = self._run(files)
        # 1 minted error → "1 error" (singular). 0 warnings → "0 warnings" (plural).
        assert "1 error," in output
        assert "0 warnings" in output


class TestFormatPdflatexErrors:
    """The contract: each error becomes a 3-line block of '! line' + 'l.NN line'
    + '<suffix line>'. Tests assert exact output shape rather than substring
    containment, so the contract is locked in."""

    def test_single_error_yields_exact_three_line_block(self):
        from pipeline.build import _format_pdflatex_errors

        stdout = (
            "This is pdfTeX, Version 3.141592653 ...\n"
            "(./main.tex\n"
            "! Undefined control sequence.\n"
            "l.42 \\frobnicate\n"
            "                {arg}\n"
            "?\n"
        )
        expected = "! Undefined control sequence.\nl.42 \\frobnicate\n                {arg}"
        assert _format_pdflatex_errors(stdout) == expected

    def test_multiple_errors_separated_by_blank_line(self):
        from pipeline.build import _format_pdflatex_errors

        stdout = (
            "! Undefined control sequence.\n"
            "l.42 \\frobnicate\n"
            "                {arg}\n"
            "(some intermediate output)\n"
            "! Missing $ inserted.\n"
            "l.78 see Eq.\n"
            "              \\eqref{wrong}\n"
        )
        expected = (
            "! Undefined control sequence.\n"
            "l.42 \\frobnicate\n"
            "                {arg}"
            "\n\n"
            "! Missing $ inserted.\n"
            "l.78 see Eq.\n"
            "              \\eqref{wrong}"
        )
        assert _format_pdflatex_errors(stdout) == expected

    def test_error_without_line_marker_yields_just_bang_line(self):
        from pipeline.build import _format_pdflatex_errors

        stdout = "! Fatal error occurred, no output PDF file produced!\n"
        assert _format_pdflatex_errors(stdout) == "! Fatal error occurred, no output PDF file produced!"

    def test_no_errors_returns_empty_string(self):
        from pipeline.build import _format_pdflatex_errors

        assert _format_pdflatex_errors("") == ""
        assert _format_pdflatex_errors("This is pdfTeX...\nOutput written.\n") == ""

    def test_caps_at_max_errors(self):
        from pipeline.build import _format_pdflatex_errors

        stdout = "\n".join(f"! error number {i}" for i in range(10))
        result = _format_pdflatex_errors(stdout, max_errors=3)
        assert result.count("! error") == 3
        # And the output is exactly 3 blocks separated by blank lines:
        assert result == "! error number 0\n\n! error number 1\n\n! error number 2"

    def test_cascading_bang_before_line_marker_isolates_each(self):
        # The lookahead must stop at the next '!', not borrow the later l.NN.
        from pipeline.build import _format_pdflatex_errors

        stdout = "! First error.\n! Second error.\nl.42 something\n                ctx\n"
        expected = "! First error.\n\n! Second error.\nl.42 something\n                ctx"
        assert _format_pdflatex_errors(stdout) == expected

    def test_lookahead_window_bounded_at_six_lines(self):
        # If l.NN is >6 lines after '!', it's outside the window — yield only the '!' line.
        from pipeline.build import _format_pdflatex_errors

        stdout = (
            "! Boundary test.\n"
            "filler 1\n"
            "filler 2\n"
            "filler 3\n"
            "filler 4\n"
            "filler 5\n"
            "filler 6\n"
            "l.99 too far\n"
            "                ctx\n"
        )
        assert _format_pdflatex_errors(stdout) == "! Boundary test."


class TestCompileMissingTools:
    """When pdflatex / biber / bibtex aren't installed, --compile must surface
    a clear actionable message rather than a Python traceback. Verified by
    monkey-patching subprocess.run to raise FileNotFoundError."""

    def _build_zip(self, files: dict) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)
        return buf.getvalue()

    def test_pdflatex_not_found_prints_clear_message(self, monkeypatch, tmp_path, capsys):
        import subprocess

        def raise_fnfe(*args, **kwargs):
            raise FileNotFoundError(2, "No such file or directory: 'pdflatex'")

        monkeypatch.setattr(subprocess, "run", raise_fnfe)
        # Block the PDF auto-open in case execution somehow gets that far.
        monkeypatch.setattr("pipeline.build._open_file", lambda p: None)

        from converter import convert

        inp = tmp_path / "in.zip"
        inp.write_bytes(
            self._build_zip(
                {
                    "main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
                }
            )
        )
        out = tmp_path / "out.zip"
        # Should complete without raising.
        convert(inp, out, compile_pdf=True)

        captured = capsys.readouterr().out
        assert "pdflatex not found" in captured
        assert "TeX Live" in captured  # message points at the install path
        # Early-return ensures the same error isn't printed three times.
        assert captured.count("pdflatex not found") == 1


class TestOpenFile:
    """`_open_file` picks the right per-platform opener. The Windows branch is
    unreachable on CI, so it is exercised with a monkeypatched `sys.platform`
    and a stubbed `os.startfile` (absent outside Windows)."""

    def test_windows_uses_startfile(self, monkeypatch):
        import pipeline.build as build
        from pathlib import PureWindowsPath

        # PureWindowsPath, not Path: a host-native Path would render the argument
        # with the host's separator, so the assertion would only hold on POSIX.
        calls = []
        monkeypatch.setattr(build.sys, "platform", "win32")
        monkeypatch.setattr(build.os, "startfile", lambda p: calls.append(p), raising=False)
        build._open_file(PureWindowsPath("C:/tmp/out.pdf"))
        assert calls == ["C:\\tmp\\out.pdf"]

    def test_macos_uses_open(self, monkeypatch):
        import pipeline.build as build
        from pathlib import PurePosixPath

        calls = []
        monkeypatch.setattr(build.sys, "platform", "darwin")
        monkeypatch.setattr(build.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
        build._open_file(PurePosixPath("/tmp/out.pdf"))
        assert calls == [["open", "/tmp/out.pdf"]]

    def test_opener_failure_warns_instead_of_raising(self, monkeypatch, capsys):
        """No registered handler makes `os.startfile` raise; a viewer that cannot
        be launched must not fail an otherwise successful compile."""
        import pipeline.build as build
        from pathlib import PureWindowsPath

        def boom(_p):
            raise OSError("no application is associated with the file")

        monkeypatch.setattr(build.sys, "platform", "win32")
        monkeypatch.setattr(build.os, "startfile", boom, raising=False)
        build._open_file(PureWindowsPath("C:/tmp/out.pdf"))

        captured = capsys.readouterr().out
        assert "could not open" in captured
        assert "no application is associated" in captured


class TestDemoFlag:
    def test_demo_dry_run(self, tmp_path):
        """--demo --dry-run should print dry-run output and not create any output zip."""
        from converter import convert

        import pipeline as _pipeline_mod
        from importlib import resources

        ref = resources.files(_pipeline_mod).joinpath("demo_project.zip")
        demo_zip = Path(str(ref))
        assert demo_zip.exists(), "demo_project.zip not found in package"

        out = tmp_path / "demo_arxiv.zip"
        captured = io.StringIO()
        sys.stdout = captured
        try:
            convert(demo_zip, out, dry_run=True)
        finally:
            sys.stdout = sys.__stdout__

        assert not out.exists()
        output = captured.getvalue()
        assert "[dry-run]" in output
        assert "No output written" in output


# ── Input resolution (directory / git URL) ────────────────────────────────────


class TestInputResolution:
    """Tests for _is_git_url, _zip_directory, and _resolve_input."""

    def test_is_git_url_https(self):
        from pipeline.resolve import _is_git_url

        assert _is_git_url("https://github.com/user/repo.git")
        assert _is_git_url("https://github.com/user/repo")

    def test_is_git_url_ssh(self):
        from pipeline.resolve import _is_git_url

        assert _is_git_url("git@github.com:user/repo.git")

    def test_is_git_url_git_protocol(self):
        from pipeline.resolve import _is_git_url

        assert _is_git_url("git://github.com/user/repo.git")

    def test_is_git_url_plain_path(self):
        from pipeline.resolve import _is_git_url

        assert not _is_git_url("paper.zip")
        assert not _is_git_url("/home/user/paper/")
        assert not _is_git_url("./my-project.git")  # local bare repo, not a URL

    def test_output_name_from_https_url(self):
        """Verify repo name derivation for https URLs."""
        url = "https://github.com/user/my-paper.git"
        name_part = url.rstrip("/").rsplit("/", 1)[-1]
        if ":" in name_part:
            name_part = name_part.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
        repo_name = name_part.removesuffix(".git")
        assert repo_name == "my-paper"

    def test_output_name_from_ssh_url(self):
        """Verify repo name derivation for git@host:user/repo style URLs."""
        url = "git@github.com:user/my-paper.git"
        name_part = url.rstrip("/").rsplit("/", 1)[-1]
        if ":" in name_part:
            name_part = name_part.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
        repo_name = name_part.removesuffix(".git")
        assert repo_name == "my-paper"

    def test_zip_directory(self, tmp_path):
        from pipeline.resolve import _zip_directory

        # Create a small directory with a .tex file
        (tmp_path / "main.tex").write_text(r"\documentclass{article}\begin{document}hi\end{document}")
        (tmp_path / "fig.png").write_bytes(b"PNG")
        (tmp_path / ".git").mkdir()
        (tmp_path / ".git" / "config").write_text("gitconfig")

        cleanup = []
        zip_path = _zip_directory(tmp_path, cleanup)
        assert zip_path.exists()
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
        assert "main.tex" in names
        assert "fig.png" in names
        # .git should be excluded
        assert not any(".git" in n for n in names)
        # Cleanup
        for d in cleanup:
            import shutil

            shutil.rmtree(d, ignore_errors=True)

    def test_zip_directory_excludes_github_metadata(self, tmp_path):
        """`.github/` is repo metadata, never a paper input. Excluding it at
        zip time prevents `_check_archive_layout` from emitting a spurious
        `hidden file or directory` warn when the GitHub Action passes a
        checked-out repo root directly to the CLI."""
        from pipeline.resolve import _zip_directory

        (tmp_path / "main.tex").write_text(r"\documentclass{article}\begin{document}hi\end{document}")
        (tmp_path / ".github").mkdir()
        (tmp_path / ".github" / "workflows").mkdir()
        (tmp_path / ".github" / "workflows" / "ci.yml").write_text("name: ci\n")

        cleanup = []
        zip_path = _zip_directory(tmp_path, cleanup)
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
        assert "main.tex" in names
        assert not any(n.startswith(".github") for n in names), names
        for d in cleanup:
            import shutil

            shutil.rmtree(d, ignore_errors=True)

    def test_zip_directory_excludes_external_symlinks(self, tmp_path):
        from pipeline.resolve import _zip_directory

        (tmp_path / "main.tex").write_text(r"\documentclass{article}\begin{document}hi\end{document}")
        # External symlink — should be excluded
        (tmp_path / "external.txt").symlink_to("/etc/hosts")
        # In-project symlink — should be included
        (tmp_path / "fig.png").write_bytes(b"PNG")
        (tmp_path / "link_fig.png").symlink_to(tmp_path / "fig.png")

        cleanup = []
        zip_path = _zip_directory(tmp_path, cleanup)
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
        assert "main.tex" in names
        assert "link_fig.png" in names  # in-project symlink kept
        assert "external.txt" not in names  # external symlink excluded
        for d in cleanup:
            import shutil

            shutil.rmtree(d, ignore_errors=True)

    def test_zip_directory_excludes_junk(self, tmp_path):
        from pipeline.resolve import _zip_directory

        (tmp_path / "main.tex").write_text(r"\documentclass{article}\begin{document}hi\end{document}")
        (tmp_path / "__pycache__").mkdir()
        (tmp_path / "__pycache__" / "mod.cpython-313.pyc").write_bytes(b"\x00")
        (tmp_path / ".DS_Store").write_bytes(b"\x00")
        (tmp_path / "Thumbs.db").write_bytes(b"\x00")
        (tmp_path / "helper.pyc").write_bytes(b"\x00")

        cleanup = []
        zip_path = _zip_directory(tmp_path, cleanup)
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
        assert "main.tex" in names
        assert not any("__pycache__" in n for n in names)
        assert ".DS_Store" not in names
        assert "Thumbs.db" not in names
        assert "helper.pyc" not in names
        for d in cleanup:
            import shutil

            shutil.rmtree(d, ignore_errors=True)

    def test_resolve_input_directory(self, tmp_path):
        from pipeline.resolve import _resolve_input

        (tmp_path / "main.tex").write_text(r"\documentclass{article}\begin{document}hi\end{document}")
        cleanup = []
        result = _resolve_input(str(tmp_path), cleanup)
        assert result.exists()
        assert result.suffix == ".zip"
        for d in cleanup:
            import shutil

            shutil.rmtree(d, ignore_errors=True)

    def test_resolve_input_zip(self, tmp_path):
        from pipeline.resolve import _resolve_input

        zip_path = tmp_path / "paper.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("main.tex", r"\documentclass{article}\begin{document}hi\end{document}")
        cleanup = []
        result = _resolve_input(str(zip_path), cleanup)
        assert result == zip_path
        assert cleanup == []

    def test_directory_input_full_pipeline(self, tmp_path):
        """End-to-end: convert() works on a zip produced from a directory."""
        from converter import convert
        from pipeline.resolve import _zip_directory

        # Set up a directory
        src = tmp_path / "project"
        src.mkdir()
        (src / "main.tex").write_text(r"\documentclass{article}\begin{document}\includegraphics{fig}\end{document}")
        (src / "fig.png").write_bytes(b"PNG")
        (src / "unused.png").write_bytes(b"PNG")

        cleanup = []
        zip_path = _zip_directory(src, cleanup)
        out = tmp_path / "out.zip"
        convert(zip_path, out)
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
        assert "main.tex" in names
        assert "fig.png" in names
        assert "unused.png" not in names
        for d in cleanup:
            import shutil

            shutil.rmtree(d, ignore_errors=True)


# ── --version flag ────────────────────────────────────────────────────────────


class TestVersionFlag:
    """`--version` should print 'latex2arxiv <version>' to stdout and exit 0."""

    def test_version_prints_and_exits_zero(self):
        import subprocess

        result = subprocess.run(
            [sys.executable, str(Path(__file__).parent.parent / "converter.py"), "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"stderr was: {result.stderr}"
        assert re.match(r"^latex2arxiv \S+", result.stdout), f"unexpected stdout: {result.stdout!r}"

    def test_get_version_returns_string(self):
        from converter import _get_version

        v = _get_version()
        assert isinstance(v, str)
        assert v  # non-empty
        # Either a real version from installed metadata, or the fallback sentinel.
        assert v == "0.0.0+unknown" or re.match(r"^\d+\.\d+", v)


# ── --json flag ───────────────────────────────────────────────────────────────


_TOP_LEVEL_JSON_KEYS = {
    "version",
    "schema_version",
    "input",
    "output",
    "main_tex",
    "dry_run",
    "removed_files",
    "kept_files",
    "errors",
    "warnings",
    "counts",
    "sizes",
    "compile",
    "flatten",
    "collapse",
    "inlined_files",
    "metadata",
}


def _run_converter(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Invoke `python converter.py <args>` and capture stdout + stderr separately."""
    return subprocess.run(
        [sys.executable, str(Path(__file__).parent.parent / "converter.py"), *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        check=False,
    )


class TestJsonOutput:
    """`--json` emits a machine-readable JSON document on stdout and routes
    all text progress / diagnostic output to stderr. Exit code is preserved
    (0 on clean run, 1 on preflight error or fatal failure)."""

    def test_json_emits_valid_json_to_stdout(self, tmp_path):
        result = _run_converter("--demo", "--dry-run", "--json", cwd=tmp_path)
        assert result.returncode == 0, f"stderr was: {result.stderr}"
        payload = json.loads(result.stdout)
        assert isinstance(payload, dict)

    def test_json_schema_top_level_keys(self, tmp_path):
        result = _run_converter("--demo", "--dry-run", "--json", cwd=tmp_path)
        payload = json.loads(result.stdout)
        assert set(payload.keys()) == _TOP_LEVEL_JSON_KEYS, (
            f"unexpected keys; missing={_TOP_LEVEL_JSON_KEYS - set(payload.keys())}, "
            f"extra={set(payload.keys()) - _TOP_LEVEL_JSON_KEYS}"
        )

    def test_json_schema_version_is_1(self, tmp_path):
        result = _run_converter("--demo", "--dry-run", "--json", cwd=tmp_path)
        payload = json.loads(result.stdout)
        assert payload["schema_version"] == 1

    def test_json_dry_run_marks_output_null(self, tmp_path):
        result = _run_converter("--demo", "--dry-run", "--json", cwd=tmp_path)
        payload = json.loads(result.stdout)
        assert payload["dry_run"] is True
        assert payload["output"] is None
        assert payload["sizes"]["output_bytes"] is None

    def test_json_stdout_is_only_json(self, tmp_path):
        """Nothing on stdout except the JSON object — no progress chatter."""
        result = _run_converter("--demo", "--dry-run", "--json", cwd=tmp_path)
        # If stdout contains anything besides the JSON object, json.loads() either
        # rejects it or parses only a prefix. Use strict=False; assert stripped
        # stdout starts with '{' and ends with '}'.
        stripped = result.stdout.strip()
        assert stripped.startswith("{") and stripped.endswith("}"), f"stdout is not pure JSON: {stripped[:200]!r}"
        # And full parse must succeed.
        json.loads(stripped)

    def test_json_progress_goes_to_stderr(self, tmp_path):
        result = _run_converter("--demo", "--dry-run", "--json", cwd=tmp_path)
        # Text mode prints things like "main tex:", "would process", etc.
        # Under --json those must be on stderr instead.
        assert "main tex:" in result.stderr or "Running demo" in result.stderr, (
            f"expected progress on stderr; got: {result.stderr[:300]!r}"
        )

    def test_json_compile_field_null_without_compile_flag(self, tmp_path):
        result = _run_converter("--demo", "--dry-run", "--json", cwd=tmp_path)
        payload = json.loads(result.stdout)
        assert payload["compile"] is None

    def test_json_counts_match_lists(self, tmp_path):
        result = _run_converter("--demo", "--dry-run", "--json", cwd=tmp_path)
        payload = json.loads(result.stdout)
        c = payload["counts"]
        assert c["removed"] == len(payload["removed_files"])
        assert c["kept"] == len(payload["kept_files"])
        assert c["errors"] == len(payload["errors"])
        assert c["warnings"] == len(payload["warnings"])

    def test_json_envelope_on_fatal_error(self, tmp_path):
        """When the input path is bogus, --json must still emit a JSON envelope
        on stdout with the error captured under `errors` and exit non-zero."""
        bogus = tmp_path / "does-not-exist.zip"
        result = _run_converter(str(bogus), "--json", cwd=tmp_path)
        assert result.returncode != 0, "fatal error must exit non-zero"
        stripped = result.stdout.strip()
        assert stripped.startswith("{"), f"no JSON envelope on fatal error: {result.stdout!r}"
        payload = json.loads(stripped)
        assert payload["errors"], "errors list must be populated on fatal failure"
        # v1 contract: errors are flat strings (not structured objects).
        # Lock the type so a future change to list[dict] fails this test.
        assert all(isinstance(e, str) for e in payload["errors"])
        assert all(isinstance(w, str) for w in payload["warnings"])

    def test_json_envelope_populates_input_bytes_when_file_exists(self, tmp_path):
        """Fatal-error envelope should populate `input` and `sizes.input_bytes`
        from the on-disk size of the input file when it exists (e.g. zip-slip
        rejection happens after we can stat the input). Surfaces debugging
        signal on early-exit instead of all-null fields."""
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("main.tex", r"\documentclass{article}\begin{document}hi\end{document}")
            zf.writestr("../escape.txt", "malicious")
        inp = tmp_path / "malicious.zip"
        inp.write_bytes(buf.getvalue())
        result = _run_converter(str(inp), "--json", cwd=tmp_path)
        assert result.returncode == 1
        payload = json.loads(result.stdout)
        assert payload["input"] == str(inp)
        assert payload["sizes"]["input_bytes"] == inp.stat().st_size
        assert payload["errors"], "zip-slip rejection must populate errors"

    def test_json_includes_version_and_main_tex(self, tmp_path):
        result = _run_converter("--demo", "--dry-run", "--json", cwd=tmp_path)
        payload = json.loads(result.stdout)
        assert payload["version"]  # non-empty
        assert payload["main_tex"]  # demo project has a known main.tex
        assert payload["main_tex"].endswith(".tex")


# ── CLI input / output path handling ──────────────────────────────────────────


def _minimal_zip(path: Path, body: str = "x") -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("main.tex", rf"\documentclass{{article}}\begin{{document}}{body}\end{{document}}")
    return path


def _assert_clean_failure(result: subprocess.CompletedProcess, snippet: str) -> None:
    combined = result.stdout + result.stderr
    assert result.returncode == 1, combined
    assert snippet in combined, combined
    assert "Traceback" not in combined, combined


class TestCliPathHandling:
    def test_output_without_zip_suffix_gets_it_appended(self, tmp_path):
        _minimal_zip(tmp_path / "paper.zip")
        result = _run_converter("paper.zip", "out.v2", cwd=tmp_path)
        assert result.returncode == 0, result.stderr
        assert zipfile.is_zipfile(tmp_path / "out.v2.zip")
        assert not (tmp_path / "out.v2").exists()
        assert "out.v2.zip" in result.stdout

    def test_uppercase_zip_suffix_is_kept(self, tmp_path):
        _minimal_zip(tmp_path / "paper.zip")
        result = _run_converter("paper.zip", "OUT.ZIP", cwd=tmp_path)
        assert result.returncode == 0, result.stderr
        assert sorted(p.name for p in tmp_path.iterdir()) == ["OUT.ZIP", "paper.zip"]

    def test_json_reports_appended_output_path(self, tmp_path):
        _minimal_zip(tmp_path / "paper.zip")
        result = _run_converter("paper.zip", "out", "--json", cwd=tmp_path)
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["output"] == "out.zip"

    def test_dry_run_reports_appended_path_and_writes_nothing(self, tmp_path):
        _minimal_zip(tmp_path / "paper.zip")
        result = _run_converter("paper.zip", "out", "--dry-run", cwd=tmp_path)
        assert result.returncode == 0, result.stderr
        assert "Would have created: out.zip" in result.stdout
        assert [p.name for p in tmp_path.iterdir()] == ["paper.zip"]

    def test_output_directory_receives_default_named_zip(self, tmp_path):
        _minimal_zip(tmp_path / "paper.zip")
        (tmp_path / "out").mkdir()
        result = _run_converter("paper.zip", "out", cwd=tmp_path)
        assert result.returncode == 0, result.stdout + result.stderr
        assert zipfile.is_zipfile(tmp_path / "out" / "paper_arxiv.zip")
        assert not (tmp_path / "out.zip").exists()

    def test_output_directory_with_directory_input(self, tmp_path):
        (tmp_path / "paper").mkdir()
        (tmp_path / "paper" / "main.tex").write_text(r"\documentclass{article}\begin{document}x\end{document}")
        (tmp_path / "out").mkdir()
        result = _run_converter("paper", "out/", cwd=tmp_path)
        assert result.returncode == 0, result.stdout + result.stderr
        assert zipfile.is_zipfile(tmp_path / "out" / "paper_arxiv.zip")

    def test_missing_output_parent_is_a_clean_error(self, tmp_path):
        _minimal_zip(tmp_path / "paper.zip")
        result = _run_converter("paper.zip", "nodir/out.zip", cwd=tmp_path)
        _assert_clean_failure(result, "output directory nodir does not exist")

    def test_missing_output_directory_with_trailing_slash_is_an_error(self, tmp_path):
        _minimal_zip(tmp_path / "paper.zip")
        result = _run_converter("paper.zip", "nodir/", cwd=tmp_path)
        _assert_clean_failure(result, "output directory nodir does not exist")
        assert not (tmp_path / "nodir.zip").exists()

    def test_missing_output_parent_fails_under_dry_run(self, tmp_path):
        _minimal_zip(tmp_path / "paper.zip")
        result = _run_converter("paper.zip", "nodir/out.zip", "--dry-run", cwd=tmp_path)
        _assert_clean_failure(result, "does not exist")

    def test_output_same_as_input_is_refused(self, tmp_path):
        src = _minimal_zip(tmp_path / "paper.zip")
        before = src.read_bytes()
        result = _run_converter("paper.zip", "paper.zip", cwd=tmp_path)
        _assert_clean_failure(result, "would overwrite the input")
        assert src.read_bytes() == before

    def test_output_same_as_input_by_another_spelling_is_refused(self, tmp_path):
        src = _minimal_zip(tmp_path / "paper.zip")
        before = src.read_bytes()
        (tmp_path / "sub").mkdir()
        result = _run_converter("paper.zip", str(tmp_path / "sub" / ".." / "paper"), cwd=tmp_path)
        _assert_clean_failure(result, "would overwrite the input")
        assert src.read_bytes() == before

    @pytest.mark.skipif(sys.platform == "win32", reason="symlink creation needs privileges on Windows")
    def test_output_symlinked_to_input_is_refused(self, tmp_path):
        src = _minimal_zip(tmp_path / "paper.zip")
        before = src.read_bytes()
        (tmp_path / "alias.zip").symlink_to(src)
        result = _run_converter("paper.zip", "alias.zip", cwd=tmp_path)
        _assert_clean_failure(result, "would overwrite the input")
        assert src.read_bytes() == before

    def test_extensionless_zip_input_gets_zip_suffixed_default_output(self, tmp_path):
        _minimal_zip(tmp_path / "paper.v2")
        result = _run_converter("paper.v2", cwd=tmp_path)
        assert result.returncode == 0, result.stdout + result.stderr
        assert zipfile.is_zipfile(tmp_path / "paper.v2_arxiv.zip")
        assert sorted(p.name for p in tmp_path.iterdir()) == ["paper.v2", "paper.v2_arxiv.zip"]

    def test_missing_input_falls_back_to_zip_suffix(self, tmp_path):
        _minimal_zip(tmp_path / "paper.zip")
        result = _run_converter("paper", cwd=tmp_path)
        assert result.returncode == 0, result.stdout + result.stderr
        assert zipfile.is_zipfile(tmp_path / "paper_arxiv.zip")
        assert "using paper.zip" in result.stdout

    def test_directory_wins_over_zip_fallback(self, tmp_path):
        _minimal_zip(tmp_path / "paper.zip", body="FROMZIP")
        (tmp_path / "paper").mkdir()
        (tmp_path / "paper" / "main.tex").write_text(r"\documentclass{article}\begin{document}FROMDIR\end{document}")
        result = _run_converter("paper", cwd=tmp_path)
        assert result.returncode == 0, result.stdout + result.stderr
        with zipfile.ZipFile(tmp_path / "paper_arxiv.zip") as zf:
            assert "FROMDIR" in zf.read("main.tex").decode()

    def test_missing_input_without_fallback_reports_not_found(self, tmp_path):
        result = _run_converter("paper", cwd=tmp_path)
        _assert_clean_failure(result, "paper not found")

    def test_non_zip_file_input_is_a_clean_error(self, tmp_path):
        (tmp_path / "notes.txt").write_text("hi")
        result = _run_converter("notes.txt", cwd=tmp_path)
        _assert_clean_failure(result, "notes.txt is not a zip archive")

    def test_dot_directory_input_names_output_after_directory(self, tmp_path):
        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "main.tex").write_text(r"\documentclass{article}\begin{document}x\end{document}")
        result = _run_converter(".", cwd=proj)
        assert result.returncode == 0, result.stdout + result.stderr
        assert zipfile.is_zipfile(proj / "proj_arxiv.zip")
        assert not (proj / "_arxiv.zip").exists()


# ── --flatten flag ────────────────────────────────────────────────────────────


def _zip_project(src: Path, dst: Path) -> Path:
    """Helper: zip a project directory into dst/<name>.zip, return the zip path."""
    zip_path = dst / (src.name + ".zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(src.rglob("*")):
            if p.is_file():
                zf.write(p, p.relative_to(src))
    return zip_path


class TestFlatten:
    """`--flatten` inlines every \\input / \\include / \\subfile reference into
    the main .tex; fragment files are dropped from the output zip; the result
    is a single-file project (plus images/bib/.bbl as needed)."""

    def _make_project(self, tmp_path: Path, files: dict[str, str]) -> Path:
        """Create a project directory under tmp_path/proj with the given files
        (path -> content). Return the directory."""
        proj = tmp_path / "proj"
        proj.mkdir()
        for rel, content in files.items():
            p = proj / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        return proj

    def _flatten_zip(self, tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
        """Build a project, run --flatten, return (output_zip_path, flattened_main_source)."""
        from converter import convert

        proj = self._make_project(tmp_path, files)
        zip_in = _zip_project(proj, tmp_path)
        out = tmp_path / "out.zip"
        convert(zip_in, out, flatten=True)
        # Read the main.tex out of the output zip.
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
            main_name = next(n for n in names if n.endswith("main.tex"))
            content = zf.read(main_name).decode("utf-8")
        return out, content

    def test_flatten_inlines_simple_input(self, tmp_path):
        out, flat = self._flatten_zip(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
Before.
\input{chap1}
After.
\end{document}""",
                "chap1.tex": "Chapter one content.",
            },
        )
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
        assert "chap1.tex" not in names, "chap1.tex must be removed after flatten"
        assert "Chapter one content." in flat
        assert r"\input{chap1}" not in flat

    def test_flatten_preserves_clearpage_for_include(self, tmp_path):
        _, flat = self._flatten_zip(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
\include{chap1}
\end{document}""",
                "chap1.tex": "INCLUDED BODY",
            },
        )
        # \include semantics: \clearpage before, content, \clearpage after.
        assert "INCLUDED BODY" in flat
        # Look for \clearpage adjacent to the inlined body.
        idx = flat.index("INCLUDED BODY")
        before = flat[:idx]
        after = flat[idx + len("INCLUDED BODY") :]
        assert r"\clearpage" in before[-200:], "expected \\clearpage before inlined \\include body"
        assert r"\clearpage" in after[:200], "expected \\clearpage after inlined \\include body"

    def test_flatten_strips_subfile_preamble(self, tmp_path):
        out, flat = self._flatten_zip(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\usepackage{subfiles}
\begin{document}
\subfile{sub}
\end{document}""",
                "sub.tex": r"""\documentclass[main]{subfiles}
\begin{document}
SUBFILE BODY ONLY.
\end{document}""",
            },
        )
        with zipfile.ZipFile(out) as zf:
            assert "sub.tex" not in zf.namelist()
        assert "SUBFILE BODY ONLY." in flat
        # Preamble pieces must NOT survive in the flattened main.
        assert r"\documentclass[main]{subfiles}" not in flat
        # Only one \begin{document} remains.
        assert flat.count(r"\begin{document}") == 1
        assert flat.count(r"\end{document}") == 1

    def test_flatten_handles_nested_includes(self, tmp_path):
        out, flat = self._flatten_zip(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
\input{a}
\end{document}""",
                "a.tex": r"Layer A start. \input{b} Layer A end.",
                "b.tex": r"Layer B start. \input{c} Layer B end.",
                "c.tex": "Layer C body.",
            },
        )
        with zipfile.ZipFile(out) as zf:
            names = set(zf.namelist())
        for fragment in ("a.tex", "b.tex", "c.tex"):
            assert fragment not in names, f"{fragment} must be inlined and dropped"
        assert "Layer A start." in flat
        assert "Layer B start." in flat
        assert "Layer C body." in flat
        assert "Layer A end." in flat

    def test_flatten_breaks_cycles(self, tmp_path):
        """A → B → A must not infinite-loop; flatten emits a warning and stops."""
        from converter import convert

        proj = self._make_project(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
\input{a}
\end{document}""",
                "a.tex": r"A body. \input{b}",
                "b.tex": r"B body. \input{a}",
            },
        )
        zip_in = _zip_project(proj, tmp_path)
        out = tmp_path / "out.zip"
        # Must complete without hanging or stack overflow.
        issues = convert(zip_in, out, flatten=True)
        assert issues is not None  # finished

    def test_flatten_warns_on_missing_file(self, tmp_path):
        from converter import convert

        proj = self._make_project(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
\input{nonexistent}
\end{document}""",
            },
        )
        zip_in = _zip_project(proj, tmp_path)
        out = tmp_path / "out.zip"
        issues = convert(zip_in, out, flatten=True)
        # The referenced file is missing; flatten should warn (not crash).
        assert any("nonexistent" in w for w in issues.warnings), (
            f"expected a missing-file warning; got warnings={issues.warnings!r}"
        )

    def test_flatten_skips_bib_in_input(self, tmp_path):
        """`\\input{foo.bib}` is a real but rare pattern — skip silently
        (don't try to inline the .bib's content into the main tex)."""
        _, flat = self._flatten_zip(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
\input{refs.bib}
Body.
\end{document}""",
                "refs.bib": "@article{key, title={x}}",
            },
        )
        # The \input{refs.bib} line must remain unmodified.
        assert r"\input{refs.bib}" in flat

    def test_flatten_appends_tex_extension(self, tmp_path):
        _, flat = self._flatten_zip(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
\input{macros}
\end{document}""",
                "macros.tex": "MACROS BODY",
            },
        )
        assert "MACROS BODY" in flat
        assert r"\input{macros}" not in flat

    def test_flatten_ignores_commented_input(self, tmp_path):
        """A commented-out \\input{x} must NOT be inlined and must NOT emit a
        missing-file warning. (The comment itself is later stripped by the
        normal pipeline cleanup, so we can't assert on its presence in the
        final output — only on flatten's behaviour at the inlining stage.)"""
        from converter import convert

        proj = self._make_project(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
% \input{nope}
\input{real}
\end{document}""",
                "real.tex": "REAL CONTENT",
            },
        )
        zip_in = _zip_project(proj, tmp_path)
        out = tmp_path / "out.zip"
        issues = convert(zip_in, out, flatten=True)
        # `real` was inlined; `nope` was inside a comment, so flatten skipped
        # it and no missing-file warning fires.
        assert not any("nope" in w for w in issues.warnings), (
            f"flatten should not warn about commented \\input{{nope}}; got {issues.warnings!r}"
        )
        assert issues.inlined_files == ["real.tex"]

    def test_flatten_errors_on_input_of_documentclass_file(self, tmp_path):
        """`\\input{x}` where x has its own `\\documentclass` would corrupt the
        output. Flatten must NOT inline that file and must record an error."""
        from converter import convert

        proj = self._make_project(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
\input{rogue}
\end{document}""",
                "rogue.tex": r"""\documentclass{article}
\begin{document}
Rogue body.
\end{document}""",
            },
        )
        zip_in = _zip_project(proj, tmp_path)
        out = tmp_path / "out.zip"
        issues = convert(zip_in, out, flatten=True)
        assert issues.errors, "expected an error for \\input of a \\documentclass file"
        assert any("rogue" in e.lower() for e in issues.errors)

    def test_flatten_idempotent_no_remaining_commands(self, tmp_path):
        """After flatten, the main.tex must contain no \\input / \\include /
        \\subfile commands (outside of comments)."""
        _, flat = self._flatten_zip(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\usepackage{subfiles}
\begin{document}
\input{a}
\include{b}
\subfile{c}
\end{document}""",
                "a.tex": "A body.",
                "b.tex": "B body.",
                "c.tex": r"""\documentclass[main]{subfiles}
\begin{document}
C body.
\end{document}""",
            },
        )
        from pipeline.deps import _strip_comments

        stripped = _strip_comments(flat)
        for cmd in (r"\input", r"\include", r"\subfile"):
            assert cmd not in stripped, f"{cmd} survived flatten; saw: {stripped!r}"

    def test_flatten_with_json_lists_inlined_files(self, tmp_path):
        """`--flatten --json` adds two top-level keys: `flatten: true` and
        `inlined_files: [...]`. Non-breaking append per schema v1 stability."""
        # Need an on-disk project to invoke as subprocess.
        proj = self._make_project(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
\input{chap}
\end{document}""",
                "chap.tex": "Chapter body.",
            },
        )
        # Zip it manually so we can pass to the CLI.
        zip_in = _zip_project(proj, tmp_path)
        result = _run_converter(str(zip_in), "--dry-run", "--flatten", "--json", cwd=tmp_path)
        assert result.returncode == 0, f"stderr was: {result.stderr}"
        payload = json.loads(result.stdout)
        assert payload.get("flatten") is True
        assert "chap.tex" in payload.get("inlined_files", []) or any(
            f.endswith("chap.tex") for f in payload.get("inlined_files", [])
        )

    def test_flatten_subfile_relative_paths(self, tmp_path):
        """\\subfile{x} inside a subdirectory must resolve relative to the
        including file's own dir, not the project root."""
        _, flat = self._flatten_zip(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\usepackage{subfiles}
\begin{document}
\subfile{chapters/ch1}
\end{document}""",
                "chapters/ch1.tex": r"""\documentclass[../main]{subfiles}
\begin{document}
Chapter one body.
\input{sec1}
\end{document}""",
                "chapters/sec1.tex": "Section one body.",
            },
        )
        assert "Chapter one body." in flat
        # `\input{sec1}` inside chapters/ch1.tex should resolve to
        # chapters/sec1.tex — but \input is project-root-relative per LaTeX,
        # so the resolver should look at root/sec1.tex (which does not exist).
        # The non-existence triggers a warning; in either case, the
        # substantive concern is that the subfile path resolution itself
        # (chapters/ch1.tex from \subfile{chapters/ch1}) worked.

    def test_flatten_same_file_included_twice(self, tmp_path):
        """A non-cyclic file referenced twice must be inlined both times,
        with no 'cycle detected' warning."""
        from converter import convert

        proj = self._make_project(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
\input{macros}
First.
\input{macros}
Second.
\end{document}""",
                "macros.tex": "MACROS",
            },
        )
        zip_in = _zip_project(proj, tmp_path)
        out = tmp_path / "out.zip"
        issues = convert(zip_in, out, flatten=True)
        with zipfile.ZipFile(out) as zf:
            names = zf.namelist()
            main_name = next(n for n in names if n.endswith("main.tex"))
            content = zf.read(main_name).decode("utf-8")
        # Two inlinings expected.
        assert content.count("MACROS") == 2, f"expected MACROS to appear twice; got {content.count('MACROS')} times"
        # No misleading cycle warning.
        assert not any("cycle" in w.lower() for w in issues.warnings), (
            f"unexpected cycle warning on multi-reference; got {issues.warnings!r}"
        )

    def test_flatten_end_to_end_dir_input(self, tmp_path):
        """Integration: pass a directory through the CLI with --flatten,
        verify the output zip is single-file."""
        proj = self._make_project(
            tmp_path,
            {
                "main.tex": r"""\documentclass{article}
\begin{document}
\input{ch1}
\input{ch2}
\end{document}""",
                "ch1.tex": "Chapter 1.",
                "ch2.tex": "Chapter 2.",
            },
        )
        result = _run_converter(str(proj), "--flatten", cwd=tmp_path)
        assert result.returncode == 0, f"stderr: {result.stderr}"
        out_zip = tmp_path / "proj_arxiv.zip"
        assert out_zip.exists()
        with zipfile.ZipFile(out_zip) as zf:
            names = set(zf.namelist())
        assert "main.tex" in names
        assert "ch1.tex" not in names
        assert "ch2.tex" not in names


class TestResizeCLI:
    def test_resize_bare_flag_uses_default(self, tmp_path):
        """--resize with no value must not exit 2; it must use DEFAULT_MAX_PX."""
        result = subprocess.run(
            [sys.executable, "converter.py", "--demo", "--dry-run", "--resize"],
            capture_output=True,
            text=True,
            cwd=str(Path(__file__).parent.parent),
        )
        assert result.returncode != 2, f"argparse rejected bare --resize: {result.stderr}"


class TestPublicAPI:
    def test_all_exports_present(self):
        import converter

        assert hasattr(converter, "__all__")
        assert "Issues" in converter.__all__
        assert "ConverterError" in converter.__all__
        assert "convert" in converter.__all__

    def test_internal_not_in_all(self):
        import converter

        assert "_emit_json" not in converter.__all__
        assert "_compile" not in converter.__all__
        assert "_do_convert" not in converter.__all__


class TestDepAnnotations:
    def test_find_used_images_return_annotation(self):
        import typing

        hints = typing.get_type_hints(find_used_images)
        ret = hints.get("return")
        assert ret is not None
        # Must be a tuple annotation, not bare set
        ret_str = str(ret).lower()
        assert "tuple" in ret_str, f"Expected tuple annotation, got: {ret}"


def _make_single_tex_zip(content: str) -> str:
    """Write a single-file LaTeX zip to a temp path and return the path string."""
    fd, path = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("main.tex", content)
    return path


class TestConfigWarningsRouted:
    def test_invalid_config_key_reaches_issues(self, tmp_path):
        """Config warnings must appear in issues.warnings, not just stdout."""
        from converter import convert

        zp = tmp_path / "proj.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("main.tex", r"\documentclass{article}\begin{document}Hi\end{document}")
        cfg = tmp_path / "bad.yaml"
        cfg.write_text("bad_key: value\n", encoding="utf-8")
        out = tmp_path / "out.zip"
        issues = convert(zp, out, config_path=cfg, dry_run=True)
        assert any("bad_key" in w or "unknown config" in w.lower() for w in issues.warnings), (
            f"Expected config warning in issues.warnings, got: {issues.warnings}"
        )


# ── T1: Pre-flight compliance checks ─────────────────────────────────────────


class TestPreFlightChecks:
    def test_today_warns(self, tmp_path):
        """\\today inside \\date{} should produce a warning."""
        from converter import convert

        src = r"\documentclass{article}\begin{document}\date{\today}Hi\end{document}"
        zp = _make_single_tex_zip(src)
        out = str(tmp_path / "out.zip")
        issues = convert(Path(zp), Path(out), dry_run=True)
        Path(zp).unlink(missing_ok=True)
        assert any("today" in w.lower() for w in issues.warnings), f"Expected \\today warning, got: {issues.warnings}"

    def test_doublespacing_warns(self, tmp_path):
        """\\doublespacing command should produce a warning."""
        from converter import convert

        src = (
            r"\documentclass{article}"
            r"\begin{document}\doublespacing text\end{document}"
        )
        zp = _make_single_tex_zip(src)
        out = str(tmp_path / "out.zip")
        issues = convert(Path(zp), Path(out), dry_run=True)
        Path(zp).unlink(missing_ok=True)
        assert any("double-spacing" in w.lower() or "doublespacing" in w.lower() for w in issues.warnings), (
            f"Expected doublespacing warning, got: {issues.warnings}"
        )

    def test_referee_documentclass_warns(self, tmp_path):
        """referee option in \\documentclass should produce a warning."""
        from converter import convert

        src = r"\documentclass[referee]{article}\begin{document}hi\end{document}"
        zp = _make_single_tex_zip(src)
        out = str(tmp_path / "out.zip")
        issues = convert(Path(zp), Path(out), dry_run=True)
        Path(zp).unlink(missing_ok=True)
        assert any("referee" in w.lower() for w in issues.warnings), f"Expected referee warning, got: {issues.warnings}"

    def test_commented_referee_not_flagged(self, tmp_path):
        """A commented-out referee \\documentclass must not warn."""
        from converter import convert

        src = (
            "\\documentclass{article}\n"
            "% \\documentclass[referee]{article} — old draft setting\n"
            "\\begin{document}x\\end{document}\n"
        )
        zp = _make_single_tex_zip(src)
        out = str(tmp_path / "out.zip")
        issues = convert(Path(zp), Path(out), dry_run=True)
        Path(zp).unlink(missing_ok=True)
        assert not any("referee" in w.lower() for w in issues.warnings), (
            f"Commented referee option should not warn, got: {issues.warnings}"
        )

    def test_commented_doublespacing_not_flagged(self, tmp_path):
        """A commented-out \\doublespacing must not warn."""
        from converter import convert

        src = "\\documentclass{article}\n% \\doublespacing\n\\begin{document}x\\end{document}\n"
        zp = _make_single_tex_zip(src)
        out = str(tmp_path / "out.zip")
        issues = convert(Path(zp), Path(out), dry_run=True)
        Path(zp).unlink(missing_ok=True)
        assert not any("double-spacing" in w.lower() for w in issues.warnings), (
            f"Commented \\doublespacing should not warn, got: {issues.warnings}"
        )

    def test_commented_today_not_flagged(self, tmp_path):
        """A commented-out \\date{\\today} must not warn."""
        from converter import convert

        src = "\\documentclass{article}\n% \\date{\\today}\n\\begin{document}x\\end{document}\n"
        zp = _make_single_tex_zip(src)
        out = str(tmp_path / "out.zip")
        issues = convert(Path(zp), Path(out), dry_run=True)
        Path(zp).unlink(missing_ok=True)
        assert not any("today" in w.lower() for w in issues.warnings), (
            f"Commented \\today should not warn, got: {issues.warnings}"
        )


# ── T2: subfile + bibliographystyle warnings ──────────────────────────────────


class TestSubfileAndBibStyle:
    def _make_zip(self, tmp_path: Path, files: dict) -> Path:
        zp = tmp_path / "proj.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)
        return zp

    def test_subfile_with_bibliographystyle_warns(self, tmp_path):
        """\\subfile pointing to a file containing \\bibliographystyle should warn."""
        from converter import convert

        main = (
            r"\documentclass{article}"
            r"\usepackage{subfiles}"
            r"\begin{document}"
            r"\subfile{supplement}"
            r"\end{document}"
        )
        supplement = (
            r"\documentclass[main]{subfiles}"
            r"\begin{document}"
            r"\bibliographystyle{plain}"
            r"\bibliography{refs}"
            r"\end{document}"
        )
        zp = self._make_zip(
            tmp_path,
            {
                "main.tex": main,
                "supplement.tex": supplement,
            },
        )
        out = tmp_path / "out.zip"
        issues = convert(zp, out, dry_run=True)
        assert any("bibliographystyle" in w.lower() or "subfile" in w.lower() for w in issues.warnings), (
            f"Expected subfile/bibliographystyle warning, got: {issues.warnings}"
        )

    def test_standalone_bibliographystyle_no_spurious_warn(self, tmp_path):
        """\\bibliographystyle in the main file (no \\subfile) should NOT produce the subfile warning."""
        from converter import convert

        src = (
            r"\documentclass{article}"
            r"\begin{document}"
            r"\bibliographystyle{plain}"
            r"\bibliography{refs}"
            r"\end{document}"
        )
        zp = _make_single_tex_zip(src)
        out = str(tmp_path / "out.zip")
        issues = convert(Path(zp), Path(out), dry_run=True)
        Path(zp).unlink(missing_ok=True)
        # The subfile-specific warning must NOT fire for standalone use
        assert not any("via \\subfile" in w for w in issues.warnings), (
            f"Got unexpected subfile warning: {issues.warnings}"
        )


# ── T4: find_main_tex ranking heuristic tests ─────────────────────────────────


class TestFindMainTex:
    def _make_zip(self, tmp_path: Path, files: dict) -> Path:
        zp = tmp_path / "proj.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)
        return zp

    def test_single_documentclass_is_main(self, tmp_path):
        from converter import convert

        zp = self._make_zip(
            tmp_path,
            {
                "main.tex": r"\documentclass{article}\begin{document}Hi\end{document}",
            },
        )
        out = tmp_path / "out.zip"
        issues = convert(zp, out, dry_run=True)
        assert issues.main_tex is not None
        assert "main.tex" in issues.main_tex

    def test_main_hint_overrides_auto(self, tmp_path):
        from converter import convert

        zp = self._make_zip(
            tmp_path,
            {
                "paper.tex": r"\documentclass{article}\begin{document}Paper\end{document}",
                "other.tex": r"\documentclass{article}\begin{document}Other\end{document}",
            },
        )
        out = tmp_path / "out.zip"
        issues = convert(zp, out, main_hint="paper.tex", dry_run=True)
        assert issues.main_tex is not None
        assert "paper.tex" in issues.main_tex

    def test_non_main_tex_without_documentclass_not_selected(self, tmp_path):
        from converter import convert

        zp = self._make_zip(
            tmp_path,
            {
                "main.tex": r"\documentclass{article}\begin{document}Hi\end{document}",
                "section.tex": "Just text, no documentclass.",
            },
        )
        out = tmp_path / "out.zip"
        issues = convert(zp, out, dry_run=True)
        assert issues.main_tex is not None
        assert "main.tex" in issues.main_tex

    def test_arxiv_named_file_preferred(self, tmp_path):
        """A file named arxiv*.tex should rank over generic names."""
        from converter import convert

        zp = self._make_zip(
            tmp_path,
            {
                "arxiv_submission.tex": r"\documentclass{article}\begin{document}arXiv\end{document}",
                "draft.tex": r"\documentclass{article}\begin{document}Draft\end{document}",
            },
        )
        out = tmp_path / "out.zip"
        issues = convert(zp, out, dry_run=True)
        assert issues.main_tex is not None
        assert "arxiv_submission.tex" in issues.main_tex

    def test_response_letter_deprioritized(self, tmp_path):
        """response*.tex should be deprioritized vs a plain paper.tex."""
        from converter import convert

        zp = self._make_zip(
            tmp_path,
            {
                "paper.tex": r"\documentclass{article}\begin{document}Paper\end{document}",
                "response.tex": r"\documentclass{article}\begin{document}Response\end{document}",
            },
        )
        out = tmp_path / "out.zip"
        issues = convert(zp, out, dry_run=True)
        assert issues.main_tex is not None
        assert "paper.tex" in issues.main_tex


class TestBibtexCoverageGaps:
    """Exercises normalize_bibtex edge cases not covered by TestNormalizeBibtex."""

    _DUP_BIB = """@article{smith2020a,
  author = {Smith, John},
  title = {Shared Title},
  year = {2020},
}
@article{smith2020b,
  author = {Smith, John},
  title = {Shared Title},
  year = {2020},
}"""

    _NO_KEY_BIB = """@misc{anon,
  note = {No doi or title here},
}"""

    _NONSTANDARD_BIB = """@article{fancy2020,
  author = {Author},
  title = {Title},
  year = {2020},
  issn = {0000-0000},
}"""

    def test_no_title_no_doi_entry_preserved(self):
        """Entry with no doi or title should still appear in output."""
        from pipeline.bibtex import normalize_bibtex

        result = normalize_bibtex(self._NO_KEY_BIB)
        assert "anon" in result

    def test_duplicate_dedup_with_cited_keys(self):
        """When a duplicate pair exists, cited_keys selects the cited entry."""
        from pipeline.bibtex import normalize_bibtex

        result = normalize_bibtex(self._DUP_BIB, cited_keys={"smith2020b"})
        assert "smith2020b" in result
        assert "smith2020a" not in result

    def test_duplicate_dedup_no_cited_keys(self):
        """Without cited_keys, first entry among duplicates is kept."""
        from pipeline.bibtex import normalize_bibtex

        result = normalize_bibtex(self._DUP_BIB, cited_keys=None)
        assert "smith2020a" in result

    def test_nonstandard_field_preserved(self):
        """Fields not in the canonical field order should not be dropped."""
        from pipeline.bibtex import normalize_bibtex

        result = normalize_bibtex(self._NONSTANDARD_BIB)
        assert "issn" in result
        assert "0000-0000" in result

    def test_no_bibtexparser_skips_normalization(self, monkeypatch):
        """When bibtexparser is absent, source is returned unchanged."""
        import pipeline.bibtex as bib_mod

        monkeypatch.setattr(bib_mod, "HAS_BIBTEXPARSER", False)
        source = "raw bib content"
        result = bib_mod.normalize_bibtex(source)
        assert result == source


class TestSimpleYamlParser:
    """Tests the built-in fallback YAML parser used when pyyaml is absent.
    Called directly since the fallback is otherwise unreachable in a pyyaml env."""

    def _parse(self, text):
        from pipeline.config import _parse_simple_yaml

        return _parse_simple_yaml(text)

    def test_simple_list(self):
        result = self._parse("commands_to_delete:\n  - \\todo\n  - \\fixme\n")
        assert result == {"commands_to_delete": [r"\todo", r"\fixme"]}

    def test_inline_mapping(self):
        result = self._parse("replacements:\n  - pattern: foo\n    replacement: bar\n")
        assert result["replacements"][0]["pattern"] == "foo"
        assert result["replacements"][0]["replacement"] == "bar"

    def test_inline_comment_stripped(self):
        result = self._parse("commands_to_delete:\n  - \\todo  # inline comment\n")
        assert result == {"commands_to_delete": [r"\todo"]}

    def test_blank_list_value_skipped(self):
        result = self._parse("commands_to_delete:\n  -   \n  - \\fixme\n")
        assert result == {"commands_to_delete": [r"\fixme"]}

    def test_load_config_uses_fallback_parser_when_no_pyyaml(self, tmp_path, monkeypatch):
        """load_config must use the built-in parser when pyyaml is unavailable."""
        import pipeline.config as cfg_mod

        monkeypatch.setattr(cfg_mod, "HAS_YAML", False)
        conf = tmp_path / "cfg.yaml"
        conf.write_text("commands_to_delete:\n  - \\todo\n")
        result = cfg_mod.load_config(conf)
        assert r"\todo" in result.get("commands_to_delete", [])


class TestConverterInternalFunctions:
    """Unit tests for converter.py internals called directly (not via subprocess)."""

    def test_resolve_input_with_directory_zips_and_excludes_pycache(self, tmp_path):
        """Directory input is zipped; __pycache__ and .pyc files are excluded."""
        from pipeline.resolve import _resolve_input

        proj = tmp_path / "proj"
        proj.mkdir()
        (proj / "main.tex").write_text(r"\documentclass{article}\begin{document}\end{document}")
        (proj / "__pycache__").mkdir()
        (proj / "__pycache__" / "junk.pyc").write_bytes(b"")
        cleanup = []
        result = _resolve_input(str(proj), cleanup)
        assert result.suffix == ".zip"
        assert result.exists()
        with zipfile.ZipFile(result) as zf:
            names = zf.namelist()
        assert "main.tex" in names
        assert not any("pycache" in n for n in names)

    def test_main_missing_input_exits_nonzero(self, monkeypatch):
        """main() without --demo and without input exits with error."""
        from converter import main

        monkeypatch.setattr(sys, "argv", ["converter.py"])
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code != 0

    def test_main_demo_dry_run(self, tmp_path, monkeypatch):
        """main() with --demo --dry-run completes without creating output."""
        from converter import main

        monkeypatch.setattr(sys, "argv", ["converter.py", "--demo", "--dry-run"])
        monkeypatch.chdir(tmp_path)
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code == 0

    def test_main_converter_error_exits_nonzero(self, tmp_path, monkeypatch):
        """main() with a nonexistent input file exits with code 1."""
        from converter import main

        monkeypatch.setattr(sys, "argv", ["converter.py", str(tmp_path / "nope.zip")])
        monkeypatch.chdir(tmp_path)
        with pytest.raises(SystemExit) as exc:
            main()
        assert exc.value.code == 1

    def test_main_json_flag_emits_json(self, tmp_path, monkeypatch, capsys):
        """main() with --json emits JSON on stdout even on error."""
        from converter import main

        monkeypatch.setattr(sys, "argv", ["converter.py", "--demo", "--dry-run", "--json"])
        monkeypatch.chdir(tmp_path)
        with pytest.raises(SystemExit):
            main()
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert "schema_version" in payload


# ─── New preflight checks (v3) ───────────────────────────────────────────────


class TestPreflightV3:
    """Tests for preflight checks added in the arXiv-guideline audit (v3)."""

    def _run(self, files: dict, tmp_path, **kwargs):
        from converter import convert

        zp = tmp_path / "in.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            for name, content in files.items():
                if isinstance(content, bytes):
                    zf.writestr(name, content)
                else:
                    zf.writestr(name, content)
        out = tmp_path / "out.zip"
        issues = convert(zp, out, dry_run=True, **kwargs)
        return issues

    # ── Recorded path shape ──

    def test_paths_recorded_with_posix_separators(self, tmp_path):
        """Zip member names are always '/'-separated, so the recorded paths that
        index back into the zip must be too. Coincides with `str()` on POSIX;
        guards the Windows behaviour."""
        files = {
            "paper/main.tex": r"\documentclass{article}\begin{document}x\end{document}",
            "figures/note.tex": r"\newcommand{\foo}{bar}",
        }
        issues = self._run(files, tmp_path)
        assert issues.main_tex == "paper/main.tex"
        assert all("\\" not in k for k in issues.kept_files)
        assert all("\\" not in r for r in issues.removed_files)

    # ── Hidden dot-files ──

    def test_hidden_file_warns(self, tmp_path):
        """A hidden .tex file that survives pruning (whitelisted via \\input) should warn."""
        files = {
            "main.tex": r"\documentclass{article}\input{.macros}\begin{document}hi\end{document}",
            ".macros.tex": r"\newcommand{\foo}{bar}",
        }
        issues = self._run(files, tmp_path)
        assert any("hidden file" in w for w in issues.warnings)

    def test_hidden_dir_warns(self, tmp_path):
        """Files inside a dot-directory that survive pruning should trigger a warning."""
        files = {
            "main.tex": r"\documentclass{article}\input{.config/macros}\begin{document}hi\end{document}",
            ".config/macros.tex": r"\newcommand{\foo}{bar}",
        }
        issues = self._run(files, tmp_path)
        assert any("hidden file" in w for w in issues.warnings)

    def test_hidden_dir_warns_once_for_many_files(self, tmp_path):
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
            ".cache/a.txt": "A",
            ".cache/b.txt": "B",
            ".cache/deep/c.txt": "C",
        }
        issues = self._run(files, tmp_path)
        hidden = [w for w in issues.warnings if "hidden file" in w]
        assert len(hidden) == 1

    def test_no_hidden_file_no_warn(self, tmp_path):
        """Normal files should not trigger hidden-file warning."""
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
        }
        issues = self._run(files, tmp_path)
        assert not any("hidden file" in w for w in issues.warnings)

    # ── \includeonly ──

    def test_includeonly_warns(self, tmp_path):
        files = {
            "main.tex": (
                r"\documentclass{article}"
                r"\includeonly{chapter1}"
                r"\begin{document}\include{chapter1}\include{chapter2}\end{document}"
            ),
            "chapter1.tex": r"\chapter{One}",
            "chapter2.tex": r"\chapter{Two}",
        }
        issues = self._run(files, tmp_path)
        assert any("includeonly" in w.lower() for w in issues.warnings)

    def test_commented_includeonly_not_flagged(self, tmp_path):
        files = {
            "main.tex": ("\\documentclass{article}\n% \\includeonly{chapter1}\n\\begin{document}hi\\end{document}"),
        }
        issues = self._run(files, tmp_path)
        assert not any("includeonly" in w.lower() for w in issues.warnings)

    # ── Missing .bib without .bbl (non-biblatex) ──

    def test_missing_bib_without_bbl_errors(self, tmp_path):
        """If \\bibliography{refs} is used but refs.bib is missing and no .bbl shipped, error."""
        files = {
            "main.tex": (
                r"\documentclass{article}"
                r"\begin{document}\cite{foo}\bibliography{refs}\end{document}"
            ),
        }
        issues = self._run(files, tmp_path)
        assert any("refs.bib" in e and "block" in e for e in issues.errors)

    def test_missing_bib_with_bbl_no_error(self, tmp_path):
        """If .bbl is shipped, missing .bib should not error."""
        files = {
            "main.tex": (
                r"\documentclass{article}"
                r"\begin{document}\cite{foo}\bibliography{refs}\end{document}"
            ),
            "main.bbl": r"\begin{thebibliography}{1}\bibitem{foo}Foo\end{thebibliography}",
        }
        issues = self._run(files, tmp_path)
        assert not any("refs.bib" in e for e in issues.errors)

    def test_bib_present_no_error(self, tmp_path):
        """If .bib is present, no error."""
        files = {
            "main.tex": (
                r"\documentclass{article}"
                r"\begin{document}\cite{foo}\bibliography{refs}\end{document}"
            ),
            "refs.bib": "@article{foo, title={Foo}}",
        }
        issues = self._run(files, tmp_path)
        assert not any("refs.bib" in e for e in issues.errors)

    def test_biblatex_missing_bib_is_error(self, tmp_path):
        files = {
            "main.tex": (
                r"\documentclass{article}"
                r"\usepackage{biblatex}"
                r"\addbibresource{refs.bib}"
                r"\begin{document}\cite{foo}\printbibliography\end{document}"
            ),
        }
        issues = self._run(files, tmp_path)
        assert any("block" in e for e in issues.errors)

    # ── Shipped psfig.sty ──

    def test_shipped_psfig_sty_errors(self, tmp_path):
        """User-supplied psfig.sty that survives pruning should be an error."""
        files = {
            "main.tex": r"\documentclass{article}\usepackage{psfig}\begin{document}hi\end{document}",
            "psfig.sty": "% fake psfig",
        }
        issues = self._run(files, tmp_path)
        assert any("psfig.sty" in e for e in issues.errors)

    def test_no_psfig_sty_no_error(self, tmp_path):
        """Without psfig.sty, no error from this check."""
        files = {
            "main.tex": r"\documentclass{article}\begin{document}hi\end{document}",
            "custom.sty": "% my style",
        }
        issues = self._run(files, tmp_path)
        assert not any("psfig.sty" in e for e in issues.errors)

    # ── Used .sty/.cls in subdirectories ──

    def test_used_subdir_sty_kept(self, tmp_path):
        issues = self._run(
            {
                "main.tex": (
                    r"\documentclass{article}\usepackage{custom}"
                    r"\begin{document}x\end{document}"
                ),
                "styles/custom.sty": "% custom package\n",
            },
            tmp_path,
        )
        assert any(k.endswith("custom.sty") for k in issues.kept_files)

    def test_path_qualified_sty_kept(self, tmp_path):
        """`\\usepackage{styles/custom}` is what a real TeX run resolves from the
        zip root, so the path-qualified reference must whitelist the file too."""
        issues = self._run(
            {
                "main.tex": (
                    r"\documentclass{article}\usepackage{styles/custom}"
                    r"\begin{document}x\end{document}"
                ),
                "styles/custom.sty": "% custom package\n",
            },
            tmp_path,
        )
        assert any(k.endswith("styles/custom.sty") for k in issues.kept_files)

    def test_unused_subdir_sty_still_pruned(self, tmp_path):
        issues = self._run(
            {
                "main.tex": r"\documentclass{article}\begin{document}x\end{document}",
                "styles/unused.sty": "% never loaded\n",
            },
            tmp_path,
        )
        assert not any(k.endswith("unused.sty") for k in issues.kept_files)

    # ── -eps-converted-to.pdf artifacts ──

    def test_eps_converted_to_pdf_warns(self, tmp_path):
        files = {
            "main.tex": (
                r"\documentclass{article}\usepackage{graphicx}"
                r"\begin{document}\includegraphics{fig1}\end{document}"
            ),
            "fig1-eps-converted-to.pdf": b"%PDF-1.4 fake",
            "fig1.eps": b"%!PS-Adobe-3.0 EPSF-3.0",
        }
        issues = self._run(files, tmp_path)
        assert any("eps-converted-to" in w for w in issues.warnings)

    def test_no_eps_converted_artifact_no_warn(self, tmp_path):
        files = {
            "main.tex": (
                r"\documentclass{article}\usepackage{graphicx}"
                r"\begin{document}\includegraphics{fig1}\end{document}"
            ),
            "fig1.pdf": b"%PDF-1.4 fake",
        }
        issues = self._run(files, tmp_path)
        assert not any("eps-converted-to" in w for w in issues.warnings)

    # ── Oversized PNG (>34 megapixel) ──

    def test_oversized_png_warns(self, tmp_path):
        """PNG exceeding 34 megapixels should warn."""
        from PIL import Image

        # Create a minimal PNG that reports large dimensions via header
        # We'll create a tiny 1x1 image and monkeypatch, or create a real large-header PNG.
        # Actually, let's create a real small PNG but test the function directly.
        from pipeline.preflight import _check_oversized_images
        from pipeline.types import Issues

        # Create a 6000x6000 = 36MP PNG (just the header; content is minimal with compression)
        img = Image.new("L", (6000, 6000), color=128)
        png_path = tmp_path / "big.png"
        img.save(png_path)

        issues = Issues()
        _check_oversized_images({png_path}, issues)
        assert any("megapixels" in w for w in issues.warnings)

    def test_small_png_no_warn(self, tmp_path):
        """PNG under 34 megapixels should not warn."""
        from PIL import Image

        from pipeline.preflight import _check_oversized_images
        from pipeline.types import Issues

        img = Image.new("L", (100, 100), color=128)
        png_path = tmp_path / "small.png"
        img.save(png_path)

        issues = Issues()
        _check_oversized_images({png_path}, issues)
        assert not any("megapixels" in w for w in issues.warnings)

    def test_decompression_bomb_png_warns(self, tmp_path):
        """PNG whose declared size trips Pillow's bomb guard should still warn."""
        import struct
        import zlib

        from pipeline.preflight import _check_oversized_images
        from pipeline.types import Issues

        def chunk(tag: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

        w = h = 20000
        png_path = tmp_path / "huge.png"
        png_path.write_bytes(
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00" * 10))
            + chunk(b"IEND", b"")
        )

        issues = Issues()
        _check_oversized_images({png_path}, issues)
        assert any("huge.png" in w_ for w_ in issues.warnings)

    # ── .eps warning suppressed for latex+dvips mode ──

    def test_eps_no_warn_with_00readme_latex(self, tmp_path):
        """If 00README specifies latex compiler, .eps should not warn."""
        files = {
            "main.tex": (
                r"\documentclass{article}\usepackage{graphicx}"
                r"\begin{document}\includegraphics{fig.eps}\end{document}"
            ),
            "fig.eps": b"%!PS-Adobe-3.0 EPSF-3.0",
            "00README": '{"process": {"compiler": "latex"}, "sources": [{"filename": "main.tex"}]}',
        }
        issues = self._run(files, tmp_path)
        assert not any(".eps image found" in w for w in issues.warnings)

    def test_eps_warns_without_00readme(self, tmp_path):
        """Without 00README, .eps should warn (pdflatex default)."""
        files = {
            "main.tex": (
                r"\documentclass{article}\usepackage{graphicx}"
                r"\begin{document}\includegraphics{fig.eps}\end{document}"
            ),
            "fig.eps": b"%!PS-Adobe-3.0 EPSF-3.0",
        }
        issues = self._run(files, tmp_path)
        assert any(".eps image found" in w for w in issues.warnings)

    @pytest.mark.parametrize("hint", ["xelatex", "lualatex"])
    def test_eps_warns_with_00readme_xxx_non_dvips_engine(self, tmp_path, hint):
        """00README.XXX declaring xelatex/lualatex must not be misread as latex+dvips."""
        files = {
            "main.tex": (
                r"\documentclass{article}\usepackage{graphicx}"
                r"\begin{document}\includegraphics{fig.eps}\end{document}"
            ),
            "fig.eps": b"%!PS-Adobe-3.0 EPSF-3.0",
            "00README.XXX": f"nohypertex,{hint}\n",
        }
        issues = self._run(files, tmp_path)
        assert any(".eps image found" in w for w in issues.warnings)

    def test_eps_no_warn_with_00readme_xxx_bare_latex(self, tmp_path):
        """Regression guard: bare `latex` in 00README.XXX still suppresses the .eps warning."""
        files = {
            "main.tex": (
                r"\documentclass{article}\usepackage{graphicx}"
                r"\begin{document}\includegraphics{fig.eps}\end{document}"
            ),
            "fig.eps": b"%!PS-Adobe-3.0 EPSF-3.0",
            "00README.XXX": "nohypertex,latex\n",
        }
        issues = self._run(files, tmp_path)
        assert not any(".eps image found" in w for w in issues.warnings)

    def test_00readme_pdflatex_does_not_enable_dvips_mode(self, tmp_path):
        """00README.XXX declaring pdflatex must not be misread as latex+dvips."""
        files = {
            "main.tex": (
                r"\documentclass{article}\usepackage{graphicx}"
                r"\begin{document}\includegraphics{fig.eps}\end{document}"
            ),
            "fig.eps": b"%!PS-Adobe-3.0 EPSF-3.0",
            "00README.XXX": "pdflatex\n",
        }
        issues = self._run(files, tmp_path)
        assert any(".eps image found" in w for w in issues.warnings)


class TestUsesBiblatex:
    def test_detects_usepackage_with_options(self):
        from pipeline.deps import uses_biblatex

        assert uses_biblatex([r"\usepackage[backend=biber,style=authoryear]{biblatex}"])

    def test_detects_bare_usepackage(self):
        from pipeline.deps import uses_biblatex

        assert uses_biblatex([r"\usepackage{biblatex}"])

    def test_detects_in_package_list(self):
        from pipeline.deps import uses_biblatex

        assert uses_biblatex([r"\usepackage{a,biblatex,b}"])

    def test_detects_addbibresource(self):
        from pipeline.deps import uses_biblatex

        assert uses_biblatex([r"\addbibresource{refs.bib}"])

    def test_detects_addbibresource_with_options(self):
        from pipeline.deps import uses_biblatex

        assert uses_biblatex([r"\addbibresource[location=local]{refs.bib}"])

    def test_negative_plain_bibtex(self):
        from pipeline.deps import uses_biblatex

        assert not uses_biblatex([r"\bibliographystyle{plain}", r"\bibliography{refs}"])

    def test_negative_biblatex_substring(self):
        from pipeline.deps import uses_biblatex

        assert not uses_biblatex([r"\usepackage{biblatexish}"])

    def test_addbibresource_optional_args_bib_discovery(self):
        assert find_used_bib_files([r"\addbibresource[location=local]{bib/refs.bib}"]) == {"refs.bib"}


class TestFindCitedKeysBiblatex:
    def _keys(self, src):
        from pipeline.deps import find_cited_keys

        return find_cited_keys([src])

    def test_autocite(self):
        assert self._keys(r"\autocite{einstein1905}") == {"einstein1905"}

    def test_parencite_with_notes(self):
        assert self._keys(r"\parencite[see][p.~5]{knuth}") == {"knuth"}

    def test_textcite_capitalized(self):
        assert self._keys(r"\Textcite{doe2024}") == {"doe2024"}

    def test_footcite_smartcite_supercite_fullcite(self):
        assert self._keys(r"\footcite{a} \smartcite{b} \supercite{c} \fullcite{d}") == {"a", "b", "c", "d"}

    def test_multicite(self):
        assert self._keys(r"\cites{a}{b}{c}") == {"a", "b", "c"}

    def test_multicite_with_notes(self):
        assert self._keys(r"\autocites[x][y]{a}[z]{b}") == {"a", "b"}

    def test_multicite_global_affixes(self):
        assert self._keys(r"\cites(pre)(post){a}{b}") == {"a", "b"}

    def test_nocite_key(self):
        assert self._keys(r"\nocite{hidden2020}") == {"hidden2020"}

    def test_nocite_star_discarded(self):
        assert self._keys(r"\nocite{*}") == set()

    def test_comma_split_in_single_group(self):
        assert self._keys(r"\autocite{a, b,c}") == {"a", "b", "c"}

    def test_natbib_regression(self):
        assert self._keys(r"\citep[e.g.][]{x} \citet*{y} \cite{z}") == {"x", "y", "z"}

    def test_volcite_out_of_scope_no_crash(self):
        assert self._keys(r"\volcite{2}{key}") == set()

    def test_starred_with_notes(self):
        assert self._keys(r"\cite*[p.1]{k}") == {"k"}

    def test_following_brace_group_not_swallowed(self):
        assert self._keys(r"\cite{a} {\bf note}") == {"a"}


class TestBiblatexBblAndPreflight:
    """biblatex .bbl parsing in the undefined-citation check plus the
    bbl-format-version / backend-mismatch / bundled-sty pre-flight warns."""

    _BBL_33 = "% $ biblatex auxiliary file $\n% $ biblatex bbl format version 3.3 $\n\\entry{einstein1905}{article}{}\n"
    _BBL_32 = "% $ biblatex auxiliary file $\n% $ biblatex bbl format version 3.2 $\n\\entry{einstein1905}{article}{}\n"
    _BBL_28 = "% $ biblatex auxiliary file $\n% $ biblatex bbl format version 2.8 $\n\\entry{einstein1905}{article}{}\n"
    _BBL_BIBTEX = "\\begin{thebibliography}{9}\n\\bibitem{einstein1905} E.\n\\end{thebibliography}\n"

    def _main_tex(self, cites=r"\autocite{einstein1905}"):
        return (
            "\\documentclass{article}\n"
            "\\usepackage[backend=biber]{biblatex}\n"
            "\\addbibresource{refs.bib}\n"
            "\\begin{document}\n"
            f"{cites}\n"
            "\\printbibliography\n"
            "\\end{document}\n"
        )

    def _run(self, files, tmp_path):
        from converter import convert

        zp = tmp_path / "in.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)
        out = tmp_path / "out.zip"
        return convert(zp, out, dry_run=True)

    # ── undefined-citation check reads \entry keys ──

    def test_bbl_entry_keys_count_as_defined(self, tmp_path):
        files = {
            "main.tex": self._main_tex(r"\autocite{einstein1905} \autocite{missingkey}"),
            "main.bbl": self._BBL_33,
        }
        issues = self._run(files, tmp_path)
        undef = [w for w in issues.warnings if "undefined citation" in w]
        assert undef, "expected an undefined-citation warn for missingkey"
        assert "missingkey" in undef[0]
        assert "einstein1905" not in undef[0]

    # ── bbl format version ──

    def test_current_format_silent(self, tmp_path):
        files = {"main.tex": self._main_tex(), "main.bbl": self._BBL_33}
        issues = self._run(files, tmp_path)
        assert not any("bbl format" in w for w in issues.warnings)

    def test_tl2023_format_warns(self, tmp_path):
        files = {"main.tex": self._main_tex(), "main.bbl": self._BBL_32}
        issues = self._run(files, tmp_path)
        assert any("TL2023" in w for w in issues.warnings)

    def test_old_format_warns_regenerate(self, tmp_path):
        files = {"main.tex": self._main_tex(), "main.bbl": self._BBL_28}
        issues = self._run(files, tmp_path)
        assert any("bbl format 2.8" in w and "regenerate" in w for w in issues.warnings)

    def test_bibtex_format_bbl_warns_mismatch(self, tmp_path):
        files = {"main.tex": self._main_tex(), "main.bbl": self._BBL_BIBTEX}
        issues = self._run(files, tmp_path)
        assert any("BibTeX-format" in w for w in issues.warnings)

    def test_headerless_bbl_silent(self, tmp_path):
        files = {"main.tex": self._main_tex(), "main.bbl": "\\entry{einstein1905}{article}{}\n"}
        issues = self._run(files, tmp_path)
        assert not any("bbl format" in w or "BibTeX-format" in w for w in issues.warnings)

    def test_bib_without_bbl_is_silent(self, tmp_path):
        files = {"main.tex": self._main_tex(), "refs.bib": "@article{einstein1905, title={X}}"}
        issues = self._run(files, tmp_path)
        assert issues.errors == []
        assert not any(".bbl" in w for w in issues.warnings)

    def test_missing_bib_and_bbl_is_error(self, tmp_path):
        issues = self._run({"main.tex": self._main_tex()}, tmp_path)
        assert any("\\addbibresource references refs.bib" in e for e in issues.errors)

    def test_shipped_bbl_covers_missing_bib(self, tmp_path):
        issues = self._run({"main.tex": self._main_tex(), "main.bbl": self._BBL_33}, tmp_path)
        assert not any("refs.bib" in e for e in issues.errors)

    def test_filecontents_bib_warns_instead_of_error(self, tmp_path):
        tex = self._main_tex().replace(
            r"\begin{document}",
            "\\begin{filecontents*}[overwrite]{refs.bib}\n@article{k, title={X}}\n\\end{filecontents*}\n"
            r"\begin{document}",
        )
        issues = self._run({"main.tex": tex}, tmp_path)
        assert issues.errors == []
        assert any("refs.bib" in w and "filecontents" in w for w in issues.warnings)

    def test_filecontents_bib_warns_for_plain_bibliography(self, tmp_path):
        tex = (
            "\\begin{filecontents*}{refs.bib}\n@article{k, title={X}}\n\\end{filecontents*}\n"
            r"\documentclass{article}\begin{document}\cite{k}\bibliography{refs}\end{document}"
        )
        issues = self._run({"main.tex": tex}, tmp_path)
        assert issues.errors == []
        assert any("refs.bib" in w and "filecontents" in w for w in issues.warnings)

    def test_commented_filecontents_does_not_excuse_missing_bib(self, tmp_path):
        tex = "% \\begin{filecontents*}{refs.bib}\n" + self._main_tex()
        issues = self._run({"main.tex": tex}, tmp_path)
        assert any("refs.bib" in e for e in issues.errors)

    def _with_resource(self, resource):
        return self._main_tex().replace(r"\addbibresource{refs.bib}", resource)

    @pytest.mark.parametrize("name", ["x.ris", "refs.json", "refs.yaml", "refs.xml"])
    def test_non_bibtex_data_source_is_kept_and_errors(self, tmp_path, name):
        from converter import convert

        zp = tmp_path / "in.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("main.tex", self._with_resource(rf"\addbibresource{{{name}}}"))
            zf.writestr(name, "data")
        out = tmp_path / "out.zip"
        issues = convert(zp, out)
        assert any(name in e and "not BibTeX data" in e for e in issues.errors)
        assert name in zipfile.ZipFile(out).namelist()

    def test_unsupported_datatype_errors(self, tmp_path):
        tex = self._with_resource(r"\addbibresource[datatype=ris]{x.ris}")
        issues = self._run({"main.tex": tex, "x.ris": "TY  - JOUR"}, tmp_path)
        assert any("not BibTeX data" in e for e in issues.errors)

    def test_biblatexml_datatype_is_accepted(self, tmp_path):
        tex = self._with_resource(r"\addbibresource[datatype=biblatexml]{refs.bltxml}")
        issues = self._run({"main.tex": tex, "refs.bltxml": "<bltx:entries/>"}, tmp_path)
        assert issues.errors == []

    def test_braced_biblatexml_datatype_is_accepted(self, tmp_path):
        tex = self._with_resource(r"\addbibresource[datatype={biblatexml}]{refs.xml}")
        issues = self._run({"main.tex": tex, "refs.xml": "<bltx:entries/>"}, tmp_path)
        assert issues.errors == []

    def test_duplicate_non_bibtex_resource_errors_once(self, tmp_path):
        tex = self._with_resource("\\addbibresource{x.ris}\n\\addbibresource{x.ris}")
        issues = self._run({"main.tex": tex, "x.ris": "TY  - JOUR"}, tmp_path)
        assert sum("not BibTeX data" in e for e in issues.errors) == 1

    def test_directory_named_like_resource_does_not_hide_bib(self, tmp_path):
        from converter import convert

        zp = tmp_path / "in.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("main.tex", self._with_resource(r"\addbibresource{refs}"))
            zf.writestr("refs.bib", "@misc{k, title={X}}")
            zf.writestr("refs/notes.txt", "x")
        out = tmp_path / "out.zip"
        convert(zp, out)
        assert "refs.bib" in zipfile.ZipFile(out).namelist()

    def test_non_bibtex_data_source_with_bbl_is_silent(self, tmp_path):
        tex = self._with_resource(r"\addbibresource{x.ris}")
        issues = self._run({"main.tex": tex, "x.ris": "TY  - JOUR", "main.bbl": self._BBL_33}, tmp_path)
        assert issues.errors == []

    def test_missing_non_bib_data_source_is_error(self, tmp_path):
        issues = self._run({"main.tex": self._with_resource(r"\addbibresource{x.ris}")}, tmp_path)
        assert any("references x.ris but" in e for e in issues.errors)

    @pytest.mark.parametrize("arg", ["refs", "refs.v2"])
    def test_resource_without_bib_extension_errors(self, tmp_path, arg):
        tex = self._with_resource(rf"\addbibresource{{{arg}}}")
        issues = self._run({"main.tex": tex, f"{arg}.bib": "@misc{k, title={X}}"}, tmp_path)
        assert issues.errors == [
            f"\\addbibresource{{{arg}}} needs the full file name — Biber does not add .bib; "
            f"use \\addbibresource{{{arg}.bib}}"
        ]

    def test_resource_without_extension_keeps_bib_in_output(self, tmp_path):
        from converter import convert

        zp = tmp_path / "in.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("main.tex", self._with_resource(r"\addbibresource{refs}"))
            zf.writestr("refs.bib", "@misc{k, title={X}}")
        out = tmp_path / "out.zip"
        convert(zp, out)
        assert "refs.bib" in zipfile.ZipFile(out).namelist()

    def test_duplicate_resource_without_extension_errors_once(self, tmp_path):
        tex = self._with_resource("\\addbibresource{refs}\n\\addbibresource{refs}")
        issues = self._run({"main.tex": tex, "refs.bib": "@misc{k, title={X}}"}, tmp_path)
        assert sum("needs the full file name" in e for e in issues.errors) == 1
        assert not any("references refs" in e for e in issues.errors)

    def test_uppercase_bib_suffix_is_kept(self, tmp_path):
        tex = self._with_resource(r"\addbibresource{REFS.BIB}")
        issues = self._run({"main.tex": tex, "REFS.BIB": "@misc{k, title={X}}"}, tmp_path)
        assert issues.errors == []

    def test_jobname_resource_resolves_to_main_bib(self, tmp_path):
        from converter import convert

        zp = tmp_path / "in.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            zf.writestr("main.tex", self._with_resource(r"\addbibresource{\jobname.bib}"))
            zf.writestr("main.bib", "@misc{k, title={X}}")
        out = tmp_path / "out.zip"
        issues = convert(zp, out)
        assert issues.errors == []
        assert "main.bib" in zipfile.ZipFile(out).namelist()

    def test_missing_jobname_bib_is_error(self, tmp_path):
        issues = self._run({"main.tex": self._with_resource(r"\addbibresource{\jobname.bib}")}, tmp_path)
        assert any("references main.bib but" in e for e in issues.errors)

    def test_jobname_bibliography_resolves_to_main_bib(self):
        assert find_used_bib_files([r"\bibliography{\jobname}"], "paper") == {"paper.bib"}

    def test_other_macro_bib_name_is_not_missing(self, tmp_path):
        issues = self._run({"main.tex": self._with_resource(r"\addbibresource{\bibdir.bib}")}, tmp_path)
        assert issues.errors == []

    def test_remote_bib_resource_warns_without_bbl(self, tmp_path):
        url = "https://example.org/refs.bib"
        issues = self._run({"main.tex": self._with_resource(rf"\addbibresource[location=remote]{{{url}}}")}, tmp_path)
        assert issues.errors == []
        assert any(url in w and "network" in w for w in issues.warnings)

    def test_remote_bib_resource_with_bbl_is_silent(self, tmp_path):
        tex = self._with_resource(r"\addbibresource[location=remote]{https://example.org/refs.bib}")
        issues = self._run({"main.tex": tex, "main.bbl": self._BBL_33}, tmp_path)
        assert not any("network" in w for w in issues.warnings)

    # ── bundled biblatex.sty ──

    def test_bundled_biblatex_sty_warns(self, tmp_path):
        files = {
            "main.tex": self._main_tex(),
            "main.bbl": self._BBL_33,
            "biblatex.sty": "% outdated bundled copy",
        }
        issues = self._run(files, tmp_path)
        assert any("bundled biblatex.sty" in w for w in issues.warnings)
        assert not any("custom style file kept" in w for w in issues.warnings)

    def test_no_bundled_sty_silent(self, tmp_path):
        files = {"main.tex": self._main_tex(), "main.bbl": self._BBL_33}
        issues = self._run(files, tmp_path)
        assert not any("bundled biblatex.sty" in w for w in issues.warnings)


class TestBiblatexKeywordsGuard:
    _KEYWORDS_BIB = """@article{k1,
  author = {A},
  title = {T},
  year = {2020},
  keywords = {physics,primary},
  abstract = {secret draft notes},
}"""

    def test_keywords_stripped_for_plain_bibtex(self):
        result = normalize_bibtex(self._KEYWORDS_BIB)
        assert "keywords" not in result

    def test_keywords_kept_for_biblatex(self):
        result = normalize_bibtex(self._KEYWORDS_BIB, is_biblatex=True)
        assert "keywords" in result
        assert "abstract" not in result


class TestCiteRegexPrecision:
    """Pinning tests for over-capture fixes: field-accessor commands, adjacent
    bare brace groups, and braced prenotes must not yield phantom keys."""

    def _keys(self, src):
        from pipeline.deps import find_cited_keys

        return find_cited_keys([src])

    def test_citefield_second_arg_not_a_key(self):
        assert self._keys(r"\citefield{key}{title}") == {"key"}

    def test_citename_second_arg_not_a_key(self):
        assert self._keys(r"\citename{key}{family}") == {"key"}

    def test_adjacent_bare_group_after_singular_cite(self):
        assert self._keys(r"\citet{smith} {2020}") == {"smith"}

    def test_braced_prenote_contents_not_scanned(self):
        assert self._keys(r"\autocite[{see, e.g.}][]{key}") == {"key"}

    def test_fullcites_multicite(self):
        assert self._keys(r"\fullcites{a}{b}") == {"a", "b"}

    def test_multicite_notes_not_scanned(self):
        assert self._keys(r"\autocites[{cf. x}]{a}[y]{b}") == {"a", "b"}

    def test_citestyle_not_a_citation(self):
        assert self._keys(r"\citestyle{plainnat}") == set()

    def test_citet_still_matches(self):
        assert self._keys(r"\citet{knuth84}") == {"knuth84"}


class TestUsesBiblatexComments:
    def test_commented_out_biblatex_not_detected(self):
        from pipeline.deps import uses_biblatex

        assert not uses_biblatex(["% \\usepackage[backend=biber]{biblatex}\n\\usepackage{natbib}"])

    def test_commented_addbibresource_not_detected(self):
        from pipeline.deps import uses_biblatex

        assert not uses_biblatex(["% \\addbibresource{refs.bib}"])


_DOC = "\\documentclass{article}\n\\begin{document}\nx\n\\end{document}\n"
_XE_README = '{"process": {"compiler": "xelatex"}}'


def _convert_files(files: dict, tmp_path, dry_run=False, **kwargs):
    from converter import convert

    zp = tmp_path / "in.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    out = tmp_path / "out.zip"
    issues = convert(zp, out, dry_run=dry_run, **kwargs)
    names = set() if dry_run else set(zipfile.ZipFile(out).namelist())
    return issues, names


class TestAncillaryAndMintedCache:
    def test_anc_files_kept(self, tmp_path):
        issues, names = _convert_files({"main.tex": _DOC, "anc/data.csv": "1,2", "anc/sub/code.py": "x=1"}, tmp_path)
        assert {"anc/data.csv", "anc/sub/code.py"} <= names
        assert not issues.errors

    def test_nested_anc_not_ancillary(self, tmp_path):
        _, names = _convert_files({"main.tex": _DOC, "extra/anc/data.csv": "1,2"}, tmp_path)
        assert "extra/anc/data.csv" not in names

    def test_tex_in_anc_warns(self, tmp_path):
        issues, names = _convert_files({"main.tex": _DOC, "anc/notes.tex": "hi"}, tmp_path)
        assert "anc/notes.tex" in names
        assert any("anc/notes.tex is a .tex file in anc/" in w for w in issues.warnings)

    def test_anc_images_not_resized(self, tmp_path):
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (400, 300)).save(buf, format="PNG")
        _, names = _convert_files({"main.tex": _DOC, "anc/big.png": buf.getvalue()}, tmp_path, resize=100)
        with zipfile.ZipFile(tmp_path / "out.zip") as zf:
            assert Image.open(io.BytesIO(zf.read("anc/big.png"))).size == (400, 300)

    def test_minted_without_cache_errors(self, tmp_path):
        src = "\\documentclass{article}\n\\usepackage{minted}\n\\begin{document}x\\end{document}\n"
        issues, _ = _convert_files({"main.tex": src}, tmp_path, dry_run=True)
        assert any("minted} requires shell-escape" in e for e in issues.errors)

    def test_minted_with_cache_warns_and_keeps_cache(self, tmp_path):
        src = "\\documentclass{article}\n\\usepackage{minted}\n\\begin{document}x\\end{document}\n"
        issues, names = _convert_files({"main.tex": src, "_minted/abc.highlight.minted": "c"}, tmp_path)
        assert not any("minted" in e for e in issues.errors)
        assert any("shipped _minted cache" in w for w in issues.warnings)
        assert "_minted/abc.highlight.minted" in names

    def test_minted_v2_cache_still_errors(self, tmp_path):
        src = "\\documentclass{article}\n\\usepackage{minted}\n\\begin{document}x\\end{document}\n"
        issues, names = _convert_files({"main.tex": src, "_minted-main/x.pygtex": "c"}, tmp_path)
        assert any("requires shell-escape" in e for e in issues.errors)
        assert "_minted-main/x.pygtex" in names

    def test_minted_cache_dropped_without_minted(self, tmp_path):
        _, names = _convert_files({"main.tex": _DOC, "_minted/abc.highlight.minted": "c"}, tmp_path)
        assert not any(n.startswith("_minted") for n in names)

    def test_hidden_and_build_junk_in_anc_dropped(self, tmp_path):
        files = {
            "main.tex": _DOC,
            "anc/.env": "SECRET=1",
            "anc/run.aux": "a",
            "anc/run.log": "l",
            "anc/x.tex~": "b",
            "anc/n.synctex.gz": "s",
            "anc/keep.csv": "1",
        }
        _, names = _convert_files(files, tmp_path)
        assert {n for n in names if n.startswith("anc/")} == {"anc/keep.csv"}

    def test_anc_bib_not_normalized(self, tmp_path):
        files = {
            "main.tex": "\\documentclass{article}\n\\begin{document}\\cite{a}\n\\bibliography{refs}\n\\end{document}\n",
            "refs.bib": "@article{a, title={A}}\n",
            "anc/refs.bib": "@article{zzz_uncited,   title={Z}}\n",
        }
        _convert_files(files, tmp_path)
        with zipfile.ZipFile(tmp_path / "out.zip") as zf:
            assert zf.read("anc/refs.bib").decode() == "@article{zzz_uncited,   title={Z}}\n"

    def test_empty_minted_dir_still_errors(self, tmp_path):
        from converter import convert

        src_dir = tmp_path / "src"
        (src_dir / "_minted").mkdir(parents=True)
        (src_dir / "main.tex").write_text(
            "\\documentclass{article}\n\\usepackage{minted}\n\\begin{document}x\\end{document}\n"
        )
        zp = tmp_path / "in.zip"
        with zipfile.ZipFile(zp, "w") as zf:
            zf.write(src_dir / "main.tex", "main.tex")
            zf.write(src_dir / "_minted", "_minted/")
        issues = convert(zp, tmp_path / "out.zip", dry_run=True)
        assert any("requires shell-escape" in e for e in issues.errors)


class TestProcessorDirectives:
    _FONTSPEC = "\\documentclass{article}\n\\usepackage{fontspec}\n\\begin{document}x\\end{document}\n"

    def test_fontspec_error_cites_00readme_json(self, tmp_path):
        issues, _ = _convert_files({"main.tex": self._FONTSPEC}, tmp_path, dry_run=True)
        (msg,) = [e for e in issues.errors if "fontspec" in e]
        assert '{"process": {"compiler": "xelatex"}}' in msg
        assert "nohypertex" not in msg

    def test_fontspec_with_json_readme_ok(self, tmp_path):
        issues, _ = _convert_files({"main.tex": self._FONTSPEC, "00README.json": _XE_README}, tmp_path, dry_run=True)
        assert not issues.errors

    def test_lualatex_readme_errors(self, tmp_path):
        files = {"main.tex": self._FONTSPEC, "00README.json": '{"process": {"compiler": "lualatex"}}'}
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        assert any("00README requests lualatex" in e for e in issues.errors)
        assert any("fontspec" in e for e in issues.errors)

    def test_yaml_readme_warns(self, tmp_path):
        issues, _ = _convert_files({"main.tex": _DOC, "00README.yml": "compiler: pdflatex\n"}, tmp_path, dry_run=True)
        assert any(w.startswith("00README.yml is not a format arXiv documents") for w in issues.warnings)

    def test_yaml_readme_is_not_a_xelatex_opt_in(self, tmp_path):
        files = {"main.tex": self._FONTSPEC, "00README.yaml": "compiler: xelatex\n"}
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        assert any("fontspec" in e for e in issues.errors)

    def test_lualatex_mentioned_outside_compiler_not_an_error(self, tmp_path):
        files = {"main.tex": _DOC, "00README.json": '{"process": {"compiler": "pdflatex"}, "note": "was lualatex"}'}
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        assert not issues.errors

    def test_lualatex_in_legacy_readme_not_an_error(self, tmp_path):
        files = {"main.tex": _DOC, "00README.XXX": "main-lualatex-notes.pdf ignore\n"}
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        assert not issues.errors

    def test_pdfoutput_conditional_not_flagged(self, tmp_path):
        src = "\\ifnum\\pdfoutput=1 \\relax\\fi\n" + _DOC
        files = {"main.tex": src, "00README.json": '{"process": {"compiler": "latex"}}'}
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        assert not any("pdfoutput" in w for w in issues.warnings)

    def test_pdfoutput_zero_without_readme_warns(self, tmp_path):
        issues, _ = _convert_files({"main.tex": "\\pdfoutput=0\n" + _DOC}, tmp_path, dry_run=True)
        assert any("\\pdfoutput=0 makes pdflatex write DVI" in w for w in issues.warnings)

    def test_pdfoutput_with_xelatex_warns(self, tmp_path):
        src = "\\pdfoutput=1\n" + self._FONTSPEC
        issues, _ = _convert_files({"main.tex": src, "00README.json": _XE_README}, tmp_path, dry_run=True)
        assert any("\\pdfoutput is set but 00README selects" in w for w in issues.warnings)

    def test_pdfoutput_with_latex_mode_warns(self, tmp_path):
        files = {"main.tex": "\\pdfoutput=1\n" + _DOC, "00README.json": '{"process": {"compiler": "latex"}}'}
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        assert any("\\pdfoutput is set" in w for w in issues.warnings)

    def test_pdfoutput_with_pdflatex_silent(self, tmp_path):
        issues, _ = _convert_files({"main.tex": "\\pdfoutput=1\n" + _DOC}, tmp_path, dry_run=True)
        assert not any("pdfoutput" in w for w in issues.warnings)


class TestMissingTargets:
    def test_missing_input_warns(self, tmp_path):
        src = "\\documentclass{article}\n\\begin{document}\n\\input{nothere}\n\\end{document}\n"
        issues, _ = _convert_files({"main.tex": src}, tmp_path, dry_run=True)
        assert any("\\input/\\include/\\subfile target not found: nothere" in w for w in issues.warnings)

    def test_missing_nested_input_warns(self, tmp_path):
        files = {
            "main.tex": "\\documentclass{article}\n\\begin{document}\n\\input{a}\n\\end{document}\n",
            "a.tex": "\\input{b}",
        }
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        assert any("target not found: b" in w for w in issues.warnings)

    def test_macro_input_not_reported(self, tmp_path):
        src = "\\documentclass{article}\n\\begin{document}\n\\input{\\sectiondir/a}\n\\end{document}\n"
        issues, _ = _convert_files({"main.tex": src}, tmp_path, dry_run=True)
        assert not any("target not found" in w for w in issues.warnings)

    def test_missing_image_warns(self, tmp_path):
        src = "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n\\includegraphics{nofig}\n\\end{document}\n"
        issues, _ = _convert_files({"main.tex": src}, tmp_path, dry_run=True)
        assert any("\\includegraphics target not found: nofig" in w for w in issues.warnings)

    def test_mwe_example_image_not_reported(self, tmp_path):
        src = "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n\\includegraphics{example-image-a}\n\\end{document}\n"
        issues, _ = _convert_files({"main.tex": src}, tmp_path, dry_run=True)
        assert not any("target not found" in w for w in issues.warnings)

    def test_uppercase_extension_image_not_reported(self, tmp_path):
        src = "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n\\includegraphics{fig}\n\\end{document}\n"
        issues, names = _convert_files({"main.tex": src, "fig.PNG": b"\x89PNG"}, tmp_path)
        assert not any("target not found" in w for w in issues.warnings)
        assert "fig.PNG" in names

    def test_present_targets_silent(self, tmp_path):
        src = "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n\\input{a}\n\\includegraphics{f.png}\n\\end{document}\n"
        issues, _ = _convert_files({"main.tex": src, "a.tex": "A", "f.png": b"\x89PNG"}, tmp_path, dry_run=True)
        assert not any("target not found" in w for w in issues.warnings)


class TestSubdirMainResolution:
    def test_root_relative_input_kept_for_subdir_main(self, tmp_path):
        files = {
            "paper/main.tex": "\\documentclass{article}\n\\begin{document}\n\\input{paper/sec}\n\\end{document}\n",
            "paper/sec.tex": "S",
            "figs/f.png": b"\x89PNG",
        }
        issues, names = _convert_files(files, tmp_path)
        assert "paper/sec.tex" in names
        assert not any("target not found" in w for w in issues.warnings)

    def test_main_dir_relative_input_still_kept(self, tmp_path):
        files = {
            "paper/main.tex": "\\documentclass{article}\n\\begin{document}\n\\input{sec}\n\\end{document}\n",
            "paper/sec.tex": "S",
            "other.txt": "x",
        }
        _, names = _convert_files(files, tmp_path)
        assert "paper/sec.tex" in names

    def test_root_copy_preferred_over_main_dir_copy(self, tmp_path):
        files = {
            "paper/main.tex": "\\documentclass{article}\n\\begin{document}\n\\input{sec}\n\\end{document}\n",
            "paper/sec.tex": "local",
            "sec.tex": "root",
        }
        _, names = _convert_files(files, tmp_path)
        assert "sec.tex" in names

    def test_subdir_warning_says_paths_resolve_from_root(self, tmp_path):
        files = {"paper/main.tex": _DOC, "other.txt": "x"}
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        (msg,) = [w for w in issues.warnings if "not at the submission root" in w]
        assert "resolve from there" in msg and "will not find" not in msg

    def test_wrapper_refs_through_folder_reported(self, tmp_path):
        files = {
            "paper/main.tex": "\\documentclass{article}\n\\begin{document}\n\\input{paper/sec}\n\\end{document}\n",
            "paper/sec.tex": "S",
        }
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        assert any("target not found: paper/sec" in w for w in issues.warnings)

    def test_wrapper_still_unwrapped_normally(self, tmp_path):
        files = {
            "proj/main.tex": "\\documentclass{article}\n\\begin{document}\n\\input{sec}\n\\end{document}\n",
            "proj/sec.tex": "S",
        }
        issues, names = _convert_files(files, tmp_path)
        assert names == {"main.tex", "sec.tex"}


class TestMissingTargetFalsePositives:
    def _warns(self, files, tmp_path):
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        return [w for w in issues.warnings if "target not found" in w]

    def test_texlive_inputs_skipped(self, tmp_path):
        src = "\\input{glyphtounicode}\n\\documentclass{article}\n\\begin{document}\n\\input{epsf}\n\\end{document}\n"
        assert not self._warns({"main.tex": src}, tmp_path)

    def test_filecontents_generated_input_skipped(self, tmp_path):
        src = (
            "\\begin{filecontents*}{gen.tex}\nX\n\\end{filecontents*}\n"
            "\\documentclass{article}\n\\begin{document}\n\\input{gen}\n\\end{document}\n"
        )
        assert not self._warns({"main.tex": src}, tmp_path)

    def test_build_outputs_skipped(self, tmp_path):
        src = "\\documentclass{article}\n\\begin{document}\n\\input{main.toc}\n\\end{document}\n"
        assert not self._warns({"main.tex": src}, tmp_path)

    def test_refs_inside_verbatim_skipped(self, tmp_path):
        src = (
            "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n"
            "\\begin{verbatim}\n\\input{inverb}\n\\includegraphics{verbimg}\n\\end{verbatim}\n\\end{document}\n"
        )
        assert not self._warns({"main.tex": src}, tmp_path)

    def test_quoted_image_ref_resolved_and_kept(self, tmp_path):
        src = '\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n\\includegraphics{"figs/space name"}\n\\end{document}\n'
        issues, names = _convert_files({"main.tex": src, "figs/space name.png": b"\x89PNG"}, tmp_path)
        assert not [w for w in issues.warnings if "target not found" in w]
        assert "figs/space name.png" in names

    def test_same_name_elsewhere_still_reported(self, tmp_path):
        src = "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n\\includegraphics{y}\n\\end{document}\n"
        assert self._warns({"main.tex": src, "figs/y.png": b"\x89PNG"}, tmp_path)

    def test_externalized_tikz_figures_skipped(self, tmp_path):
        src = (
            "\\documentclass{article}\n\\usepackage{tikz}\n\\usetikzlibrary{external}\n\\tikzexternalize\n"
            "\\usepackage{graphicx}\n\\begin{document}\n\\includegraphics{main-figure0}\n\\end{document}\n"
        )
        assert not self._warns({"main.tex": src}, tmp_path)

    def test_directory_named_tex_does_not_crash(self, tmp_path):
        issues, _ = _convert_files({"paper/main.tex": _DOC, "paper/figs.tex/a.png": b"\x89PNG"}, tmp_path)
        assert not issues.errors


class TestMissingTargetRound2:
    def _warns(self, files, tmp_path):
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        return [w for w in issues.warnings if "target not found" in w]

    def test_padded_and_quoted_missing_refs_reported(self, tmp_path):
        src = (
            "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n"
            '\\includegraphics{"missingq"}\n\\includegraphics{ missings }\n\\input{ missingi }\n\\end{document}\n'
        )
        warns = self._warns({"main.tex": src}, tmp_path)
        assert any(w.startswith("\\includegraphics target not found: missingq ") for w in warns)
        assert any(w.startswith("\\includegraphics target not found: missings ") for w in warns)
        assert any(w.startswith("\\input/\\include/\\subfile target not found: missingi ") for w in warns)

    def test_mixed_case_extension_not_accepted(self, tmp_path):
        src = "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n\\includegraphics{mixed}\n\\end{document}\n"
        assert self._warns({"main.tex": src, "mixed.Png": b"\x89PNG"}, tmp_path)

    def test_file_in_cwd_does_not_hide_missing_input(self, tmp_path, monkeypatch):
        (tmp_path / "cwd").mkdir()
        (tmp_path / "cwd" / "sectionx.tex").write_text("x")
        monkeypatch.chdir(tmp_path / "cwd")
        src = "\\documentclass{article}\n\\begin{document}\n\\input{sectionx}\n\\end{document}\n"
        assert self._warns({"main.tex": src}, tmp_path)

    def test_ifnum_with_spaces_not_flagged(self, tmp_path):
        src = "\\ifnum  \\pdfoutput = 1 \\relax\\fi\n" + _DOC
        files = {"main.tex": src, "00README.json": '{"process": {"compiler": "latex"}}'}
        issues, _ = _convert_files(files, tmp_path, dry_run=True)
        assert not any("pdfoutput" in w for w in issues.warnings)

    def test_directory_case_mismatch_reported(self, tmp_path):
        src = "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n\\includegraphics{figs/a.png}\n\\end{document}\n"
        assert self._warns({"main.tex": src, "Figs/a.png": b"\x89PNG"}, tmp_path)

    def test_starred_and_overpic_missing_refs_reported(self, tmp_path):
        src = (
            "\\documentclass{article}\n\\usepackage{graphicx,overpic}\n\\begin{document}\n"
            "\\includegraphics*[width=1cm]{missing_star}\n\\begin{overpic}[scale=.5]{missing_overpic}\\end{overpic}\n"
            "\\end{document}\n"
        )
        warns = self._warns({"main.tex": src}, tmp_path)
        assert any("target not found: missing_star " in w for w in warns)
        assert any("target not found: missing_overpic " in w for w in warns)

    def test_kpsewhich_called_once_for_many_missing_refs(self, tmp_path, monkeypatch):
        import pipeline.preflight as pf

        calls = []
        monkeypatch.setattr(pf.shutil, "which", lambda name: "/usr/bin/kpsewhich")

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            out = "/dist" if "-var-value" in cmd else ""
            return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

        monkeypatch.setattr(pf.subprocess, "run", fake_run)
        figs = "".join(f"\\includegraphics{{figs/f{i}}}\n" for i in range(40))
        src = "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n" + figs + "\\end{document}\n"
        warns = self._warns({"main.tex": src}, tmp_path)
        assert len(warns) == 40
        assert len(calls) == 2

    def test_starred_includegraphics_image_kept(self, tmp_path):
        src = "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n\\includegraphics*[width=1cm]{fig}\n\\end{document}\n"
        issues, names = _convert_files({"main.tex": src, "fig.png": b"\x89PNG"}, tmp_path)
        assert "fig.png" in names


class TestEmptyFiles:
    """arXiv's upload removes zero-length files, breaking anything that loads them."""

    _MAIN = "\\documentclass{article}\\begin{document}\\input{sec}\\end{document}"

    def _run(self, files: dict, tmp_path: Path, **kwargs):
        from converter import convert

        inp = tmp_path / "in.zip"
        with zipfile.ZipFile(inp, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)
        out = tmp_path / "out.zip"
        captured = io.StringIO()
        sys.stdout = captured
        try:
            issues = convert(inp, out, **kwargs)
        finally:
            sys.stdout = sys.__stdout__
        return issues, out

    def test_kept_empty_file_warns_with_relative_path(self, tmp_path):
        issues, _ = self._run({"main.tex": self._MAIN, "sub/sec.tex": "", "sec.tex": ""}, tmp_path)
        empty = [w for w in issues.warnings if w.startswith("empty file:")]
        assert empty == [
            "empty file: sec.tex — arXiv removes empty files at upload, so "
            "anything that inputs or loads it will fail; add content or drop the reference"
        ]

    def test_removed_empty_file_does_not_warn(self, tmp_path):
        files = {"main.tex": self._MAIN, "sec.tex": "text", "aux/main.out": ""}
        issues, _ = self._run(files, tmp_path)
        assert not [w for w in issues.warnings if w.startswith("empty file:")]

    def test_empty_file_warns_in_dry_run(self, tmp_path):
        issues, _ = self._run({"main.tex": self._MAIN, "sec.tex": ""}, tmp_path, dry_run=True)
        assert any(w.startswith("empty file: sec.tex") for w in issues.warnings)

    def test_comment_only_tex_is_not_emptied(self, tmp_path):
        issues, out = self._run({"main.tex": self._MAIN, "sec.tex": "% TODO: write this\n"}, tmp_path)
        with zipfile.ZipFile(out) as zf:
            assert zf.read("sec.tex") == b"%\n"
        assert not [w for w in issues.warnings if w.startswith("empty file:")]


class TestGlossaryFiles:
    """arXiv runs no glossary tool, so the files LaTeX reads back must ship (#258)."""

    def _run(self, files: dict, tmp_path: Path, **kwargs):
        from converter import convert

        tmp_path.mkdir(parents=True, exist_ok=True)
        inp = tmp_path / "in.zip"
        with zipfile.ZipFile(inp, "w") as zf:
            for name, content in files.items():
                zf.writestr(name, content)
        out = tmp_path / "out.zip"
        sys.stdout = io.StringIO()
        try:
            issues = convert(inp, out, **kwargs)
        finally:
            sys.stdout = sys.__stdout__
        return issues

    @staticmethod
    def _doc(preamble: str = "", body: str = "hi") -> str:
        return f"\\documentclass{{article}}{preamble}\\begin{{document}}{body}\\end{{document}}"

    def test_find_glossary_types(self):
        from pipeline.deps import find_glossary_types

        src = (
            "\\newglossary[nlg]{notation}{not}{ntn}{Notation}\n"
            "\\newglossary*{rules}{Rules}\n"
            "\\altnewglossary{lists}{lst}{Lists}\n"
            "% \\newglossary{commented}{cmt}{cmo}{C}\n"
            "\\newcommand{\\mk}[1]{\\newglossary{#1}{x}{y}{T}}\n"
        )
        aux = "\\@newglossary{fromaux}{alg2}{in2}{out2}\n"
        types = find_glossary_types([src], [aux])
        assert types["notation"] == "not"
        assert types["rules"] == "rules-gls"
        assert types["lists"] == "lst-gls"
        assert types["fromaux"] == "in2"
        assert types["acronym"] == "acr" and types["abbreviations"] == "gls-abr"
        assert "commented" not in types and "#1" not in types

    def test_is_glstex(self):
        from pipeline.deps import is_glstex

        assert is_glstex("main.glstex", "main") and is_glstex("main-2.glstex", "main")
        assert not is_glstex("other.glstex", "main") and not is_glstex("main-x.glstex", "main")

    def test_default_outputs_kept_inputs_and_logs_removed(self, tmp_path):
        ship = ["main.acr", "main.sls", "main.gls-abr", "main.glstex", "main-1.glstex"]
        drop = ["main.glo", "main.acn", "main.slo", "main.glg", "main.alg", "main.glsdefs", "other.acr"]
        files = {"main.tex": self._doc(), **{n: "x" for n in ship + drop}}
        issues = self._run(files, tmp_path, dry_run=True)
        assert set(ship) <= set(issues.kept_files)
        assert set(drop) <= set(issues.removed_files)

    def test_declared_glossary_types_kept(self, tmp_path):
        pre = "\\newglossary[nlg]{notation}{not}{ntn}{Notation}\\newglossary*{rules}{Rules}\\altnewglossary{lists}{lst}{L}"
        ship = ["main.not", "main.rules-gls", "main.lst-gls"]
        files = {"main.tex": self._doc(pre), **{n: "x" for n in ship}, "main.ntn": "x"}
        issues = self._run(files, tmp_path, dry_run=True)
        assert set(ship) <= set(issues.kept_files)
        assert "main.ntn" in issues.removed_files

    def test_type_recorded_only_in_aux_is_kept(self, tmp_path):
        files = {
            "main.tex": self._doc(),
            "aux/main.aux": "\\@newglossary{custom}{clg}{cgs}{cgo}\n",
            "main.cgs": "x",
        }
        issues = self._run(files, tmp_path, dry_run=True)
        assert "main.cgs" in issues.kept_files
        assert "aux/main.aux" in issues.removed_files

    def test_output_left_in_subdirectory_warns_and_is_not_moved(self, tmp_path):
        files = {"main.tex": self._doc("\\usepackage[acronym]{glossaries}", "\\printacronyms"), "aux/main.acr": "x"}
        issues = self._run(files, tmp_path, dry_run=True)
        assert any(w.startswith("main.acr is only in aux/main.acr") for w in issues.warnings)
        assert not any("\\printacronyms used" in w for w in issues.warnings)
        assert "main.acr" not in issues.kept_files

    def test_printacronyms_without_acr_warns(self, tmp_path):
        files = {"main.tex": self._doc("\\usepackage[acronym]{glossaries}", "\\printacronyms")}
        issues = self._run(files, tmp_path, dry_run=True)
        assert any(w.startswith("\\printacronyms used but no .acr file at root") for w in issues.warnings)

    def test_printacronyms_with_acr_silent(self, tmp_path):
        files = {"main.tex": self._doc("\\usepackage[acronym]{glossaries}", "\\printacronyms"), "main.acr": "x"}
        issues = self._run(files, tmp_path, dry_run=True)
        assert not any("\\printacronyms used" in w for w in issues.warnings)

    def test_printglossary_custom_type_needs_its_own_file(self, tmp_path):
        pre = "\\newglossary[nlg]{notation}{not}{ntn}{Notation}"
        body = "\\printglossary\\printglossary[type=notation]"
        issues = self._run({"main.tex": self._doc(pre, body), "main.gls": "x"}, tmp_path, dry_run=True)
        assert any(w.startswith("\\printglossary used but no .not file at root") for w in issues.warnings)
        assert not any("no .gls file" in w for w in issues.warnings)

    def test_bib2gls_resources_without_glstex_warn(self, tmp_path):
        pre = "\\usepackage[record]{glossaries-extra}\\GlsXtrLoadResources[src=terms]"
        issues = self._run({"main.tex": self._doc(pre, "\\printunsrtglossaries")}, tmp_path, dry_run=True)
        assert any(w.startswith("\\GlsXtrLoadResources used but no main.glstex") for w in issues.warnings)
        issues = self._run({"main.tex": self._doc(pre), "main.glstex": "x"}, tmp_path / "x", dry_run=True)
        assert not any("GlsXtrLoadResources" in w for w in issues.warnings)

    # Regressions found in review of #260.

    def test_printglossary_acronymtype_resolves(self, tmp_path):
        pre = "\\usepackage[acronym]{glossaries}\\makeglossaries"
        issues = self._run({"main.tex": self._doc(pre, "\\printglossary[type=\\acronymtype]")}, tmp_path, dry_run=True)
        assert any(w.startswith("\\printglossary used but no .acr file") for w in issues.warnings)

    def test_unresolved_type_macro_falls_back_to_main(self, tmp_path):
        issues = self._run({"main.tex": self._doc("", "\\printglossary[type=\\mytype]")}, tmp_path, dry_run=True)
        assert any(w.startswith("\\printglossary used but no .gls file") for w in issues.warnings)

    def test_acro_package_printacronyms_needs_no_file(self, tmp_path):
        pre = "\\usepackage{acro}\\DeclareAcronym{x}{short=X,long=Ex}"
        issues = self._run({"main.tex": self._doc(pre, "\\ac{x}\\printacronyms")}, tmp_path, dry_run=True)
        assert not any(".acr" in w for w in issues.warnings)

    def test_unused_file_in_subdirectory_does_not_warn(self, tmp_path):
        issues = self._run({"main.tex": self._doc(), "build/main.ind": "x"}, tmp_path, dry_run=True)
        assert not any("main.ind" in w for w in issues.warnings)

    def test_misplaced_copies_warn_once(self, tmp_path):
        files = {
            "main.tex": self._doc("\\usepackage[acronym]{glossaries}", "\\printacronyms"),
            "build/main.acr": "x",
            "out/main.acr": "x",
        }
        issues = self._run(files, tmp_path, dry_run=True)
        assert [w for w in issues.warnings if "main.acr" in w] == [
            "main.acr is only in build/main.acr, out/main.acr — LaTeX reads it from the submission root, "
            "so arXiv will not find it; copy it there and re-run latex2arxiv"
        ]

    def test_printglossary_options_with_brackets(self, tmp_path):
        pre = "\\usepackage[symbols]{glossaries}"
        body = "\\printglossary[title={A [b]},type=symbols]"
        issues = self._run({"main.tex": self._doc(pre, body), "main.gls": "x"}, tmp_path, dry_run=True)
        assert any(w.startswith("\\printglossary used but no .sls file") for w in issues.warnings)

    def test_printglossaries_checks_every_defined_type(self, tmp_path):
        pre = "\\usepackage[acronym]{glossaries}"
        issues = self._run({"main.tex": self._doc(pre, "\\printglossaries"), "main.gls": "x"}, tmp_path, dry_run=True)
        assert any(w.startswith("\\printglossaries used but no .acr file") for w in issues.warnings)

    def test_printglossaries_with_nomain_skips_main(self, tmp_path):
        pre = "\\usepackage[nomain,acronym]{glossaries}"
        issues = self._run({"main.tex": self._doc(pre, "\\printglossaries"), "main.acr": "x"}, tmp_path, dry_run=True)
        assert not any("printglossaries" in w for w in issues.warnings)

    def test_abbreviation_type_macros_resolve(self, tmp_path):
        pre = "\\usepackage[abbreviations]{glossaries-extra}"
        for macro in ("\\acronymtype", "\\glsxtrabbrvtype"):
            files = {"main.tex": self._doc(pre, f"\\printglossary[type={macro}]"), "main.gls-abr": "x"}
            issues = self._run(files, tmp_path / macro.strip("\\"), dry_run=True)
            assert not any("printglossary used" in w for w in issues.warnings), macro

    def test_option_set_to_false_defines_no_type(self, tmp_path):
        pre = "\\usepackage[acronym=false]{glossaries}"
        issues = self._run({"main.tex": self._doc(pre, "\\printglossaries"), "main.gls": "x"}, tmp_path, dry_run=True)
        assert not any(".acr" in w for w in issues.warnings)

    def test_printglossary_options_with_nested_braces(self, tmp_path):
        pre = "\\usepackage[symbols]{glossaries}"
        body = "\\printglossary[title={\\textbf{S}},type=symbols]"
        issues = self._run({"main.tex": self._doc(pre, body), "main.gls": "x"}, tmp_path, dry_run=True)
        assert any(w.startswith("\\printglossary used but no .sls file") for w in issues.warnings)
