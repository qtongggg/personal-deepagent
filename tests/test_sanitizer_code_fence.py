from src.utils.sanitizer import sanitize_table_pipes


def test_sanitize_table_pipes_ignores_fenced_code_blocks():
    raw = (
        "| Col A | Col B |\n"
        "| :--- | :--- |\n"
        "| 1 | 2 |\n"
        "```text\n"
        "| not a table row\n"
        "```\n"
    )
    out = sanitize_table_pipes(raw)
    assert "| not a table row\n" in out
    assert "| not a table row |" not in out
