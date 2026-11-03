from lifeboard.main import app


def test_schema_contains_contract_models() -> None:
    schema = app.openapi()
    assert "/api/health" in schema["paths"]
    assert {"Summary", "AttentionItem"} <= set(schema["components"]["schemas"])
