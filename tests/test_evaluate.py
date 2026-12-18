import pytest

from codehub.cli import main
from codehub.evaluate import run_eval


def test_path_scoring(indexed, tmp_path, capsys):
    cases = tmp_path / "cases.yaml"
    cases.write_text(r"""
- query: reconnectWithBackoff
  repo: demo
  expect: [SocketClient.ts]
- query: upload build to s3
  repo: demo
  expect: ['tools\deploy.py', tools/deploy.py]
""", encoding="utf-8")
    _, metrics = run_eval(indexed, cases)
    assert metrics["hit@5"] == 1
    assert main(["-c", str(tmp_path / "config.yaml"), "eval", str(cases), "--match", "exact"]) == 0
    output = capsys.readouterr().out
    assert "match=exact" in output and "hit@5=0.500" in output and "mrr=0.500" in output
    cases.write_text(r"- {query: upload build to s3, expect: ['tools\deploy.py']}", encoding="utf-8")
    results, _ = run_eval(indexed, cases, match="exact")
    assert results[0].rank == 1
    cases.write_text("- {query: upload build to s3, expect: ['  tools/deploy.py ']}", encoding="utf-8")
    results, _ = run_eval(indexed, cases, match="exact")
    assert results[0].rank == 1


@pytest.mark.parametrize("contents", [
    "- {query: test, repo: absent, expect: [file]}",
    "[]", "- {query: test, expect: []}", "- {query: test, expect: file}",
    "- {query: test, expect: ['']}", "- {query: test, expect: [../file]}",
])
def test_bad_cases(indexed, tmp_path, contents):
    cases = tmp_path / "cases.yaml"
    cases.write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError):
        run_eval(indexed, cases, match="exact")
