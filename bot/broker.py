"""Pick the broker adapter from BROKER (mt5 | oanda). Both expose the same methods."""
from __future__ import annotations


def make_broker(cfg):
    if cfg.broker == "mt5":
        from .mt5 import MT5Client
        return MT5Client(cfg.mt5_symbol, cfg.mt5_login, cfg.mt5_password, cfg.mt5_server, cfg.mt5_path,
                         cfg.mt5_magic, cfg.mt5_deviation, cfg.mt5_server_utc_offset, cfg.allow_live)
    from .oanda import OandaClient
    client = OandaClient(cfg.host, cfg.api_token, cfg.account_id)
    client.env_label = cfg.env
    return client
