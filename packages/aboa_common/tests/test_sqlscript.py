import pytest

from aboa_common.db.sqlscript import split_statements


def test_splits_plain_statements_and_drops_comments() -> None:
    sql = "-- caller's comment; with semicolon\nCREATE TABLE a (x int);\n\nSELECT 1;  -- trailing\n"
    assert split_statements(sql) == ["CREATE TABLE a (x int)", "SELECT 1"]


def test_keeps_semicolons_inside_quotes_and_dollar_bodies() -> None:
    sql = """
    INSERT INTO t VALUES ('a;b', 'it''s; fine', "odd;ident");
    CREATE FUNCTION f() RETURNS int LANGUAGE plpgsql AS $$
    #variable_conflict use_column
    DECLARE v int;  -- inner comment; kept
    BEGIN v := 1; RETURN v; END $$;
    DO $body$ BEGIN PERFORM 1; END $body$;
    SELECT '$$not a tag$$';
    """
    out = split_statements(sql)
    assert len(out) == 4
    assert out[0].endswith('"odd;ident")')
    assert "RETURN v; END $$" in out[1] and "-- inner comment; kept" in out[1]
    assert out[2] == "DO $body$ BEGIN PERFORM 1; END $body$"
    assert out[3] == "SELECT '$$not a tag$$'"


def test_positional_params_are_not_dollar_tags() -> None:
    assert split_statements("SELECT $1; SELECT 2") == ["SELECT $1", "SELECT 2"]


@pytest.mark.parametrize("bad", ["SELECT 'open", "DO $$ BEGIN", 'SELECT "x'])
def test_unterminated_quotes_raise(bad: str) -> None:
    with pytest.raises(ValueError, match="unterminated"):
        split_statements(bad)
