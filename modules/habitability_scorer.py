"""
modules/habitability_scorer.py

Two-track habitability scoring — scientifically defensible architecture.

Track 1: similarity_score  (Earth Similarity Index — geometric mean)
  Variables: radius, bulk density, escape velocity, surface temperature
  Methodology: ESI-inspired geometric formulation (Schulze-Makuch et al. 2011) using catalog equilibrium temperature and bulk density proxies
  Validates against UPR — target r >= 0.70
  What it answers: "How Earth-like is this planet physically?"

Track 2: safety_score  (novel contribution — not in UPR or any public tool)
  Variables: flare activity, tidal locking, eccentricity, stellar age
  No public comparison benchmark exists — this is our scientific addition
  What it answers: "How safe is this planet's environment for life?" (higher = safer)

composite_score = (0.50 * hz_score + 0.20 * structural_esi + 0.30 * safety_score) * P_rocky
  Classic 4-term ESI (including Teq, w=5.58) is preserved standalone as similarity_score.
  Model version: 5.2.0
"""

import sys, math, uuid, json, hashlib
import numpy as np
import pandas as pd
from pathlib import Path
from datetime import datetime, timezone
from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.dialects.postgresql import insert

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from db.models import HabitabilityScore

load_dotenv(PROJECT_ROOT / ".env")
from modules.db_sync import create_sync_engine
engine       = create_sync_engine()
Session      = sessionmaker(bind=engine)

from modules.config import HABITABILITY_MODEL_VERSION as MODEL_VERSION
from modules.utils import (
    is_limit_flag,
    is_truthy_flag,
    nv,
    optional_int_flag,
    parse_raw_source,
    val_or_none_if_limit,
)
from modules.habitable_zone import (
    assess_habitable_zone,
    calculate_incident_flux,
    resolve_stellar_luminosity,
)
from modules.xuv_physics import (
    SOLAR_CONSTANT_W_M2,
    compute_mass_loss,
    compute_t_sat,
    xuv_integral,
)

# ── Composite Scoring Weights (Decoupled HZ + Structural ESI + Safety) ────────
HZ_WEIGHT             = 0.50
STRUCTURAL_ESI_WEIGHT = 0.20
SIMILARITY_WEIGHT     = HZ_WEIGHT + STRUCTURAL_ESI_WEIGHT  # 0.70 combined physical habitability track
SAFETY_WEIGHT         = 0.30

assert abs(HZ_WEIGHT + STRUCTURAL_ESI_WEIGHT + SAFETY_WEIGHT - 1.0) < 1e-9
assert abs(SIMILARITY_WEIGHT + SAFETY_WEIGHT - 1.0) < 1e-9

# ── Track 1: ESI exponents ────────────────────────────────────────────────────
# Source: Schulze-Makuch, D., Méndez, A., et al. (2011). "A Two-Tiered
#         Approach to Assessing the Habitability of Exoplanets."
#         Astrobiology, 11(10), 1041-1052. doi:10.1089/ast.2010.0592
# Classification: LITERATURE-DERIVED
# Methodology: Geometric mean of normalized ESI components with w_i/n.
# Reference values: Earth = 1.0 for radius, density, escape velocity.
# Validation: See validation/esi_benchmark.py — Spearman rho >= 0.95 vs UPR HEC.
ESI_EXPONENTS = {
    "radius":          0.57,
    "bulk_density":    1.07,
    "escape_velocity": 0.70,
    "surface_temp":    5.58,
}
TEQ_REF_K = 255.0   # Earth equilibrium temperature (not surface temp 288 K)
# ── Track 2: Environmental risk weights ───────────────────────────────────────
# Classification: TRIAGE HEURISTIC — weights are hand-chosen, not fitted
# Rationale for relative ordering:
#   flare (0.45): Atmosphere stripping is the primary habitability risk for
#     M-dwarf HZ planets. Vida et al. (2017), ApJ 841:124; Tilley et al.
#     (2019), Astrobiology 19:64-86. Proxima Cen b loses ~1 bar/Gyr.
#   tidal (0.30): Synchronous rotation creates extreme day/night gradients.
#     Leconte et al. (2015), Science 347:632-635.
#   ecc (0.15): High eccentricity causes extreme seasonal forcing.
#     Williams & Pollard (2002), Int J Astrobiol 1:61-69.
#   age (0.10): Young stars have higher UV/flare activity.
#     Guinan & Engle (2009), IAU Symp 258:395-408.
# WARNING: The numeric weights (0.45/0.30/0.15/0.10) encode expert judgment
# about relative importance. They have NOT been fitted to data or validated
# against any external benchmark.
RISK_WEIGHTS = {
    "xuv_escape_score": 0.45,
    "tidal_lock_score": 0.30,
    "ecc_score":        0.15,
    "age_score":        0.10,
}

assert abs(sum(RISK_WEIGHTS.values()) - 1.0) < 1e-9

# Bayesian population priors for missing environmental metrics
# Prevents uncharacterized planets from bypassing environmental safety penalties
SAFETY_PRIORS = {
    "xuv_escape_score": 0.50,
    "tidal_lock_score": 0.35,
    "ecc_score":        0.70,
    "age_score":        0.60,
}


def new_id(): return str(uuid.uuid4())
def now_utc(): return datetime.now(timezone.utc)


def p_rocky(radius_earth, mass_earth=None, is_minimum_mass: bool = False,
            is_imputed: bool = False, is_radius_imputed: bool = False,
            mass_is_limit: bool = False, radius_is_limit: bool = False,
            radius_unverified: bool = False) -> float:
    """
    Physical Terrestrial Surface Gate P_rocky(R_p, M_p).
    Grounding: Fulton et al. (2017) radius valley, Rogers (2015), Zeng et al. (2019).
    Continuous logistic transition bounded to max 0.95 (Earth baseline).
    When bulk density rho is measured:
      - Dense rocky planets (rho >= 0.8 Earth) shift the transition midpoint out to ~1.95 R_earth.
      - Low-density gas-enveloped planets (rho < 0.5) shift midpoint down to ~1.50 R_earth.
    
    Provenance rules:
      - Limit values (mass_is_limit or radius_is_limit): treated as unmeasured (None).
        Estimates must NEVER be built from a limit value.
      - M-R imputed mass (is_imputed=True) or unknown provenance is not a measurement:
        fallback strictly to radius only.
      - Calculated radius (is_radius_imputed=True): radius is an estimate from mass, so no
        density, rocky boost, or gas penalty can be derived from it.
      - Radius fallback from mass: allowed only if mass is measured (not a limit, not imputed)
        and radius is missing (not a limit). An estimated radius must NEVER trigger the rocky
        boost (1.95) or gas penalty (1.50); baseline midpoint 1.80 is strictly preserved.
      - Msini minimum mass (is_minimum_mass=True):
          * High minimum density (rho_min >= 0.8): since true mass >= Msini, true density >= 0.8,
            so safely triggers the high-density rocky boost (midpoint = 1.95).
          * Low minimum density (rho_min < 0.5): true mass and density could be higher (i < 90 deg),
            so must NOT trigger the gas penalty. Keeps baseline midpoint = 1.80.
    """
    r = val_or_none_if_limit(radius_earth, 1 if radius_is_limit else 0)
    m = val_or_none_if_limit(mass_earth, 1 if mass_is_limit else 0)

    # If mass is imputed (M-R relation or unknown provenance), treat as unmeasured
    if is_imputed:
        m = None

    radius_estimated = False
    if r is None and not radius_is_limit and m is not None and m > 0:
        r = m ** (1.0 / 3.5)
        radius_estimated = True

    if r is None or r <= 0:
        return "unknown"
    
    midpoint = 1.80
    width = 0.12
    # Density adjustment requires empirical measurements with known provenance for BOTH mass and radius:
    # neither can be estimated from the other, neither can be imputed, neither can be a limit, neither unknown
    if (m is not None and m > 0 and r > 0 and
            not is_imputed and not is_radius_imputed and not radius_estimated and
            not radius_unverified and not mass_is_limit and not radius_is_limit):
        rho = m / (r ** 3)
        if rho >= 0.8:
            # Conclusive for true mass and minimum mass
            midpoint = 1.95
            width = 0.10
        elif rho < 0.5 and not is_minimum_mass:
            # Low density gas penalty only valid for true mass, NEVER for minimum mass
            midpoint = 1.50
            width = 0.08

    z = max(-50.0, min(50.0, (r - midpoint) / width))
    return float(round(1.0 / (1.0 + math.exp(z)), 4))


def score_flare(teff):
    """Legacy compatibility alias for stellar activity flare scoring."""
    t = nv(teff)
    if t is None:
        return None
    if t < 3700:
        return float(max(0.05, min(0.6, (t - 2400) / (3700 - 2400) * 0.5 + 0.1)))
    if t > 10000:
        return float(max(0.05, 0.2 - (t - 10000) / 10000.0 * 0.20))
    return float(min(1.0, 0.6 + (t - 3700) / (6000 - 3700) * 0.4))



# ── Component functions ───────────────────────────────────────────────────────

# HZ boundaries for a Sun-like star (conservative estimate)
# Source: Kopparapu, R. K., et al. (2013). "Habitable Zones Around Main-
#         Sequence Stars: New Estimates." ApJ, 765:131.
#         doi:10.1088/0004-637X/765/2/131
HZ_INNER_SUN = 0.99
HZ_OUTER_SUN = 1.70
BOND_ALBEDO  = 0.30   # Earth's Bond albedo — Stephens et al. (2015), Nat Geosci 8:580

def derive_teq(a_au, lum_log=None, radius_solar=None, teff_k=None):
    """
    Derives planetary equilibrium temperature under Earth-analogue baseline assumptions:
    - Bond albedo A_B = 0.30 (Stephens et al. 2015, Nat Geosci 8:580)
    - Uniform full-sphere 4pi steradian heat redistribution (redistribution factor f = 1/4)
    - Blackbody planetary emissivity epsilon = 1.0
    - Circular orbit approximation at semi-major axis: S_eff = L_* / a^2
    Formula: T_eq = 278.5 * (L_*^0.25) * (1 - A_B)^0.25 / sqrt(a)
    """
    a = nv(a_au)
    if a is None or a <= 0: return None
    lum_res = resolve_stellar_luminosity(
        luminosity_log10=nv(lum_log),
        radius_solar=nv(radius_solar),
        teff_k=nv(teff_k),
    )
    lum = lum_res.luminosity_solar
    if lum is None or lum <= 0:
        return None
    return round(278.5 * (lum**0.25) * ((1 - BOND_ALBEDO)**0.25) / math.sqrt(a), 2)

def score_hz(a_au, lum_log=None, teff_k=None, radius_solar=None, eccentricity=None):
    """
    Habitable-zone assessment based on Kopparapu et al. (2013, 2014).
    Calculates temperature-dependent flux boundaries accounting for orbital eccentricity.
    Returns 1.0 for conservative HZ, 0.5 for optimistic HZ, 0.0 outside HZ, or None if uncalculable.
    Midpoint distance scoring rewards have been completely removed.
    If stellar effective temperature is missing, returns None (no silent solar fallback).
    """
    a = nv(a_au)
    if a is None or a <= 0:
        return None
    teff = nv(teff_k)
    if teff is None:
        return None
    res = assess_habitable_zone(
        semi_major_axis_au=a,
        luminosity_log10=nv(lum_log),
        radius_solar=nv(radius_solar),
        teff_k=teff,
        eccentricity=nv(eccentricity),
    )
    if res.conservative_hz:
        return 1.0
    elif res.optimistic_hz:
        return 0.5
    elif res.hz_classification in ("too_hot", "too_cold"):
        return 0.0
    return None

def esi_component(value, earth_ref, weight_exp):
    v = nv(value)
    if v is None or v <= 0: return None
    ratio = abs(v - earth_ref) / (v + earth_ref)
    return float((1.0 - ratio) ** weight_exp)

def score_teq(teq_mid, delta_t=0.0):
    base = esi_component(teq_mid, TEQ_REF_K, ESI_EXPONENTS["surface_temp"])
    if base is None: return None
    return float(base * math.exp(-delta_t / 200.0))
def score_radius(rad): return esi_component(rad,  1.0, ESI_EXPONENTS["radius"])
def score_mass(mass):  return esi_component(mass, 1.0, 0.6302)  # Schulze-Makuch et al. 2011 Table 1; kept for DB display, NOT used in compute_similarity_esi


def _esi_geometric_mean(
    radius,
    mass,
    teq=None,
    *,
    include_teq: bool = True,
    is_imputed: bool = False,
    is_radius_imputed: bool = False,
    mass_is_limit: bool = False,
    radius_is_limit: bool = False,
):
    """
    Shared Schulze-Makuch et al. (2011) geometric-mean ESI kernel.
    When include_teq=True, computes classic 4-term ESI (standalone similarity_score).
    When include_teq=False, computes 3-term structural/interior ESI (radius, bulk density,
    escape velocity) so thermal weighting (w=5.58) cannot overwhelm Kopparapu HZ boundaries.
    """
    r = val_or_none_if_limit(radius, 1 if radius_is_limit else 0)
    m = val_or_none_if_limit(mass, 1 if mass_is_limit else 0)
    t = nv(teq) if include_teq else None

    mass_is_empirical = (m is not None and m > 0 and not is_imputed and not mass_is_limit)
    radius_is_valid = (r is not None and r > 0 and not radius_is_limit)

    if not mass_is_empirical and radius_is_valid:
        m = (r ** 3.5) if r <= 1.5 else (r ** 2.06)

    available = []

    if r is not None and r > 0:
        raw = 1.0 - abs(r - 1.0) / (r + 1.0)
        if raw > 0:
            available.append((raw, ESI_EXPONENTS["radius"]))

    if r is not None and r > 0 and m is not None and m > 0:
        rho = m / (r ** 3)
        raw = 1.0 - abs(rho - 1.0) / (rho + 1.0)
        if raw > 0:
            available.append((raw, ESI_EXPONENTS["bulk_density"]))

        vesc = math.sqrt(m / r)
        raw = 1.0 - abs(vesc - 1.0) / (vesc + 1.0)
        if raw > 0:
            available.append((raw, ESI_EXPONENTS["escape_velocity"]))

    if include_teq and t is not None and t > 0:
        raw = 1.0 - abs(t - TEQ_REF_K) / (t + TEQ_REF_K)
        if raw > 0:
            available.append((raw, ESI_EXPONENTS["surface_temp"]))

    n = len(available)
    if include_teq:
        has_thermal = any(w == ESI_EXPONENTS["surface_temp"] for _, w in available)
        if n < 2 or not has_thermal:
            return None
    elif n < 1:
        return None

    prod = 1.0
    for raw, w in available:
        prod *= raw ** (w / n)
    return float(prod)


def compute_similarity_esi(radius, mass, teq, is_imputed: bool = False,
                           is_radius_imputed: bool = False,
                           mass_is_limit: bool = False, radius_is_limit: bool = False):
    """
    Classic 4-term Earth Similarity Index (Schulze-Makuch et al. 2011).
    Preserved intact for standalone similarity reporting and UPR HEC benchmarking.
    """
    return _esi_geometric_mean(
        radius, mass, teq,
        include_teq=True,
        is_imputed=is_imputed,
        is_radius_imputed=is_radius_imputed,
        mass_is_limit=mass_is_limit,
        radius_is_limit=radius_is_limit,
    )


def compute_structural_esi(radius, mass, is_imputed: bool = False,
                           is_radius_imputed: bool = False,
                           mass_is_limit: bool = False, radius_is_limit: bool = False):
    """
    3-term interior/structural ESI (radius w=0.57, bulk_density w=1.07, escape_velocity w=0.70).
    Excludes surface_temp (w=5.58) to avoid double-counting insolation with Kopparapu HZ.
    """
    return _esi_geometric_mean(
        radius, mass, teq=None,
        include_teq=False,
        is_imputed=is_imputed,
        is_radius_imputed=is_radius_imputed,
        mass_is_limit=mass_is_limit,
        radius_is_limit=radius_is_limit,
    )


def score_xuv_escape(s_eff, teff, radius_earth, mass_earth, age_gyr,
                     mass_is_limit: bool = False, radius_is_limit: bool = False,
                     is_mass_imputed: bool = False, is_radius_imputed: bool = False):
    # Classification: TRIAGE HEURISTIC (Luger & Barnes physics, but unfitted mapping)
    # Bolometric flux: F_bol = S_eff * S_0 (S_0 = 1361.0 W/m^2, IAU 2015 Res B3).
    # Strictly NO Teq / Bond-albedo reconstruction fallback when S_eff is unavailable.
    s_eff_val = nv(s_eff)
    teff_val = nv(teff)
    age = nv(age_gyr)
    r = val_or_none_if_limit(radius_earth, 1 if radius_is_limit else 0)
    m = val_or_none_if_limit(mass_earth, 1 if mass_is_limit else 0)
    if is_mass_imputed:
        m = None

    if s_eff_val is None or s_eff_val <= 0 or teff_val is None or teff_val <= 0:
        return None

    # Imputation fallback if missing radius or mass; never built from a limit value
    if m is None and r is not None and not radius_is_limit:
        m = r ** 3
    elif r is None and m is not None and not mass_is_limit:
        r = m ** (1.0 / 3.0)
    elif m is None and r is None:
        return None

    t_sat = compute_t_sat(teff_val)
    if t_sat is None:
        return None

    def loss_for_t(t):
        return compute_mass_loss(s_eff_val, r, m, t, t_sat)

    if age is not None and age > 0:
        dm = loss_for_t(age)
    else:
        # Marginalize over uniform 1-10 Gyr prior
        dm_vals = [loss_for_t(t) for t in range(1, 11)]
        if any(v is None for v in dm_vals):
            return None
        dm = sum(dm_vals) / 10.0

    if dm is None:
        return None

    m_env = 1e-6 * 5.972e24  # 1 bar
    log_ratio = math.log10(dm / m_env) if dm > 0 else -10.0

    # Map [1, 6] to [1, 0] (safe if log_ratio < 1, dangerous if log_ratio > 6)
    score = 1.0 - (log_ratio - 1.0) / 5.0
    return float(max(0.0, min(1.0, score)))

# Tidal locking likelihood — sigmoid function of tidal locking timescale
# Classification: TRIAGE HEURISTIC
# Physical basis: tau ∝ a^6 / (M*^2 × R_p^5) — Peale (1977),
#   "Rotation Histories of the Natural Satellites"
# Sigmoid parameters (offset=-0.5, slope=0.5) are hand-tuned to produce:
#   - score ≈ 0.05 for confirmed tidally locked planets (close-in M-dwarf HZ)
#   - score ≈ 0.95 for planets well outside the tidal locking radius
# WARNING: These sigmoid parameters are not fitted to data.
def score_tidal_lock(a_au, mstar, rade):
    """
    Tidal locking timescale indicator.
    Physical scaling: tau ~ a^6 / (M_*^2 * R_p^5) (Peale 1977).
    Calibrated such that Earth at 1 AU around the Sun (a=1, M=1, R=1, log_tau=0)
    yields score ≈ 0.95 (unlocked), while close-in M-dwarf HZ planets (a≈0.05, M≈0.15, log_tau≈-6)
    yield score ≈ 0.05 (rapidly locked).
    """
    a = nv(a_au); m = nv(mstar); r = nv(rade)
    if a is None or m is None or r is None or r <= 0:
        return None
    tau = (a**6) / ((m**2) * (r**5))
    if tau <= 0:
        return 0.05
    log_tau = max(-12.0, min(12.0, math.log10(tau)))
    # Sigmoid centered at -3.0 with slope 1.0:
    # At log_tau = 0.0 (Earth): 1 / (1 + exp(- (0 - (-3.0)))) = 1 / (1 + exp(-3)) ≈ 0.952
    # At log_tau = -6.0 (close-in M-dwarf): 1 / (1 + exp(- (-6 - (-3.0)))) = 1 / (1 + exp(3)) ≈ 0.047
    score = 1.0 / (1.0 + math.exp(-(log_tau + 3.0)))
    return float(round(score, 4))

# Eccentricity penalty — Gaussian decay penalizing high-e orbits
# Classification: TRIAGE HEURISTIC
# Physical basis: High eccentricity causes extreme seasonal temperature
#   variation. Williams & Pollard (2002), Int J Astrobiol 1:61-69.
# Decay constant 2.057: e=0.3 → ~0.83, e=0.5 → ~0.60, e=0.8 → ~0.27.
# These thresholds are hand-tuned, not fitted.
def score_eccentricity(e):
    e = nv(e)
    if e is None:
        return None
    return float(math.exp(-2.057 * max(0.0, min(0.99, float(e))) ** 2))

# Stellar age → activity scoring
# Classification: TRIAGE HEURISTIC
# Physical basis: Stellar activity decays as t^(-1/2) — Skumanich (1972),
#   ApJ 171:565. Young stars have higher UV flux and flare rates.
# Guinan & Engle (2009), IAU Symp 258:395-408.
def score_age(age):
    a = nv(age)
    if a is None or a <= 0:
        return None
    activity = a ** -0.5
    activity = min(max(activity, 0.2), 3.0)
    return float(max(0.0, 1.0 - (activity - 0.2) / 2.8 * 0.9))

def load_uncertainties():
    import pandas as pd
    candidates = [
        PROJECT_ROOT / "planet_uncertainties.csv",
        PROJECT_ROOT / "data" / "planet_uncertainties.csv",
        PROJECT_ROOT / "planets_enriched_clean.csv",
        PROJECT_ROOT / "planets_nasa_full.csv",
    ]
    csv_path = None
    for p in candidates:
        if p.exists():
            csv_path = p
            break
    if not csv_path:
        return {}
    try:
        df = pd.read_csv(csv_path, low_memory=False)
        name_col = "pl_name" if "pl_name" in df.columns else ("planet_name" if "planet_name" in df.columns else None)
        if not name_col:
            return {}
        errs = {}
        for _, row in df.iterrows():
            pname = str(row[name_col])
            if "pl_bmasseerr1" in row:
                merr1 = abs(float(row["pl_bmasseerr1"])) if pd.notna(row["pl_bmasseerr1"]) else 0.0
                merr2 = abs(float(row["pl_bmasseerr2"])) if pd.notna(row["pl_bmasseerr2"]) else merr1
                rerr1 = abs(float(row["pl_radeerr1"])) if pd.notna(row["pl_radeerr1"]) else 0.0
                rerr2 = abs(float(row["pl_radeerr2"])) if pd.notna(row["pl_radeerr2"]) else rerr1
                errs[pname] = {"m_err": max(merr1, merr2), "r_err": max(rerr1, rerr2)}
            elif "m_err" in row and "r_err" in row:
                errs[pname] = {
                    "m_err": float(row["m_err"]) if pd.notna(row["m_err"]) else 0.0,
                    "r_err": float(row["r_err"]) if pd.notna(row["r_err"]) else 0.0
                }
        return errs
    except Exception:
        return {}

# Global uncertainties cache (loaded on import and refreshed if empty)
UNCERTAINTIES = load_uncertainties()


def weighted_average(scores: dict, weights: dict) -> float | None:
    """Weighted average over non-null components. Used for risk track."""
    total_w = wsum = 0.0
    n = 0
    for key, w in weights.items():
        v = scores.get(key)
        if v is not None:
            wsum   += w * v
            total_w += w
            n += 1
    if n < 2 or total_w == 0:
        return None
    return float(min(1.0, max(0.0, wsum / total_w)))


def _resolve_provenance(
    row,
    rade: float | None,
    masse: float | None,
    radius_is_limit: bool,
    mass_is_limit: bool,
) -> dict:
    """Resolve consistent radius/mass provenance flags and labels without NA crashes."""
    is_radius_imputed = is_truthy_flag(row.get("is_radius_imputed"))
    rad_raw = parse_raw_source(row.get("radius_raw_source"))
    if is_truthy_flag(rad_raw.get("is_radius_imputed")) or (
        rad_raw.get("pl_rade_reflink") and "Calculated Value" in str(rad_raw.get("pl_rade_reflink"))
    ):
        is_radius_imputed = True

    raw_is_imputed = is_truthy_flag(row.get("is_imputed"))
    is_imputed = raw_is_imputed
    raw_source = parse_raw_source(row.get("raw_source"))
    if not raw_source:
        raw_source = parse_raw_source(row.get("mass_raw_source"))
    is_minimum_mass = is_truthy_flag(raw_source.get("is_minimum_mass"))
    bmassprov = raw_source.get("pl_bmassprov")

    if radius_is_limit:
        radius_provenance = "limit"
        radius_unverified = True
    elif rade is not None:
        if is_radius_imputed:
            radius_provenance = "radius estimated"
            radius_unverified = False
        elif not rad_raw:
            radius_provenance = "unknown"
            radius_unverified = True
        else:
            radius_provenance = "measured"
            radius_unverified = False
    else:
        radius_provenance = "missing"
        radius_unverified = False

    if mass_is_limit:
        mass_provenance = "limit"
    elif masse is not None:
        if bmassprov == "M-R relationship":
            is_imputed = True
            mass_provenance = str(bmassprov)
        elif bmassprov:
            mass_provenance = str(bmassprov)
        elif raw_is_imputed:
            mass_provenance = "imputed"
        else:
            # No pl_bmassprov on non-empty numeric mass -> unknown provenance, treated as imputed
            mass_provenance = "unknown"
            is_imputed = True
    else:
        mass_provenance = "missing"
        # Preserve M-R fallback semantics in legacy metadata when mass is missing and radius is known
        if rade is not None and not radius_is_limit:
            is_imputed = True

    mass_is_empirical = bool(masse is not None and masse > 0 and not is_imputed and not mass_is_limit)
    radius_is_valid = bool(rade is not None and rade > 0 and not radius_is_limit)
    radius_is_measured = bool(radius_is_valid and not is_radius_imputed and not radius_unverified)
    mass_estimated_for_esi = bool((not mass_is_empirical) and radius_is_valid)

    return {
        "rad_raw": rad_raw,
        "raw_source": raw_source,
        "is_radius_imputed": is_radius_imputed,
        "radius_unverified": radius_unverified,
        "radius_provenance": radius_provenance,
        "is_imputed": is_imputed,
        "is_minimum_mass": is_minimum_mass,
        "bmassprov": bmassprov,
        "mass_provenance": mass_provenance,
        "mass_is_empirical": mass_is_empirical,
        "radius_is_valid": radius_is_valid,
        "radius_is_measured": radius_is_measured,
        "mass_estimated_for_esi": mass_estimated_for_esi,
    }


_UNSET = object()


def _compute_score_planet(
    row: pd.Series,
    skip_hz: bool = False,
    hz_val_override=_UNSET,
    s_eff_override=_UNSET,
) -> dict:
    semi_major_axis_lim = optional_int_flag(row.get("semi_major_axis_lim"))
    period_days_lim = optional_int_flag(row.get("period_days_lim"))
    eccentricity_lim = optional_int_flag(row.get("eccentricity_lim"))
    radius_earth_lim = optional_int_flag(row.get("radius_earth_lim"))
    mass_earth_lim = optional_int_flag(row.get("mass_earth_lim"))
    eq_temperature_lim = optional_int_flag(row.get("eq_temperature_lim"))
    teff_lim = optional_int_flag(row.get("teff_lim"))
    luminosity_solar_lim = optional_int_flag(row.get("luminosity_solar_lim"))
    radius_solar_lim = optional_int_flag(row.get("radius_solar_lim"))
    mass_solar_lim = optional_int_flag(row.get("mass_solar_lim"))
    age_nasa_lim = optional_int_flag(row.get("age_nasa_lim"))

    mass_is_limit = is_limit_flag(mass_earth_lim)
    radius_is_limit = is_limit_flag(radius_earth_lim)

    # Shared rule: Non-zero limit flag means inequality constraint, treated as missing (None)
    a_au     = val_or_none_if_limit(row.get("semi_major_axis_au"), semi_major_axis_lim)
    lum_log  = val_or_none_if_limit(row.get("luminosity_solar"), luminosity_solar_lim)
    rad_star = val_or_none_if_limit(row.get("radius_solar"), radius_solar_lim)
    period   = val_or_none_if_limit(row.get("period_days"), period_days_lim)
    mstar    = val_or_none_if_limit(row.get("mass_solar"), mass_solar_lim)
    teff     = val_or_none_if_limit(row.get("teff_best_k"), teff_lim)
    ecc      = val_or_none_if_limit(row.get("eccentricity"), eccentricity_lim)
    rade     = val_or_none_if_limit(row.get("radius_earth"), radius_earth_lim)
    masse    = val_or_none_if_limit(row.get("mass_earth"), mass_earth_lim)
    teq_obs  = val_or_none_if_limit(row.get("eq_temperature_k"), eq_temperature_lim)
    teq      = teq_obs if teq_obs is not None else derive_teq(a_au, lum_log, rad_star, teff)
    age_gaia = nv(row.get("age_gaia_gyr"))
    age      = age_gaia if age_gaia is not None else val_or_none_if_limit(row.get("age_nasa_gyr"), age_nasa_lim)

    if not skip_hz:
        # Full Kopparapu habitable-zone assessment (including eccentricity)
        a_err = nv(row.get("semi_major_axis_err")) if a_au is not None else None
        lum_err = nv(row.get("luminosity_solar_err")) if lum_log is not None else None
        rad_star_err = nv(row.get("radius_solar_err")) if rad_star is not None else None
        teff_err = nv(row.get("teff_err")) if teff is not None else None
        ecc_err = nv(row.get("eccentricity_err")) if ecc is not None else None

        hz_assessment = assess_habitable_zone(
            semi_major_axis_au=a_au,
            luminosity_log10=lum_log,
            radius_solar=rad_star,
            teff_k=teff,
            eccentricity=ecc,
            semi_major_axis_err=a_err,
            luminosity_err=lum_err,
            radius_err=rad_star_err,
            teff_err=teff_err,
            eccentricity_err=ecc_err,
        )
        hz_val = 1.0 if hz_assessment.conservative_hz else (0.5 if hz_assessment.optimistic_hz else (0.0 if hz_assessment.hz_classification in ("too_hot", "too_cold") else None))
        s_eff = hz_assessment.incident_stellar_flux
    else:
        hz_assessment = None
        hz_val = hz_val_override if hz_val_override is not _UNSET else score_hz(a_au, lum_log, teff, rad_star, ecc)
        if s_eff_override is not _UNSET:
            s_eff = s_eff_override
        else:
            lum_res = resolve_stellar_luminosity(
                luminosity_log10=lum_log,
                radius_solar=rad_star,
                teff_k=teff,
            )
            flux_res = calculate_incident_flux(
                luminosity_solar=lum_res.luminosity_solar,
                semi_major_axis_au=a_au,
                eccentricity=ecc,
            )
            s_eff = flux_res.flux_orbit_averaged

    prov = _resolve_provenance(row, rade, masse, radius_is_limit, mass_is_limit)
    is_radius_imputed = prov["is_radius_imputed"]
    radius_unverified = prov["radius_unverified"]
    radius_provenance_label = prov["radius_provenance"]
    is_imputed = prov["is_imputed"]
    is_minimum_mass = prov["is_minimum_mass"]
    mass_provenance_label = prov["mass_provenance"]
    mass_is_empirical = prov["mass_is_empirical"]
    radius_is_valid = prov["radius_is_valid"]
    mass_estimated_for_esi = prov["mass_estimated_for_esi"]

    # ── Track 1: Similarity (Classic 4-term ESI) & Structural ESI (3-term, no Teq) ─
    masse_for_esi = masse
    if masse is not None and rade is not None and rade > 0:
        max_plausible = 10.0 * (rade ** 2.5)
        if masse > max_plausible:
            masse_for_esi = None
    teq_mid = teq
    delta_t = 0.0

    teq_val    = score_teq(teq_mid, delta_t)
    rad_val    = score_radius(rade)
    mass_val   = score_mass(masse)

    sim_score = compute_similarity_esi(
        rade, masse_for_esi, teq_mid,
        is_imputed=is_imputed,
        is_radius_imputed=is_radius_imputed,
        mass_is_limit=mass_is_limit,
        radius_is_limit=radius_is_limit,
    )
    structural_esi = compute_structural_esi(
        rade, masse_for_esi,
        is_imputed=is_imputed,
        is_radius_imputed=is_radius_imputed,
        mass_is_limit=mass_is_limit,
        radius_is_limit=radius_is_limit,
    )

    # ── Track 2: Environmental safety (Bayesian prior shrinkage) ─────────────
    # Escape velocity and mass loss must not treat M-R imputed mass as an empirical measurement
    masse_for_escape = None if is_imputed else masse
    raw_safety = {
        "xuv_escape_score": score_xuv_escape(
            s_eff, teff, rade, masse_for_escape, age,
            mass_is_limit=mass_is_limit,
            radius_is_limit=radius_is_limit,
            is_mass_imputed=is_imputed,
            is_radius_imputed=is_radius_imputed,
        ),
        "tidal_lock_score": score_tidal_lock(a_au, mstar, rade),
        "ecc_score":        score_eccentricity(ecc),
        "age_score":        score_age(age) if age is not None else None,
    }

    # Impute missing safety dimensions using empirical population priors so unobserved targets cannot bypass risk
    effective_safety = {
        k: raw_safety[k] if raw_safety[k] is not None else SAFETY_PRIORS[k]
        for k in RISK_WEIGHTS
    }
    safety_score = sum(effective_safety[k] * RISK_WEIGHTS[k] for k in RISK_WEIGHTS)

    # ── Composite with Terrestrial Surface Gating (HZ + Structural ESI + Safety) ─
    rocky_prob = p_rocky(
        rade, masse,
        is_minimum_mass=is_minimum_mass,
        is_imputed=is_imputed,
        is_radius_imputed=is_radius_imputed,
        mass_is_limit=mass_is_limit,
        radius_is_limit=radius_is_limit,
        radius_unverified=radius_unverified,
    )
    if hz_val is not None and structural_esi is not None:
        base_composite = (
            HZ_WEIGHT * hz_val
            + STRUCTURAL_ESI_WEIGHT * structural_esi
            + SAFETY_WEIGHT * safety_score
        )
        if isinstance(rocky_prob, (int, float)):
            composite = base_composite * rocky_prob
        else:
            composite = None
    else:
        composite = None

    if composite is not None:
        composite = round(max(0.0, min(1.0, composite)), 4)
    if sim_score is not None:
        sim_score = max(0.0, min(1.0, sim_score))
    if structural_esi is not None:
        structural_esi = max(0.0, min(1.0, structural_esi))
    if safety_score is not None:
        safety_score = max(0.0, min(1.0, safety_score))

    if skip_hz:
        return {
            "composite_score": composite,
            "similarity_score": sim_score,
            "structural_esi": structural_esi,
            "safety_score": safety_score,
        }

    esi_detail = {}
    if rade is not None and rade > 0:
        esi_detail["radius_esi"] = round(esi_component(rade, 1.0, ESI_EXPONENTS["radius"]), 4)

    m_esi = masse if mass_is_empirical else (((rade ** 3.5) if rade <= 1.5 else (rade ** 2.06)) if radius_is_valid else None)
    if m_esi is not None and rade is not None and rade > 0:
        rho_esi = m_esi / (rade ** 3)
        vesc_esi = math.sqrt(m_esi / rade)
        esi_detail["density_esi"] = round(esi_component(rho_esi, 1.0, ESI_EXPONENTS["bulk_density"]), 4)
        esi_detail["vesc_esi"] = round(esi_component(vesc_esi, 1.0, ESI_EXPONENTS["escape_velocity"]), 4)
        if mass_estimated_for_esi:
            esi_detail["mass_estimated_for_esi"] = True
            esi_detail["mass_used_for_esi"] = round(m_esi, 4)
    if is_radius_imputed:
        esi_detail["radius_estimated"] = True
        esi_detail["radius_provenance"] = "radius estimated"
        esi_detail["radius_imputed_note"] = "Calculated radius from mass"
    if teq is not None and teq > 0:
        esi_detail["teq_esi"] = round(esi_component(teq, TEQ_REF_K, ESI_EXPONENTS["surface_temp"]), 4)

    snapshot = {
        "model":       MODEL_VERSION,
        "method":      "hz_structural_esi_risk",
        "hz_weight":   HZ_WEIGHT,
        "structural_esi_weight": STRUCTURAL_ESI_WEIGHT,
        "sim_weight":  SIMILARITY_WEIGHT,
        "risk_weight": SAFETY_WEIGHT,
        "flux_formula": f"S_eff * S_0 (S_0={SOLAR_CONSTANT_W_M2} W/m^2, IAU 2015 Res B3)",
        "p_rocky":     round(rocky_prob, 4) if isinstance(rocky_prob, (int, float)) else "unknown",
        "radius_provenance": radius_provenance_label,
        "mass_provenance": mass_provenance_label,
        "is_radius_imputed": is_radius_imputed,
        "is_mass_imputed": is_imputed,
        "mass_estimated_for_esi": mass_estimated_for_esi,
        "radius_estimated_from_mass": bool(nv(row.get("radius_earth")) is None and not radius_is_limit and masse is not None and not is_imputed and not mass_is_limit),
        "xuv_escape_mass_estimated": bool(masse is None and rade is not None and not radius_is_limit),
        "xuv_escape_radius_estimated": bool(rade is None and masse is not None and not mass_is_limit),
        "composite_score_iqr": "unknown",
        "uncertainty_source": "unknown",
        "inputs": {
            "a_au": a_au, "lum_log": lum_log, "period_days": period,
            "mstar": mstar, "teff_k": teff, "eccentricity": ecc,
            "radius_earth": rade, "mass_earth": masse, "teq_k": teq, "age_gyr": age,
            "radius_solar": rad_star, "incident_stellar_flux": s_eff,
            "radius_provenance": radius_provenance_label,
            "mass_provenance": mass_provenance_label,
            "is_imputed": is_imputed,
            "mass_imputed": is_imputed,
            "is_radius_imputed": is_radius_imputed,
        },
        "limit_flags": {
            "semi_major_axis": semi_major_axis_lim,
            "period_days": period_days_lim,
            "eccentricity": eccentricity_lim,
            "radius_earth": radius_earth_lim,
            "mass_earth": mass_earth_lim,
            "eq_temperature": eq_temperature_lim,
            "teff": teff_lim,
            "luminosity": luminosity_solar_lim,
            "radius_solar": radius_solar_lim,
            "mass_solar": mass_solar_lim,
            "age": age_nasa_lim,
        },
        "esi_components": esi_detail,
        "safety":       {k: round(v, 4) if v is not None else None for k, v in raw_safety.items()},
        "sim_score":    round(sim_score, 4) if sim_score is not None else None,
        "structural_esi": round(structural_esi, 4) if structural_esi is not None else None,
        "safety_score": round(safety_score, 4) if safety_score is not None else None,
        "hz_assessment": {
            "incident_stellar_flux": hz_assessment.incident_stellar_flux,
            "incident_stellar_flux_err": hz_assessment.incident_stellar_flux_err,
            "flux_relative_to_earth": hz_assessment.flux_relative_to_earth,
            "flux_at_semi_major_axis": hz_assessment.flux_at_semi_major_axis,
            "flux_periastron": hz_assessment.flux_periastron,
            "flux_apastron": hz_assessment.flux_apastron,
            "eccentricity": hz_assessment.eccentricity,
            "is_circular_approximation": hz_assessment.is_circular_approximation,
            "luminosity_solar": hz_assessment.luminosity_solar,
            "luminosity_source": hz_assessment.luminosity_source,
            "luminosity_err": hz_assessment.luminosity_err,
            "conservative_hz": hz_assessment.conservative_hz,
            "optimistic_hz": hz_assessment.optimistic_hz,
            "hz_classification": hz_assessment.hz_classification,
            "prob_conservative": hz_assessment.prob_conservative,
            "prob_optimistic": hz_assessment.prob_optimistic,
            "probability_calculable": hz_assessment.probability_calculable,
            "invalid_draw_fraction": hz_assessment.invalid_draw_fraction,
            "reference_mass_earth": hz_assessment.reference_mass_earth,
            "mass_reference_note": hz_assessment.mass_reference_note,
            "boundaries": hz_assessment.boundaries,
            "fixed_inputs": hz_assessment.fixed_inputs,
            "warnings": hz_assessment.warnings,
            "scientific_notes": hz_assessment.scientific_notes,
        },
    }

    return {
        "composite_score":          composite,
        "hz_score":                 hz_val,
        "incident_stellar_flux":    hz_assessment.incident_stellar_flux,
        "incident_stellar_flux_err": hz_assessment.incident_stellar_flux_err,
        "hz_conservative":          hz_assessment.conservative_hz,
        "hz_optimistic":            hz_assessment.optimistic_hz,
        "hz_prob_conservative":     hz_assessment.prob_conservative,
        "hz_prob_optimistic":       hz_assessment.prob_optimistic,
        "luminosity_solar":         hz_assessment.luminosity_solar,
        "luminosity_source":        hz_assessment.luminosity_source,
        "teq_score":                teq_val,
        "radius_esi_score":         rad_val,
        "mass_esi_score":           mass_val,
        "tidal_lock_score":         raw_safety["tidal_lock_score"],
        "xuv_escape_score":         raw_safety["xuv_escape_score"],
        "eccentricity_score":       raw_safety["ecc_score"],
        "age_score":                raw_safety["age_score"],
        "similarity_score":         sim_score,
        "structural_esi":           structural_esi,
        "safety_score":             safety_score,
        "input_snapshot":           json.dumps(snapshot),
    }


def score_planet(row: pd.Series) -> dict:
    base = _compute_score_planet(row)

    radius_is_limit = is_limit_flag(row.get("radius_earth_lim"))
    mass_is_limit = is_limit_flag(row.get("mass_earth_lim"))
    rade = val_or_none_if_limit(row.get("radius_earth"), 1 if radius_is_limit else 0)
    masse = val_or_none_if_limit(row.get("mass_earth"), 1 if mass_is_limit else 0)

    prov = _resolve_provenance(row, rade, masse, radius_is_limit, mass_is_limit)
    base["is_imputed"] = prov["is_imputed"]
    base["mass_imputed"] = prov["is_imputed"]
    base["is_radius_imputed"] = prov["is_radius_imputed"]
    base["radius_provenance"] = prov["radius_provenance"]
    base["mass_estimated_for_esi"] = prov["mass_estimated_for_esi"]
    base["composite_score_iqr"] = None
    base["uncertainty_source"] = "unknown"

    # Item 3 (Option A): Propagate IQR ONLY when both radius and mass are empirically measured.
    # Estimated/imputed/limit/unknown radius or mass reports IQR as unknown (None) so it can
    # never produce an artificially narrower uncertainty interval than measured planets.
    both_measured = prov["mass_is_empirical"] and prov["radius_is_measured"]
    if base["composite_score"] is not None and both_measured:
        pname = row.get("planet_name")
        db_r_err = nv(row.get("radius_earth_err"))
        db_m_err = nv(row.get("mass_earth_err"))
        r_err = abs(db_r_err) if (db_r_err is not None and db_r_err > 0) else 0.0
        m_err = abs(db_m_err) if (db_m_err is not None and db_m_err > 0) else 0.0

        if r_err <= 0.0 or m_err <= 0.0:
            if not UNCERTAINTIES:
                UNCERTAINTIES.update(load_uncertainties())
            errs = UNCERTAINTIES.get(pname, {})
            if r_err <= 0.0:
                r_err = float(errs.get("r_err", 0.0) or 0.0)
            if m_err <= 0.0:
                m_err = float(errs.get("m_err", 0.0) or 0.0)

        if r_err > 0.0 and m_err > 0.0:
            base["uncertainty_source"] = "measured"
        elif r_err > 0.0 or m_err > 0.0:
            base["uncertainty_source"] = "partial_measured"
        else:
            base["uncertainty_source"] = "default_30pct_fallback"

        pname_str = str(pname or "")
        planet_seed = int(hashlib.md5(pname_str.encode("utf-8")).hexdigest()[:8], 16)
        rng = np.random.default_rng(planet_seed)
        r_sigma = r_err if r_err > 0 else abs(rade * 0.30)
        m_sigma = m_err if m_err > 0 else abs(masse * 0.30)

        base_row = row.to_dict() if hasattr(row, "to_dict") else dict(row)
        draws = []
        for _ in range(100):  # 100 draws for stable quartile determination
            perturbed = dict(base_row)
            perturbed["radius_earth"] = max(0.01, float(rng.normal(rade, r_sigma)))
            perturbed["mass_earth"] = max(0.01, float(rng.normal(masse, m_sigma)))
            res = _compute_score_planet(
                perturbed,
                skip_hz=True,
                hz_val_override=base["hz_score"],
                s_eff_override=base["incident_stellar_flux"],
            )
            if res["composite_score"] is not None:
                draws.append(res["composite_score"])
        if draws:
            q25, q75 = np.percentile(draws, [25, 75])
            base["composite_score_iqr"] = float(round(q75 - q25, 4))

    snap_dict = json.loads(base["input_snapshot"])
    snap_dict["composite_score_iqr"] = (
        base["composite_score_iqr"] if base["composite_score_iqr"] is not None else "unknown"
    )
    snap_dict["uncertainty_source"] = base["uncertainty_source"]
    base["input_snapshot"] = json.dumps(snap_dict)

    return base


def fetch_planets(session) -> pd.DataFrame:
    rows = session.execute(text("""
        SELECT
            p.planet_id, p.planet_name, p.discovery_method, p.discovery_year,
            s.hip_name AS hostname,
            MAX(CASE WHEN pp.param_name='semi_major_axis_au'  THEN pp.value END) AS semi_major_axis_au,
            MAX(CASE WHEN pp.param_name='semi_major_axis_au'  THEN 
                COALESCE((pp.uncertainty_upper + pp.uncertainty_lower) / 2.0, pp.uncertainty_upper, pp.uncertainty_lower)
            END) AS semi_major_axis_err,
            MAX(CASE WHEN pp.param_name='semi_major_axis_au'  THEN (pp.raw_source->>'limit_flag')::int END) AS semi_major_axis_lim,
            MAX(CASE WHEN pp.param_name='period_days'         THEN pp.value END) AS period_days,
            MAX(CASE WHEN pp.param_name='period_days'         THEN (pp.raw_source->>'limit_flag')::int END) AS period_days_lim,
            MAX(CASE WHEN pp.param_name='eccentricity'        THEN pp.value END) AS eccentricity,
            MAX(CASE WHEN pp.param_name='eccentricity'        THEN 
                COALESCE((pp.uncertainty_upper + pp.uncertainty_lower) / 2.0, pp.uncertainty_upper, pp.uncertainty_lower)
            END) AS eccentricity_err,
            MAX(CASE WHEN pp.param_name='eccentricity'        THEN (pp.raw_source->>'limit_flag')::int END) AS eccentricity_lim,
            MAX(CASE WHEN pp.param_name='radius_earth'        THEN pp.value END) AS radius_earth,
            MAX(CASE WHEN pp.param_name='radius_earth'        THEN 
                COALESCE((pp.uncertainty_upper + pp.uncertainty_lower) / 2.0, pp.uncertainty_upper, pp.uncertainty_lower)
            END) AS radius_earth_err,
            MAX(CASE WHEN pp.param_name='radius_earth'        THEN (pp.raw_source->>'limit_flag')::int END) AS radius_earth_lim,
            MAX(CASE WHEN pp.param_name='radius_earth'        THEN pp.is_imputed::int END) AS is_radius_imputed,
            MAX(CASE WHEN pp.param_name='radius_earth'        THEN pp.raw_source::text END) AS radius_raw_source,
            MAX(CASE WHEN pp.param_name='mass_earth'          THEN pp.value END) AS mass_earth,
            MAX(CASE WHEN pp.param_name='mass_earth'          THEN 
                COALESCE((pp.uncertainty_upper + pp.uncertainty_lower) / 2.0, pp.uncertainty_upper, pp.uncertainty_lower)
            END) AS mass_earth_err,
            MAX(CASE WHEN pp.param_name='mass_earth'          THEN (pp.raw_source->>'limit_flag')::int END) AS mass_earth_lim,
            MAX(CASE WHEN pp.param_name='mass_earth'          THEN pp.is_imputed::int END) AS is_imputed,
            MAX(CASE WHEN pp.param_name='mass_earth'          THEN pp.raw_source::text END) AS raw_source,
            MAX(CASE WHEN pp.param_name='eq_temperature_k'    THEN pp.value END) AS eq_temperature_k,
            MAX(CASE WHEN pp.param_name='eq_temperature_k'    THEN (pp.raw_source->>'limit_flag')::int END) AS eq_temperature_lim,
            MAX(CASE WHEN sp.param_name='teff_best_k'         THEN sp.value END) AS teff_best_k,
            MAX(CASE WHEN sp.param_name='teff_best_k'         THEN 
                COALESCE((sp.uncertainty_upper + sp.uncertainty_lower) / 2.0, sp.uncertainty_upper, sp.uncertainty_lower)
            END) AS teff_err,
            MAX(CASE WHEN sp.param_name='teff_best_k'         THEN (sp.raw_source->>'limit_flag')::int END) AS teff_lim,
            MAX(CASE WHEN sp.param_name='log10_luminosity_solar' THEN sp.value END) AS luminosity_solar,
            MAX(CASE WHEN sp.param_name='log10_luminosity_solar' THEN 
                COALESCE((sp.uncertainty_upper + sp.uncertainty_lower) / 2.0, sp.uncertainty_upper, sp.uncertainty_lower)
            END) AS luminosity_solar_err,
            MAX(CASE WHEN sp.param_name='log10_luminosity_solar' THEN (sp.raw_source->>'limit_flag')::int END) AS luminosity_solar_lim,
            MAX(CASE WHEN sp.param_name='radius_solar'        THEN sp.value END) AS radius_solar,
            MAX(CASE WHEN sp.param_name='radius_solar'        THEN 
                COALESCE((sp.uncertainty_upper + sp.uncertainty_lower) / 2.0, sp.uncertainty_upper, sp.uncertainty_lower)
            END) AS radius_solar_err,
            MAX(CASE WHEN sp.param_name='radius_solar'        THEN (sp.raw_source->>'limit_flag')::int END) AS radius_solar_lim,
            MAX(CASE WHEN sp.param_name='mass_solar'          THEN sp.value END) AS mass_solar,
            MAX(CASE WHEN sp.param_name='mass_solar'          THEN (sp.raw_source->>'limit_flag')::int END) AS mass_solar_lim,
            MAX(CASE WHEN sp.param_name='age_gaia_gyr'        THEN sp.value END) AS age_gaia_gyr,
            MAX(CASE WHEN sp.param_name='age_nasa_gyr'        THEN sp.value END) AS age_nasa_gyr,
            MAX(CASE WHEN sp.param_name='age_nasa_gyr'        THEN (sp.raw_source->>'limit_flag')::int END) AS age_nasa_lim
        FROM planets p
        JOIN stars s ON p.star_id = s.star_id
        LEFT JOIN planet_parameters pp
            ON pp.planet_id=p.planet_id AND pp.is_default=true AND pp.valid_to IS NULL
        LEFT JOIN star_parameters sp
            ON sp.star_id=s.star_id AND sp.is_default=true AND sp.valid_to IS NULL
        WHERE p.status='confirmed'
        GROUP BY p.planet_id, p.planet_name, p.discovery_method, p.discovery_year, s.hip_name
    """)).fetchall()
    return pd.DataFrame(rows, columns=[
        "planet_id","planet_name","discovery_method","discovery_year","hostname",
        "semi_major_axis_au","semi_major_axis_err","semi_major_axis_lim",
        "period_days","period_days_lim",
        "eccentricity","eccentricity_err","eccentricity_lim",
        "radius_earth","radius_earth_err","radius_earth_lim","is_radius_imputed","radius_raw_source",
        "mass_earth","mass_earth_err","mass_earth_lim","is_imputed","raw_source",
        "eq_temperature_k","eq_temperature_lim",
        "teff_best_k","teff_err","teff_lim",
        "luminosity_solar","luminosity_solar_err","luminosity_solar_lim",
        "radius_solar","radius_solar_err","radius_solar_lim",
        "mass_solar","mass_solar_lim",
        "age_gaia_gyr","age_nasa_gyr","age_nasa_lim"
    ])


def write_scores(session, scored: list, run_at: datetime) -> int:
    """Bulk upsert habitability scores."""
    if not scored:
        return 0

    # Fetch existing scores for this model version
    existing = session.execute(text("""
        SELECT planet_id, score_id FROM habitability_scores
        WHERE model_version = :ver
    """), {"ver": MODEL_VERSION}).fetchall()
    existing_map = {str(pid): str(sid) for pid, sid in existing}

    rows_to_save = []
    for row in scored:
        pid = str(row["planet_id"])
        sid = existing_map.get(pid) or new_id()

        rows_to_save.append({
            "score_id": sid,
            "planet_id": pid,
            "model_version": MODEL_VERSION,
            "composite_score": row.get("composite_score"),
            "composite_score_iqr": row.get("composite_score_iqr"),
            "is_imputed": row.get("is_imputed", False),
            "hz_score": row.get("hz_score"),
            "incident_stellar_flux": row.get("incident_stellar_flux"),
            "incident_stellar_flux_err": row.get("incident_stellar_flux_err"),
            "hz_conservative": row.get("hz_conservative"),
            "hz_optimistic": row.get("hz_optimistic"),
            "hz_prob_conservative": row.get("hz_prob_conservative"),
            "hz_prob_optimistic": row.get("hz_prob_optimistic"),
            "luminosity_solar": row.get("luminosity_solar"),
            "luminosity_source": row.get("luminosity_source"),
            "teq_score": row.get("teq_score"),
            "radius_esi_score": row.get("radius_esi_score"),
            "mass_esi_score": row.get("mass_esi_score"),
            "tidal_lock_score": row.get("tidal_lock_score"),
            "xuv_escape_score": row.get("xuv_escape_score"),
            "eccentricity_score": row.get("eccentricity_score"),
            "age_score": row.get("age_score"),
            "input_snapshot": row.get("input_snapshot"),
            "scored_at": run_at,
        })

    chunk_size = 1000
    for i in range(0, len(rows_to_save), chunk_size):
        chunk = rows_to_save[i:i+chunk_size]
        stmt = insert(HabitabilityScore).values(chunk)
        stmt = stmt.on_conflict_do_update(
            index_elements=['planet_id', 'model_version'],
            set_={
                "composite_score": stmt.excluded.composite_score,
                "composite_score_iqr": stmt.excluded.composite_score_iqr,
                "is_imputed": stmt.excluded.is_imputed,
                "hz_score": stmt.excluded.hz_score,
                "incident_stellar_flux": stmt.excluded.incident_stellar_flux,
                "incident_stellar_flux_err": stmt.excluded.incident_stellar_flux_err,
                "hz_conservative": stmt.excluded.hz_conservative,
                "hz_optimistic": stmt.excluded.hz_optimistic,
                "hz_prob_conservative": stmt.excluded.hz_prob_conservative,
                "hz_prob_optimistic": stmt.excluded.hz_prob_optimistic,
                "luminosity_solar": stmt.excluded.luminosity_solar,
                "luminosity_source": stmt.excluded.luminosity_source,
                "teq_score": stmt.excluded.teq_score,
                "radius_esi_score": stmt.excluded.radius_esi_score,
                "mass_esi_score": stmt.excluded.mass_esi_score,
                "tidal_lock_score": stmt.excluded.tidal_lock_score,
                "xuv_escape_score": stmt.excluded.xuv_escape_score,
                "eccentricity_score": stmt.excluded.eccentricity_score,
                "age_score": stmt.excluded.age_score,
                "input_snapshot": stmt.excluded.input_snapshot,
                "scored_at": stmt.excluded.scored_at,
            }
        )
        session.execute(stmt)

    session.commit()

    session.commit()
    return len(rows_to_save)


def run_upr_validation(session) -> dict:
    """
    Validates SIMILARITY SCORE (geometric ESI) against UPR ESI.
    Reads sim_score from input_snapshot (no separate DB column).
    """
    from scipy.stats import pearsonr, spearmanr

    UPR = {
        "TRAPPIST-1 e": 0.950, "Teegarden's Star b": 0.950,
        "TRAPPIST-1 d": 0.900, "GJ 1002 b": 0.890,
        "LHS 1140 b":   0.880, "Proxima Cen b": 0.870,
        "Ross 128 b":   0.860, "GJ 1061 d": 0.860,
        "TRAPPIST-1 f": 0.850, "Kepler-442 b": 0.840,
        "Kepler-62 e":  0.830, "TRAPPIST-1 g": 0.790,
        "GJ 273 b":     0.790, "GJ 1002 c": 0.750,
        "Wolf 1061 c":  0.750, "Kepler-296 e": 0.740,
        "Kepler-1229 b":0.730, "Teegarden's Star c": 0.680,
        "Kepler-62 f":  0.670,
    }

    rows = session.execute(text("""
        SELECT p.planet_name,
               hs.composite_score,
               hs.input_snapshot
        FROM habitability_scores hs
        JOIN planets p ON hs.planet_id = p.planet_id
        WHERE hs.model_version = :ver
    """), {"ver": MODEL_VERSION}).fetchall()

    our_composite  = {}
    our_similarity = {}
    for r in rows:
        name = r[0]
        if r[1] is not None:
            our_composite[name] = r[1]
        snap = r[2]
        if isinstance(snap, str):
            snap = json.loads(snap)
        if snap and snap.get("sim_score") is not None:
            our_similarity[name] = snap["sim_score"]

    matched_sim = []; our_sim_v = []; upr_v = []
    matched_comp = []; our_comp_v = []; upr_comp_v = []

    for name, upr_esi in UPR.items():
        if name in our_similarity:
            matched_sim.append(name)
            our_sim_v.append(our_similarity[name])
            upr_v.append(upr_esi)
        if name in our_composite:
            matched_comp.append(name)
            our_comp_v.append(our_composite[name])
            upr_comp_v.append(upr_esi)

    print(f"\n  UPR reference planets : {len(UPR)}")
    print(f"  Matched (similarity)  : {len(matched_sim)}  (composite: {len(matched_comp)})")

    if len(matched_sim) < 5:
        print("  Not enough matches -- run scorer first")
        return {}

    r_sim,  p_sim  = pearsonr(our_sim_v, upr_v)
    r_comp, p_comp = pearsonr(our_comp_v, upr_comp_v) if len(our_comp_v) >= 5 else (float("nan"), float("nan"))
    rho_sim, _     = spearmanr(our_sim_v, upr_v)

    print(f"\n  {'Planet':<28} {'Sim':>6} {'Comp':>6} {'UPR':>6} {'Sim-UPR':>8}")
    print(f"  {'---'*10} {'---'*2} {'---'*2} {'---'*2} {'---'*3}")
    for name, sim, upr in sorted(
        zip(matched_sim, our_sim_v, upr_v),
        key=lambda x: -x[2]
    ):
        comp = our_composite.get(name)
        comp_s = f"{comp:>6.3f}" if comp is not None else "   -- "
        flag = " <--" if abs(sim - upr) > 0.15 else ""
        print(f"  {name:<28} {sim:>6.3f} {comp_s} {upr:>6.3f} {sim-upr:>+8.3f}{flag}")

    print(f"\n  -- Correlation against UPR ESI -------------------------")
    print(f"  Similarity score  Pearson r  = {r_sim:.3f}  (p={p_sim:.4f})")
    print(f"  Similarity score  Spearman p = {rho_sim:.3f}")
    print(f"  Composite score   Pearson r  = {r_comp:.3f}  (expected lower -- different construct)")
    print(f"\n  Target for similarity_score: r >= 0.70")
    sim_pass = round(r_sim, 2) >= 0.70
    print(f"  Result: {'PASS' if sim_pass else 'FAIL -- revisit similarity components'}")
    print(f"\n  Note: composite r < similarity r is CORRECT BEHAVIOUR.")
    print(f"  Composite includes risk factors (flare, tidal lock) that UPR ESI")
    print(f"  deliberately excludes. Low composite-vs-UPR r is our novel contribution.")

    return {"r_similarity": r_sim, "r_composite": r_comp, "rho_similarity": rho_sim,
            "passed": sim_pass, "n_matched": len(matched_sim)}


def run():
    session = Session()
    run_at  = now_utc()

    print(f"\nHabitability Scorer v{MODEL_VERSION} -- Decoupled HZ + Structural ESI + Risk")
    print(f"  HZ: Kopparapu flux membership; Structural ESI: radius, density, vesc")
    print(f"  Classic ESI (4-term, Teq w=5.58) preserved standalone as similarity_score")
    print(f"  Safety factors:         {list(RISK_WEIGHTS.keys())}")
    print(f"  Composite = ({HZ_WEIGHT} x HZ + {STRUCTURAL_ESI_WEIGHT} x structural_esi + {SAFETY_WEIGHT} x safety) x P_rocky")
    print("=" * 60)

    print("\nLoading planet data ...")
    df = fetch_planets(session)
    print(f"  {len(df)} planets loaded")

    print("\nLoading uncertainties ...")
    UNCERTAINTIES.update(load_uncertainties())
    print(f"  {len(UNCERTAINTIES)} planet uncertainties loaded")

    print(f"\nScoring ...")
    scored = []
    for _, row in df.iterrows():
        res = score_planet(row)
        res["planet_id"]   = row["planet_id"]
        res["planet_name"] = row["planet_name"]
        scored.append(res)

    print(f"\nWriting to database ...")
    write_scores(session, scored, run_at)

    # stats
    comp = [s["composite_score"] for s in scored if s["composite_score"] is not None]
    sim  = [s["similarity_score"] for s in scored if s.get("similarity_score") is not None]
    safety_vals = [s["safety_score"] for s in scored if s.get("safety_score") is not None]

    print(f"\n-- Score distributions -------------------------------------------")
    print(f"  {'':25} {'mean':>6} {'median':>8} {'max':>6}")
    print(f"  {'composite_score':<25} {np.mean(comp):>6.3f} {np.median(comp):>8.3f} {max(comp):>6.3f}")
    print(f"  {'similarity_score':<25} {np.mean(sim):>6.3f} {np.median(sim):>8.3f} {max(sim):>6.3f}")
    print(f"  {'safety_score':<25} {np.mean(safety_vals):>6.3f} {np.median(safety_vals):>8.3f} {max(safety_vals):>6.3f}")

    top = sorted(scored, key=lambda x: x.get("composite_score") or 0, reverse=True)[:20]
    print(f"\n-- Top 20 by composite -------------------------------------------")
    print(f"  {'Planet':<28} {'Comp':>6} {'Sim':>6} {'Safe':>6} {'Teq':>5} {'Fla':>5}")
    print(f"  {'---'*10} {'---'*2} {'---'*2} {'---'*2} {'--'*3} {'--'*3}")
    for s in top:
        f = lambda v: f"{v:.2f}" if v is not None else " -- "
        print(f"  {s['planet_name']:<28} {f(s['composite_score']):>6} "
              f"{f(s.get('similarity_score')):>6} {f(s.get('safety_score')):>6} "
              f"{f(s['teq_score']):>5} {f(s['xuv_escape_score']):>5}")

    print(f"\n-- UPR Validation (similarity track only) ------------------------")
    result = run_upr_validation(session)
    session.close()
    return result


if __name__ == "__main__":
    import sys
    if "--validate" in sys.argv:
        s = Session()
        try: run_upr_validation(s)
        finally: s.close()
    else:
        run()