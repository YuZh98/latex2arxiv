import json
import subprocess
import sys
import zipfile
from pathlib import Path

import yaml

from converter import convert


def _make_input_zip(path: Path) -> bytes:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "main.tex",
            r"\documentclass{article}\usepackage{graphicx}"
            r"\graphicspath{{figures/}}\input{sections/part}\input{appendix/part}"
            r"\begin{document}\includegraphics{figure}\end{document}",
        )
        archive.writestr("sections/part.tex", r"\includegraphics{../figures/figure}")
        archive.writestr("appendix/part.tex", "Appendix text.")
        archive.writestr("figures/figure.png", b"\x89PNG\r\n\x1a\n\x00figure")
    return path.read_bytes()


def test_collapse_flag_flattens_zip_and_rewrites_references(tmp_path: Path) -> None:
    input_zip = tmp_path / "paper.zip"
    original_bytes = _make_input_zip(input_zip)
    output_zip = tmp_path / "paper_arxiv.zip"

    result = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).parents[1] / "converter.py"),
            str(input_zip),
            str(output_zip),
            "--collapse",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr + result.stdout
    assert json.loads(result.stdout)["collapse"] is True
    with zipfile.ZipFile(output_zip) as archive:
        names = archive.namelist()
        assert all("/" not in name for name in names)
        assert {"main.tex", "sections_part.tex", "part.tex", "figure.png"} <= set(names)
        main = archive.read("main.tex").decode("utf-8")
        assert r"\input{sections_part.tex}" in main
        assert r"\input{part.tex}" in main
        assert r"\graphicspath{{./}}" in main
        assert r"\includegraphics{figure.png}" in archive.read("sections_part.tex").decode("utf-8")

    assert input_zip.read_bytes() == original_bytes


def test_collapse_defaults_to_false(tmp_path: Path) -> None:
    input_zip = tmp_path / "paper.zip"
    _make_input_zip(input_zip)
    output_zip = tmp_path / "paper_arxiv.zip"

    issues = convert(input_zip, output_zip)
    assert issues.collapse is False

    with zipfile.ZipFile(output_zip) as archive:
        assert "sections/part.tex" in archive.namelist()


def test_github_action_collapse_input_defaults_to_false() -> None:
    action_path = Path(__file__).parents[1] / "action.yml"
    action = yaml.safe_load(action_path.read_text(encoding="utf-8"))
    assert action["inputs"]["collapse"]["default"] == "false"
    run_script = next(step["run"] for step in action["runs"]["steps"] if step.get("id") == "run")
    assert 'if [ "$L2A_COLLAPSE" = "true" ]; then' in run_script
    assert "ARGS+=(--collapse)" in run_script
