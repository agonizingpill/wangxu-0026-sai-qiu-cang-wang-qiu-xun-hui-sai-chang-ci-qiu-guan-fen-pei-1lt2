"""Identify the lot of an unlabelled can from drop-test rebound readings.

Each candidate lot keeps its own Gaussian-process model with the *same* fixed
kernel used by ``bounce_predictor`` so the two lots are compared like for like.
Identification readings are purely evidence for this comparison: they never
touch ``bounce_observations`` until an operator confirms the lot, at which point
the whole can joins that lot's training sample.
"""
import numpy as np
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import RBF, WhiteKernel
from sklearn.preprocessing import StandardScaler

from core.errors import DomainError
from domain.bounce_predictor import evidence_sha

MIN_READINGS_FOR_VERDICT = 2


def _model(readings):
    """Fit one lot model; return None when the evidence cannot support it."""
    measures = np.array([[r["open_minutes"], r["humidity_pct"]] for r in readings], dtype=float)
    observed = np.array([float(r["rebound_cm"]) for r in readings])
    scaler = StandardScaler().fit(measures)
    if np.linalg.matrix_rank(scaler.transform(measures)) != 2:
        return None
    kernel = RBF(length_scale=[1.2, 1.4], length_scale_bounds="fixed") + WhiteKernel(
        noise_level=0.018, noise_level_bounds="fixed",
    )
    regressor = GaussianProcessRegressor(kernel=kernel, optimizer=None, normalize_y=True)
    return regressor.fit(scaler.transform(measures), observed), scaler


def fit_lots(lot_a_readings, lot_b_readings):
    """Build both candidate models, surfacing which lot lacks usable evidence."""
    if len(lot_a_readings) < 12 or len({r["sample_can"] for r in lot_a_readings}) < 3:
        raise DomainError(409, "Candidate lot A needs 12 observations across at least three cans")
    if len(lot_b_readings) < 12 or len({r["sample_can"] for r in lot_b_readings}) < 3:
        raise DomainError(409, "Candidate lot B needs 12 observations across at least three cans")
    model_a = _model(lot_a_readings)
    model_b = _model(lot_b_readings)
    if model_a is None or model_b is None:
        raise DomainError(409, "Candidate lot experiments must independently vary humidity and opening time")
    return model_a, model_b


def _interval(model_bundle, open_minutes, humidity_pct):
    regressor, scaler = model_bundle
    mean, std = regressor.predict(scaler.transform([[open_minutes, humidity_pct]]), return_std=True)
    estimate, deviation = float(mean[0]), float(std[0])
    lower, upper = estimate - 1.96 * deviation, estimate + 1.96 * deviation
    return estimate, deviation, lower, upper


def _within_training_range(readings, open_minutes, humidity_pct):
    opens = [r["open_minutes"] for r in readings]
    humidity = [r["humidity_pct"] for r in readings]
    return min(opens) <= open_minutes <= max(opens) and min(humidity) <= humidity_pct <= max(humidity)


def compare(lot_a_code, lot_b_code, lot_a_readings, lot_b_readings, drops):
    """Score every identification drop against both lot models and take a vote.

    A drop votes for the lot whose mean is closest, but only when the drop
    lies inside that lot's modelled 95% interval. Drops outside a lot's
    experiment envelope cannot be scored for that lot. The recommendation needs
    a strict majority of usable votes; otherwise the can stays ``pending``.
    """
    model_a, model_b = fit_lots(lot_a_readings, lot_b_readings)
    per_drop = []
    votes = {"lot_a": 0, "lot_b": 0, "tie": 0, "unresolved": 0}
    for drop in drops:
        age, rh, measured = drop["open_minutes"], drop["humidity_pct"], float(drop["rebound_cm"])
        row = {
            "test_ref": drop["test_ref"], "open_minutes": age, "humidity_pct": rh,
            "observed_rebound_cm": round(measured, 2),
        }
        in_a = _within_training_range(lot_a_readings, age, rh)
        in_b = _within_training_range(lot_b_readings, age, rh)
        if not in_a or not in_b:
            row["status"] = "out_of_experiment_range"
            row["inside_lot_a"] = False
            row["inside_lot_b"] = False
            row["vote"] = "unresolved"
            votes["unresolved"] += 1
            per_drop.append(row)
            continue

        mean_a, _, low_a, high_a = _interval(model_a, age, rh)
        mean_b, _, low_b, high_b = _interval(model_b, age, rh)
        inside_a = low_a <= measured <= high_a
        inside_b = low_b <= measured <= high_b
        dist_a = abs(measured - mean_a)
        dist_b = abs(measured - mean_b)
        if not inside_a and not inside_b:
            vote = "unresolved"
        elif inside_a and not inside_b:
            vote = "lot_a"
        elif inside_b and not inside_a:
            vote = "lot_b"
        elif dist_a < dist_b:
            vote = "lot_a"
        elif dist_b < dist_a:
            vote = "lot_b"
        else:
            vote = "tie"
        votes[vote] += 1
        row.update({
            "status": "scored",
            "lot_a": {"code": lot_a_code, "mean_rebound_cm": round(mean_a, 4),
                      "modeled_interval_cm": [round(low_a, 4), round(high_a, 4)],
                      "inside_interval": inside_a, "distance_to_mean_cm": round(dist_a, 4)},
            "lot_b": {"code": lot_b_code, "mean_rebound_cm": round(mean_b, 4),
                      "modeled_interval_cm": [round(low_b, 4), round(high_b, 4)],
                      "inside_interval": inside_b, "distance_to_mean_cm": round(dist_b, 4)},
            "vote": vote,
        })
        per_drop.append(row)

    usable = votes["lot_a"] + votes["lot_b"]
    if usable < MIN_READINGS_FOR_VERDICT or votes["lot_a"] == votes["lot_b"]:
        recommendation = "pending"
    else:
        recommendation = "lot_a" if votes["lot_a"] > votes["lot_b"] else "lot_b"
    return {
        "method": "dual_lot_gaussian_process_vote",
        "candidate_lot_a": lot_a_code,
        "candidate_lot_b": lot_b_code,
        "drops_evaluated": len(drops),
        "votes": votes,
        "recommendation": recommendation,
        "recommended_lot": (
            lot_a_code if recommendation == "lot_a"
            else lot_b_code if recommendation == "lot_b" else None
        ),
        "drop_evidence": per_drop,
        "lot_a_training_sha256": evidence_sha(lot_a_readings),
        "lot_b_training_sha256": evidence_sha(lot_b_readings),
    }
