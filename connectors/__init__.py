"""Modulare dateibasierte Konnektoren für Depots, Bankdateien, Assets, Kurse und FX-Daten."""

from connectors.bank_files import ingest_camt053, ingest_generic_csv
from connectors.fx_rates import ingest_fx_rates
from connectors.manual_assets import ingest_manual_assets
from connectors.market_prices import ingest_market_prices
from connectors.trade_republic import ingest_trade_republic_csv

__all__ = [
    "ingest_trade_republic_csv",
    "ingest_generic_csv",
    "ingest_camt053",
    "ingest_manual_assets",
    "ingest_market_prices",
    "ingest_fx_rates",
]
