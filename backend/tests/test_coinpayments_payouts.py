from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import parse_qs
import hmac

import httpx
import pytest
from pydantic import SecretStr

from app import coinpayments_payouts as provider

PUBLIC_KEY = "a" * 64
PRIVATE_KEY = "b" * 64
CREDENTIALS = provider.PayoutCredentials(PUBLIC_KEY, PRIVATE_KEY)
NOW = 1_800_000_000
CALLBACK = "https://example.test/api/withdrawals/coinpayments/ipn"


def install_transport(monkeypatch, handler):
    original = httpx.AsyncClient
    def client(**kwargs):
        assert kwargs["follow_redirects"] is False and kwargs["trust_env"] is False
        assert kwargs["timeout"].connect == 5
        return original(**kwargs, transport=httpx.MockTransport(handler))
    monkeypatch.setattr(provider.httpx, "AsyncClient", client)


def rate(currency="BTC", **changes):
    values = {
        "currency": currency, "name": "Bitcoin", "rate_btc": Decimal("1"),
        "tx_fee_units": 100, "last_update": NOW - 5, "is_fiat": False,
        "status": "online", "supports_wallet": True, "requires_destination_tag": False,
        **changes,
    }
    return provider.CoinRate(**values)


def rates():
    return {"USD": rate("USD", name="US Dollar", is_fiat=True, rate_btc=Decimal("0.00001"), supports_wallet=False),
            "BTC": rate()}


def test_credentials_validate_configuration_and_hide_keys():
    settings = SimpleNamespace(live_payments_enabled=True, session_cookie_secure=True,
                               coinpayments_public_key=PUBLIC_KEY, coinpayments_private_key=SecretStr(PRIVATE_KEY))
    assert provider.credentials_for(settings) == CREDENTIALS
    assert PUBLIC_KEY not in repr(CREDENTIALS) and PRIVATE_KEY not in repr(CREDENTIALS)
    for changes in ({"live_payments_enabled":False}, {"session_cookie_secure":False},
                    {"coinpayments_public_key":"invalid"}, {"coinpayments_private_key":SecretStr("invalid")}):
        assert provider.credentials_for(SimpleNamespace(**{**vars(settings), **changes})) is None


async def test_client_signs_exact_form_and_returns_typed_balances(monkeypatch):
    requests = []
    def respond(request):
        requests.append(request)
        assert str(request.url) == provider.API_URL
        assert request.headers["hmac"] == hmac.digest(PRIVATE_KEY.encode(), request.content, "sha512").hex()
        body = parse_qs(request.content.decode())
        assert body == {"version":["1"],"cmd":["balances"],"key":[PUBLIC_KEY],"format":["json"],"all":["1"]}
        return httpx.Response(200,json={"error":"ok","result":{"BTC":{"balance":10500000,"balancef":"0.10500000"}}})
    install_transport(monkeypatch, respond)
    assert await provider.fetch_balances(CREDENTIALS) == {"BTC":10500000}
    assert len(requests) == 1


async def test_submit_fixes_coin_amount_note_and_confirmation_without_usd_reconversion(monkeypatch):
    requests = []
    def respond(request):
        requests.append(request)
        body = parse_qs(request.content.decode())
        assert body["cmd"] == ["create_withdrawal"]
        assert body["amount"] == ["0.00123456"]
        assert body["auto_confirm"] == ["1"] and body["add_tx_fee"] == ["0"]
        assert body["note"] == ["snickz-withdrawal:local-id"]
        assert body["ipn_url"] == [CALLBACK] and body["dest_tag"] == ["123"]
        assert "currency2" not in body
        return httpx.Response(200,content='{"error":"ok","result":{"id":"CW-123","status":1,"amount":0.00123456}}')
    install_transport(monkeypatch, respond)
    result=await provider.create_withdrawal(CREDENTIALS,currency="BTC",address="safe-address",coin_amount="0.00123456",
                                            withdrawal_id="local-id",ipn_url=CALLBACK,destination_tag="123")
    assert result == provider.SubmittedWithdrawal("CW-123",1,123456)
    assert len(requests) == 1


async def test_transport_timeout_is_ambiguous_and_never_resubmits(monkeypatch):
    requests=[]
    def respond(request):
        requests.append(request)
        raise httpx.ReadTimeout("sensitive upstream message",request=request)
    install_transport(monkeypatch,respond)
    with pytest.raises(provider.ProviderUnavailable) as failure:
        await provider.create_withdrawal(CREDENTIALS,currency="BTC",address="safe-address",coin_amount="0.00123456",
                                         withdrawal_id="local-id",ipn_url=CALLBACK)
    assert len(requests)==1
    assert "sensitive" not in str(failure.value)
    assert PRIVATE_KEY not in str(failure.value)


async def test_rejection_uses_safe_code_and_malformed_success_remains_ambiguous(monkeypatch):
    def reject(request):
        return httpx.Response(200,json={"error":"Permission denied " + PRIVATE_KEY,"result":[]})
    install_transport(monkeypatch,reject)
    with pytest.raises(provider.ProviderRejected) as failure:
        await provider.fetch_balances(CREDENTIALS)
    assert failure.value.code == "permission_denied" and PRIVATE_KEY not in str(failure.value)
    monkeypatch.undo()
    install_transport(monkeypatch,lambda request:httpx.Response(200,json={"error":"ok","result":{"status":1}}))
    with pytest.raises(provider.ProviderUnavailable):
        await provider.create_withdrawal(CREDENTIALS,currency="BTC",address="safe-address",coin_amount="0.00123456",
                                         withdrawal_id="local-id",ipn_url=CALLBACK)


def test_quote_uses_exact_units_and_receiver_network_fee():
    quote=provider.build_quote(rates(),currency="BTC",gross_micros=5_555_555,platform_fee_micros=55_555,now=NOW)
    assert quote.coin_units == 5500 and quote.net_coin_units == 5400
    assert quote.network_fee_units == 100
    assert quote.payout_micros == 5_500_000
    assert quote.coin_amount == "0.00005500" and quote.net_coin_amount == "0.00005400"
    assert quote.network_fee == "0.00000100" and quote.usd_per_coin == "100000"
    assert quote.expires_at == NOW+120
    target=rates()
    target["BTC"]=rate(rate_btc=Decimal("3"),tx_fee_units=0)
    fractional=provider.build_quote(target,currency="BTC",gross_micros=5_000_001,platform_fee_micros=0,now=NOW)
    assert fractional.coin_units == 1666


@pytest.mark.parametrize("change", [
    {"status":"offline"}, {"is_fiat":True}, {"supports_wallet":False},
    {"name":"Bitcoin Testnet"}, {"last_update":NOW-301}, {"last_update":NOW+61},
    {"rate_btc":Decimal("NaN")}, {"rate_btc":Decimal("0")}, {"tx_fee_units":6000},
])
def test_quote_rejects_unavailable_or_stale_coin_and_unpayable_amount(change):
    current=rates()
    current["BTC"]=rate(**change)
    with pytest.raises(provider.QuoteUnavailable):
        provider.build_quote(current,currency="BTC",gross_micros=5_000_000,platform_fee_micros=0,now=NOW)


async def test_rates_keep_offline_zero_rates_and_parse_integer_fees(monkeypatch):
    result={"USD":{"is_fiat":1,"rate_btc":"0.00001","last_update":str(NOW),"tx_fee":"0","status":"online","name":"Dollar","capabilities":[]},
            "BTC":{"is_fiat":0,"rate_btc":"1","last_update":str(NOW),"tx_fee":"0.000001001","status":"online","name":"Bitcoin","capabilities":["wallet"]},
            "OLD":{"is_fiat":0,"rate_btc":"0","last_update":"1","tx_fee":"0","status":"offline","name":"Old","capabilities":[]}}
    install_transport(monkeypatch,lambda request:httpx.Response(200,json={"error":"ok","result":result}))
    current=await provider.fetch_rates(CREDENTIALS)
    assert current["BTC"].tx_fee_units==101 and current["BTC"].supports_wallet
    assert current["USD"].is_fiat and current["OLD"].rate_btc==0


async def test_info_and_paginated_history_require_matching_integer_amounts(monkeypatch):
    info={"status":2,"coin":"BTC","amount":123456,"amountf":"0.00123456","send_address":"safe-address", "send_txid":"chain-tx", "note":"snickz-withdrawal:local-id", "time_created":NOW}
    def respond(request):
        command=parse_qs(request.content.decode())["cmd"][0]
        if command=="get_withdrawal_info":
            return httpx.Response(200,json={"error":"ok","result":info})
        return httpx.Response(200,json={"error":"ok","result":[{**info,"id":"CW-123"}]})
    install_transport(monkeypatch,respond)
    detail=await provider.fetch_withdrawal_info(CREDENTIALS,"CW-123")
    assert detail.status==2 and detail.amount_units==123456 and detail.transaction_id=="chain-tx"
    history=await provider.fetch_withdrawal_history(CREDENTIALS,newer=NOW-30,limit=20,start=0)
    assert history==[detail] and history[0].note=="snickz-withdrawal:local-id"
    info["amountf"]="0.00123457"
    with pytest.raises(provider.ProviderUnavailable):
        await provider.fetch_withdrawal_info(CREDENTIALS,"CW-123")
