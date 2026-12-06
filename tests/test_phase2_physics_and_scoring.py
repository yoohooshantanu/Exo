"""
tests/test_phase2_physics_and_scoring.py
Phase 2 Scientific Remediation Tests (written TDD-first before implementation).

Covers:
1. Single shared XUV physics implementation across habitability_scorer and validation/xuv_escape_model.
2. Bolometric flux F_bol = S_eff * S_0 (S_0 = 1361.0 W/m^2, IAU 2015 Resolution B3) — NO Teq/albedo fallback.
3. Standalone Classic Schulze-Makuch ESI (similarity_score) decoupled from Composite Habitability Score.
4. Structural ESI (radius, density, escape velocity; excludes surface_temp w=5.58) + Kopparapu HZ + Safety weights.
5. IQR gating, snapshot metadata, model version bump (5.2.0), and Solar System monotonicity.
"""
import json
import math

import pandas as pd
import pytest

from modules.config import HABITABILITY_MODEL_VERSION
from modules.habitability_scorer import (
    compute_mass_loss,
    score_planet,
    score_xuv_escape,
    xuv_integral,
)


class TestSharedXuvPhysicsAndFluxFix:
    def test_single_shared_xuv_implementation(self):
        from validation.xuv_escape_model import (
            compute_mass_loss as val_compute_mass_loss,
        )
        from validation.xuv_escape_model import (
            xuv_integral as val_xuv_integral,
        )

        assert compute_mass_loss is val_compute_mass_loss
        assert xuv_integral is val_xuv_integral

    def test_compute_mass_loss_uses_iau_solar_constant_not_albedo_teq(self):
        # At 1 AU Solar equivalent (s_eff = 1.0), F_bol MUST be 1.0 * 1361.0 W/m^2 (IAU 2015 Res B3),
        # NOT 4 * sigma * (255 K)^4 (~959.2 W/m^2).
        s_eff = 1.0
        r_e = 1.0
        m_e = 1.0
        t_gyr = 4.5
        t_sat = 0.1

        rp = r_e * 6.371e6
        mp = m_e * 5.972e24
        expected_f_bol = s_eff * 1361.0
        expected_dm = (0.1 * math.pi * (rp ** 3) * expected_f_bol * xuv_integral(t_gyr, t_sat)) / (
            6.6743e-11 * mp
        )

        actual_dm = compute_mass_loss(s_eff, r_e, m_e, t_gyr, t_sat)
        assert actual_dm is not None
        assert math.isclose(actual_dm, expected_dm, rel_tol=1e-6)

        # Explicitly verify it does NOT equal the old 4 * sigma * 255^4 bug (~30% underestimate)
        buggy_f_bol = 4.0 * 5.67e-8 * (255.0 ** 4)
        buggy_dm = (0.1 * math.pi * (rp ** 3) * buggy_f_bol * xuv_integral(t_gyr, t_sat)) / (
            6.6743e-11 * mp
        )
        assert actual_dm > buggy_dm * 1.35

    def test_no_albedo_fallback_when_s_eff_unavailable(self):
        # Missing / invalid S_eff must return None, never reconstructed from Teq / (1 - A)
        assert compute_mass_loss(None, 1.0, 1.0, 4.5, 0.1) is None
        assert compute_mass_loss(float("nan"), 1.0, 1.0, 4.5, 0.1) is None
        assert compute_mass_loss(0.0, 1.0, 1.0, 4.5, 0.1) is None
        assert compute_mass_loss(-1.0, 1.0, 1.0, 4.5, 0.1) is None

        # score_xuv_escape returns None when S_eff is missing
        assert score_xuv_escape(None, 5778.0, 1.0, 1.0, 4.5) is None

        # Even if archival eq_temperature_k is present in a planet row, if semi_major_axis_au
        # or luminosity is missing (so S_eff is unavailable), xuv_escape_score MUST be None!
        row_teq_only = pd.Series({
            "planet_id": "xuv-no-flux",
            "planet_name": "Teq Without Flux b",
            "semi_major_axis_au": None,
            "luminosity_solar": 0.0,
            "teff_best_k": 5778.0,
            "radius_solar": 1.0,
            "eq_temperature_k": 255.0,
            "radius_earth": 1.0,
            "radius_raw_source": '{"limit_flag": 0}',
            "mass_earth": 1.0,
            "raw_source": '{"pl_bmassprov": "Mass", "limit_flag": 0}',
            "age_gaia_gyr": 4.5,
        })
        res = score_planet(row_teq_only)
        assert res["incident_stellar_flux"] is None
        assert res["xuv_escape_score"] is None


class TestStructuralEsiAndCompositeDecoupling:
    def test_phase2_weights_and_version(self):
        from modules.habitability_scorer import HZ_WEIGHT, SAFETY_WEIGHT, STRUCTURAL_ESI_WEIGHT

        assert HABITABILITY_MODEL_VERSION == "5.2.0"
        assert math.isclose(HZ_WEIGHT, 0.50, rel_tol=1e-9)
        assert math.isclose(STRUCTURAL_ESI_WEIGHT, 0.20, rel_tol=1e-9)
        assert math.isclose(SAFETY_WEIGHT, 0.30, rel_tol=1e-9)
        assert math.isclose(HZ_WEIGHT + STRUCTURAL_ESI_WEIGHT + SAFETY_WEIGHT, 1.0, rel_tol=1e-9)

    def test_structural_esi_excludes_teq_and_enforces_limits(self):
        from modules.habitability_scorer import compute_structural_esi

        assert math.isclose(compute_structural_esi(1.0, 1.0), 1.0, rel_tol=1e-6)
        assert compute_structural_esi(None, 1.0) is None
        assert compute_structural_esi(1.0, 1.0, radius_is_limit=True) is None

        # Mass limit/imputed uses R-only M-R scaling without using the limit mass
        s_meas = compute_structural_esi(1.5, 8.0, is_imputed=False)
        s_imp = compute_structural_esi(1.5, 8.0, is_imputed=True)
        assert s_meas is not None and s_imp is not None and s_meas != s_imp

    def test_classic_esi_preserved_for_upr_and_hot_planet_decoupled_from_composite(self):
        # Earth twin INSIDE conservative HZ vs Earth twin TOO HOT (outside HZ despite archival Teq=255K)
        base_hz = {
            "planet_id": "p2-hz",
            "planet_name": "HZ Rocky b",
            "semi_major_axis_au": 1.0,
            "luminosity_solar": 0.0,
            "teff_best_k": 5778.0,
            "radius_solar": 1.0,
            "eccentricity": 0.0,
            "radius_earth": 1.0,
            "radius_earth_err": 0.05,
            "radius_raw_source": '{"limit_flag": 0}',
            "mass_earth": 1.0,
            "mass_earth_err": 0.05,
            "raw_source": '{"pl_bmassprov": "Mass", "limit_flag": 0}',
            "eq_temperature_k": 255.0,
            "mass_solar": 1.0,
            "age_gaia_gyr": 4.5,
        }
        too_hot = dict(
            base_hz,
            planet_id="p2-hot",
            planet_name="Out of HZ b",
            semi_major_axis_au=0.50,  # S_eff = 4.0 S_earth -> well inside Recent Venus limit (too_hot)
            eq_temperature_k=255.0,   # Even with archival Teq = 255 K, HZ membership is 0.0!
        )

        res_hz = score_planet(pd.Series(base_hz))
        res_hot = score_planet(pd.Series(too_hot))

        # Standalone Classic ESI still scores ~1.0 when Teq=255 K (benchmark behavior unchanged)
        assert res_hz["similarity_score"] == pytest.approx(1.0, abs=1e-4)
        assert res_hot["similarity_score"] == pytest.approx(1.0, abs=1e-4)

        # Decoupled Composite reflects Kopparapu HZ membership (hz=1.0 vs hz=0.0):
        assert res_hz["hz_score"] == 1.0
        assert res_hot["hz_score"] == 0.0
        assert res_hz["composite_score"] > 0.85
        assert res_hot["composite_score"] < 0.50

        snap_hz = json.loads(res_hz["input_snapshot"])
        assert snap_hz["model"] == "5.2.0"
        assert snap_hz["method"] == "hz_structural_esi_risk"
        assert snap_hz["hz_weight"] == 0.50
        assert snap_hz["structural_esi_weight"] == 0.20
        assert snap_hz["structural_esi"] == pytest.approx(1.0, abs=1e-4)
        assert res_hz["composite_score_iqr"] is not None and res_hz["composite_score_iqr"] > 0

    def test_solar_system_controls_and_strict_monotonicity(self):
        from validation.sanity_checks import run_sanity_checks

        results, scores = run_sanity_checks()
        failures = [r for r in results if not r.passed]
        assert not failures, [f.message for f in failures]
        assert (
            scores["Earth"]["composite_score"]
            > scores["Mars"]["composite_score"]
            > scores["Venus"]["composite_score"]
            > scores["Jupiter"]["composite_score"]
        )
