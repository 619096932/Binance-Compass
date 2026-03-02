from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from binance_perpetual_rating_service.analytics.lightgbm_model import TrainedModelBundle, fit_scaler, train_lightgbm_model


class LightGBMModelTest(unittest.TestCase):
    def test_lightgbm_model_separates_simple_samples(self) -> None:
        feature_order = ["x"]
        samples = [{"x": float(value)} for value in (-12, -11, -10, -9, -8, -7, -6, -5, -4, -3, -2, -1, 1, 2, 3, 4, 5, 6)]
        labels = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1]
        scaler = fit_scaler(samples, feature_order)
        transformed = [scaler.transform(sample) for sample in samples]
        model = train_lightgbm_model(transformed, labels, feature_order, num_boost_round=48)
        low_prob = model.predict_probability(scaler.transform({"x": -1.5}))
        high_prob = model.predict_probability(scaler.transform({"x": 1.5}))
        self.assertLess(low_prob, high_prob)

    def test_lightgbm_returns_placeholder_when_positive_samples_too_few(self) -> None:
        feature_order = ["x"]
        samples = [{"x": float(value)} for value in range(20)]
        labels = [0] * 17 + [1, 1, 1]
        scaler = fit_scaler(samples, feature_order)
        transformed = [scaler.transform(sample) for sample in samples]
        model = train_lightgbm_model(transformed, labels, feature_order)
        self.assertTrue(model.placeholder)

    def test_bundle_can_save_and_load_lightgbm_models(self) -> None:
        feature_order = ["x"]
        samples = [{"x": float(value)} for value in (-12, -11, -10, -9, -8, -7, -6, -5, -4, -3, -2, -1, 1, 2, 3, 4, 5, 6)]
        labels = [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1]
        scaler = fit_scaler(samples, feature_order)
        transformed = [scaler.transform(sample) for sample in samples]
        model = train_lightgbm_model(transformed, labels, feature_order, num_boost_round=32)
        bundle = TrainedModelBundle(scaler=scaler, crash_model=model, surge_model=model)

        with tempfile.TemporaryDirectory() as tmpdir:
            bundle.save(Path(tmpdir), {"config_hash": "demo"})
            loaded = TrainedModelBundle.load(Path(tmpdir))

        low_prob = loaded.crash_model.predict_probability(loaded.scaler.transform({"x": -1.5}))
        high_prob = loaded.crash_model.predict_probability(loaded.scaler.transform({"x": 1.5}))
        self.assertLess(low_prob, high_prob)


if __name__ == "__main__":
    unittest.main()
