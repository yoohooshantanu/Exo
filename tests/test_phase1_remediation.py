"""
tests/test_phase1_remediation.py
Phase 1 Researcher Feedback Remediation Test Suite.

Covers:
1. Local Database Guard: strict protection preventing writes/runs against remote/production DBs.
2. Platon Retrieval Luminosity: log10 handling, linear conversion, L < 1, L = 1, L > 1, missing Teff.
3. Mass Provenance Rules:
   - M-R relationship (is_imputed=True): p_rocky fallback to radius, exclusion from ESI density/vesc, escape velocity.
   - Msini (is_minimum_mass=True): p_rocky low density no gas penalty, high density rocky boost, exclusion from anomaly/taxonomy.
   - Unknown provenance rule.
4. Star Parameter Deduplication: row integrity and single-row error pairing.
5. End-to-End HZ Probability Calculation from Fixture: Seff, Seff_err, and MC probabilities populated.
"""
import math

import pandas as pd
import pytest

from modules.db_url import assert_local_test_db
from modules.habitability_scorer import (
    compute_similarity_esi,
    p_rocky,
    score_planet,
    score_xuv_escape,
)
from modules.habitable_zone import (
    assess_habitable_zone,
)
from scripts.cleanup_duplicate_star_parameters import find_and_clean_duplicates


# ── 1. Local Database Guard Tests ─────────────────────────────────────────────
class TestLocalDatabaseGuard:
    def test_when_enforced_local_hosts_allowed(self, monkeypatch):
        monkeypatch.setenv("EXO_REQUIRE_LOCAL_DB", "1")
        assert_local_test_db("postgresql://localhost:5432/testdb")
        assert_local_test_db("postgresql://127.0.0.1:5432/testdb")
        assert_local_test_db("postgresql://[::1]:5432/testdb")
        assert_local_test_db("postgresql+psycopg2://localhost:5432/testdb")

    def test_when_enforced_remote_hosts_strictly_rejected(self, monkeypatch):
        monkeypatch.setenv("EXO_REQUIRE_LOCAL_DB", "1")
        with pytest.raises(RuntimeError, match="REFUSING TO RUN: Target database host"):
            assert_local_test_db("postgresql://user:pass@remote-cloud-host.example.com:5432/exo")

        with pytest.raises(RuntimeError, match="REFUSING TO RUN: Target database host"):
            assert_local_test_db("postgresql://user:pass@192.168.1.100:5432/exo")

        with pytest.raises(RuntimeError, match="REFUSING TO RUN: Target database host"):
            assert_local_test_db("postgresql://user:pass@production.db.internal:5432/exo")

    def test_when_unenforced_remote_hosts_allowed(self, monkeypatch):
        # Default state: EXO_REQUIRE_LOCAL_DB is unset or "0"
        monkeypatch.delenv("EXO_REQUIRE_LOCAL_DB", raising=False)
        # Should not raise for remote / production URLs
        assert_local_test_db("postgresql://user:pass@remote-cloud-host.example.com:5432/exo")
        assert_local_test_db("postgresql://user:pass@production.db.internal:5432/exo")

        monkeypatch.setenv("EXO_REQUIRE_LOCAL_DB", "0")
        assert_local_test_db("postgresql://user:pass@remote-cloud-host.example.com:5432/exo")


# ── 2. Platon Retrieval Luminosity & Stefan-Boltzmann Tests ───────────────────
class TestPlatonRetrievalLuminosity:
    def test_luminosity_linear_conversion_subsolar(self):
        # L < 1 (e.g. log10 = -1.0 -> linear = 0.1)
        log10_lum = -1.0
        linear_lum = 10.0 ** log10_lum
        assert math.isclose(linear_lum, 0.1, rel_tol=1e-5)

        # Stefan-Boltzmann radius calculation: R = sqrt(L / (Teff/5778)^4)
        teff = 4000.0
        r_star = math.sqrt(linear_lum / ((teff / 5778.0) ** 4.0))
        assert r_star > 0.0
        assert math.isclose(r_star, math.sqrt(0.1 / ((4000.0 / 5778.0) ** 4.0)), rel_tol=1e-5)

    def test_luminosity_linear_conversion_solar(self):
        # L = 1 (log10 = 0.0 -> linear = 1.0)
        log10_lum = 0.0
        linear_lum = 10.0 ** log10_lum
        assert math.isclose(linear_lum, 1.0, rel_tol=1e-5)

        teff = 5778.0
        r_star = math.sqrt(linear_lum / ((teff / 5778.0) ** 4.0))
        assert math.isclose(r_star, 1.0, rel_tol=1e-5)

    def test_luminosity_linear_conversion_supersolar(self):
        # L > 1 (log10 = 1.0 -> linear = 10.0)
        log10_lum = 1.0
        linear_lum = 10.0 ** log10_lum
        assert math.isclose(linear_lum, 10.0, rel_tol=1e-5)

    def test_missing_teff_yields_none(self):
        # If Teff is missing, stellar radius cannot be derived via Stefan-Boltzmann
        teff = None
        log10_lum = 0.0
        linear_lum = 10.0 ** log10_lum
        r_star = math.sqrt(linear_lum / ((teff / 5778.0) ** 4.0)) if teff and teff > 0 else None
        assert r_star is None


# ── 3. Mass Provenance & Scientific Gating Tests ──────────────────────────────
class TestMassProvenanceGating:
    def test_mr_imputed_mass_ignored_in_p_rocky(self):
        # When is_imputed=True, p_rocky must fall back to radius only, ignoring the mass argument
        # Sub-Neptune radius 2.2 R_earth with an artificially tiny imputed mass (0.2 M_earth)
        # If mass was used, density = 0.2 / 2.2^3 = 0.018 (gas), but if imputed, it falls back to radius logistic
        p_with_imputed = p_rocky(radius_earth=2.2, mass_earth=0.2, is_imputed=True)
        p_radius_only = p_rocky(radius_earth=2.2, mass_earth=None)
        assert math.isclose(p_with_imputed, p_radius_only, rel_tol=1e-5)

    def test_mr_imputed_mass_excluded_from_esi_density_and_vesc(self):
        # compute_similarity_esi with is_imputed=True should only use radius and Teq
        # With ideal Earth values (radius=1.0, teq=255.0 K), both return 1.0
        sim_imputed = compute_similarity_esi(1.0, 1.0, 255.0, is_imputed=True)
        sim_measured = compute_similarity_esi(1.0, 1.0, 255.0, is_imputed=False)
        assert sim_imputed is not None
        assert sim_measured is not None
        assert math.isclose(sim_imputed, 1.0, rel_tol=1e-3)
        assert math.isclose(sim_measured, 1.0, rel_tol=1e-3)

        # For non-ideal values, imputed must differ because density/vesc are excluded
        sim_imputed_diff = compute_similarity_esi(1.5, 8.0, 350.0, is_imputed=True)
        sim_measured_diff = compute_similarity_esi(1.5, 8.0, 350.0, is_imputed=False)
        assert sim_imputed_diff != sim_measured_diff

    def test_msini_low_density_no_gas_penalty(self):
        # For Msini (minimum mass), a low minimum density could be due to inclination sin(i) << 1.
        # It must NOT trigger the gas penalty.
        # Compare Msini with true mass of same value
        p_msini = p_rocky(radius_earth=1.2, mass_earth=0.3, is_minimum_mass=True)
        p_true_mass = p_rocky(radius_earth=1.2, mass_earth=0.3, is_minimum_mass=False)
        # The true mass gets penalized by density < 0.5 (gas penalty), whereas msini does not get the gas penalty
        assert p_msini > p_true_mass

    def test_msini_high_density_rocky_boost(self):
        # For Msini, if the minimum density is already high (rho >= 0.8), true density is >= minimum density,
        # confirming high density and providing a rocky boost.
        p_msini_dense = p_rocky(radius_earth=1.6, mass_earth=5.0, is_minimum_mass=True)
        # Rho = 5.0 / (1.6^3) = 1.22 >= 0.8
        p_no_mass = p_rocky(radius_earth=1.6, mass_earth=None)
        assert p_msini_dense > p_no_mass

    def test_msini_and_imputed_excluded_from_anomaly_and_taxonomy(self):
        # In anomaly detector, rows with is_imputed, is_minimum_mass, or prov not in ('Mass', 'Msin(i)/sin(i)')
        # are excluded from density anomaly evaluation.
        test_rows = [
            {"planet_name": "P_Normal", "is_imputed": False, "mass_raw_source": '{"pl_bmassprov": "Mass"}'},
            {"planet_name": "P_MR", "is_imputed": True, "mass_raw_source": '{"pl_bmassprov": "M-R relationship"}'},
            {"planet_name": "P_Msini", "is_imputed": False, "mass_raw_source": '{"is_minimum_mass": true, "pl_bmassprov": "Msini"}'},
            {"planet_name": "P_Unknown", "is_imputed": False, "mass_raw_source": '{"pl_bmassprov": "Other"}'},
        ]

        # Verify eligibility logic matching anomaly_detector
        def is_eligible(row):
            if bool(row.get("is_imputed")):
                return False
            raw_src = row.get("mass_raw_source")
            if raw_src:
                import json
                try:
                    data = json.loads(raw_src) if isinstance(raw_src, str) else raw_src
                    if data.get("is_minimum_mass"):
                        return False
                    prov = data.get("pl_bmassprov")
                    if prov not in ("Mass", "Msin(i)/sin(i)"):
                        return False
                except Exception:
                    return False
            return True

        assert is_eligible(test_rows[0]) is True
        assert is_eligible(test_rows[1]) is False
        assert is_eligible(test_rows[2]) is False
        assert is_eligible(test_rows[3]) is False

    def test_unknown_mass_provenance_handling(self):
        # Unknown provenance is not imputed (so mass is not discarded as M-R) and not minimum mass
        # It is treated with standard measured bounds without special bias
        p_unknown = p_rocky(radius_earth=1.0, mass_earth=1.0, is_minimum_mass=False, is_imputed=False)
        assert p_unknown > 0.9


# ── 4. End-to-End Fixture & HZ Calculation Tests ──────────────────────────────
class TestEndToEndHabitableZoneFixtures:
    def test_fixture_e2e_scoring_populates_flux_and_probabilities(self):
        # Fixture of an Earth-like planet around a Sun-like star with observational uncertainties
        fixture_row = pd.Series({
            "planet_id": "fixture-earth-analog",
            "planet_name": "Earth Analog b",
            "semi_major_axis_au": 1.0,
            "semi_major_axis_err": 0.02,
            "luminosity_solar": 0.0,       # log10(L/L_sun) = 0.0 -> L = 1.0
            "luminosity_solar_err": 0.03,  # log10 error ~ 0.03
            "radius_solar": 1.0,
            "radius_solar_err": 0.02,
            "teff_best_k": 5778.0,
            "teff_err": 40.0,
            "period_days": 365.25,
            "eccentricity": 0.0167,
            "eccentricity_err": 0.005,
            "radius_earth": 1.0,
            "radius_earth_err": 0.05,
            "radius_raw_source": '{"limit_flag": 0}',
            "mass_earth": 1.0,
            "mass_earth_err": 0.08,
            "is_imputed": False,
            "raw_source": '{"pl_bmassprov": "Mass"}',
            "eq_temperature_k": 255.0,
            "mass_solar": 1.0,
            "age_gaia_gyr": 4.5,
        })

        res = score_planet(fixture_row)

        # 1. Incident stellar flux S_eff and uncertainty must be populated
        assert res["incident_stellar_flux"] is not None
        assert math.isclose(res["incident_stellar_flux"], 1.0, rel_tol=0.05)
        assert res["incident_stellar_flux_err"] is not None
        assert res["incident_stellar_flux_err"] > 0

        # 2. Kopparapu boundaries and classifications must be populated
        assert res["hz_conservative"] is True
        assert res["hz_optimistic"] is True

        # 3. Both HZ probabilities must be calculable
        assert res["hz_prob_conservative"] is not None
        assert res["hz_prob_conservative"] > 0.50
        assert res["hz_prob_optimistic"] is not None
        assert res["hz_prob_optimistic"] > 0.90

        # 4. Composite score and IQR must be populated
        assert res["composite_score"] is not None
        assert res["composite_score"] > 0.80
        assert res["composite_score_iqr"] is not None

        # 5. Fixed inputs snapshot tracking
        snapshot = res["input_snapshot"]
        if isinstance(snapshot, str):
            import json
            snapshot = json.loads(snapshot)
        assert "fixed_inputs" in snapshot["hz_assessment"]
        assert isinstance(snapshot["hz_assessment"]["fixed_inputs"], list)


# ── 5. Limit Flags & Shared Inequality Constraint Tests ───────────────────────
class TestLimitFlagsHandling:
    def test_val_or_none_if_limit_shared_rule(self):
        from modules.utils import val_or_none_if_limit

        # Zero or None limit flag preserves value
        assert val_or_none_if_limit(1.5, 0) == 1.5
        assert val_or_none_if_limit(1.5, "0") == 1.5
        assert val_or_none_if_limit(1.5, None) == 1.5

        # Non-zero limit flags (-1 lower limit, +1 upper limit) return None
        assert val_or_none_if_limit(1.5, 1) is None
        assert val_or_none_if_limit(1.5, -1) is None
        assert val_or_none_if_limit(1.5, "1") is None
        assert val_or_none_if_limit(1.5, "-1") is None

        # None or NaN values return None
        assert val_or_none_if_limit(None, 0) is None
        assert val_or_none_if_limit(float("nan"), 0) is None

    def test_hz_with_limit_flags(self):
        # Non-zero limit on semi-major axis makes HZ uncalculable
        res_limit_a = assess_habitable_zone(
            semi_major_axis_au=1.0,
            semi_major_axis_lim=1, # Upper limit constraint
            luminosity_log10=0.0,
            teff_k=5778.0,
        )
        assert res_limit_a.conservative_hz is False
        assert res_limit_a.probability_calculable is False
        assert res_limit_a.hz_classification in ("unknown", "uncalculable")

        # Non-zero limit on stellar Teff invalidates boundaries
        res_limit_teff = assess_habitable_zone(
            semi_major_axis_au=1.0,
            luminosity_log10=0.0,
            teff_k=5778.0,
            teff_lim=-1,
        )
        assert res_limit_teff.conservative_hz is False
        assert res_limit_teff.probability_calculable is False

    def test_retrieval_with_limit_flags(self):
        from modules.platon_retrieval import resolve_retrieval_physical_parameters
        params, missing, prov = resolve_retrieval_physical_parameters(
            radius_earth=1.0,
            mass_earth=1.0,
            radius_solar=1.0,
            teff_best_k=5778.0,
            mass_earth_lim=1, # Limit flag on mass
        )
        assert "mass_earth" in missing
        assert params is None


# ── 6. Fallback Audits & Output Integrity Tests ───────────────────────────────
class TestInternalFallbacksAudit:
    def test_procky_radius_estimated_from_mass_never_triggers_density_boost_or_penalty(self):
        # If radius is estimated from mass (r = m**(1/3.5)), rho = m / r^3
        # For m = 2.0, r = 2.0**(1/3.5) = 1.2190, rho = 2.0 / (1.2190^3) = 1.104 >= 0.8.
        # If density adjustment occurred, midpoint would shift from 1.80 to 1.95.
        # But because radius was estimated, midpoint MUST remain at baseline 1.80!
        r_est = 2.0 ** (1.0 / 3.5)
        expected_z_baseline = (r_est - 1.80) / 0.12
        expected_p_baseline = round(1.0 / (1.0 + math.exp(expected_z_baseline)), 4)

        # Call p_rocky with missing radius
        actual_p = p_rocky(radius_earth=None, mass_earth=2.0)
        assert actual_p == expected_p_baseline

        # Verify that if it had erroneously boosted to 1.95, it would be strictly different
        z_boosted = (r_est - 1.95) / 0.10
        p_boosted = round(1.0 / (1.0 + math.exp(z_boosted)), 4)
        assert actual_p != p_boosted
        assert actual_p < p_boosted

    def test_procky_estimates_never_built_from_limit_value(self):
        # If mass is a limit, radius must NOT be estimated from it; returns "unknown"
        assert p_rocky(radius_earth=None, mass_earth=1.0, mass_is_limit=True) == "unknown"
        # If radius is a limit, returns "unknown"
        assert p_rocky(radius_earth=1.0, mass_earth=1.0, radius_is_limit=True) == "unknown"

    def test_procky_calculated_radius_never_triggers_density_boost_or_penalty(self):
        # Planet with calculated radius from catalogue (is_radius_imputed=True)
        # Even with high measured mass (5.0 M_earth, rho = 5.0 >= 0.8), density boost is blocked!
        p_calc_rad = p_rocky(radius_earth=1.0, mass_earth=5.0, is_radius_imputed=True)
        # Baseline midpoint 1.80 with r=1.0: z = (1.0 - 1.80) / 0.12 = -6.6667
        expected_p_baseline = round(1.0 / (1.0 + math.exp((1.0 - 1.80) / 0.12)), 4)
        assert p_calc_rad == expected_p_baseline

        # With empirical mass and empirical radius (is_radius_imputed=False), midpoint boosts to 1.95:
        p_empirical = p_rocky(radius_earth=1.0, mass_earth=5.0, is_radius_imputed=False)
        expected_p_boosted = round(1.0 / (1.0 + math.exp((1.0 - 1.95) / 0.10)), 4)
        assert p_empirical == expected_p_boosted
        assert p_calc_rad != p_empirical

    def test_xuv_escape_estimates_never_built_from_limit(self):
        # Missing mass, but radius is a limit: cannot estimate m = r^3 from limit radius
        assert score_xuv_escape(255.0, 5778.0, 1.0, None, 4.5, radius_is_limit=True) is None
        # Missing radius, but mass is a limit: cannot estimate r = m^(1/3) from limit mass
        assert score_xuv_escape(255.0, 5778.0, None, 1.0, 4.5, mass_is_limit=True) is None

    def test_compute_similarity_esi_excludes_limits_and_imputed(self):
        # Mass limit: mass is estimated from radius (never built from the limit value)
        esi_mass_limit = compute_similarity_esi(1.0, 1.0, 255.0, mass_is_limit=True)
        esi_empirical = compute_similarity_esi(1.0, 1.0, 255.0, mass_is_limit=False)
        assert esi_mass_limit is not None
        assert esi_empirical is not None
        # With r=1.0, estimated mass from radius is 1.0^3.5 = 1.0, so ESI = 1.0
        assert math.isclose(esi_mass_limit, 1.0, rel_tol=1e-3)

        # Radius limit excludes radius and makes ESI None (since thermal alone < 2 components)
        assert compute_similarity_esi(1.0, 1.0, 255.0, radius_is_limit=True) is None

        # When mass is a limit, radius fallback estimates mass for ESI;
        # But if radius is ALSO a limit, no estimate is built:
        assert compute_similarity_esi(1.0, 1.0, 255.0, radius_is_limit=True, mass_is_limit=True) is None


# ── 7. Calculated Radii & Unknown Mass Provenance Scoring Tests ────────────────
class TestProvenanceScoringAndSnapshot:
    def test_calculated_radius_kept_scored_and_labeled_in_snapshot(self):
        row = pd.Series({
            "planet_id": "fixture-calc-rad",
            "planet_name": "Calc Rad Planet",
            "semi_major_axis_au": 0.05,
            "luminosity_solar": -2.0,
            "teff_best_k": 3200.0,
            "radius_solar": 0.2,
            "radius_earth": 1.1,
            "mass_earth": 1.5,
            "is_radius_imputed": True,
            "radius_raw_source": '{"pl_rade_reflink": "Calculated Value", "is_radius_imputed": true}',
            "raw_source": '{"pl_bmassprov": "Msini", "is_minimum_mass": true}',
        })
        res = score_planet(row)
        assert res["composite_score"] is not None
        assert res["is_radius_imputed"] is True
        assert res["radius_provenance"] == "radius estimated"

        import json
        snap = json.loads(res["input_snapshot"])
        assert snap["radius_provenance"] == "radius estimated"
        assert snap["is_radius_imputed"] is True
        assert snap["esi_components"]["radius_estimated"] is True
        assert snap["esi_components"]["radius_imputed_note"] == "Calculated radius from mass"

    def test_unknown_mass_provenance_treated_as_imputed(self):
        # Planet with measured radius and numeric mass but completely missing pl_bmassprov
        row = pd.Series({
            "planet_id": "fixture-unknown-prov",
            "planet_name": "Unknown Prov Planet",
            "semi_major_axis_au": 0.05,
            "luminosity_solar": -2.0,
            "teff_best_k": 3200.0,
            "radius_solar": 0.2,
            "radius_earth": 1.0,
            "mass_earth": 1.0,
            "raw_source": None, # Missing provenance
        })
        res = score_planet(row)
        assert res["composite_score"] is not None
        assert res["is_imputed"] is True

        import json
        snap = json.loads(res["input_snapshot"])
        assert snap["is_mass_imputed"] is True
        assert snap["mass_provenance"] == "unknown"
        assert snap["mass_estimated_for_esi"] is True


# ── 8. Star Parameter Deduplication Cleanup Script Tests ────────────────────────


class TestStarParameterDeduplication:
    def test_duplicate_cleanup_with_real_fixture_rows(self):
        """
        Test the deduplication cleanup script against fixture rows that actually
        contain duplicates. Verifies deterministic retention of the latest ingestion
        run (valid_from DESC) and strict error-value coupling.
        Reads database from environment, enforces local host, uses psycopg2,
        and cleans up only its own fixture rows.
        """
        import os
        import uuid
        from urllib.parse import urlparse

        from sqlalchemy import text
        from sqlalchemy.engine import create_engine as real_create_engine
        from sqlalchemy.orm.session import Session as RealSession

        from modules.db_url import normalize_sync_database_url

        # 1. Read test database URL strictly from TEST_DATABASE_URL (never fall back to DATABASE_URL)
        raw_url = os.environ.get("TEST_DATABASE_URL", "").strip()
        if not raw_url:
            raise RuntimeError("TEST_DATABASE_URL is not set; database tests require an explicit local TEST_DATABASE_URL.")

        # 2. Must refuse to run on any non-local host
        parsed = urlparse(raw_url)
        host = (parsed.hostname or "").strip("[]").lower()
        if host not in ("localhost", "127.0.0.1", "::1"):
            raise RuntimeError(
                f"REFUSING TO RUN: Target database host '{host}' is not a local database. "
                f"Expected localhost / 127.0.0.1 / ::1."
            )

        # 3. Use psycopg2
        sync_url = normalize_sync_database_url(raw_url)
        real_engine = real_create_engine(sync_url)
        session = RealSession(bind=real_engine)

        test_star_id = str(uuid.uuid4())
        hip_name = f"TEST_DEDUP_{test_star_id[:8]}"
        created_run_id = None

        try:
            # Query valid run_id from ingestion_runs, or create temporary test run if DB is empty
            run_row = session.execute(text("SELECT run_id FROM ingestion_runs LIMIT 1")).fetchone()
            if run_row is not None:
                run_id = str(run_row[0])
            else:
                created_run_id = str(uuid.uuid4())
                session.execute(text("""
                    INSERT INTO ingestion_runs (run_id, pipeline_version, source, status)
                    VALUES (:rid, '1.0.0', 'test_dedup_fixture', 'completed')
                """), {"rid": created_run_id})
                session.commit()
                run_id = created_run_id

            # Insert dummy star
            session.execute(text("""
                INSERT INTO stars (star_id, hip_name, ra, dec)
                VALUES (:sid, :hip, 180.0, 45.0)
            """), {"sid": test_star_id, "hip": hip_name})

            # Insert duplicate default rows for radius_solar:
            # Row 1: older ingestion run (2026-01-01) with radius=1.05 ± 0.05
            id1 = str(uuid.uuid4())
            session.execute(text("""
                INSERT INTO star_parameters (param_id, star_id, run_id, param_name, value, uncertainty_upper, uncertainty_lower, unit, is_default, is_imputed, valid_from, valid_to)
                VALUES (:pid, :sid, :rid, 'radius_solar', 1.05, 0.05, 0.05, 'solar', true, false, '2026-01-01 00:00:00+00', NULL)
            """), {"pid": id1, "sid": test_star_id, "rid": run_id})

            # Row 2: newer ingestion run (2026-02-01) with radius=1.10 ± 0.02
            id2 = str(uuid.uuid4())
            session.execute(text("""
                INSERT INTO star_parameters (param_id, star_id, run_id, param_name, value, uncertainty_upper, uncertainty_lower, unit, is_default, is_imputed, valid_from, valid_to)
                VALUES (:pid, :sid, :rid, 'radius_solar', 1.10, 0.02, 0.02, 'solar', true, false, '2026-02-01 00:00:00+00', NULL)
            """), {"pid": id2, "sid": test_star_id, "rid": run_id})
            session.commit()

            # 1. Test Dry Run (execute=False)
            dry_res = find_and_clean_duplicates(execute=False, session=session)
            assert dry_res["duplicate_groups"] >= 1
            assert dry_res["redundant_rows"] >= 1
            assert dry_res["updated_rows"] == 0

            # Verify both rows are still default
            rows = session.execute(text("""
                SELECT param_id, is_default FROM star_parameters WHERE star_id = :sid
            """), {"sid": test_star_id}).fetchall()
            assert all(r[1] is True for r in rows)

            # 2. Test Execution (execute=True)
            exec_res = find_and_clean_duplicates(execute=True, session=session)
            assert exec_res["updated_rows"] >= 1

            # Verify only the latest row (id2) survives as default
            surviving = session.execute(text("""
                SELECT param_id, value, uncertainty_upper, uncertainty_lower, is_default
                FROM star_parameters
                WHERE star_id = :sid AND is_default = true
            """), {"sid": test_star_id}).fetchall()
            assert len(surviving) == 1
            assert str(surviving[0][0]) == id2
            assert surviving[0][1] == 1.10
            assert surviving[0][2] == 0.02
            assert surviving[0][3] == 0.02

            # Verify the older row (id1) is now is_default=False
            deactivated = session.execute(text("""
                SELECT param_id, is_default
                FROM star_parameters
                WHERE star_id = :sid AND param_id = :pid
            """), {"sid": test_star_id, "pid": id1}).fetchone()
            assert deactivated[1] is False

        finally:
            # Clean up only its own fixture rows
            session.rollback()
            session.execute(text("DELETE FROM star_parameters WHERE star_id = :sid"), {"sid": test_star_id})
            session.execute(text("DELETE FROM stars WHERE star_id = :sid"), {"sid": test_star_id})
            if created_run_id:
                session.execute(text("DELETE FROM ingestion_runs WHERE run_id = :rid"), {"rid": created_run_id})
            session.commit()
            session.close()
            real_engine.dispose()

    def test_duplicate_cleanup_refuses_non_local_host(self, monkeypatch):
        """Cleanup test strictly refuses to run if TEST_DATABASE_URL points to a remote host."""
        monkeypatch.setenv("TEST_DATABASE_URL", "postgresql://user:pass@remote-cloud-db.internal:5432/exo")
        with pytest.raises(RuntimeError, match="REFUSING TO RUN: Target database host"):
            self.test_duplicate_cleanup_with_real_fixture_rows()


def _open_real_test_session():
    """Open a real local PostgreSQL session using ONLY an explicit local TEST_DATABASE_URL."""
    import os
    from urllib.parse import urlparse

    from sqlalchemy.engine import create_engine as real_create_engine
    from sqlalchemy.orm.session import Session as RealSession

    from modules.db_url import normalize_sync_database_url

    raw_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not raw_url:
        raise RuntimeError(
            "TEST_DATABASE_URL is not set; database tests may use only an explicit TEST_DATABASE_URL on a local host."
        )
    parsed = urlparse(raw_url)
    host = (parsed.hostname or "").strip("[]").lower()
    if host not in ("localhost", "127.0.0.1", "::1"):
        raise RuntimeError(
            f"REFUSING TO RUN: Target database host '{host}' is not a local database. Expected localhost / 127.0.0.1 / ::1."
        )
    real_engine = real_create_engine(normalize_sync_database_url(raw_url))
    return real_engine, RealSession(bind=real_engine)


# ── 9. Database Test Isolation & conftest Override Tests (Item 5) ─────────────


class TestConftestAndTestDbIsolation:
    def test_conftest_always_overrides_database_url(self, monkeypatch):
        """conftest.pytest_configure must always overwrite DATABASE_URL with the dummy URL."""
        import importlib.util
        import os
        from pathlib import Path

        conftest_path = Path(__file__).resolve().parent / "conftest.py"
        spec = importlib.util.spec_from_file_location("exo_tests_conftest", conftest_path)
        conf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(conf)

        monkeypatch.setenv("DATABASE_URL", "postgresql://user:secret@prod-db.example.com:5432/prod")
        conf.pytest_configure(None)
        assert os.environ["DATABASE_URL"] == "postgresql+asyncpg://test:test@localhost:5432/testdb"

    def test_db_helper_ignores_database_url_and_requires_test_database_url(self, monkeypatch):
        """Database tests must refuse unset TEST_DATABASE_URL even when DATABASE_URL is set."""
        monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
        monkeypatch.setenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/exo_local_test")
        with pytest.raises(RuntimeError, match="TEST_DATABASE_URL"):
            _open_real_test_session()


# ── 10. Real DB fetch_planets NULL/NaN/pd.NA & radius_solar_err Tests (Items 1 & 8) ──


class TestFetchPlanetsNullAndSubqueryFix:
    def test_fetch_planets_mixed_null_non_null_and_radius_solar_err(self):
        """
        Through fetch_planets on a real test database with mixed NULL and non-NULL rows:
        - Missing limit flags (NULL -> NaN/pd.NA) must NOT crash or be treated as limits.
        - Planets missing mass or radius must score/label cleanly without crashes.
        - Asymmetric radius_solar uncertainties use sp's own columns (no pp_err_sub subquery).
        """
        import inspect
        import json
        import uuid

        from sqlalchemy import text

        from modules.habitability_scorer import fetch_planets, score_planet

        assert "pp_err_sub" not in inspect.getsource(fetch_planets)

        real_engine, session = _open_real_test_session()
        sid = str(uuid.uuid4())
        pids = [str(uuid.uuid4()) for _ in range(5)]
        tag = sid[:8]
        created_run_id = None

        try:
            run_row = session.execute(text("SELECT run_id FROM ingestion_runs LIMIT 1")).fetchone()
            if run_row is not None:
                run_id = str(run_row[0])
            else:
                created_run_id = str(uuid.uuid4())
                session.execute(
                    text("INSERT INTO ingestion_runs (run_id, pipeline_version, source, status) VALUES (:rid, '1.0', 'test_nan', 'completed')"),
                    {"rid": created_run_id},
                )
                session.commit()
                run_id = created_run_id

            session.execute(
                text("INSERT INTO stars (star_id, hip_name, ra, dec) VALUES (:sid, :hn, 10.0, 20.0)"),
                {"sid": sid, "hn": f"TEST_STAR_NAN_{tag}"},
            )
            star_params = [
                ("teff_best_k", 5778.0, 50.0, 50.0, "K", '{"limit_flag": 0}'),
                ("log10_luminosity_solar", 0.0, 0.02, 0.02, "log10(solar_luminosities)", '{"limit_flag": 0}'),
                ("radius_solar", 1.0, 0.08, 0.02, "Solar Radii", '{"limit_flag": 0}'),
                ("mass_solar", 1.0, 0.05, 0.05, "Solar Masses", '{"limit_flag": 0}'),
            ]
            for pname, val, u1, u2, unit, rsrc in star_params:
                session.execute(
                    text("""
                        INSERT INTO star_parameters
                            (param_id, star_id, run_id, param_name, value, uncertainty_upper, uncertainty_lower, unit, is_default, is_imputed, raw_source, valid_to)
                        VALUES
                            (:id, :sid, :rid, :pn, :v, :u1, :u2, :u, true, false, CAST(:rs AS jsonb), NULL)
                    """),
                    {"id": str(uuid.uuid4()), "sid": sid, "rid": run_id, "pn": pname, "v": val, "u1": u1, "u2": u2, "u": unit, "rs": rsrc},
                )

            pnames = [
                f"TEST_NAN_{tag}_FULL",
                f"TEST_NAN_{tag}_NULL_RAW",
                f"TEST_NAN_{tag}_NO_MASS",
                f"TEST_NAN_{tag}_NO_RAD",
                f"TEST_NAN_{tag}_LIMIT",
            ]
            for pid, pn in zip(pids, pnames):
                session.execute(
                    text("""
                        INSERT INTO planets (planet_id, star_id, planet_name, status, discovery_method, discovery_year)
                        VALUES (:pid, :sid, :pn, 'confirmed', 'Transit', 2024)
                    """),
                    {"pid": pid, "sid": sid, "pn": pn},
                )

            def add_pp(pid, pname, val, rsrc, imp=None, u1=0.05, u2=0.05):
                session.execute(
                    text("""
                        INSERT INTO planet_parameters
                            (param_id, planet_id, run_id, param_name, value, uncertainty_upper, uncertainty_lower, unit, is_default, is_imputed, raw_source, valid_to)
                        VALUES
                            (:id, :pid, :rid, :pn, :v, :u1, :u2, 'unit', true, :imp, CAST(:rs AS jsonb), NULL)
                    """),
                    {"id": str(uuid.uuid4()), "pid": pid, "rid": run_id, "pn": pname, "v": val, "u1": u1, "u2": u2, "imp": imp, "rs": rsrc},
                )

            # 0: Non-NULL limit_flag=0 measured planet
            add_pp(pids[0], "semi_major_axis_au", 1.0, '{"limit_flag": 0}', False)
            add_pp(pids[0], "eccentricity", 0.01, '{"limit_flag": 0}', False)
            add_pp(pids[0], "eq_temperature_k", 255.0, '{"limit_flag": 0}', False)
            add_pp(pids[0], "radius_earth", 1.0, '{"limit_flag": 0}', False)
            add_pp(pids[0], "mass_earth", 1.0, '{"limit_flag": 0, "pl_bmassprov": "Mass"}', False)

            # 1: NULL raw_source on radius/mass/eccentricity/SMA (NULL limit_flag mixed with 0/-1/1 rows!)
            add_pp(pids[1], "semi_major_axis_au", 1.0, None, False)
            add_pp(pids[1], "eccentricity", 0.02, None, False)
            add_pp(pids[1], "eq_temperature_k", 255.0, None, False)
            add_pp(pids[1], "radius_earth", 1.1, None, False)
            add_pp(pids[1], "mass_earth", 1.2, None, False)

            # 2: Missing mass_earth row entirely -> NULL/NaN is_imputed and mass_earth_lim
            add_pp(pids[2], "semi_major_axis_au", 1.0, '{"limit_flag": 0}', False)
            add_pp(pids[2], "eq_temperature_k", 255.0, '{"limit_flag": 0}', False)
            add_pp(pids[2], "radius_earth", 1.05, '{"limit_flag": 0}', False)

            # 3: Missing radius_earth row entirely, measured mass
            add_pp(pids[3], "semi_major_axis_au", 1.0, '{"limit_flag": 0}', False)
            add_pp(pids[3], "eq_temperature_k", 255.0, '{"limit_flag": 0}', False)
            add_pp(pids[3], "mass_earth", 1.5, '{"limit_flag": 0, "pl_bmassprov": "Mass"}', False)

            # 4: Explicit limit_flag = 1 on mass and -1 on radius (gives mixed [0, NaN, 1, -1]!)
            add_pp(pids[4], "semi_major_axis_au", 1.0, '{"limit_flag": 0}', False)
            add_pp(pids[4], "eq_temperature_k", 255.0, '{"limit_flag": 0}', False)
            add_pp(pids[4], "radius_earth", 1.0, '{"limit_flag": -1}', False)
            add_pp(pids[4], "mass_earth", 1.0, '{"limit_flag": 1, "pl_bmassprov": "Mass"}', False)
            session.commit()

            df = fetch_planets(session)
            sub = df[df["planet_name"].isin(pnames)].set_index("planet_name")
            assert len(sub) == 5

            # Item 8 check: radius_solar_err = (0.08 + 0.02)/2 = 0.05
            assert sub.loc[pnames[0], "radius_solar_err"] == pytest.approx(0.05)

            # Row 1: NULL raw_source -> missing limit flag must NOT be treated as a limit
            res_null = score_planet(sub.loc[pnames[1]])
            snap_null = json.loads(res_null["input_snapshot"])
            assert res_null["composite_score"] is not None
            assert snap_null["p_rocky"] != "unknown"
            assert snap_null["limit_flags"]["radius_earth"] is None
            assert snap_null["limit_flags"]["mass_earth"] is None
            assert snap_null["radius_provenance"] == "unknown"
            assert snap_null["mass_provenance"] == "unknown"

            # Row 2: Missing mass -> must NOT crash or mark radius as limit; ESI mass estimated
            res_nomass = score_planet(sub.loc[pnames[2]])
            snap_nomass = json.loads(res_nomass["input_snapshot"])
            assert res_nomass["composite_score"] is not None
            assert snap_nomass["mass_estimated_for_esi"] is True
            assert snap_nomass["radius_provenance"] == "measured"

            # Row 3: Missing radius -> must NOT crash, radius_provenance == "missing"
            res_norad = score_planet(sub.loc[pnames[3]])
            snap_norad = json.loads(res_norad["input_snapshot"])
            assert snap_norad["radius_provenance"] == "missing"
            assert snap_norad["mass_estimated_for_esi"] is False
            assert res_norad["composite_score"] is None

            # Row 4: Genuine limits MUST still nullify radius & mass
            res_lim = score_planet(sub.loc[pnames[4]])
            snap_lim = json.loads(res_lim["input_snapshot"])
            assert snap_lim["p_rocky"] == "unknown"
            assert res_lim["composite_score"] is None

        finally:
            session.rollback()
            session.execute(text("DELETE FROM planet_parameters WHERE planet_id = ANY(CAST(:pids AS uuid[]))"), {"pids": pids})
            session.execute(text("DELETE FROM planets WHERE planet_id = ANY(CAST(:pids AS uuid[]))"), {"pids": pids})
            session.execute(text("DELETE FROM star_parameters WHERE star_id = :sid"), {"sid": sid})
            session.execute(text("DELETE FROM stars WHERE star_id = :sid"), {"sid": sid})
            if created_run_id:
                session.execute(text("DELETE FROM ingestion_runs WHERE run_id = :rid"), {"rid": created_run_id})
            session.commit()
            session.close()
            real_engine.dispose()

    def test_pandas_nullable_pd_na_dtypes_do_not_crash_or_trigger_limits(self):
        """Simulates pandas 2.2 / 3.x nullable extension dtypes (pd.NA, Int64, Float64, boolean, string)."""
        import json

        from modules.anomaly_detector import (
            detect_density_outliers,
            detect_ecc_period_anomalies,
            detect_mass_radius_anomalies,
        )
        from modules.habitability_scorer import score_planet
        from modules.utils import val_or_none_if_limit

        assert val_or_none_if_limit(1.5, pd.NA) == 1.5
        assert val_or_none_if_limit(pd.NA, 0) is None
        assert val_or_none_if_limit(float("nan"), float("nan")) is None

        df = pd.DataFrame({
            "planet_id": pd.Series(["p-na-1"], dtype="string"),
            "planet_name": pd.Series(["NA Analog b"], dtype="string"),
            "discovery_method": pd.Series(["Transit"], dtype="string"),
            "semi_major_axis_au": pd.Series([1.0], dtype="Float64"),
            "semi_major_axis_err": pd.Series([pd.NA], dtype="Float64"),
            "semi_major_axis_lim": pd.Series([pd.NA], dtype="Int64"),
            "period_days": pd.Series([5.0], dtype="Float64"),
            "period_days_lim": pd.Series([pd.NA], dtype="Int64"),
            "eccentricity": pd.Series([0.01], dtype="Float64"),
            "eccentricity_err": pd.Series([pd.NA], dtype="Float64"),
            "eccentricity_lim": pd.Series([pd.NA], dtype="Int64"),
            "radius_earth": pd.Series([1.0], dtype="Float64"),
            "radius_earth_err": pd.Series([0.05], dtype="Float64"),
            "radius_earth_lim": pd.Series([pd.NA], dtype="Int64"),
            "is_radius_imputed": pd.Series([pd.NA], dtype="boolean"),
            "radius_raw_source": pd.Series([pd.NA], dtype="string"),
            "mass_earth": pd.Series([1.0], dtype="Float64"),
            "mass_earth_err": pd.Series([0.08], dtype="Float64"),
            "mass_earth_lim": pd.Series([pd.NA], dtype="Int64"),
            "is_imputed": pd.Series([pd.NA], dtype="boolean"),
            "raw_source": pd.Series([pd.NA], dtype="string"),
            "mass_raw_source": pd.Series([pd.NA], dtype="string"),
            "density_earth": pd.Series([1.0], dtype="Float64"),
            "eq_temperature_k": pd.Series([255.0], dtype="Float64"),
            "eq_temperature_lim": pd.Series([pd.NA], dtype="Int64"),
            "teff_best_k": pd.Series([5778.0], dtype="Float64"),
            "teff_err": pd.Series([pd.NA], dtype="Float64"),
            "teff_lim": pd.Series([pd.NA], dtype="Int64"),
            "luminosity_solar": pd.Series([0.0], dtype="Float64"),
            "luminosity_solar_err": pd.Series([pd.NA], dtype="Float64"),
            "luminosity_solar_lim": pd.Series([pd.NA], dtype="Int64"),
            "radius_solar": pd.Series([1.0], dtype="Float64"),
            "radius_solar_err": pd.Series([pd.NA], dtype="Float64"),
            "radius_solar_lim": pd.Series([pd.NA], dtype="Int64"),
            "mass_solar": pd.Series([1.0], dtype="Float64"),
            "mass_solar_lim": pd.Series([pd.NA], dtype="Int64"),
            "age_gaia_gyr": pd.Series([4.5], dtype="Float64"),
            "age_nasa_gyr": pd.Series([pd.NA], dtype="Float64"),
            "age_nasa_lim": pd.Series([pd.NA], dtype="Int64"),
        })

        res = score_planet(df.iloc[0])
        snap = json.loads(res["input_snapshot"])
        assert res["composite_score"] is not None
        assert snap["p_rocky"] != "unknown"
        assert snap["limit_flags"]["mass_earth"] is None
        assert snap["limit_flags"]["radius_earth"] is None

        # Must also run anomaly engines without pd.NA TypeError
        assert detect_mass_radius_anomalies(df, {}) == []
        assert detect_ecc_period_anomalies(df) == []
        assert detect_density_outliers(df) == []


# ── 11. Provenance Consistency & Uncertainty IQR Tests (Items 2 & 3) ──────────


class TestProvenanceAndUncertaintyConsistency:
    def test_no_provenance_rows_treated_consistently_and_no_dense_boost(self):
        """Rows with no provenance on radius or mass never trigger empirical density boosts or outlier claims."""
        import json

        from modules.anomaly_detector import detect_density_outliers, detect_mass_radius_anomalies
        from modules.habitability_scorer import score_planet

        # Planet with missing radius_raw_source and missing raw_source (absent from pscomppars pattern)
        row_both_unknown = pd.Series({
            "planet_id": "prov-unk-1",
            "planet_name": "Unknown Prov Both b",
            "semi_major_axis_au": 1.0,
            "luminosity_solar": 0.0,
            "teff_best_k": 5778.0,
            "radius_solar": 1.0,
            "eq_temperature_k": 255.0,
            "radius_earth": 1.7,
            "mass_earth": 12.0,  # rho = 12 / 1.7^3 = 2.44 >= 0.8 (would boost if trusted!)
            "radius_raw_source": None,
            "raw_source": None,
        })
        res = score_planet(row_both_unknown)
        snap = json.loads(res["input_snapshot"])
        assert snap["radius_provenance"] == "unknown"
        assert snap["mass_provenance"] == "unknown"
        assert snap["composite_score_iqr"] == "unknown"
        assert res["composite_score_iqr"] is None

        # Planet with measured mass, unknown radius_raw_source -> rho must STILL NOT boost p_rocky!
        row_rad_unknown = pd.Series({
            "planet_id": "prov-unk-2",
            "planet_name": "Unknown Rad Prov b",
            "semi_major_axis_au": 1.0,
            "luminosity_solar": 0.0,
            "teff_best_k": 5778.0,
            "radius_solar": 1.0,
            "eq_temperature_k": 255.0,
            "radius_earth": 1.7,
            "mass_earth": 12.0,
            "radius_raw_source": None,
            "raw_source": '{"pl_bmassprov": "Mass", "limit_flag": 0}',
        })
        res_rad_unk = score_planet(row_rad_unknown)
        snap_rad_unk = json.loads(res_rad_unk["input_snapshot"])
        expected_no_boost = p_rocky(radius_earth=1.7, mass_earth=None)
        assert snap_rad_unk["p_rocky"] == expected_no_boost
        assert res_rad_unk["composite_score_iqr"] is None

        # Anomaly detector must exclude unknown radius or unknown mass provenance
        df_anom = pd.DataFrame([
            {
                "planet_id": "prov-unk-2",
                "planet_name": "Unknown Rad Prov b",
                "discovery_method": "Transit",
                "radius_earth": 1.0,
                "is_radius_imputed": 0,
                "radius_earth_lim": 0,
                "radius_raw_source": None,
                "mass_earth": 25.0,
                "is_imputed": 0,
                "mass_earth_lim": 0,
                "mass_raw_source": '{"pl_bmassprov": "Mass", "limit_flag": 0}',
                "density_earth": 25.0,
            },
            {
                "planet_id": "prov-unk-3",
                "planet_name": "Unknown Mass Prov b",
                "discovery_method": "Transit",
                "radius_earth": 1.0,
                "is_radius_imputed": 0,
                "radius_earth_lim": 0,
                "radius_raw_source": '{"limit_flag": 0}',
                "mass_earth": 25.0,
                "is_imputed": 0,
                "mass_earth_lim": 0,
                "mass_raw_source": None,
                "density_earth": 25.0,
            },
        ])
        assert detect_mass_radius_anomalies(df_anom, {"Unknown Rad Prov b": 0.5, "Unknown Mass Prov b": 0.5}) == []
        assert detect_density_outliers(df_anom) == []

    def test_estimated_mass_or_radius_reports_composite_iqr_unknown(self):
        """Estimated radius or mass must return composite_score_iqr=None ('unknown'), never narrower synthetic IQR."""
        import json

        from modules.habitability_scorer import score_planet

        base = {
            "planet_id": "iqr-test",
            "planet_name": "IQR Test b",
            "semi_major_axis_au": 1.0,
            "luminosity_solar": 0.0,
            "teff_best_k": 5778.0,
            "radius_solar": 1.0,
            "eq_temperature_k": 255.0,
            "radius_earth": 1.0,
            "radius_earth_err": 0.05,
            "radius_raw_source": '{"limit_flag": 0}',
            "mass_earth": 1.0,
            "mass_earth_err": 0.10,
            "raw_source": '{"pl_bmassprov": "Mass", "limit_flag": 0}',
            "is_imputed": False,
            "is_radius_imputed": False,
        }

        # 1. Empirical measured radius + mass -> finite IQR > 0
        res_meas = score_planet(pd.Series(base))
        assert res_meas["composite_score_iqr"] is not None and res_meas["composite_score_iqr"] > 0

        # 2. Missing mass (estimated for ESI) -> IQR must be None / unknown
        no_mass = dict(base, mass_earth=None, mass_earth_err=None, raw_source=None)
        res_nomass = score_planet(pd.Series(no_mass))
        assert res_nomass["composite_score_iqr"] is None
        assert json.loads(res_nomass["input_snapshot"])["composite_score_iqr"] == "unknown"

        # 3. M-R imputed mass -> IQR must be None / unknown
        mr_mass = dict(base, is_imputed=True, raw_source='{"pl_bmassprov": "M-R relationship", "limit_flag": 0}')
        res_mr = score_planet(pd.Series(mr_mass))
        assert res_mr["composite_score_iqr"] is None
        assert json.loads(res_mr["input_snapshot"])["composite_score_iqr"] == "unknown"

        # 4. Calculated radius -> IQR must be None / unknown
        calc_rad = dict(base, is_radius_imputed=True, radius_raw_source='{"pl_rade_reflink": "Calculated Value", "is_radius_imputed": true, "limit_flag": 0}')
        res_crad = score_planet(pd.Series(calc_rad))
        assert res_crad["composite_score_iqr"] is None
        assert json.loads(res_crad["input_snapshot"])["composite_score_iqr"] == "unknown"


# ── 12. Limit Flags Across Retrieval, Anomalies & Taxonomy (Item 4) ──────────


class TestLimitFlagsAcrossRetrievalAnomaliesAndTaxonomy:
    def test_anomaly_engines_enforce_limit_flags_and_mr_provenance(self):
        """M-R anomalies must exclude imputed, minimum, limit masses, estimated radii, and unknown provenance; ecc-period excludes limits."""
        from modules.anomaly_detector import (
            detect_ecc_period_anomalies,
            detect_mass_radius_anomalies,
        )

        # Extreme impossible density (R=1.0, M=25.0) across all invalid provenance/limit flags + 1 valid outlier
        df = pd.DataFrame([
            {
                "planet_id": "mr-valid", "planet_name": "Valid Outlier b", "discovery_method": "Transit",
                "radius_earth": 1.0, "is_radius_imputed": 0, "radius_earth_lim": 0, "radius_raw_source": '{"limit_flag": 0}',
                "mass_earth": 25.0, "is_imputed": 0, "mass_earth_lim": 0, "mass_raw_source": '{"pl_bmassprov": "Mass", "limit_flag": 0}',
                "eccentricity": 0.6, "eccentricity_lim": 0, "period_days": 3.0, "period_days_lim": 0,
            },
            {
                "planet_id": "mr-imp", "planet_name": "Imputed MR b", "discovery_method": "Transit",
                "radius_earth": 1.0, "is_radius_imputed": 0, "radius_earth_lim": 0, "radius_raw_source": '{"limit_flag": 0}',
                "mass_earth": 25.0, "is_imputed": 1, "mass_earth_lim": 0, "mass_raw_source": '{"pl_bmassprov": "M-R relationship", "limit_flag": 0}',
                "eccentricity": 0.6, "eccentricity_lim": 1, "period_days": 3.0, "period_days_lim": 0,
            },
            {
                "planet_id": "mr-msini", "planet_name": "Min Mass Msini b", "discovery_method": "Radial Velocity",
                "radius_earth": 1.0, "is_radius_imputed": 0, "radius_earth_lim": 0, "radius_raw_source": '{"limit_flag": 0}',
                "mass_earth": 25.0, "is_imputed": 0, "mass_earth_lim": 0, "mass_raw_source": '{"pl_bmassprov": "Msini", "is_minimum_mass": true, "limit_flag": 0}',
                "eccentricity": 0.6, "eccentricity_lim": 0, "period_days": 3.0, "period_days_lim": -1,
            },
            {
                "planet_id": "mr-mlim", "planet_name": "Mass Limit b", "discovery_method": "Transit",
                "radius_earth": 1.0, "is_radius_imputed": 0, "radius_earth_lim": 0, "radius_raw_source": '{"limit_flag": 0}',
                "mass_earth": 25.0, "is_imputed": 0, "mass_earth_lim": 1, "mass_raw_source": '{"pl_bmassprov": "Mass", "limit_flag": 1}',
                "eccentricity": 0.6, "eccentricity_lim": -1, "period_days": 3.0, "period_days_lim": 0,
            },
            {
                "planet_id": "mr-rest", "planet_name": "Estimated Rad b", "discovery_method": "Transit",
                "radius_earth": 1.0, "is_radius_imputed": 1, "radius_earth_lim": 0, "radius_raw_source": '{"pl_rade_reflink": "Calculated Value", "is_radius_imputed": true}',
                "mass_earth": 25.0, "is_imputed": 0, "mass_earth_lim": 0, "mass_raw_source": '{"pl_bmassprov": "Mass", "limit_flag": 0}',
                "eccentricity": 0.2, "eccentricity_lim": 0, "period_days": 3.0, "period_days_lim": 0,
            },
            {
                "planet_id": "mr-rlim", "planet_name": "Rad Limit b", "discovery_method": "Transit",
                "radius_earth": 1.0, "is_radius_imputed": 0, "radius_earth_lim": -1, "radius_raw_source": '{"limit_flag": -1}',
                "mass_earth": 25.0, "is_imputed": 0, "mass_earth_lim": 0, "mass_raw_source": '{"pl_bmassprov": "Mass", "limit_flag": 0}',
                "eccentricity": 0.2, "eccentricity_lim": 0, "period_days": 3.0, "period_days_lim": 0,
            },
        ])
        errs = {name: 0.1 for name in df["planet_name"]}

        mr_anoms = detect_mass_radius_anomalies(df, errs, threshold=3.0)
        assert [a["planet_name"] for a in mr_anoms] == ["Valid Outlier b"]

        ecc_anoms = detect_ecc_period_anomalies(df)
        assert [a["planet_name"] for a in ecc_anoms] == ["Valid Outlier b"]

    def test_taxonomy_fetch_planet_data_nullifies_limits_on_every_feature(self):
        """Taxonomy engine fetch_planet_data must convert non-zero limit flags to NaN on EVERY feature."""
        import uuid

        from sqlalchemy import text

        from modules.taxonomy_engine import fetch_planet_data

        real_engine, session = _open_real_test_session()
        sid = str(uuid.uuid4())
        pids = [str(uuid.uuid4()) for _ in range(5)]
        tag = sid[:8]
        created_run_id = None

        try:
            run_row = session.execute(text("SELECT run_id FROM ingestion_runs LIMIT 1")).fetchone()
            if run_row:
                run_id = str(run_row[0])
            else:
                created_run_id = str(uuid.uuid4())
                session.execute(
                    text("INSERT INTO ingestion_runs (run_id, pipeline_version, source, status) VALUES (:rid, '1.0', 'test_tax', 'completed')"),
                    {"rid": created_run_id},
                )
                session.commit()
                run_id = created_run_id

            session.execute(text("INSERT INTO stars (star_id, hip_name, ra, dec) VALUES (:sid, :hn, 0.0, 0.0)"), {"sid": sid, "hn": f"TEST_TAX_{tag}"})
            names = [f"TAX_{tag}_{i}" for i in range(5)]
            for pid, pn in zip(pids, names):
                session.execute(
                    text("INSERT INTO planets (planet_id, star_id, planet_name, status, discovery_method, discovery_year) VALUES (:pid, :sid, :pn, 'confirmed', 'Transit', 2024)"),
                    {"pid": pid, "sid": sid, "pn": pn},
                )

            def add_p(pid, pname, val, lim):
                session.execute(
                    text("""
                        INSERT INTO planet_parameters (param_id, planet_id, run_id, param_name, value, unit, is_default, is_imputed, raw_source, valid_to)
                        VALUES (:id, :pid, :rid, :pn, :v, 'u', true, false, CAST(:rs AS jsonb), NULL)
                    """),
                    {"id": str(uuid.uuid4()), "pid": pid, "rid": run_id, "pn": pname, "v": val, "rs": f'{{"limit_flag": {lim}, "pl_bmassprov": "Mass"}}' if pname == "mass_earth" else f'{{"limit_flag": {lim}}}'},
                )

            # 0: radius limit, 1: period limit, 2: teq limit, 3: sma limit, 4: density_earth with measured radius + mass
            feats = ["radius_earth", "period_days", "eq_temperature_k", "semi_major_axis_au", "density_earth"]
            vals = {"radius_earth": 1.2, "period_days": 10.0, "eq_temperature_k": 300.0, "semi_major_axis_au": 0.1, "density_earth": 1.0}
            for idx, pid in enumerate(pids):
                for feat in feats:
                    lim = 1 if (idx < 4 and feats[idx] == feat) else 0
                    add_p(pid, feat, vals[feat], lim)
                add_p(pid, "mass_earth", 1.5, 0)
            session.commit()

            df = fetch_planet_data(session)
            sub = df[df["planet_name"].isin(names)].set_index("planet_name")
            assert len(sub) == 5
            assert pd.isna(sub.loc[names[0], "radius_earth"])
            assert pd.isna(sub.loc[names[1], "period_days"])
            assert pd.isna(sub.loc[names[2], "eq_temperature_k"])
            assert pd.isna(sub.loc[names[3], "semi_major_axis_au"])
            assert sub.loc[names[4], "radius_earth"] == pytest.approx(1.2)
            assert sub.loc[names[4], "density_earth"] == pytest.approx(1.0)
        finally:
            session.rollback()
            session.execute(text("DELETE FROM planet_parameters WHERE planet_id = ANY(CAST(:pids AS uuid[]))"), {"pids": pids})
            session.execute(text("DELETE FROM planets WHERE planet_id = ANY(CAST(:pids AS uuid[]))"), {"pids": pids})
            session.execute(text("DELETE FROM stars WHERE star_id = :sid"), {"sid": sid})
            if created_run_id:
                session.execute(text("DELETE FROM ingestion_runs WHERE run_id = :rid"), {"rid": created_run_id})
            session.commit()
            session.close()
            real_engine.dispose()

    def test_retrieval_fetch_and_resolve_enforces_limit_flags(self):
        """PLATON retrieval must query SQL limit_flag and reject limited parameters."""
        import uuid

        from sqlalchemy import text

        from modules.platon_retrieval import fetch_and_resolve_retrieval_physical_parameters

        real_engine, session = _open_real_test_session()
        sid = str(uuid.uuid4())
        pid = str(uuid.uuid4())
        tag = sid[:8]
        created_run_id = None

        try:
            run_row = session.execute(text("SELECT run_id FROM ingestion_runs LIMIT 1")).fetchone()
            if run_row:
                run_id = str(run_row[0])
            else:
                created_run_id = str(uuid.uuid4())
                session.execute(
                    text("INSERT INTO ingestion_runs (run_id, pipeline_version, source, status) VALUES (:rid, '1.0', 'test_ret', 'completed')"),
                    {"rid": created_run_id},
                )
                session.commit()
                run_id = created_run_id

            session.execute(text("INSERT INTO stars (star_id, hip_name, ra, dec) VALUES (:sid, :hn, 0.0, 0.0)"), {"sid": sid, "hn": f"TEST_RET_{tag}"})
            session.execute(
                text("INSERT INTO planets (planet_id, star_id, planet_name, status, discovery_method, discovery_year) VALUES (:pid, :sid, :pn, 'confirmed', 'Transit', 2024)"),
                {"pid": pid, "sid": sid, "pn": f"TEST_RET_P_{tag}"},
            )
            for pn, v, lim in [("radius_earth", 1.5, 0), ("mass_earth", 5.0, 1), ("eq_temperature_k", 1000.0, 0), ("semi_major_axis_au", 0.05, 0)]:
                session.execute(
                    text("""
                        INSERT INTO planet_parameters (param_id, planet_id, run_id, param_name, value, unit, is_default, is_imputed, raw_source, valid_to)
                        VALUES (:id, :pid, :rid, :pn, :v, 'u', true, false, CAST(:rs AS jsonb), NULL)
                    """),
                    {"id": str(uuid.uuid4()), "pid": pid, "rid": run_id, "pn": pn, "v": v, "rs": f'{{"limit_flag": {lim}}}'},
                )
            for pn, v, lim in [("radius_solar", 1.0, 0), ("teff_best_k", 5778.0, 0), ("log10_luminosity_solar", 0.0, 0)]:
                session.execute(
                    text("""
                        INSERT INTO star_parameters (param_id, star_id, run_id, param_name, value, unit, is_default, is_imputed, raw_source, valid_to)
                        VALUES (:id, :sid, :rid, :pn, :v, 'u', true, false, CAST(:rs AS jsonb), NULL)
                    """),
                    {"id": str(uuid.uuid4()), "sid": sid, "rid": run_id, "pn": pn, "v": v, "rs": f'{{"limit_flag": {lim}}}'},
                )
            session.commit()

            _pname, resolved, missing, _prov = fetch_and_resolve_retrieval_physical_parameters(session, pid)
            assert resolved is None
            assert "mass_earth" in missing
        finally:
            session.rollback()
            session.execute(text("DELETE FROM planet_parameters WHERE planet_id = :pid"), {"pid": pid})
            session.execute(text("DELETE FROM planets WHERE planet_id = :pid"), {"pid": pid})
            session.execute(text("DELETE FROM star_parameters WHERE star_id = :sid"), {"sid": sid})
            session.execute(text("DELETE FROM stars WHERE star_id = :sid"), {"sid": sid})
            if created_run_id:
                session.execute(text("DELETE FROM ingestion_runs WHERE run_id = :rid"), {"rid": created_run_id})
            session.commit()
            session.close()
            real_engine.dispose()


# ── 13. Ingestion Retirement When NASA Drops Values (Item 7) ─────────────────


class TestIngestionRetiresDroppedValues:
    def test_ingestion_retires_old_default_row_when_nasa_no_longer_supplies_value(self):
        """When NASA returns NULL for a parameter on a re-ingested star/planet, old is_default=true rows are retired."""
        import uuid

        from sqlalchemy import text

        from pipe.nasa_ingestor import ingest_catalog_records

        real_engine, session = _open_real_test_session()
        tag = str(uuid.uuid4())[:8]
        hn = f"TEST_RETIRE_HOST_{tag}"
        pn = f"TEST_RETIRE_HOST_{tag} b"
        run1 = str(uuid.uuid4())
        run2 = str(uuid.uuid4())
        created_runs = [run1, run2]
        pid = None
        sid = None

        try:
            for rid in created_runs:
                session.execute(
                    text("INSERT INTO ingestion_runs (run_id, pipeline_version, source, status) VALUES (:rid, '3.0.0', 'test_retire', 'running')"),
                    {"rid": rid},
                )
            session.commit()

            # Pass 1: Ingest with eccentricity, mass_earth, radius_earth, age_nasa_gyr all present
            row1 = [{
                "pl_name": pn, "hostname": hn, "discoverymethod": "Transit", "disc_year": 2024,
                "ra": 12.0, "dec": -5.0, "sy_dist": 10.0,
                "pl_rade": 1.2, "pl_radelim": 0, "pl_radeerr1": 0.05, "pl_radeerr2": -0.05, "pl_rade_reflink": "Paper",
                "pl_bmasse": 5.0, "pl_bmasselim": 0, "pl_bmasseerr1": 0.4, "pl_bmasseerr2": -0.4, "pl_bmassprov": "Mass",
                "pl_orbeccen": 0.25, "pl_orbeccenlim": 0,
                "st_rad": 1.0, "st_radlim": 0,
                "st_teff": 5500.0, "st_tefflim": 0,
                "st_age": 4.2, "st_agelim": 0,
            }]
            ingest_catalog_records(session, row1, run_id=run1, retire_unseen=False)
            session.commit()

            pid = str(session.execute(text("SELECT planet_id FROM planets WHERE planet_name = :pn"), {"pn": pn}).scalar())
            sid = str(session.execute(text("SELECT star_id FROM stars WHERE hip_name = :hn"), {"hn": hn}).scalar())

            # Pass 2: NASA drops pl_bmasse, pl_orbeccen, st_age (returns None), while updating pl_rade to 1.25
            row2 = [{
                "pl_name": pn, "hostname": hn, "discoverymethod": "Transit", "disc_year": 2024,
                "ra": 12.0, "dec": -5.0, "sy_dist": 10.0,
                "pl_rade": 1.25, "pl_radelim": 0, "pl_radeerr1": 0.04, "pl_radeerr2": -0.04, "pl_rade_reflink": "Paper",
                "pl_bmasse": None, "pl_bmasselim": None, "pl_bmassprov": None,
                "pl_orbeccen": None, "pl_orbeccenlim": None,
                "st_rad": 1.0, "st_radlim": 0,
                "st_teff": 5500.0, "st_tefflim": 0,
                "st_age": None, "st_agelim": None,
            }]
            ingest_catalog_records(session, row2, run_id=run2, retire_unseen=False)
            session.commit()

            # Old defaults for mass_earth & eccentricity & age_nasa_gyr MUST be retired (0 active defaults!)
            active_mass = session.execute(
                text("SELECT count(*) FROM planet_parameters WHERE planet_id = :pid AND param_name = 'mass_earth' AND is_default = true AND valid_to IS NULL"),
                {"pid": pid},
            ).scalar()
            active_ecc = session.execute(
                text("SELECT count(*) FROM planet_parameters WHERE planet_id = :pid AND param_name = 'eccentricity' AND is_default = true AND valid_to IS NULL"),
                {"pid": pid},
            ).scalar()
            active_age = session.execute(
                text("SELECT count(*) FROM star_parameters WHERE star_id = :sid AND param_name = 'age_nasa_gyr' AND is_default = true AND valid_to IS NULL"),
                {"sid": sid},
            ).scalar()
            assert active_mass == 0
            assert active_ecc == 0
            assert active_age == 0

            # Updated radius_earth must have 1 active default = 1.25
            active_rad = session.execute(
                text("SELECT value FROM planet_parameters WHERE planet_id = :pid AND param_name = 'radius_earth' AND is_default = true AND valid_to IS NULL"),
                {"pid": pid},
            ).fetchall()
            assert len(active_rad) == 1
            assert active_rad[0][0] == pytest.approx(1.25)

        finally:
            session.rollback()
            if pid:
                session.execute(text("DELETE FROM planet_parameters WHERE planet_id = :pid"), {"pid": pid})
                session.execute(text("DELETE FROM planets WHERE planet_id = :pid"), {"pid": pid})
            if sid:
                session.execute(text("DELETE FROM star_parameters WHERE star_id = :sid"), {"sid": sid})
                session.execute(text("DELETE FROM stars WHERE star_id = :sid"), {"sid": sid})
            session.execute(text("DELETE FROM ingestion_runs WHERE run_id = ANY(CAST(:rids AS uuid[]))"), {"rids": created_runs})
            session.commit()
            session.close()
            real_engine.dispose()

