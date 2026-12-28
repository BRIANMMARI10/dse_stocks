import pytest

from soko_pulse import bank_statements as B


def _pnl(interest, non_interest, ni, eps):
    return {
        "interest_income": interest,
        "non_interest_income": non_interest,
        "net_income": ni,
        "eps": eps,
    }


def _bs(assets, borrowings, equity):
    return {
        "total_assets": assets,
        "borrowings": borrowings,
        "equity": equity,
    }


def test_ttm_with_fy_baseline():
    fy = _pnl([100, 90], [40, 35], [20, 18], [4, 3.6])
    q = _pnl([110, 105, 100, 95, 80, 70], [50, 48, 45, 42, 35, 30],
             [25, 24, 23, 22, 18, 16], [5, 4.8, 4.6, 4.4, 3.6, 3.2])
    bs = _bs([1000], [100], [500])
    out = B.ttm_fundamentals(q, bs, fy, _bs([900], [90], [450]), q_quarter=3)
    assert out["net_income"] == pytest.approx((20 + 18 - 16) * 1e6)
    assert out["revenue"] == pytest.approx((140 + 115 - 100) * 1e6)
    assert out["eps"] == pytest.approx((20 + 18 - 16) * 1e6 / (20 / 4 * 1e6))
    assert out["total_equity"] == pytest.approx(500e6)
    assert out["total_debt"] == pytest.approx(100e6)
    assert "TTM = FY audited" in out["note"]


def test_ttm_without_fy_annualizes_latest_quarter():
    q = _pnl([10, 10, 10, 10, 40, 30], [5, 5, 5, 5, 20, 15],
             [2, 2, 2, 2, 8, 6], [0.5, 0.5, 0.5, 0.5, 2, 1.5])
    bs = _bs([1000], [100], [500])
    out = B.ttm_fundamentals(q, bs, None, None, q_quarter=3)
    assert out["net_income"] == pytest.approx(8 * 4 / 3 * 1e6)
    assert out["revenue"] == pytest.approx((40 + 20) * 4 / 3 * 1e6)
    assert out["eps"] == pytest.approx(2 * 4 / 3)
    assert "annualized from latest cumulative quarter" in out["note"]


def test_ttm_split_adjustment_effective_in_past():
    q = _pnl([10, 10, 10, 10, 40, 30], [5, 5, 5, 5, 20, 15],
             [2, 2, 2, 2, 8, 6], [0.5, 0.5, 0.5, 0.5, 2, 1.5])
    bs = _bs([1000], [100], [500])
    out = B.ttm_fundamentals(q, bs, None, None, q_quarter=3,
                             split={"ratio": 10, "effective": "2000-01-01"})
    assert "shares adjusted for 10:1 split" in out["note"]
    assert out["shares_outstanding"] == pytest.approx(8 / 2 * 10 * 1e6)


def test_ttm_split_not_effective_yet():
    q = _pnl([10, 10, 10, 10, 40, 30], [5, 5, 5, 5, 20, 15],
             [2, 2, 2, 2, 8, 6], [0.5, 0.5, 0.5, 0.5, 2, 1.5])
    bs = _bs([1000], [100], [500])
    out = B.ttm_fundamentals(q, bs, None, None, q_quarter=3,
                             split={"ratio": 10, "effective": "2999-01-01"})
    assert "shares adjusted" not in out["note"]
    assert out["shares_outstanding"] == pytest.approx(4e6)


def test_parse_condensed_reports_missing_fields(tmp_path):
    from pypdf import PdfWriter
    p = tmp_path / "blank.pdf"
    w = PdfWriter()
    w.add_blank_page(width=100, height=100)
    with open(p, "wb") as f:
        w.write(f)
    with pytest.raises(ValueError, match="could not extract"):
        B.parse_condensed(str(p))
