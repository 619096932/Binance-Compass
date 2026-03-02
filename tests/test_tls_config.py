from __future__ import annotations

import os
import unittest

from binance_perpetual_rating_service.clients.binance import BinanceClientError, BinanceFuturesClient
from binance_perpetual_rating_service.config import load_app_config
from binance_perpetual_rating_service.storage.jsonl_store import JsonlStore


class TlsConfigTest(unittest.TestCase):
    def test_ssl_verify_can_be_disabled_by_env(self) -> None:
        previous = os.environ.get("BINANCE_SSL_VERIFY")
        try:
            os.environ["BINANCE_SSL_VERIFY"] = "false"
            config = load_app_config()
            self.assertFalse(config.network.ssl_verify)
            client = BinanceFuturesClient(config, JsonlStore(config.storage.retention_days))
            self.assertEqual(client._ssl_context.verify_mode, 0)
        finally:
            if previous is None:
                os.environ.pop("BINANCE_SSL_VERIFY", None)
            else:
                os.environ["BINANCE_SSL_VERIFY"] = previous

    def test_missing_ca_bundle_raises_clear_error(self) -> None:
        previous = os.environ.get("BINANCE_CA_BUNDLE")
        try:
            os.environ["BINANCE_CA_BUNDLE"] = "/tmp/not-exists-ca.pem"
            config = load_app_config()
            with self.assertRaises(BinanceClientError):
                BinanceFuturesClient(config, JsonlStore(config.storage.retention_days))
        finally:
            if previous is None:
                os.environ.pop("BINANCE_CA_BUNDLE", None)
            else:
                os.environ["BINANCE_CA_BUNDLE"] = previous


if __name__ == "__main__":
    unittest.main()
