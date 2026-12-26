from src.utils.sanitizer import sanitize_table_pipes


def test_sanitize_table_pipes_closes_unclosed_row():
    raw = (
        "| Model | ALFWorld | WebShop |\n"
        "| :--- | :--- | :--- |\n"
        "| ReAct | 71% | 40.0\n"
        "| Act | 45% | 30.1 |\n"
    )
    fixed = sanitize_table_pipes(raw)
    lines = fixed.strip().splitlines()
    assert lines[2] == "| ReAct | 71% | 40.0 |"
    assert lines[3] == "| Act | 45% | 30.1 |"
