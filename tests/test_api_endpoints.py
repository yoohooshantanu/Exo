"""
Tests for API endpoints using FastAPI's TestClient.

Mocks the database session so tests run without a live PostgreSQL instance.
Tests verify HTTP status codes, response shapes, query parameters, and error handling.
"""
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi.testclient import TestClient


# ── Build a mock session that returns realistic data ─────────────────────────

def _make_mock_session():
    """Create an AsyncMock session that behaves like SQLAlchemy AsyncSession."""
    session = AsyncMock()

    # Default: return empty results for any query
    result = MagicMock()
    result.mappings.return_value.all.return_value = []
    result.mappings.return_value.one_or_none.return_value = None
    result.mappings.return_value.one.return_value = {
        "total_planets": 5000, "total_stars": 4000,
        "total_spectra": 200, "scored_planets": 3000,
        "predicted_systems": 500, "biosig_detections": 50,
        "anomaly_flags": 300, "avg_hab_score": 0.42,
    }
    result.scalar.return_value = 0
    session.execute.return_value = result
    session.close = AsyncMock()
    return session


def _get_test_client():
    """Build a TestClient with the DB dependency overridden."""
    # We need to import app AFTER conftest has patched sqlalchemy
    from api.main import app
    from api.db import get_db

    mock_session = _make_mock_session()

    async def override_get_db():
        yield mock_session

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    return client, mock_session, app


# ── Health Endpoint ──────────────────────────────────────────────────────────

class TestHealthEndpoint:
    def test_health_returns_ok(self):
        client, _, app = _get_test_client()
        response = client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "ok"
        app.dependency_overrides.clear()


# ── Stats Endpoint ───────────────────────────────────────────────────────────

class TestStatsEndpoint:
    def test_stats_returns_200(self):
        from api.main import app
        from api.db import get_db

        # Build a mock session with the stats result pre-configured
        session = AsyncMock()
        stats_result = MagicMock()
        stats_result.mappings.return_value.one.return_value = {
            "stars": 4521,
            "planets": 5832,
            "habitability_scores": 3210,
            "orbital_predictions": 512,
            "molecule_detections": 67,
            "atmospheric_spectra": 247,
            "anomaly_flags": 318,
            "taxonomy_clusters": 42,
        }
        session.execute.return_value = stats_result
        session.close = AsyncMock()

        async def override_get_db():
            yield session

        app.dependency_overrides[get_db] = override_get_db
        client = TestClient(app)

        response = client.get("/api/stats")
        assert response.status_code == 200
        data = response.json()
        assert "stars" in data
        assert "planets" in data
        assert data["planets"] == 5832
        assert data["taxonomy_clusters"] == 42
        app.dependency_overrides.clear()


# ── Planets List Endpoint ────────────────────────────────────────────────────

class TestPlanetsListEndpoint:
    def test_planets_list_returns_200(self):
        client, session, app = _get_test_client()

        # Mock count query
        count_result = MagicMock()
        count_result.scalar.return_value = 2

        # Mock list query
        list_result = MagicMock()
        list_result.mappings.return_value.all.return_value = [
            {
                "planet_name": "TRAPPIST-1 e",
                "hostname": "TRAPPIST-1",
                "discovery_method": "Transit",
                "discovery_year": 2017,
                "radius_earth": 0.92,
                "mass_earth": 0.69,
                "period_days": 6.10,
                "eq_temperature_k": 251.0,
                "semi_major_axis_au": 0.029,
                "composite_score": 0.85,
                "discovery_score": 72.5,
                "hz_score": 0.91,
                "cluster_name": "Temperate Rocky",
            },
            {
                "planet_name": "Kepler-442 b",
                "hostname": "Kepler-442",
                "discovery_method": "Transit",
                "discovery_year": 2015,
                "radius_earth": 1.34,
                "mass_earth": None,
                "period_days": 112.3,
                "eq_temperature_k": 233.0,
                "semi_major_axis_au": 0.409,
                "composite_score": 0.72,
                "discovery_score": 55.1,
                "hz_score": 0.88,
                "cluster_name": "Cold Rocky",
            },
        ]

        # Return count first, then list
        session.execute.side_effect = [count_result, list_result]

        response = client.get("/api/planets?page=1&page_size=50")
        assert response.status_code == 200
        data = response.json()
        assert "items" in data
        assert "total" in data
        assert "page" in data
        assert "pages" in data
        assert data["total"] == 2
        assert len(data["items"]) == 2
        assert data["items"][0]["planet_name"] == "TRAPPIST-1 e"
        app.dependency_overrides.clear()

    def test_planets_list_pagination_params(self):
        client, session, app = _get_test_client()

        count_result = MagicMock()
        count_result.scalar.return_value = 0
        list_result = MagicMock()
        list_result.mappings.return_value.all.return_value = []
        session.execute.side_effect = [count_result, list_result]

        response = client.get("/api/planets?page=2&page_size=10")
        assert response.status_code == 200
        data = response.json()
        assert data["page"] == 2
        assert data["page_size"] == 10
        app.dependency_overrides.clear()

    def test_planets_list_invalid_page(self):
        client, _, app = _get_test_client()
        response = client.get("/api/planets?page=0")
        assert response.status_code == 422  # Validation error (ge=1)
        app.dependency_overrides.clear()

    def test_planets_list_oversized_page(self):
        client, _, app = _get_test_client()
        response = client.get("/api/planets?page_size=9999")
        assert response.status_code == 422  # Validation error (le=500)
        app.dependency_overrides.clear()


# ── Planet Detail Endpoint ───────────────────────────────────────────────────

class TestPlanetDetailEndpoint:
    def test_planet_not_found_returns_404(self):
        client, session, app = _get_test_client()

        # Mock: planet query returns None
        detail_result = MagicMock()
        detail_result.mappings.return_value.one_or_none.return_value = None
        session.execute.return_value = detail_result

        response = client.get("/api/planets/NonExistentPlanet-999z")
        assert response.status_code == 404
        app.dependency_overrides.clear()

    def test_planet_detail_returns_hz_scientific_fields(self):
        client, session, app = _get_test_client()

        detail_mock = MagicMock()
        detail_mock.mappings.return_value.one_or_none.return_value = {
            "planet_name": "Kepler-442 b",
            "planet_id": "test-planet-id",
            "hostname": "Kepler-442",
            "star_id": "test-star-id",
            "status": "confirmed",
            "discovery_method": "Transit",
            "discovery_year": 2015,
            "radius_earth": 1.34,
            "mass_earth": 2.34,
            "period_days": 112.3,
            "eq_temperature_k": 233.0,
            "semi_major_axis_au": 0.409,
            "eccentricity": 0.04,
            "density_earth": 0.98,
            "composite_score": 0.88,
            "composite_score_iqr": 0.03,
            "is_imputed": False,
            "is_radius_imputed": False,
            "mass_estimated_for_esi": True,
            "radius_provenance": "measured",
            "hz_score": 1.0,
            "incident_stellar_flux": 0.70,
            "incident_stellar_flux_err": 0.04,
            "flux_at_semi_major_axis": 0.699,
            "flux_periastron": 0.758,
            "flux_apastron": 0.646,
            "is_circular_approximation": False,
            "reference_mass_earth": 1.0,
            "mass_reference_note": "Boundaries computed for 1.0 M_earth reference atmosphere (Kopparapu et al. 2013, 2014).",
            "invalid_draw_fraction": 0.0,
            "conservative_hz": True,
            "optimistic_hz": True,
            "hz_classification": "conservative",
            "prob_conservative": 0.92,
            "prob_optimistic": 0.98,
            "hz_luminosity_solar": 0.117,
            "hz_luminosity_source": "derived",
            "teq_score": 0.95,
            "radius_esi_score": 0.98,
            "mass_esi_score": 0.94,
            "tidal_lock_score": 0.05,
            "xuv_escape_score": 0.70,
            "eccentricity_score": 0.99,
            "age_score": 0.80,
            "similarity_score": 0.95,
            "safety_score": 0.55,
            "cluster_label": 1,
            "cluster_name": "Temperate Terrestrial",
            "distance_to_centroid": 0.12,
            "discovery_score": 82.5,
            "observability_index": 75.0,
            "physical_triage_index": 85.0,
            "characterization_index": 78.0,
        }

        empty_list_mock = MagicMock()
        empty_list_mock.mappings.return_value.all.return_value = []

        session.execute.side_effect = [
            detail_mock,
            empty_list_mock,  # anomalies
            empty_list_mock,  # biosigs
            empty_list_mock,  # spectra
            empty_list_mock,  # sys_planets
            empty_list_mock,  # sys_gaps
            empty_list_mock,  # prov
        ]

        response = client.get("/api/planets/Kepler-442%20b")
        assert response.status_code == 200
        data = response.json()
        assert data["planet_name"] == "Kepler-442 b"
        assert "habitability" in data
        hab = data["habitability"]
        assert hab["incident_stellar_flux"] == 0.70
        assert hab["incident_stellar_flux_err"] == 0.04
        assert hab["flux_periastron"] == 0.758
        assert hab["flux_apastron"] == 0.646
        assert hab["is_circular_approximation"] is False
        assert hab["reference_mass_earth"] == 1.0
        assert hab["conservative_hz"] is True
        assert hab["optimistic_hz"] is True
        assert hab["hz_classification"] == "conservative"
        assert hab["prob_conservative"] == 0.92
        assert hab["luminosity_source"] == "derived"
        assert hab["mass_estimated_for_esi"] is True
        app.dependency_overrides.clear()

    def test_trappist_1e_out_of_domain_returns_unknown_and_warning(self):
        client, session, app = _get_test_client()

        detail_mock = MagicMock()
        detail_mock.mappings.return_value.one_or_none.return_value = {
            "planet_name": "TRAPPIST-1 e",
            "planet_id": "trappist-1e-id",
            "hostname": "TRAPPIST-1",
            "star_id": "trappist-1-star-id",
            "status": "confirmed",
            "discovery_method": "Transit",
            "discovery_year": 2017,
            "radius_earth": 0.92,
            "mass_earth": 0.69,
            "period_days": 6.10,
            "eq_temperature_k": 251.0,
            "semi_major_axis_au": 0.0293,
            "eccentricity": 0.006,
            "density_earth": 0.88,
            "composite_score": 0.85,
            "composite_score_iqr": 0.04,
            "is_imputed": False,
            "mass_estimated_for_esi": False,
            "hz_score": 0.0,
            "incident_stellar_flux": 0.66,
            "incident_stellar_flux_err": 0.03,
            "flux_at_semi_major_axis": 0.66,
            "flux_periastron": 0.668,
            "flux_apastron": 0.652,
            "is_circular_approximation": False,
            "reference_mass_earth": 1.0,
            "mass_reference_note": "Boundaries computed for 1.0 M_earth reference atmosphere (Kopparapu et al. 2013, 2014).",
            "invalid_draw_fraction": 1.0,
            "conservative_hz": False,
            "optimistic_hz": False,
            "hz_classification": "unknown",
            "prob_conservative": None,
            "prob_optimistic": None,
            "hz_luminosity_solar": 0.00055,
            "hz_luminosity_source": "derived",
            "teq_score": 0.95,
            "radius_esi_score": 0.98,
            "mass_esi_score": 0.94,
            "tidal_lock_score": 0.05,
            "xuv_escape_score": 0.70,
            "eccentricity_score": 0.99,
            "age_score": 0.80,
            "similarity_score": 0.95,
            "safety_score": 0.55,
            "cluster_label": 1,
            "cluster_name": "Temperate Terrestrial",
            "distance_to_centroid": 0.12,
            "discovery_score": 82.5,
            "observability_index": 75.0,
            "physical_triage_index": 85.0,
            "characterization_index": 78.0,
        }

        empty_list_mock = MagicMock()
        empty_list_mock.mappings.return_value.all.return_value = []

        session.execute.side_effect = [
            detail_mock,
            empty_list_mock,
            empty_list_mock,
            empty_list_mock,
            empty_list_mock,
            empty_list_mock,
            empty_list_mock,
        ]

        response = client.get("/api/planets/TRAPPIST-1%20e")
        assert response.status_code == 200
        data = response.json()
        assert data["planet_name"] == "TRAPPIST-1 e"
        assert "habitability" in data
        hab = data["habitability"]
        # Must be unknown, not conservative!
        assert hab["hz_classification"] == "unknown"
        assert hab["conservative_hz"] is False
        assert hab["optimistic_hz"] is False
        assert hab["prob_conservative"] is None
        assert hab["prob_optimistic"] is None
        assert hab["mass_estimated_for_esi"] is False
        assert hab["invalid_draw_fraction"] == 1.0
        app.dependency_overrides.clear()


# ── CORS Headers ─────────────────────────────────────────────────────────────

class TestCorsHeaders:
    def test_cors_allows_localhost(self):
        client, _, app = _get_test_client()
        response = client.options(
            "/health",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            }
        )
        # CORS preflight should succeed
        assert response.status_code in (200, 204)
        app.dependency_overrides.clear()


# ── API Structure ────────────────────────────────────────────────────────────

class TestApiStructure:
    def test_docs_endpoint_exists(self):
        client, _, app = _get_test_client()
        response = client.get("/docs")
        assert response.status_code == 200
        app.dependency_overrides.clear()

    def test_redoc_endpoint_exists(self):
        client, _, app = _get_test_client()
        response = client.get("/redoc")
        assert response.status_code == 200
        app.dependency_overrides.clear()

    def test_openapi_json_exists(self):
        client, _, app = _get_test_client()
        response = client.get("/openapi.json")
        assert response.status_code == 200
        schema = response.json()
        assert "paths" in schema
        assert "/health" in schema["paths"]
        assert "/api/planets" in schema["paths"]
        assert "/api/stats" in schema["paths"]
        app.dependency_overrides.clear()

    def test_post_retrieval_endpoint_exists(self):
        """POST retrieval is available for validated planet/spectrum pairs."""
        client, session, app = _get_test_client()

        schema = client.get("/openapi.json").json()
        post_path = "/api/planets/{planet_name}/spectra/{spec_id}/retrieve"
        assert post_path in schema["paths"]
        assert "post" in schema["paths"][post_path]

        # Missing planet/spectrum should 404
        not_found = MagicMock()
        not_found.fetchone.return_value = None
        session.execute.return_value = not_found

        response = client.post("/api/planets/TRAPPIST-1%20e/spectra/spec-1/retrieve")
        assert response.status_code == 404
        app.dependency_overrides.clear()

    def test_start_retrieval_returns_202(self):
        from api.main import app
        from api.db import get_db

        session = AsyncMock()
        lookup = MagicMock()
        lookup.fetchone.return_value = ("planet-uuid",)

        running = MagicMock()
        running.mappings.return_value.one_or_none.return_value = None

        created = MagicMock()
        created.mappings.return_value.one.return_value = {
            "retrieval_id": "ret-1",
            "spec_id": "spec-1",
            "model_name": "PLATON_v1",
            "status": "running",
            "run_time_seconds": None,
            "best_fit_params": None,
            "evidence_ln_z": None,
            "error_message": None,
            "created_at": None,
        }

        session.execute.side_effect = [lookup, running, MagicMock(), created]
        session.commit = AsyncMock()
        session.close = AsyncMock()

        async def override_get_db():
            yield session

        app.dependency_overrides[get_db] = override_get_db
        client = TestClient(app)

        response = client.post("/api/planets/TRAPPIST-1%20e/spectra/spec-1/retrieve")
        assert response.status_code == 202
        assert response.json()["status"] == "running"
        app.dependency_overrides.clear()


# ── Spectrum & Validation Integrity Integration Tests ───────────────────────

class TestSpectrumEndpointBinding:
    def test_get_spectrum_binds_spec_id_and_returns_view(self):
        """Verify that GET /api/planets/{planet_name}/spectrum binds spec_id and does not raise 500."""
        from api.main import app
        from api.db import get_db

        session = AsyncMock()

        # Mock spectra list with multiple observations
        mock_specs = MagicMock()
        mock_specs.mappings.return_value.all.return_value = [
            {"spec_id": "spec-obs-1", "instrument": "NIRSpec", "facility": "JWST", "obs_type": "transmission"},
            {"spec_id": "spec-obs-2", "instrument": "WFC3", "facility": "HST", "obs_type": "transmission"},
        ]

        mock_points = MagicMock()
        mock_points.mappings.return_value.all.return_value = [
            {"point_id": 1, "wavelength_um": 1.4, "depth_ppm": 1200.0, "depth_err_upper": 20.0, "depth_err_lower": 20.0}
        ]

        mock_detections = MagicMock()
        mock_detections.mappings.return_value.all.return_value = [
            {
                "molecule": "H2O", "detection_sigma": 4.2, "confidence": 0.95,
                "detection_tier": "screening_candidate", "hitran_match_count": 5,
                "features_analyzed": 6, "snr": 8.5, "model_version": "3.0.0",
                "abiotic_ruled_out": False
            }
        ]

        mock_hitran = MagicMock()
        mock_hitran.mappings.return_value.all.return_value = [
            {"molecule": "H2O", "wavelength_um": 1.4, "intensity": 0.8}
        ]

        session.execute.side_effect = [mock_specs, mock_points, mock_detections, mock_hitran]
        session.close = AsyncMock()

        async def override_get_db():
            yield session

        app.dependency_overrides[get_db] = override_get_db
        client = TestClient(app)

        response = client.get("/api/planets/K2-18%20b/spectrum")
        assert response.status_code == 200
        data = response.json()
        assert data["spec_id"] == "spec-obs-1"
        assert len(data["points"]) == 1
        assert len(data["detections"]) == 1
        assert data["detections"][0]["molecule"] == "H2O"

        # Verify that calls 3 and 4 received spec_id="spec-obs-1"
        call_args_list = session.execute.call_args_list
        assert len(call_args_list) == 4
        # call 2 is SPECTRUM_POINTS
        assert call_args_list[1][0][1] == {"spec_id": "spec-obs-1"}
        # call 3 is SPECTRUM_DETECTIONS -> must receive planet_name AND spec_id
        assert call_args_list[2][0][1] == {"planet_name": "K2-18 b", "spec_id": "spec-obs-1"}
        # call 4 is HITRAN_LINES_FOR_PLANET -> must receive planet_name AND spec_id
        assert call_args_list[3][0][1] == {"planet_name": "K2-18 b", "spec_id": "spec-obs-1"}

        app.dependency_overrides.clear()


class TestValidationIntegrityEndpoints:
    def test_solar_system_control_failure_cannot_display_as_pass(self):
        """Verify that if a Solar System control fails, the API does not mask it as PASS."""
        from api.main import app
        from api.db import get_db

        session = AsyncMock()

        # Mock validation_runs
        val_run_mock = MagicMock()
        val_run_mock.mappings.return_value.one_or_none.return_value = {
            "run_id": "mock-run-uuid",
            "engine_version": "5.0.0",
            "orbital_version": "3.1.0",
            "biosig_version": "3.0.0",
            "dataset_version": "UPR + NASA",
            "started_at": None,
            "completed_at": None,
            "total_samples": 4611,
            "status": "failed",
        }

        # Mock validation_results with a failed Earth control
        val_res_mock = MagicMock()
        val_res_mock.mappings.return_value.all.return_value = [
            {
                "benchmark_name": "Solar System Sanity Control",
                "metric_name": "Earth Composite Score",
                "expected_value": 1.0,
                "actual_value": 0.40,  # Below threshold
                "tolerance": 0.50,
                "sample_count": 1,
                "status": "FAIL",      # Explicitly failed
            },
            {
                "benchmark_name": "Solar System Sanity Control",
                "metric_name": "Mars Composite Score",
                "expected_value": 0.72,
                "actual_value": 0.74,
                "tolerance": 0.20,
                "sample_count": 1,
                "status": "PASS",
            },
            {
                "benchmark_name": "Solar System Sanity Control",
                "metric_name": "Venus Composite Score",
                "expected_value": 0.39,
                "actual_value": 0.41,
                "tolerance": 0.10,
                "sample_count": 1,
                "status": "PASS",
            },
            {
                "benchmark_name": "Solar System Sanity Control",
                "metric_name": "Jupiter Composite Score",
                "expected_value": 0.24,
                "actual_value": 0.0,
                "tolerance": 0.0,
                "sample_count": 1,
                "status": "PASS",
            },
        ]

        from datetime import datetime, timezone
        generic_scalar = MagicMock()
        generic_scalar.scalar.return_value = 100
        dt_scalar = MagicMock()
        dt_scalar.scalar.return_value = datetime.now(timezone.utc)
        generic_fetchall = MagicMock()
        generic_fetchall.fetchall.return_value = []
        generic_fetchone = MagicMock()
        generic_fetchone.fetchone.return_value = None

        def side_effect_fn(*args, **kwargs):
            query_str = str(args[0]) if args else ""
            if "FROM validation_runs" in query_str:
                return val_run_mock
            elif "FROM validation_results" in query_str:
                return val_res_mock
            elif "SELECT MAX(" in query_str:
                return dt_scalar
            elif "SELECT COUNT(*)" in query_str:
                return generic_scalar
            elif "GROUP BY" in query_str:
                return generic_fetchall
            else:
                return generic_fetchone

        session.execute.side_effect = side_effect_fn
        session.close = AsyncMock()

        async def override_get_db():
            yield session

        app.dependency_overrides[get_db] = override_get_db
        client = TestClient(app)

        response = client.get("/api/validation/metrics")
        assert response.status_code == 200
        data = response.json()
        eval_run = data["evaluation_run"]
        assert eval_run["pipeline_status"] == "Failed"

        controls = {c["planet"]: c for c in eval_run["solar_system_controls"]}
        assert controls["Earth"]["status"] == "FAIL"
        assert controls["Earth"]["status"] != "PASS"

        app.dependency_overrides.clear()

    def test_jwst_insufficient_data_handled_gracefully(self):
        """Verify that insufficient JWST data does not cause KeyError in record_empirical_run."""
        from validation.jwst_allocation_validation import compute_jwst_validation_metrics
        from unittest.mock import MagicMock
        import pandas as pd

        # Mock engine returning an empty dataframe (insufficient samples)
        mock_engine = MagicMock()
        with patch("pandas.read_sql") as mock_read_sql:
            mock_read_sql.return_value = pd.DataFrame(columns=[
                "planet_name", "star_id", "discovery_year", "physical_triage_index", "observability_index"
            ])
            metrics = compute_jwst_validation_metrics(mock_engine)

            assert "obs_passed" in metrics
            assert "triage_passed" in metrics
            assert metrics["obs_passed"] is False
            assert metrics["triage_passed"] is False
            assert metrics["passed"] is False
            assert metrics["inference_method"] == "insufficient_data"

    def test_validation_metrics_returns_ci_and_inference_method(self):
        """Verify that /api/validation/metrics exposes ci and inference_method for statistical tracks."""
        from api.main import app
        from api.db import get_db

        session = AsyncMock()

        val_run_mock = MagicMock()
        val_run_mock.mappings.return_value.one_or_none.return_value = {
            "run_id": "mock-run-uuid-2",
            "engine_version": "5.0.0",
            "orbital_version": "3.1.0",
            "biosig_version": "3.0.0",
            "dataset_version": "UPR + NASA",
            "started_at": None,
            "completed_at": None,
            "total_samples": 5587,
            "status": "completed",
        }

        val_res_mock = MagicMock()
        val_res_mock.mappings.return_value.all.return_value = [
            {
                "benchmark_name": "UPR ESI Benchmark Correlation",
                "metric_name": "Pearson r",
                "expected_value": 0.70,
                "actual_value": 0.772,
                "tolerance": 0.0,
                "ci_lower": None, "ci_upper": None, "p_value": None, "inference_method": None,
                "sample_count": 20,
                "status": "PASS",
            },
            {
                "benchmark_name": "UPR ESI Benchmark Rank Order",
                "metric_name": "Spearman rho",
                "expected_value": 0.80,
                "actual_value": 0.806,
                "tolerance": 0.0,
                "ci_lower": None, "ci_upper": None, "p_value": None, "inference_method": None,
                "sample_count": 20,
                "status": "PASS",
            },
            {
                "benchmark_name": "Geometric Observability Power",
                "metric_name": "Odds Ratio",
                "expected_value": 2.00,
                "actual_value": 2.69,
                "tolerance": 5.04e-80,
                "ci_lower": 2.43, "ci_upper": 2.98, "p_value": 5.04e-80,
                "inference_method": "cluster_robust",
                "sample_count": 5587,
                "status": "PASS",
            },
            {
                "benchmark_name": "Historical JWST Selection Independence Analysis",
                "metric_name": "Triage Odds Ratio",
                "expected_value": 1.00,
                "actual_value": 1.22,
                "tolerance": 9.32e-03,
                "ci_lower": 1.05, "ci_upper": 1.41, "p_value": 9.32e-03,
                "inference_method": "cluster_robust",
                "sample_count": 5587,
                "status": "PASS",
            },
            {
                "benchmark_name": "Solar System Sanity Control",
                "metric_name": "Earth Composite Score",
                "expected_value": 1.0, "actual_value": 0.868, "tolerance": 0.868,
                "ci_lower": None, "ci_upper": None, "p_value": None, "inference_method": None,
                "sample_count": 1, "status": "PASS",
            },
            {
                "benchmark_name": "Solar System Sanity Control",
                "metric_name": "Mars Composite Score",
                "expected_value": 0.721, "actual_value": 0.745, "tolerance": 0.505,
                "ci_lower": None, "ci_upper": None, "p_value": None, "inference_method": None,
                "sample_count": 1, "status": "PASS",
            },
            {
                "benchmark_name": "Solar System Sanity Control",
                "metric_name": "Venus Composite Score",
                "expected_value": 0.39, "actual_value": 0.406, "tolerance": 0.0,
                "ci_lower": None, "ci_upper": None, "p_value": None, "inference_method": None,
                "sample_count": 1, "status": "PASS",
            },
            {
                "benchmark_name": "Solar System Sanity Control",
                "metric_name": "Jupiter Composite Score",
                "expected_value": 0.239, "actual_value": 0.0, "tolerance": 0.0,
                "ci_lower": None, "ci_upper": None, "p_value": None, "inference_method": None,
                "sample_count": 1, "status": "PASS",
            },
        ]

        from datetime import datetime, timezone
        generic_scalar = MagicMock()
        generic_scalar.scalar.return_value = 100
        dt_scalar = MagicMock()
        dt_scalar.scalar.return_value = datetime.now(timezone.utc)
        generic_fetchall = MagicMock()
        generic_fetchall.fetchall.return_value = []
        generic_fetchone = MagicMock()
        generic_fetchone.fetchone.return_value = None

        def side_effect_fn(*args, **kwargs):
            query_str = str(args[0]) if args else ""
            if "FROM validation_runs" in query_str:
                return val_run_mock
            elif "FROM validation_results" in query_str:
                return val_res_mock
            elif "SELECT MAX(" in query_str:
                return dt_scalar
            elif "SELECT COUNT(*)" in query_str:
                return generic_scalar
            elif "GROUP BY" in query_str:
                return generic_fetchall
            else:
                return generic_fetchone

        session.execute.side_effect = side_effect_fn
        session.close = AsyncMock()

        async def override_get_db():
            yield session

        app.dependency_overrides[get_db] = override_get_db
        client = TestClient(app)

        response = client.get("/api/validation/metrics")
        assert response.status_code == 200
        data = response.json()
        eval_run = data["evaluation_run"]
        tracks = {t["track"]: t for t in eval_run["tracks"]}

        # Check Track 2
        assert tracks["Geometric Observability Power"]["ci"] == [2.43, 2.98]
        assert tracks["Geometric Observability Power"]["inference_method"] == "cluster_robust"

        # Check Track 3
        assert tracks["Historical JWST Selection Independence Analysis"]["ci"] == [1.05, 1.41]
        assert tracks["Historical JWST Selection Independence Analysis"]["inference_method"] == "cluster_robust"

        app.dependency_overrides.clear()


# ── Atmospheric Retrieval Reproducibility Endpoints ─────────────────────────

class TestAtmosphericRetrievalEndpoints:
    def test_get_retrievals_returns_reproducibility_fields(self):
        client, session, app = _get_test_client()

        retrieval_mock = MagicMock()
        retrieval_mock.mappings.return_value.all.return_value = [
            {
                "retrieval_id": "ret-test-uuid",
                "planet_id": "p-wasp-39b",
                "spec_id": "spec-prism-01",
                "model_name": "PLATON_v1",
                "model_version": "1.0.0",
                "status": "completed",
                "reproducibility_status": "reproducibility_verified",
                "sampler_name": "PyMultiNest",
                "sampler_version": "2.12",
                "random_seed": 42,
                "sampler_parameters": {"n_live_points": 500},
                "configuration_record": {"retrieval_id": "ret-test-uuid", "model_name": "PLATON_v1"},
                "opacity_provenance": [
                    {
                        "species": "H2O",
                        "database": "ExoMol",
                        "source_release": "2018",
                        "line_list_or_file_id": "POKAZATEL",
                        "provenance_verified": True,
                    }
                ],
                "priors_record": [
                    {
                        "parameter": "Rp",
                        "distribution": "uniform",
                        "lower_bound": 0.5,
                        "upper_bound": 2.5,
                    }
                ],
                "temperature_profile_record": {"profile_type": "isothermal"},
                "convergence_diagnostics": {
                    "converged": True,
                    "evidence_ln_z": -310.4,
                    "evidence_err_ln_z": 0.12,
                },
                "posterior_file": "outputs/retrievals/ret-test-uuid_posterior.json",
                "created_at": "2026-11-26T12:00:00Z",
                "completed_at": "2026-11-26T12:05:00Z",
            }
        ]
        session.execute.return_value = retrieval_mock

        response = client.get("/api/planets/WASP-39%20b/spectra/spec-prism-01/retrievals")
        assert response.status_code == 200
        items = response.json()
        assert len(items) == 1
        item = items[0]
        assert item["retrieval_id"] == "ret-test-uuid"
        assert item["reproducibility_status"] == "reproducibility_verified"
        assert item["sampler_name"] == "PyMultiNest"
        assert item["random_seed"] == 42
        assert len(item["opacity_provenance"]) == 1
        assert item["opacity_provenance"][0]["species"] == "H2O"
        assert item["convergence_diagnostics"]["converged"] is True

        app.dependency_overrides.clear()

    def test_get_retrieval_config_returns_json_attachment(self):
        client, session, app = _get_test_client()

        retrieval_mock = MagicMock()
        retrieval_mock.mappings.return_value.one_or_none.return_value = {
            "retrieval_id": "ret-download-test",
            "planet_id": "p-1",
            "spec_id": "s-1",
            "model_name": "PLATON_v1",
            "model_version": "1.0.0",
            "status": "completed",
            "reproducibility_status": "reproducibility_verified",
            "configuration_record": {
                "retrieval_id": "ret-download-test",
                "model_name": "PLATON_v1",
                "model_version": "1.0.0",
                "sampler": {"sampler_name": "PyMultiNest", "random_seed": 42},
                "species_opacity_provenance": [{"species": "CO2", "database": "ExoMol"}],
            },
        }
        session.execute.return_value = retrieval_mock

        response = client.get("/api/retrievals/ret-download-test/config")
        assert response.status_code == 200
        assert "application/json" in response.headers["content-type"]
        assert 'attachment; filename="retrieval_config_ret-download-test.json"' in response.headers["content-disposition"]
        data = response.json()
        assert data["retrieval_id"] == "ret-download-test"
        assert data["sampler"]["random_seed"] == 42

        app.dependency_overrides.clear()

    def test_get_retrieval_config_404_when_not_found(self):
        client, session, app = _get_test_client()

        retrieval_mock = MagicMock()
        retrieval_mock.mappings.return_value.one_or_none.return_value = None
        session.execute.return_value = retrieval_mock

        response = client.get("/api/retrievals/non-existent-id/config")
        assert response.status_code == 404

        app.dependency_overrides.clear()

