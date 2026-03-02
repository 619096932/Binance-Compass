from __future__ import annotations

import json
import math
import pickle
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np

try:
    import lightgbm as lgb
except ImportError:  # pragma: no cover - depends on runtime environment
    lgb = None


class LightGBMDependencyError(RuntimeError):
    """Raised when lightgbm is required but not installed."""


def _require_lightgbm():
    if lgb is None:
        raise LightGBMDependencyError("lightgbm is required for prediction training; install project dependencies first")
    return lgb


@dataclass(slots=True)
class StandardScalerProfile:
    feature_order: list[str]
    means: list[float]
    stds: list[float]

    def transform(self, sample: dict[str, float]) -> list[float]:
        result: list[float] = []
        for idx, name in enumerate(self.feature_order):
            value = sample.get(name, 0.0)
            scale = self.stds[idx]
            if scale == 0:
                result.append(0.0)
            else:
                result.append((value - self.means[idx]) / scale)
        return result


@dataclass(slots=True)
class LightGBMModelProfile:
    feature_order: list[str]
    positive_count: int
    negative_count: int
    placeholder: bool
    booster: Any | None = None

    def predict_probability(self, transformed_sample: Iterable[float]) -> float:
        total = self.positive_count + self.negative_count
        base_rate = min(max((self.positive_count + 0.5) / (total + 1.0), 1e-6), 1 - 1e-6)
        if self.placeholder or self.booster is None:
            return base_rate
        row = [float(value) for value in transformed_sample]
        probabilities = self.booster.predict(np.asarray([row], dtype=float))
        if not probabilities:
            return base_rate
        return float(probabilities[0])

    def save(self, path: Path) -> None:
        payload = {
            "feature_order": self.feature_order,
            "positive_count": self.positive_count,
            "negative_count": self.negative_count,
            "placeholder": self.placeholder,
            "booster_model_str": self.booster.model_to_string() if self.booster is not None else None,
        }
        with path.open("wb") as handle:
            pickle.dump(payload, handle)

    @classmethod
    def load(cls, path: Path) -> "LightGBMModelProfile":
        with path.open("rb") as handle:
            payload = pickle.load(handle)
        booster_model_str = payload.get("booster_model_str")
        booster = None
        if booster_model_str:
            booster = _require_lightgbm().Booster(model_str=str(booster_model_str))
        return cls(
            feature_order=list(payload["feature_order"]),
            positive_count=int(payload["positive_count"]),
            negative_count=int(payload["negative_count"]),
            placeholder=bool(payload["placeholder"]),
            booster=booster,
        )


@dataclass(slots=True)
class TrainedModelBundle:
    scaler: StandardScalerProfile
    crash_model: LightGBMModelProfile
    surge_model: LightGBMModelProfile

    def save(self, target_dir: Path, manifest: dict) -> None:
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        with (target_dir / "scaler.pkl").open("wb") as handle:
            pickle.dump(asdict(self.scaler), handle)
        self.crash_model.save(target_dir / "crash_model.pkl")
        self.surge_model.save(target_dir / "surge_model.pkl")

    @classmethod
    def load(cls, target_dir: Path) -> "TrainedModelBundle":
        with (target_dir / "scaler.pkl").open("rb") as handle:
            scaler = StandardScalerProfile(**pickle.load(handle))
        crash = LightGBMModelProfile.load(target_dir / "crash_model.pkl")
        surge = LightGBMModelProfile.load(target_dir / "surge_model.pkl")
        return cls(scaler=scaler, crash_model=crash, surge_model=surge)


def fit_scaler(samples: list[dict[str, float]], feature_order: list[str]) -> StandardScalerProfile:
    means: list[float] = []
    stds: list[float] = []
    for name in feature_order:
        column = [sample.get(name, 0.0) for sample in samples]
        mu = sum(column) / len(column) if column else 0.0
        variance = sum((value - mu) ** 2 for value in column) / len(column) if column else 0.0
        means.append(mu)
        stds.append(math.sqrt(variance))
    return StandardScalerProfile(feature_order=feature_order, means=means, stds=stds)


def train_lightgbm_model(
    transformed_samples: list[list[float]],
    labels: list[int],
    feature_order: list[str],
    *,
    num_boost_round: int = 96,
) -> LightGBMModelProfile:
    positive_count = sum(labels)
    negative_count = len(labels) - positive_count
    if positive_count < 5 or negative_count < 10:
        return LightGBMModelProfile(
            feature_order=feature_order,
            positive_count=positive_count,
            negative_count=negative_count,
            placeholder=True,
            booster=None,
        )

    library = _require_lightgbm()
    matrix = np.asarray(transformed_samples, dtype=float)
    target = np.asarray(labels, dtype=int)
    dataset = library.Dataset(matrix, label=target, feature_name=feature_order, free_raw_data=False)
    booster = library.train(
        params={
            "objective": "binary",
            "metric": "binary_logloss",
            "learning_rate": 0.05,
            "num_leaves": 15,
            "min_data_in_leaf": 5,
            "feature_fraction": 1.0,
            "bagging_fraction": 1.0,
            "bagging_freq": 0,
            "lambda_l2": 0.5,
            "verbosity": -1,
            "seed": 42,
            "num_threads": 1,
            "deterministic": True,
            "force_col_wise": True,
        },
        train_set=dataset,
        num_boost_round=num_boost_round,
    )
    return LightGBMModelProfile(
        feature_order=feature_order,
        positive_count=positive_count,
        negative_count=negative_count,
        placeholder=False,
        booster=booster,
    )
