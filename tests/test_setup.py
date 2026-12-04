from db import get_conn


def test_connects(test_db):
    with get_conn(test_db) as c:
        assert c.execute("select 1").fetchone() == (1,)
