import time,os,tempfile,uuid,sys,json
from unittest.mock import patch
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import bankimport as b
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding,PrivateFormat,NoEncryption
import httpx
os.umask(0o077)
key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
app=str(uuid.uuid4())
uid=str(uuid.uuid4())
limits = {"C24": 180*86400, "N26": 90*86400, "PayPal": 3601}
directory_calls = []
granted = (datetime.now(timezone.utc) + timedelta(minutes=30)).replace(microsecond=0)

def expect_stop(fn, *args):
    try:
        fn(*args)
    except b.Stop:
        return
    raise AssertionError("Stop erwartet")

provider = dict(name="C24", country="DE")
for entries in ([], [provider], [provider, provider]):
    expect_stop(b.consent_seconds, entries, "C24")
for invalid in (None, True, 0, -1, "180", 1.5):
    expect_stop(b.consent_seconds, [dict(provider, maximum_consent_validity=invalid)], "C24")
for invalid in (None, "invalid", "2099-01-01T12:00:00", "2000-01-01T00:00:00Z"):
    expect_stop(b.confirmed_expiry, {"access": {"valid_until": invalid}})
expect_stop(b.confirmed_expiry, {})
assert b.confirmed_expiry({"access": {"valid_until": granted.isoformat()}}) == granted.timestamp()
assert granted.strftime("%Y-%m-%d %H:%M UTC") in b.format_expiry(granted.timestamp())
assert b.account_meta({"identification_hash": "h-1", "currency": "EUR", "cash_account_type": "CACC",
                       "product": "Giro", "account_id": {"iban": "DE00000000000000000042"}}) == {
    "identification_hash": "h-1", "currency": "EUR", "cash_account_type": "CACC",
    "product": "Giro", "account_id_type": "iban"}
assert b.account_meta({"identification_hash": "h-pp", "currency": "EUR",
                       "account_id": {"other": {"scheme_name": "BBAN", "identification": "wallet-1"}}}) == {
    "identification_hash": "h-pp", "currency": "EUR", "account_id_type": "BBAN"}
assert b.validate_auth_url("https://auth.enablebanking.com/ais/start", "C24") == "auth.enablebanking.com"
assert b.validate_auth_url("https://www.paypal.com/connect?flowEntry=static", "PayPal") == "www.paypal.com"
assert b.validate_auth_url("https://app.n26.com/login", "N26") == "app.n26.com"
assert b.validate_auth_url("https://tilisy.enablebanking.com/ais/start", "PayPal") == "tilisy.enablebanking.com"
for bad_url, bad_bank in [
    ("https://www.paypal.com/connect", "C24"),
    ("https://www.paypal.com.evil.com/connect", "PayPal"),
    ("http://www.paypal.com/connect", "PayPal"),
    ("https://user@www.paypal.com/connect", "PayPal"),
    ("https://www.paypal.com:8443/connect", "PayPal"),
    ("https://auth.enablebanking.com/other", "C24"),
]:
    expect_stop(b.validate_auth_url, bad_url, bad_bank)
last_bank = None

def mock(r):
    assert r.url.host=="api.enablebanking.com"
    b.jwt.decode(r.headers["authorization"].split()[1],key.public_key(),algorithms=['RS256'],audience='api.enablebanking.com')
    path=r.url.path
    def ok(body):return httpx.Response(200,json=body)
    if path=='/application':return ok(dict(environment='PRODUCTION',active=True,services=['AIS'],redirect_urls=[b.CALLBACK]))
    if path=='/aspsps':
        assert r.method == "GET"
        assert dict(r.url.params) == dict(country="DE", service="AIS", psu_type="personal")
        directory_calls.append(path)
        return ok(dict(aspsps=[dict(provider, country="AT", maximum_consent_validity=123)] +
                       [dict(name=name, country="DE", maximum_consent_validity=seconds)
                        for name, seconds in limits.items()]))
    if path=='/auth':
        global last_bank
        req=json.loads(r.content)
        last_bank = req["aspsp"]["name"]
        requested = datetime.fromisoformat(req["access"]["valid_until"])
        assert requested.utcoffset() == timedelta(0)
        assert abs(requested.timestamp() - time.time() - limits[req["aspsp"]["name"]]) < 5
        assert req['psu_type']=='personal'
        assert (req.get('auth_method')=='PUSH_OTP')==(req['aspsp']['name']=='C24')
        auth_url = ('https://www.paypal.com/connect?state=' if last_bank == 'PayPal'
                    else 'https://auth.enablebanking.com/ais/start?test=') + req['state']
        return ok(dict(url=auth_url))
    if path=='/sessions':
        assert json.loads(r.content)=={'code':'abc'}
        acct_id = {"other": {"scheme_name": "EMAIL", "identification": "synthetic"}} if last_bank == "PayPal" else {"iban":"DE00000000000000000042"}
        return ok(dict(session_id='s', access=dict(valid_until=granted.strftime("%Y-%m-%dT%H:%M:%SZ")),
                       accounts=[dict(uid=uid, identification_hash="hash-"+last_bank, currency="EUR",
                                      cash_account_type="CACC", product=last_bank+"-Account",
                                      account_id=acct_id)]))
    if path.endswith('/balances'):return ok(dict(balances=[{}]))
    assert path=='/accounts/'+uid+'/transactions'
    return ok(dict(transactions=[dict(status='BOOK',booking_date='2026-03-01',credit_debit_indicator='DBIT',transaction_amount=dict(currency='EUR',amount='4.50'))],continuation_key='cur' if repeat or 'continuation_key' not in r.url.params else None))
with tempfile.TemporaryDirectory() as d:
    os.chdir(d)
    b.BASE=Path(d)
    Path('key').write_bytes(key.private_bytes(Encoding.PEM,PrivateFormat.PKCS8,NoEncryption()))
    Path('.env').write_text('ENABLE_BANKING_APP_ID='+app+'\nENABLE_BANKING_KEY_PATH=key')
    Path('file.csv').write_text('Buchungsdatum;Betrag\n01.03.2026;-4,50\n01.03.2026;-4,50\n')
    repeat=False
    real=httpx.Client
    with patch('bankimport.httpx.Client',side_effect=lambda **kw:real(transport=httpx.MockTransport(mock),**kw)),patch('builtins.input',return_value='j'),patch('bankimport.webbrowser.open',return_value=True) as op,patch('bankimport.sys.stdin.isatty',return_value=True),patch('bankimport.getpass.getpass',side_effect=lambda _:b.CALLBACK+'?code=abc&state='+op.call_args.args[0].split('=')[-1]):
        for bank in b.BANKS:
            sys.argv=['bankimport',bank]
            assert b.main()==0
            saved = json.loads(Path(bank+"-import-session.json").read_bytes())
            assert saved["until"] == granted.timestamp()
            assert saved["accounts"][0]["identification_hash"] == "hash-"+bank
            latest_index = sorted((Path('imports')/bank).glob("*/index.json"))[-1]
            idx_acct = json.loads(latest_index.read_bytes())["accounts"][0]
            assert idx_acct["identification_hash"] == "hash-"+bank
            assert idx_acct["currency"] == "EUR"
            assert idx_acct["account_id_type"] == ("EMAIL" if bank == "PayPal" else "iban")
        # Legacy session without "accounts" field remains compatible
        legacy = json.loads(Path("C24-import-session.json").read_bytes())
        legacy.pop("accounts", None)
        Path("C24-import-session.json").write_text(json.dumps(legacy))
        sys.argv=['bankimport','C24']
        assert b.main()==0 and op.call_count==3
        assert len(directory_calls) == 3
        limits["C24"] = 60*86400
        sys.argv=['bankimport','C24','--neu']
        assert b.main()==0 and op.call_count==4 and len(directory_calls)==4
        Path("ref.csv").write_text("Buchungsdatum,Betrag,Kontonummer\n"+'01.03.2026,"-4,50 €",42\n'*2+'01.03.2026,"-4,50 €",43\n')
        sys.argv=['bankimport','--csv','ref.csv']
        with patch("bankimport.httpx.Client",side_effect=AssertionError):
            assert b.main()==0
        result=json.loads(next(Path('imports').glob("C24/*/vergleich.json")).read_text())
        stats=result['konten']['1']
        assert stats['Treffer']==2 and stats['nur CSV']==stats['nur API']==0
        repeat=True
        sys.argv=['bankimport','C24']
        assert b.main()==1
        sys.argv=['bankimport','--csv','ref.csv']
        try: b.main()
        except b.Stop:pass
        else:raise AssertionError
    for url in [b.CALLBACK+'?code=abc&state=bad','https://example.com/callback?state=test&code=abc']:
        try:b.callback_code(url,'test')
        except b.Stop:pass
        else:raise AssertionError
    print('OK')
