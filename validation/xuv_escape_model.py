import sys
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import modules.xuv_physics as _xuv  # noqa: E402
from modules.utils import nv  # noqa: E402

G = _xuv.GRAV_CONSTANT
M_EARTH = _xuv.M_EARTH_KG
R_EARTH = _xuv.R_EARTH_M
SEC_PER_GYR = _xuv.SEC_PER_GYR
EPSILON = _xuv.XUV_HEATING_EFFICIENCY
M_ENV = _xuv.ONE_BAR_ENVELOPE_KG
SOLAR_CONSTANT_W_M2 = _xuv.SOLAR_CONSTANT_W_M2
compute_t_sat = _xuv.compute_t_sat
xuv_integral = _xuv.xuv_integral
compute_mass_loss = _xuv.compute_mass_loss

__all__ = [
    "G",
    "M_EARTH",
    "R_EARTH",
    "SEC_PER_GYR",
    "EPSILON",
    "M_ENV",
    "SOLAR_CONSTANT_W_M2",
    "compute_t_sat",
    "xuv_integral",
    "compute_mass_loss",
    "expected_retention",
    "run_model",
    "sanity_check",
]


def expected_retention(s_eff, radius_earth, mass_earth, t_sat_gyr, age_gyr, age_is_imputed):
    """
    Compute atmospheric retention probability using F_bol = S_eff * S_0.
    Strictly returns NaN when incident stellar flux S_eff or T_sat is missing
    (no equilibrium temperature / Bond-albedo reconstruction fallback).
    If age is missing or imputed, marginalize over a uniform 1-10 Gyr prior.
    """
    flux_val = nv(s_eff)
    tsat_val = nv(t_sat_gyr)
    if flux_val is None or flux_val <= 0 or tsat_val is None or tsat_val <= 0:
        return np.nan

    r_val = nv(radius_earth)
    m_val = nv(mass_earth)
    # Impute missing mass or radius using rocky density approximation M = R^3
    if m_val is None and r_val is not None and r_val > 0:
        m_val = r_val ** 3
    elif r_val is None and m_val is not None and m_val > 0:
        r_val = m_val ** (1.0 / 3.0)
    elif r_val is None or m_val is None or r_val <= 0 or m_val <= 0:
        return np.nan

    def retention_from_t(t):
        dm = compute_mass_loss(flux_val, r_val, m_val, t, tsat_val)
        if dm is None:
            return np.nan
        return 1.0 / (1.0 + (dm / M_ENV))

    age_val = nv(age_gyr)
    if age_val is not None and age_val > 0 and not age_is_imputed:
        return retention_from_t(age_val)
    t_samples = np.linspace(1.0, 10.0, 100)
    retentions = [retention_from_t(t) for t in t_samples]
    return float(np.mean(retentions))


def run_model(df):
    """
    Apply the XUV model to a dataset containing incident stellar flux (S_eff).
    """
    results = []

    for _, row in df.iterrows():
        t_sat = compute_t_sat(row.get("teff"))
        s_eff = row.get("incident_stellar_flux")
        if s_eff is None:
            s_eff = row.get("flux_relative_to_earth")
        retention = expected_retention(
            s_eff=s_eff,
            radius_earth=row.get("radius_earth"),
            mass_earth=row.get("mass_earth"),
            t_sat_gyr=t_sat,
            age_gyr=row.get("age_gyr"),
            age_is_imputed=bool(row.get("age_is_imputed", False)),
        )
        results.append({
            "planet_id": row["planet_id"],
            "planet_name": row["planet_name"],
            "teff": row.get("teff"),
            "t_sat_gyr": t_sat,
            "retention_prob": retention,
        })

    return pd.DataFrame(results)


def sanity_check():
    print("--- LUGER & BARNES SANITY CHECK ---")
    s_eff = 1.0  # Earth incident flux (S_0 = 1361 W/m^2)
    r = 1.0
    m = 1.0
    age = 4.5

    # G-dwarf (Teff = 5800K)
    t_sat_g = compute_t_sat(5800)
    ret_g = expected_retention(s_eff, r, m, t_sat_g, age, False)

    # M-dwarf (Teff = 3000K)
    t_sat_m = compute_t_sat(3000)
    ret_m = expected_retention(s_eff, r, m, t_sat_m, age, False)

    print("Target: Earth-sized planet at S_eff=1.0 S_earth (1361 W/m^2), Age=4.5 Gyr")
    print(f"G-dwarf (5800K): t_sat = {t_sat_g:.2f} Gyr, Retention = {ret_g:.4e}")
    print(f"M-dwarf (3000K): t_sat = {t_sat_m:.2f} Gyr, Retention = {ret_m:.4e}")
    if ret_m < ret_g:
        print("Sanity Check PASSED: M-dwarf has strictly lower retention due to extended saturation phase.\n")
    else:
        print("Sanity Check FAILED: Model does not penalize M-dwarf correctly.\n")

if __name__ == "__main__":
    sanity_check()
    snapshot_path = Path("outputs/snapshots/latest_snapshot.csv")
    if not snapshot_path.exists():
        print(f"Snapshot not found at {snapshot_path}")
    else:
        df = pd.read_csv(snapshot_path)
        out_df = run_model(df)
        print(out_df.head(10))
        print(f"\nModel applied successfully to {len(out_df)} planets.")
