"""
modules/xuv_physics.py

Shared Luger & Barnes (2015) energy-limited hydrodynamic XUV atmospheric escape
calculations without any database side effects.

Physical formulation:
  - Incident bolometric flux: F_bol = S_eff * S_0
    where S_0 = 1361.0 W/m^2 (IAU 2015 Resolution B3 nominal total solar irradiance;
    Prsa et al. 2016, AJ 152:41) and S_eff is dimensionless Earth-equivalent flux.
  - Strictly NO Teq / Bond-albedo reconstruction fallback is permitted when S_eff
    is unavailable.
"""
import math
from typing import Optional

from modules.utils import nv

# Nominal solar constant & CODATA physical constants
SOLAR_CONSTANT_W_M2 = 1361.0        # IAU 2015 Resolution B3 (W m^-2 at 1 AU)
GRAV_CONSTANT = 6.6743e-11          # m^3 kg^-1 s^-2 (CODATA 2018)
M_EARTH_KG = 5.972e24               # kg
R_EARTH_M = 6.371e6                 # m
SEC_PER_GYR = 1e9 * 365.25 * 24 * 3600

# Model parameters
XUV_HEATING_EFFICIENCY = 0.1
ONE_BAR_ENVELOPE_KG = 1e-6 * M_EARTH_KG


def compute_t_sat(teff) -> Optional[float]:
    """
    Compute XUV saturation timescale (Gyr) from stellar effective temperature.
    Interpolates between 0.1 Gyr at 6000 K (FGK; Jackson et al. 2012) and
    1.0 Gyr at 3000 K (M dwarf; Engle & Guinan 2018), clamped to [0.1, 1.5] Gyr.
    Returns None when Teff is unavailable or non-positive.
    """
    t_eff = nv(teff)
    if t_eff is None or t_eff <= 0:
        return None
    t_sat = 0.1 + 0.9 * (6000.0 - t_eff) / (6000.0 - 3000.0)
    return float(max(0.1, min(1.5, t_sat)))


def xuv_integral(t_gyr: float, t_sat_gyr: float) -> Optional[float]:
    """
    Time integral of (L_XUV / L_bol) dt in seconds under broken power-law decay:
      L_XUV / L_bol = 1e-3                   for t <= t_sat
      L_XUV / L_bol = 1e-3 * (t / t_sat)^-1.5 for t > t_sat
    Wait-free piecewise analytical integral:
      I(t) = 1e-3 * t                                         (t <= t_sat)
      I(t) = 1e-3 * t_sat * (3 - 2 * sqrt(t_sat / t))         (t > t_sat)
    Note: The post-saturation tail coefficient is (3 - 2*sqrt(t_sat/t)) only if
    alpha = -1.5: int_{t_sat}^t (u/t_sat)^(-1.5) du = 2*t_sat*(1 - sqrt(t_sat/t)),
    so 1 + 2*(1 - sqrt(t_sat/t)) = 3 - 2*sqrt(t_sat/t).
    """
    t_val = nv(t_gyr)
    t_sat_val = nv(t_sat_gyr)
    if t_val is None or t_sat_val is None or t_val <= 0 or t_sat_val <= 0:
        return None
    t_sec = t_val * SEC_PER_GYR
    t_sat_sec = t_sat_val * SEC_PER_GYR
    if t_sec <= t_sat_sec:
        return float(1e-3 * t_sec)
    return float(1e-3 * t_sat_sec * (3.0 - 2.0 * math.sqrt(t_sat_sec / t_sec)))


def compute_mass_loss(
    s_eff,
    radius_earth,
    mass_earth,
    t_gyr: float,
    t_sat_gyr: float,
) -> Optional[float]:
    """
    Compute cumulative energy-limited atmospheric mass loss (kg) over age t_gyr.

    Uses F_bol = S_eff * S_0 (S_0 = 1361.0 W/m^2, IAU 2015 Resolution B3).
    Never reconstructs F_bol from equilibrium temperature / assumed Bond albedo.
    Returns None if S_eff, radius_earth, mass_earth, t_gyr, or t_sat_gyr is missing or <= 0.
    """
    flux_earth = nv(s_eff)
    r_e = nv(radius_earth)
    m_e = nv(mass_earth)
    if flux_earth is None or r_e is None or m_e is None:
        return None
    if flux_earth <= 0 or r_e <= 0 or m_e <= 0:
        return None

    integral_s = xuv_integral(t_gyr, t_sat_gyr)
    if integral_s is None:
        return None

    rp = r_e * R_EARTH_M
    mp = m_e * M_EARTH_KG
    f_bol = flux_earth * SOLAR_CONSTANT_W_M2
    u_xuv = f_bol * integral_s
    delta_m = (XUV_HEATING_EFFICIENCY * math.pi * (rp ** 3) * u_xuv) / (GRAV_CONSTANT * mp)
    return float(delta_m)
