"""Local read-only Enable Banking AIS client. Run with .venv/bin/python scripts/bankimport.py.
Never initiates payments. No public web server required. Raw data is stored locally
outside Git.
"""
import argparse
import re
import csv
import getpass
import io
import json
import os
import secrets
import socket
import sys
import time
import webbrowser
from collections import Counter
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import jwt
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from warehouse.config import ConfigError, bank_slug, resolve_bank_config  # noqa: E402

CALLBACK = "https://localhost:8443/callback"
BASE = Path.home() / ".config/personal-finance"
BANKS = ("C24", "N26", "PayPal")
AUTH_HOSTS = {
    "C24": (),
    "N26": ("app.n26.com", "n26.com", "aisp.tech26.de"),
    "PayPal": ("www.paypal.com", "paypal.com"),
}


class Stop(Exception):
    pass


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise Stop("Privaten Ordner prüfen: Rechte 700 erforderlich.")
    return path


def save(path, data):
    if path.is_symlink():
        raise Stop("Refusing to overwrite symlink.")
    tmp = path.with_name(secrets.token_hex(12) + ".tmp")
    with tmp.open("xb") as file:
        file.write(data)
    if os.name == "posix":
        os.chmod(tmp, 0o600)
    tmp.replace(path)


def callback_code(url, state):
    parsed = urlsplit(url.strip())
    if (parsed.scheme, parsed.netloc, parsed.path) != ("https", "localhost:8443", "/callback"):
        raise Stop("Falsche Rückgabeadresse. Keine Daten übermittelt.")
    q = parse_qs(parsed.query)
    if q.get("state") != [state] or "error" in q or len(q.get("code", [])) != 1:
        raise Stop("Freigabe abgebrochen, ungültig oder unvollständig.")
    return q["code"][0]


def validate_auth_url(url, bank, extra_hosts=None):
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or u.username or u.password or u.port is not None or not host:
        raise Stop(f"Unexpected authorization domain ({host or 'unknown'}). Aborted.")
    if host == "auth.enablebanking.com" and u.path.startswith("/ais/"):
        return host
    allowed = set(AUTH_HOSTS.get(bank, ())) | {h.lower() for h in (extra_hosts or ())}
    if host == "tilisy.enablebanking.com" or host in allowed:
        return host
    raise Stop(
        f"Unexpected authorization domain ({host}). Aborted. "
        f"If official, allow it via --allow-auth-host {host} or config.json."
    )


def prompt(url, state, bank, extra_hosts=None):
    host = validate_auth_url(url, bank, extra_hosts=extra_hosts)
    if not sys.stdin.isatty():
        raise Stop("Interactive terminal required.")
    # Reserve both loopback addresses without accepting connections or installing certificates.
    with ExitStack() as stack:
        for family, ip in [(socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")]:
            s = stack.enter_context(socket.socket(family))
            if family == socket.AF_INET6:
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s.bind((ip, 8443))
        print("Authorization domain:", host)
        print("After approving in your browser, a localhost connection error is expected.")
        print("Copy the full https://localhost:8443/callback?... URL from the address bar.")
        print("Paste it below and press Enter. Input remains hidden.")
        if not webbrowser.open(url):
            raise Stop("Could not open browser.")
        return callback_code(getpass.getpass("Local callback URL: "), state)


def consent_seconds(providers, bank, country="DE"):
    matches = [p for p in providers if p.get("country") == country and p.get("name") == bank]
    if len(matches) != 1:
        raise Stop(f"Anbieter im AIS-Verzeichnis ({country}) nicht eindeutig gefunden.")
    seconds = matches[0].get("maximum_consent_validity")
    if type(seconds) is not int or seconds <= 0:
        raise Stop("Keine gültige maximale Freigabedauer für diesen Anbieter.")
    return seconds


def confirmed_expiry(result):
    try:
        value = result["access"]["valid_until"]
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        expiry = datetime.fromisoformat(value)
        if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
            raise ValueError
        return expiry.timestamp()
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
        raise Stop("Kein gültiges Ablaufdatum bestätigt. Sitzung nicht gespeichert.") from None


def format_expiry(timestamp):
    expiry = datetime.fromtimestamp(timestamp, timezone.utc)
    remaining = max(0, int(timestamp - time.time()))
    if remaining >= 86400:
        span = f"~{round(remaining / 86400)} days"
    elif remaining >= 3600:
        span = f"~{round(remaining / 3600)} hours"
    else:
        span = f"{remaining} seconds"
    return f"{expiry.strftime('%Y-%m-%d %H:%M UTC')} ({span})"


def account_meta(account):
    account_id = account.get("account_id") or {}
    if account_id.get("iban"):
        id_type = "iban"
    elif isinstance(account_id.get("other"), dict):
        id_type = account_id["other"].get("scheme_name") or "other"
    else:
        id_type = None
    raw = {
        "identification_hash": account.get("identification_hash"),
        "currency": account.get("currency"),
        "cash_account_type": account.get("cash_account_type"),
        "product": account.get("product"),
        "account_id_type": id_type,
    }
    return {k: v for k, v in raw.items() if isinstance(v, str) and v.strip()}


class Client:
    def __init__(self, http, config):
        self.http = http
        self.app = str(UUID(config["ENABLE_BANKING_APP_ID"]))
        pem = Path(config["ENABLE_BANKING_KEY_PATH"]).expanduser()
        if pem.is_symlink() or not pem.is_file() or (os.name == "posix" and (pem.stat().st_mode & 0o077)):
            raise Stop("PEM private key file must exist, not be a symlink, and have mode 600.")
        self.key = pem.read_bytes()

    def request(self, path, body=None, params=None):
        now = int(time.time())
        token = jwt.encode(dict(iss="enablebanking.com", aud="api.enablebanking.com",
                                iat=now, exp=now+300), self.key, algorithm="RS256",
                           headers={"kid": self.app, "typ": "JWT"})
        r = self.http.request("POST" if body is not None else "GET",
                              "https://api.enablebanking.com/"+path, json=body,
                              params=params, headers={"Authorization": "Bearer "+token})
        if not r.is_success:
            raise Stop("HTTP %s bei %s. " % (r.status_code, path.split("/")[-1]) +
                       ("Abruflimit beachten, später erneut versuchen." if r.status_code == 429
                        else "Bei abgelaufener Bankfreigabe --neu nutzen."))
        return r

    def session(self, bank, renew, bank_cfg=None):
        cfg = bank_cfg or resolve_bank_config(BASE, bank)
        slug = cfg["slug"]
        country = cfg["country"]
        psu_type = cfg["psu_type"]
        language = cfg["language"]
        dest = BASE / (slug + "-import-session.json")
        if dest.exists() and not renew:
            old = json.loads(dest.read_bytes())
            if old["app"] == self.app and old["until"] > time.time():
                print("Using saved session.")
                return old
        providers = self.request("aspsps", params=dict(country=country, service="AIS",
                                                       psu_type=psu_type)).json()["aspsps"]
        seconds = consent_seconds(providers, bank, country=country)
        duration = f"{seconds // 86400} days" if seconds % 86400 == 0 else f"{seconds} seconds"
        print(bank, "– requesting read-only access for", duration, "(including extended history).")
        if input("Open browser? [y/N] ").strip().lower() not in ("y", "yes", "j", "ja"):
            raise Stop("Skipped.")
        state = secrets.token_hex(24)
        try:
            until = datetime.now(timezone.utc) + timedelta(seconds=seconds)
        except OverflowError:
            raise Stop("Freigabedauer außerhalb des gültigen Zeitbereichs.") from None
        data = dict(access=dict(valid_until=until.isoformat(), balances=True, transactions=True,
                                transactions_extended_history=True),
                    aspsp=dict(name=bank, country=country), state=state,
                    redirect_url=CALLBACK, psu_type=psu_type, language=language)
        if cfg.get("auth_method"):
            data["auth_method"] = cfg["auth_method"]
        url = self.request("auth", data).json()["url"]
        code = prompt(url, state, bank, extra_hosts=cfg.get("auth_hosts"))
        result = self.request("sessions", {"code": code}).json()
        expiry = confirmed_expiry(result)
        session = dict(app=self.app, until=expiry, session_id=result["session_id"],
                       numbers=[account_number(a) for a in result["accounts"]],
                       uids=[a.get("uid") for a in result["accounts"]],
                       accounts=[account_meta(a) for a in result["accounts"]])
        if not any(session["uids"]):
            raise Stop("Keine abrufbaren Konten in der Freigabe.")
        save(dest, json.dumps(session).encode())
        print("Consent confirmed until", format_expiry(expiry) + ".")
        return session

    def transactions(self, prefix, folder, start):
        rows, seen = [], set()
        params = {"date_from": start.isoformat()}
        for number in range(1, 1001):
            resp = self.request(prefix+"transactions", params=params)
            save(folder / ("page-%04d.json" % number), resp.content)
            page = resp.json()
            if not isinstance(page["transactions"], list):
                raise Stop("Unerwartetes Datenformat.")
            rows.extend(page["transactions"])
            cursor = page.get("continuation_key")
            if not cursor:
                return rows
            if cursor in seen:
                raise Stop("Wiederholter Seitenschlüssel. Abruf unvollständig.")
            seen.add(cursor)
            params["continuation_key"] = cursor
        raise Stop("Seitenlimit. Abruf unvollständig.")


def booked(rows):
    return [r for r in rows if r.get("status") == "BOOK"]


def summary(rows):
    booking_days = [date.fromisoformat(r["booking_date"][:10]) for r in rows if r.get("booking_date")]
    tx_days = [date.fromisoformat(r["transaction_date"][:10]) for r in rows if r.get("transaction_date")]
    days = booking_days or tx_days
    stats = {"Zeilen": len(rows), "Gebucht": len(booked(rows)),
             "Zeitraum": str(min(days))+" bis "+str(max(days)) if days else "kein Datum",
             "Mit Buchungsdatum": len(booking_days),
             "Mit Transaktionsdatum": len(tx_days),
             "Mit Verwendungszweck": sum(bool(r.get("remittance_information")) for r in rows),
             "Mit Gegenpartei": sum(bool((r.get({"DBIT":"creditor","CRDT":"debtor"}.get(
                 r.get("credit_debit_indicator"))) or {}).get("name")) for r in rows)}
    for field in ("entry_reference", "transaction_id"):
        ids = [r[field] for r in rows if r.get(field)]
        stats[field+" vorhanden / verschieden"] = [len(ids),len(set(ids))]
    return stats


def account_number(account):
    iban = ((account.get("account_id") or {}).get("iban") or "").replace(" ", "").upper()
    if len(iban) == 22 and iban.startswith("DE") and iban[2:].isdigit():
        return iban[-10:]
    return None


def read_c24(path):
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    if not text.strip():
        raise Stop("CSV ist leer.")
    delim = csv.Sniffer().sniff(text.splitlines()[0], ";,\t").delimiter
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    names = [name.strip().lower() for name in reader.fieldnames]
    if len(names) != len(set(names)) or not {"kontonummer","buchungsdatum","betrag"} <= set(names):
        raise Stop("Erwartet wird ein C24-Export mit Kontonummer, Buchungsdatum und Betrag.")
    reader.fieldnames = names
    accounts = {}
    for r in reader:
        try:
            if None in r or any(r.get(k) is None for k in ("kontonummer","buchungsdatum","betrag","währung","waehrung") if k in names):
                raise ValueError
            key = r["kontonummer"].strip()
            if not key.isdigit() or len(key) > 10:
                raise ValueError
            if r.get("währung", r.get("waehrung","EUR")).strip().upper() != "EUR":
                raise ValueError
            amount = r["betrag"].strip().removesuffix("€").removesuffix("EUR").strip()
            if not re.fullmatch(r"[+-]?(?:[0-9]+(?:[.,][0-9]{1,2})?|[0-9]{1,3}(?:[.][0-9]{3})+,[0-9]{2})",amount):
                raise ValueError
            if "," in amount:
                amount = amount.replace(".","").replace(",",".")
            day = datetime.strptime(r["buchungsdatum"].strip(),"%d.%m.%Y").date()
            accounts.setdefault(key.zfill(10),Counter())[day,Decimal(amount)] += 1
        except ValueError:
            raise Stop(f"Format oder Währung in CSV-Zeile {reader.line_num} prüfen.") from None
    if not accounts:
        raise Stop("CSV ohne Umsätze.")
    return accounts


def compare(rows, expected, start, end):
    selected = Counter({k:v for k,v in expected.items() if start <= k[0] <= end})
    actual = Counter()
    for r in booked(rows):
        try:
            day = date.fromisoformat(r["booking_date"])
            if not start <= day <= end:
                continue
            v = r["transaction_amount"]
            if v["currency"] != "EUR":
                raise ValueError
            sign = {"DBIT": -1, "CRDT": 1}[r["credit_debit_indicator"]]
            amount = Decimal(str(v["amount"]))
            if not amount.is_finite() or amount != amount.quantize(Decimal("0.01")):
                raise ValueError
            actual[day,sign*abs(amount)] += 1
        except (KeyError, ValueError, TypeError, ArithmeticError):
            raise Stop("Mindestens eine Buchung ist unklar oder keine EUR-Buchung.") from None
    matched = sum((selected & actual).values())
    missing, extra = selected-actual, actual-selected
    def months(counter):
        return sorted({d.strftime("%Y-%m") for d,amt in counter})
    return {"Treffer":matched,"nur CSV":sum(missing.values()),"nur API":sum(extra.values()),
            "Monate mit Abweichungen":months(missing+extra),
            "Vergleich": "keine beidseitige Datenbasis" if not selected or not actual
            else "Abweichungen" if missing or extra else "Tag und Betrag stimmen überein"}


def evaluate(folder, args):
    meta = json.loads((folder/"index.json").read_bytes())
    print("C24 · lokaler Vergleich · Abruf",folder.name)
    start = max(args.ab, date.fromisoformat(meta["ab"]))
    end = min(args.bis or date.max, date.fromisoformat(meta["tag"]))
    if start > end:
        raise Stop("Zeitraum liegt außerhalb des Abrufs.")
    print("Auswertung",start,"bis",end,"einschließlich. CSV muss diesen Zeitraum abdecken.")
    expected = read_c24(args.csv)
    used = set()
    mapping = Counter(entry["number"] for entry in meta["accounts"])
    results = {}
    for entry in meta["accounts"]:
        key, index = entry["number"], entry["index"]
        print("Konto",index)
        if not key or key not in expected or mapping[key] != 1:
            print("Keine eindeutige Kontozuordnung. Kein Vergleich.")
            continue
        if not entry.get("pages"):
            print("Kein abgeschlossener Abruf.")
            continue
        rows = []
        for n in range(1,entry["pages"]+1):
            page = json.loads((folder/f"konto-{index}"/f"page-{n:04d}.json").read_bytes())
            if bool(page.get("continuation_key")) != (n < entry["pages"]):
                raise Stop("Unvollständige Seitenfolge.")
            rows.extend(page["transactions"])
        result = compare(rows,expected[key],start,end)
        used.add(key)
        print(json.dumps(result,ensure_ascii=False))
        results[index] = result
    print("CSV-Konten ohne Vergleich:",len(set(expected)-used))
    if not results:
        raise Stop("Keine Konten verglichen. Keine Aussage zur Vollständigkeit möglich.")
    print("Nur gebuchte EUR-Umsätze. Gleicher Tag und Betrag belegen keine Identität.")
    save(folder/"vergleich.json",json.dumps(dict(ab=str(start),bis=str(end),konten=results)).encode())


def run(api, bank, args, bank_cfg=None):
    cfg = bank_cfg or resolve_bank_config(BASE, bank)
    sess = api.session(bank, args.neu, bank_cfg=cfg)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    root = private_dir(BASE/"imports"/cfg["slug"]/stamp)
    meta = dict(provider=bank,country=cfg["country"],ab=str(args.ab),tag=date.today().isoformat(),accounts=[])
    failed = False
    meta_list = sess.get("accounts") or []
    for index,uid in enumerate(sess["uids"],1):
        number = (sess.get("numbers") or [None]*len(sess["uids"]))[index-1]
        info = meta_list[index-1] if index-1 < len(meta_list) and isinstance(meta_list[index-1], dict) else {}
        entry = dict(index=index,number=number,pages=0)
        for key in ("identification_hash", "currency", "cash_account_type", "product", "account_id_type"):
            if info.get(key):
                entry[key] = info[key]
        meta["accounts"].append(entry)
        print(bank,"· Konto",index)
        try:
            if not uid:
                raise Stop("Kein Zugriff auf dieses Konto.")
            prefix = "accounts/"+str(UUID(uid))+"/"
            folder = private_dir(root/f"konto-{index}")
            try:
                balance = api.request(prefix+"balances")
                save(folder/"balances.json",balance.content)
                print("Salden erhalten:",len(balance.json()["balances"]))
            except Stop as e:
                failed = True
                print(e)
            rows = api.transactions(prefix,folder,args.ab)
            stats = summary(rows)
            entry["pages"] = len(list(folder.glob("page-*.json")))
            report = json.dumps(stats,ensure_ascii=False,indent=2)
            save(folder/"report.json",report.encode())
            print(report)
        except (Stop,httpx.RequestError) as e:
            failed = True
            print(str(e) if isinstance(e,Stop) else "Netzwerkfehler beim Abruf.")
        save(root/"index.json",json.dumps(meta).encode())
    print("Abruf",stamp,"·", "teilweise fehlgeschlagen" if failed else "abgeschlossen")
    return failed


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bank",nargs="?",default="C24",help="Provider name from Enable Banking directory (e.g. ING-DiBa, C24, N26, PayPal)")
    parser.add_argument("--country",help="ISO-2 country code (default from config.json or DE)")
    parser.add_argument("--auth-method",help="Optional Enable Banking auth method (e.g. PUSH_OTP)")
    parser.add_argument("--allow-auth-host",action="append",default=[],help="Allow an official direct OAuth domain of the provider")
    parser.add_argument("--from","--ab",dest="ab",type=date.fromisoformat,help="Start date (YYYY-MM-DD)")
    parser.add_argument("--to","--bis",dest="bis",type=date.fromisoformat,help="End date for CSV check (YYYY-MM-DD)")
    parser.add_argument("--renew","--neu",dest="neu",action="store_true",help="Request a fresh bank authorization")
    parser.add_argument("--csv",type=Path,help="Compare a local C24 CSV export against the latest C24 run (offline)")
    args = parser.parse_args()
    try:
        bank_cfg = resolve_bank_config(
            BASE,
            args.bank,
            country=args.country,
            auth_method=args.auth_method,
            extra_auth_hosts=args.allow_auth_host,
        )
    except ConfigError as exc:
        raise Stop(str(exc)) from None
    if args.csv:
        if args.bank != "C24" or args.neu:
            parser.error("--csv nur für C24 ohne --neu")
        args.ab = args.ab or date.min
        runs = sorted((BASE/"imports"/bank_slug("C24")).glob("*/index.json"))
        if not runs:
            raise Stop("Zuerst einen C24-Abruf mit dieser Version abschließen.")
        evaluate(runs[-1].parent,args)
        return 0
    if args.bis:
        parser.error("--bis ist nur für den CSV-Vergleich vorgesehen.")
    args.ab = args.ab or date(2026,1,1)
    if args.ab > date.today():
        raise Stop("Startdatum liegt in der Zukunft.")
    private_dir(BASE)
    if not Path(".env").is_file():
        raise Stop("Bitte im Projektordner mit bestehender .env starten.")
    with httpx.Client(timeout=60,trust_env=False,follow_redirects=False) as http:
        api = Client(http,dotenv_values(".env"))
        config = api.request("application").json()
        if not (config.get("environment")=="PRODUCTION" and config.get("active")
                and "AIS" in config.get("services",[]) and CALLBACK in config.get("redirect_urls",[])):
            raise Stop("App-Aktivierung, AIS und registrierte Callback-URL prüfen.")
        return int(run(api,args.bank,args,bank_cfg=bank_cfg))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Stop as e:
        print(e)
    except (KeyboardInterrupt,EOFError):
        print("Abgebrochen.")
    except Exception as e:
        print("Lokaler Fehler:",type(e).__name__,"– Konfiguration, Netzwerk, Port oder Datenformat prüfen.")
    sys.exit(1)
