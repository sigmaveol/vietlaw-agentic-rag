from datetime import date as _date

import pytest

from src.retrieval.filters import ANY_DATE, check_date, chroma_where, is_valid_at

OLD = {"effective_date": "2013-05-01", "expiry_date": "2021-01-01"}
NEW = {"effective_date": "2021-01-01", "expiry_date": None}
FUTURE = {"effective_date": "2099-01-01", "expiry_date": None, "validity_status": "NOT_YET_EFFECTIVE"}


@pytest.mark.parametrize("date, old, new", [(None, False, True), ("2020-12-31", True, False),
                                            ("2021-01-01", False, True), ("2013-05-01", True, False),
                                            ("2010-01-01", False, False)])
def test_is_valid_at_boundaries(date, old, new):
    assert (is_valid_at(OLD, date), is_valid_at(NEW, date)) == (old, new)


@pytest.mark.parametrize("bad", ["2020", "01/03/2020", "2020-13-01", "hôm qua"])
def test_bad_date_rejected(bad):
    with pytest.raises(ValueError):
        is_valid_at(NEW, bad)
    with pytest.raises(ValueError):
        chroma_where(bad)
    with pytest.raises(ValueError):
        is_valid_at(NEW, None, today=bad)
    with pytest.raises(ValueError):
        chroma_where(None, today=bad)


def test_today_rejects_any_sentinel():
    with pytest.raises(ValueError):
        is_valid_at(NEW, None, today=ANY_DATE)
    with pytest.raises(ValueError):
        chroma_where(None, today=ANY_DATE)


def test_compact_date_is_normalized():
    assert check_date("20200301") == "2020-03-01"
    assert check_date(None) is None


def test_chroma_where_shapes():
    today_int = int(_date.today().strftime("%Y%m%d"))
    assert chroma_where() == {"$and": [{"effective_from": {"$lte": today_int}},
                                       {"effective_to": {"$gt": today_int}}]}
    assert chroma_where(today="2026-12-07") == {"$and": [{"effective_from": {"$lte": 20261207}},
                                                         {"effective_to": {"$gt": 20261207}}]}
    assert chroma_where("2020-03-01") == {"$and": [{"effective_from": {"$lte": 20200301}},
                                                   {"effective_to": {"$gt": 20200301}}]}


def test_current_lookup_rejects_not_yet_effective_and_future_effective_date():
    future_no_status = {"effective_date": "2099-01-01", "expiry_date": None}
    assert is_valid_at(FUTURE, None) is False
    assert is_valid_at(FUTURE, None, today="2026-12-07") is False
    assert is_valid_at(future_no_status, None) is False
    assert is_valid_at(future_no_status, None, today="2026-12-07") is False
    # Khi truyền today đúng ngày có hiệu lực và văn bản không mang trạng thái vô hiệu -> hợp lệ
    assert is_valid_at(future_no_status, None, today="2099-01-01") is True


@pytest.mark.parametrize("status_val", [
    "Hết hiệu lực",
    "Chưa có hiệu lực",
    "Ngưng hiệu lực",
    "NOT_YET_EFFECTIVE",
    "EXPIRED",
    "REPEALED",
    "SUSPENDED",
])
def test_current_lookup_rejects_inactive_statuses(status_val):
    by_status = {"effective_date": "2020-01-01", "expiry_date": None, "status": status_val}
    by_validity_status = {"effective_date": "2020-01-01", "expiry_date": None, "validity_status": status_val}
    assert is_valid_at(by_status, None, today="2026-12-07") is False
    assert is_valid_at(by_validity_status, None, today="2026-12-07") is False


def test_historical_date_ignores_current_expired_status_and_uses_date_range():
    expired_now = {"effective_date": "2013-05-01", "expiry_date": "2021-01-01", "status": "Hết hiệu lực"}
    assert is_valid_at(expired_now, "2020-06-01") is True
    assert is_valid_at(expired_now, None, today="2026-12-07") is False


def test_any_date_accepts_every_version():
    expired = {"effective_date": "2013-05-01", "expiry_date": "2021-01-01"}
    future = {"effective_date": "2099-01-01", "expiry_date": None}
    assert check_date(ANY_DATE) == ANY_DATE
    assert is_valid_at(expired, ANY_DATE) and is_valid_at(future, ANY_DATE)


def test_chroma_where_any_is_none():
    assert chroma_where(ANY_DATE) is None
