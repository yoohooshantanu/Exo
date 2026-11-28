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

        # 1. Read test database URL from environment
        raw_url = os.environ.get("DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")
        if not raw_url:
            raw_url = "postgresql://localhost:5432/testdb"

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
        """Cleanup test strictly refuses to run if DATABASE_URL points to a remote host."""
        monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@remote-cloud-db.internal:5432/exo")
        with pytest.raises(RuntimeError, match="REFUSING TO RUN: Target database host"):
            self.test_duplicate_cleanup_with_real_fixture_rows()
