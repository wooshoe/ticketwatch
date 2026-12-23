from decimal import Decimal as D

from ticketwatch.currency import Rate, convert, resolve_rate
from ticketwatch.models import Offer, PaymentPlan, classify_category, classify_date_set, money
from ticketwatch.pricing import change, fee_model_from, price_view, q
from ticketwatch.providers.reference import reference_offers
from conftest import FakeHttp, fx_payload
from ticketwatch.http import FetchError


def offer(**kw):
    base = dict(event_id="e", name="Weekend GA", category="GA", date_set="weekend",
                status="AVAILABLE", currency="CAD")
    base.update(kw)
    return Offer(**base)


def test_reference_totals_and_two_people(fvded):
    refs = reference_offers(fvded)
    ga = refs[0]
    v = price_view(ga, refs, [1, 2])
    assert v.total == D("430.27") and v.total_kind == "verified"
    assert v.group_totals[2] == D("860.54")
    assert q(v.per_day) == D("143.42")
    vip = price_view(refs[2], refs, [2])
    assert vip.group_totals[2] == D("1193.94") and q(vip.per_day) == D("198.99")


def test_fee_model_reproduces_reference_total(fvded):
    for r in reference_offers(fvded):
        m = fee_model_from(r)
        assert abs(q(m.estimate_total(r.base)) - r.total) <= D("0.01")


def test_estimate_from_face_value_is_labelled(fvded):
    refs = reference_offers(fvded)
    v = price_view(offer(price_min=D("349.99")), refs, [1, 2])
    assert v.total_kind == "estimated" and "estimated" in v.note
    assert v.total > D("349.99")


def test_single_day_uses_category_model_and_per_day(fvded):
    refs = reference_offers(fvded)
    v = price_view(offer(name="Saturday GA", date_set="sat", price_min=D("149.99")), refs, [2])
    assert v.total_kind == "estimated" and v.per_day == v.total


def test_missing_fees_never_zero():
    v = price_view(offer(price_min=D("100")), [], [2])
    assert v.total is None and v.total_kind == "face_value_only"
    assert v.group_totals[2] is None


def test_per_order_fee_counted_once():
    o = offer(base=D("100"), total=D("120"), order_fees={"delivery": D("5.00")})
    v = price_view(o, [], [1, 2, 4])
    assert v.group_totals[1] == D("125") and v.group_totals[2] == D("245") and v.group_totals[4] == D("485")


def test_unknown_order_fee_labelled():
    o = offer(total=D("120"), order_fees={"delivery": None})
    assert "order fees unknown" in price_view(o, [], [2]).note


def test_change_and_zero_denominator():
    assert change(D("430.27"), D("455.27")) == (D("25.00"), D("25.00") / D("430.27") * 100)
    assert change(D("0"), D("10"))[1] is None
    assert change(None, D("10")) == (None, None)


def test_payment_plan_no_double_count():
    plan = PaymentPlan(deposit=D("50"), installments=[{"amount": "50", "due": "2027-02-01"},
                                                      {"amount": "340.27", "due": "2027-03-01"}],
                       deposit_included_in_installments=False, plan_fee=D("10"))
    assert plan.total_cost() == D("450.27")
    plan.deposit_included_in_installments = True
    assert plan.total_cost() == D("400.27")
    o = offer(total=D("430.27"), payment_plan=plan)
    v = price_view(o, [], [1])
    assert v.plan_difference == D("-30.00")
    unknown = PaymentPlan(deposit=D("50"), installments=[{"amount": None}])
    assert unknown.total_cost() is None


def test_money_parsing():
    assert money("CA$1,193.94") == D("1193.94")
    assert money("") is None and money(None) is None


def test_classifiers():
    assert classify_category("Weekend GA+ Pass") == "GA+"
    assert classify_category("Weekend General Admission") == "GA"
    assert classify_category("VIP Weekend") == "VIP"
    assert classify_date_set("Friday + Sunday GA") == "fri+sun"
    assert classify_date_set("Saturday Only") == "sat"
    assert classify_date_set("3-Day Pass") == "weekend"


def test_fx_conversion_and_stale_fallback(settings):
    r, w = resolve_rate(FakeHttp({"bankofcanada": fx_payload("1.25")}), settings, [], "2027-01-04T09:00:00-08:00")
    assert r.rate == D("0.800000") and w is None
    assert convert(D("100"), "CAD", "USD", r) == D("80.000000")
    assert convert(D("80"), "USD", "CAD", r) == D("100")
    hist = [r.to_row()]
    r2, w2 = resolve_rate(FakeHttp({"bankofcanada": FetchError("down")}), settings, hist, "2027-01-20T09:00:00-08:00")
    assert r2.stale and "last known" in r2.label() and "days old" in w2
    r3, w3 = resolve_rate(FakeHttp({"bankofcanada": FetchError("down")}), settings, [], "2027-01-20T09:00:00-08:00")
    assert r3 is None and w3


def test_bad_fx_payload(settings):
    r, w = resolve_rate(FakeHttp({"bankofcanada": {"observations": []}}), settings, [], "2027-01-04T09:00:00-08:00")
    assert r is None and "FX retrieval failed" in w
