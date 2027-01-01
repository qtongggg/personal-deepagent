from unittest.mock import patch

from src.skills.retriever_skill import _resolve_document_name


def test_resolve_document_name_strips_trailing_year_suffix():
    def fake_sql(sql: str):
        if "arxiv_toolformer'" in sql.lower() and "2023" not in sql.lower():
            return [{"document_name": "ARXIV_TOOLFORMER"}]
        return []

    with patch("src.skills.catalog_skill.query_catalog_sql", side_effect=fake_sql):
        assert _resolve_document_name("ARXIV_TOOLFORMER_2023") == "ARXIV_TOOLFORMER"
