"""SQL queries for the API."""
from sqlalchemy import text

from modules.discovery_score import DATA_QUALITY_SQL

DISCOVERY_SCORE_SQL = f"""ROUND(GREATEST(0, LEAST((
    COALESCE(hs.composite_score, 0) * 40
    + LEAST(
        COALESCE((
          SELECT COUNT(*) * 5.0 * (0.5 + 0.5 * LEAST(AVG(md.detection_sigma), 10.0) / 5.0)
          FROM molecule_detections md
          WHERE md.planet_id = p.planet_id
            AND md.detection_sigma >= 3.0
            AND COALESCE(md.hitran_match_count, 0) >= 3
        ), 0)
      , 25)
    + {DATA_QUALITY_SQL}
    + LEAST(
        (SELECT COUNT(*) FROM planets p2 WHERE p2.star_id = p.star_id AND p2.status = 'confirmed') * 1.5
        + (SELECT COUNT(*) FROM orbital_predictions op WHERE op.star_id = p.star_id) * 2.0
      , 10)
    - LEAST((SELECT COUNT(*) FROM anomaly_flags af WHERE af.planet_id = p.planet_id) * 3.0, 10)
), 100))::numeric, 1)"""


PLANET_LIST = text(f"""
SELECT
    p.planet_name,
    s.hip_name AS hostname,
    p.discovery_method,
    p.discovery_year,
    MAX(CASE WHEN pp.param_name = 'radius_earth' THEN pp.value END) AS radius_earth,
    MAX(CASE WHEN pp.param_name = 'mass_earth' THEN pp.value END) AS mass_earth,
    MAX(CASE WHEN pp.param_name = 'period_days' THEN pp.value END) AS period_days,
    MAX(CASE WHEN pp.param_name = 'eq_temperature_k' THEN pp.value END) AS eq_temperature_k,
    MAX(CASE WHEN pp.param_name = 'semi_major_axis_au' THEN pp.value END) AS semi_major_axis_au,
    hs.composite_score,
    hs.composite_score_iqr,
    hs.is_imputed,
    (hs.input_snapshot->>'is_radius_imputed')::boolean AS is_radius_imputed,
    (hs.input_snapshot->>'mass_estimated_for_esi')::boolean AS mass_estimated_for_esi,
    hs.input_snapshot->>'radius_provenance' AS radius_provenance,
    hs.hz_score,
    tc.cluster_name,
    MAX((hs.input_snapshot->'hz_assessment'->>'incident_stellar_flux')::float) AS incident_stellar_flux,
    MAX((hs.input_snapshot->'hz_assessment'->>'conservative_hz')::boolean) AS conservative_hz,
    MAX((hs.input_snapshot->'hz_assessment'->>'optimistic_hz')::boolean) AS optimistic_hz,
    MAX(hs.input_snapshot->'hz_assessment'->>'hz_classification') AS hz_classification,
    MAX(hs.input_snapshot->'hz_assessment'->>'luminosity_source') AS luminosity_source,
    MAX((hs.input_snapshot->'hz_assessment'->>'prob_conservative')::float) AS prob_conservative,
    MAX((hs.input_snapshot->'hz_assessment'->>'prob_optimistic')::float) AS prob_optimistic,
    COALESCE(mvs.discovery_score, 0) AS discovery_score,
    mvs.observability_index,
    mvs.physical_triage_index,
    mvs.characterization_index
FROM planets p
JOIN stars s ON p.star_id = s.star_id
LEFT JOIN planet_parameters pp
    ON pp.planet_id = p.planet_id AND pp.is_default = true AND pp.valid_to IS NULL
LEFT JOIN habitability_scores hs
    ON hs.planet_id = p.planet_id AND hs.model_version = :score_version
LEFT JOIN (
    SELECT DISTINCT ON (planet_id) planet_id, cluster_name
    FROM taxonomy_clusters
    ORDER BY planet_id, run_at DESC
) tc ON tc.planet_id = p.planet_id
LEFT JOIN mv_discovery_scores mvs ON mvs.planet_id = p.planet_id
WHERE (CAST(:method AS VARCHAR) IS NULL OR p.discovery_method = CAST(:method AS VARCHAR))
  AND (CAST(:year_min AS INTEGER) IS NULL OR p.discovery_year >= CAST(:year_min AS INTEGER))
  AND (CAST(:year_max AS INTEGER) IS NULL OR p.discovery_year <= CAST(:year_max AS INTEGER))
  AND (CAST(:min_score AS REAL) IS NULL OR COALESCE(mvs.discovery_score, 0) >= CAST(:min_score AS REAL))
  AND (CAST(:search AS VARCHAR) IS NULL
       OR p.planet_name ILIKE '%' || CAST(:search AS VARCHAR) || '%'
       OR s.hip_name ILIKE '%' || CAST(:search AS VARCHAR) || '%')
  AND p.status = 'confirmed'
GROUP BY p.planet_id, mvs.discovery_score, mvs.observability_index, mvs.physical_triage_index, mvs.characterization_index, 
         p.planet_name, s.hip_name, hs.composite_score_iqr, hs.is_imputed,
         p.discovery_method, p.discovery_year,
         hs.composite_score, hs.hz_score, tc.cluster_name
ORDER BY mvs.physical_triage_index DESC NULLS LAST, p.planet_name
LIMIT :limit OFFSET :offset
""")

PLANET_LIST_COUNT = text("""
SELECT COUNT(DISTINCT p.planet_id)
FROM planets p
JOIN stars s ON p.star_id = s.star_id
LEFT JOIN habitability_scores hs
    ON hs.planet_id = p.planet_id AND hs.model_version = :score_version
LEFT JOIN mv_discovery_scores mvs ON mvs.planet_id = p.planet_id
WHERE (CAST(:method AS VARCHAR) IS NULL OR p.discovery_method = CAST(:method AS VARCHAR))
  AND (CAST(:year_min AS INTEGER) IS NULL OR p.discovery_year >= CAST(:year_min AS INTEGER))
  AND (CAST(:year_max AS INTEGER) IS NULL OR p.discovery_year <= CAST(:year_max AS INTEGER))
  AND (CAST(:min_score AS REAL) IS NULL OR COALESCE(mvs.discovery_score, 0) >= CAST(:min_score AS REAL))
  AND (CAST(:search AS VARCHAR) IS NULL
       OR p.planet_name ILIKE '%' || CAST(:search AS VARCHAR) || '%'
       OR s.hip_name ILIKE '%' || CAST(:search AS VARCHAR) || '%')
  AND p.status = 'confirmed'
""")

CSV_EXPORT = text(f"""
SELECT
    p.planet_name,
    s.hip_name AS hostname,
    p.discovery_method,
    p.discovery_year,
    MAX(CASE WHEN pp.param_name = 'radius_earth' THEN pp.value END) AS radius_earth,
    MAX(CASE WHEN pp.param_name = 'mass_earth' THEN pp.value END) AS mass_earth,
    MAX(CASE WHEN pp.param_name = 'period_days' THEN pp.value END) AS period_days,
    MAX(CASE WHEN pp.param_name = 'eq_temperature_k' THEN pp.value END) AS eq_temperature_k,
    MAX(CASE WHEN pp.param_name = 'semi_major_axis_au' THEN pp.value END) AS semi_major_axis_au,
    tc.cluster_name,
    mvs.observability_index,
    mvs.physical_triage_index,
    mvs.characterization_index,
    hs.composite_score,
    hs.composite_score_iqr,
    hs.is_imputed,
    (hs.input_snapshot->>'is_radius_imputed')::boolean AS is_radius_imputed,
    (hs.input_snapshot->>'mass_estimated_for_esi')::boolean AS mass_estimated_for_esi,
    hs.input_snapshot->>'radius_provenance' AS radius_provenance,
    (hs.input_snapshot->'hz_assessment'->>'incident_stellar_flux')::float AS incident_stellar_flux,
    (hs.input_snapshot->'hz_assessment'->>'incident_stellar_flux_err')::float AS incident_stellar_flux_err,
    (hs.input_snapshot->'hz_assessment'->>'flux_at_semi_major_axis')::float AS flux_at_semi_major_axis,
    (hs.input_snapshot->'hz_assessment'->>'flux_periastron')::float AS flux_periastron,
    (hs.input_snapshot->'hz_assessment'->>'flux_apastron')::float AS flux_apastron,
    (hs.input_snapshot->'hz_assessment'->>'is_circular_approximation')::boolean AS is_circular_approximation,
    (hs.input_snapshot->'hz_assessment'->>'conservative_hz')::boolean AS conservative_hz,
    (hs.input_snapshot->'hz_assessment'->>'optimistic_hz')::boolean AS optimistic_hz,
    hs.input_snapshot->'hz_assessment'->>'hz_classification' AS hz_classification,
    (hs.input_snapshot->'hz_assessment'->>'prob_conservative')::float AS prob_conservative,
    (hs.input_snapshot->'hz_assessment'->>'prob_optimistic')::float AS prob_optimistic,
    (hs.input_snapshot->'hz_assessment'->>'invalid_draw_fraction')::float AS invalid_draw_fraction,
    (hs.input_snapshot->'hz_assessment'->>'valid_draw_fraction')::float AS valid_draw_fraction,
    (hs.input_snapshot->'hz_assessment'->>'is_conditional_probability')::boolean AS is_conditional_probability,
    (hs.input_snapshot->'hz_assessment'->>'domain_crossing_heuristic_threshold')::float AS domain_crossing_heuristic_threshold,
    hs.input_snapshot->'hz_assessment'->'sampling_assumptions' AS sampling_assumptions,
    (hs.input_snapshot->'hz_assessment'->>'reference_mass_earth')::float AS reference_mass_earth,
    hs.input_snapshot->'hz_assessment'->>'mass_reference_note' AS mass_reference_note,
    (hs.input_snapshot->'hz_assessment'->>'luminosity_solar')::float AS hz_luminosity_solar,
    hs.input_snapshot->'hz_assessment'->>'luminosity_source' AS hz_luminosity_source,
    (hs.input_snapshot->'hz_assessment'->>'luminosity_err')::float AS hz_luminosity_err,
    hs.input_snapshot->'hz_assessment'->'boundaries' AS hz_boundaries,
    hs.input_snapshot->'hz_assessment'->'warnings' AS hz_warnings,
    hs.input_snapshot->'hz_assessment'->'scientific_notes' AS hz_scientific_notes,
    MAX(CASE WHEN sp.param_name = 'teff_best_k' THEN sp.value END) AS teff_best_k,
    MAX(CASE WHEN sp.param_name = 'radius_solar' THEN sp.value END) AS radius_solar,
    MAX(CASE WHEN sp.param_name = 'log10_luminosity_solar' THEN sp.value END) AS star_luminosity_solar
FROM planets p
JOIN stars s ON p.star_id = s.star_id
LEFT JOIN planet_parameters pp
    ON pp.planet_id = p.planet_id AND pp.is_default = true AND pp.valid_to IS NULL
LEFT JOIN star_parameters sp
    ON sp.star_id = s.star_id AND sp.is_default = true AND sp.valid_to IS NULL
LEFT JOIN habitability_scores hs
    ON hs.planet_id = p.planet_id AND hs.model_version = :score_version
LEFT JOIN (
    SELECT DISTINCT ON (planet_id) planet_id, cluster_name
    FROM taxonomy_clusters
    ORDER BY planet_id, run_at DESC
) tc ON tc.planet_id = p.planet_id
LEFT JOIN mv_discovery_scores mvs ON mvs.planet_id = p.planet_id
WHERE (CAST(:method AS VARCHAR) IS NULL OR p.discovery_method = CAST(:method AS VARCHAR))
  AND (CAST(:year_min AS INTEGER) IS NULL OR p.discovery_year >= CAST(:year_min AS INTEGER))
  AND (CAST(:year_max AS INTEGER) IS NULL OR p.discovery_year <= CAST(:year_max AS INTEGER))
  AND (CAST(:min_score AS REAL) IS NULL OR COALESCE(mvs.discovery_score, 0) >= CAST(:min_score AS REAL))
  AND (CAST(:search AS VARCHAR) IS NULL
       OR p.planet_name ILIKE '%' || CAST(:search AS VARCHAR) || '%'
       OR s.hip_name ILIKE '%' || CAST(:search AS VARCHAR) || '%')
  AND p.status = 'confirmed'
GROUP BY p.planet_id, mvs.observability_index, mvs.physical_triage_index, mvs.characterization_index, 
         p.planet_name, s.hip_name, hs.composite_score, hs.composite_score_iqr, hs.is_imputed,
         p.discovery_method, p.discovery_year, tc.cluster_name
ORDER BY mvs.physical_triage_index DESC NULLS LAST, p.planet_name
""")


PLANET_DETAIL = text(f"""
SELECT
    p.planet_name,
    p.planet_id::text,
    s.hip_name AS hostname,
    s.star_id::text,
    p.status,
    p.discovery_method,
    p.discovery_year,
    MAX(CASE WHEN pp.param_name = 'radius_earth' THEN pp.value END) AS radius_earth,
    MAX(CASE WHEN pp.param_name = 'mass_earth' THEN pp.value END) AS mass_earth,
    MAX(CASE WHEN pp.param_name = 'period_days' THEN pp.value END) AS period_days,
    MAX(CASE WHEN pp.param_name = 'eq_temperature_k' THEN pp.value END) AS eq_temperature_k,
    MAX(CASE WHEN pp.param_name = 'semi_major_axis_au' THEN pp.value END) AS semi_major_axis_au,
    MAX(CASE WHEN pp.param_name = 'eccentricity' THEN pp.value END) AS eccentricity,
    MAX(CASE WHEN pp.param_name = 'density_earth' THEN pp.value END) AS density_earth,
    hs.composite_score,
    hs.hz_score,
    hs.teq_score,
    hs.radius_esi_score,
    hs.mass_esi_score,
    hs.tidal_lock_score,
    hs.xuv_escape_score,
    hs.eccentricity_score,
    hs.age_score,
    COALESCE(
        (hs.input_snapshot->>'sim_score')::float,
        CASE WHEN hs.composite_score IS NOT NULL AND hs.xuv_escape_score IS NOT NULL
             THEN (hs.composite_score - 0.30 * COALESCE(
                 (COALESCE(hs.xuv_escape_score, 0) * 0.45 + COALESCE(hs.tidal_lock_score, 0) * 0.30 +
                  COALESCE(hs.eccentricity_score, 0) * 0.15 + COALESCE(hs.age_score, 0) * 0.10), 0
             )) / 0.70
             ELSE NULL
        END
    ) AS similarity_score,
    COALESCE(
        (hs.input_snapshot->>'safety_score')::float,
        (hs.input_snapshot->>'risk_score')::float,
        CASE WHEN hs.xuv_escape_score IS NOT NULL
             THEN COALESCE(hs.xuv_escape_score, 0) * 0.45 + COALESCE(hs.tidal_lock_score, 0) * 0.30 +
                  COALESCE(hs.eccentricity_score, 0) * 0.15 + COALESCE(hs.age_score, 0) * 0.10
             ELSE NULL
        END
    ) AS safety_score,
    tc.cluster_label,
    tc.cluster_name,
    tc.distance_to_centroid,
    COALESCE(mvs.discovery_score, 0) AS discovery_score,
    mvs.observability_index,
    mvs.physical_triage_index,
    mvs.characterization_index,
    hs.composite_score_iqr,
    hs.is_imputed,
    (hs.input_snapshot->>'is_radius_imputed')::boolean AS is_radius_imputed,
    (hs.input_snapshot->>'mass_estimated_for_esi')::boolean AS mass_estimated_for_esi,
    hs.input_snapshot->>'radius_provenance' AS radius_provenance,
    (hs.input_snapshot->'hz_assessment'->>'incident_stellar_flux')::float AS incident_stellar_flux,
    (hs.input_snapshot->'hz_assessment'->>'incident_stellar_flux_err')::float AS incident_stellar_flux_err,
    (hs.input_snapshot->'hz_assessment'->>'flux_at_semi_major_axis')::float AS flux_at_semi_major_axis,
    (hs.input_snapshot->'hz_assessment'->>'flux_periastron')::float AS flux_periastron,
    (hs.input_snapshot->'hz_assessment'->>'flux_apastron')::float AS flux_apastron,
    (hs.input_snapshot->'hz_assessment'->>'is_circular_approximation')::boolean AS is_circular_approximation,
    (hs.input_snapshot->'hz_assessment'->>'conservative_hz')::boolean AS conservative_hz,
    (hs.input_snapshot->'hz_assessment'->>'optimistic_hz')::boolean AS optimistic_hz,
    hs.input_snapshot->'hz_assessment'->>'hz_classification' AS hz_classification,
    (hs.input_snapshot->'hz_assessment'->>'prob_conservative')::float AS prob_conservative,
    (hs.input_snapshot->'hz_assessment'->>'prob_optimistic')::float AS prob_optimistic,
    (hs.input_snapshot->'hz_assessment'->>'invalid_draw_fraction')::float AS invalid_draw_fraction,
    (hs.input_snapshot->'hz_assessment'->>'valid_draw_fraction')::float AS valid_draw_fraction,
    (hs.input_snapshot->'hz_assessment'->>'is_conditional_probability')::boolean AS is_conditional_probability,
    (hs.input_snapshot->'hz_assessment'->>'domain_crossing_heuristic_threshold')::float AS domain_crossing_heuristic_threshold,
    hs.input_snapshot->'hz_assessment'->'sampling_assumptions' AS sampling_assumptions,
    (hs.input_snapshot->'hz_assessment'->>'reference_mass_earth')::float AS reference_mass_earth,
    hs.input_snapshot->'hz_assessment'->>'mass_reference_note' AS mass_reference_note,
    (hs.input_snapshot->'hz_assessment'->>'luminosity_solar')::float AS hz_luminosity_solar,
    hs.input_snapshot->'hz_assessment'->>'luminosity_source' AS hz_luminosity_source,
    (hs.input_snapshot->'hz_assessment'->>'luminosity_err')::float AS hz_luminosity_err,
    hs.input_snapshot->'hz_assessment'->'boundaries' AS hz_boundaries,
    hs.input_snapshot->'hz_assessment'->'warnings' AS hz_warnings,
    hs.input_snapshot->'hz_assessment'->'scientific_notes' AS hz_scientific_notes,
    MAX(CASE WHEN sp.param_name = 'teff_best_k' THEN sp.value END) AS teff_best_k,
    MAX(CASE WHEN sp.param_name = 'radius_solar' THEN sp.value END) AS radius_solar,
    MAX(CASE WHEN sp.param_name = 'log10_luminosity_solar' THEN sp.value END) AS star_luminosity_solar
FROM planets p
JOIN stars s ON p.star_id = s.star_id
LEFT JOIN planet_parameters pp
    ON pp.planet_id = p.planet_id AND pp.is_default = true AND pp.valid_to IS NULL
LEFT JOIN star_parameters sp
    ON sp.star_id = s.star_id AND sp.is_default = true AND sp.valid_to IS NULL
LEFT JOIN habitability_scores hs
    ON hs.planet_id = p.planet_id AND hs.model_version = :score_version
LEFT JOIN (
    SELECT DISTINCT ON (planet_id) planet_id, cluster_label, cluster_name, distance_to_centroid
    FROM taxonomy_clusters
    ORDER BY planet_id, run_at DESC
) tc ON tc.planet_id = p.planet_id
LEFT JOIN mv_discovery_scores mvs ON mvs.planet_id = p.planet_id
WHERE p.planet_name = :planet_name
GROUP BY p.planet_id, mvs.discovery_score, mvs.observability_index, mvs.physical_triage_index, mvs.characterization_index,
         s.hip_name, s.star_id,
         hs.composite_score, hs.composite_score_iqr, hs.is_imputed, hs.hz_score, hs.teq_score,
         hs.radius_esi_score, hs.mass_esi_score,
         hs.tidal_lock_score, hs.xuv_escape_score,
         hs.eccentricity_score, hs.age_score, hs.input_snapshot,
         tc.cluster_label, tc.cluster_name, tc.distance_to_centroid
""")

PLANET_ANOMALIES = text("""
SELECT anomaly_type, deviation_sigma
FROM anomaly_flags af
JOIN planets p ON af.planet_id = p.planet_id
WHERE p.planet_name = :planet_name
ORDER BY af.deviation_sigma DESC
""")

PLANET_BIOSIGS = text("""
SELECT md.molecule, md.detection_sigma, md.wavelength_um, md.hitran_match_count,
       md.abiotic_ruled_out, md.instrument, md.facility,
       COALESCE(md.detection_tier, 
           CASE WHEN md.detection_sigma >= 3.0 AND COALESCE(md.hitran_match_count, 0) >= 3 THEN 'screening_candidate'
                WHEN md.detection_sigma >= 2.0 AND COALESCE(md.hitran_match_count, 0) >= 2 THEN 'marginal'
                ELSE 'rejected' END) AS detection_tier
FROM molecule_detections md
JOIN planets p ON md.planet_id = p.planet_id
WHERE p.planet_name = :planet_name
  AND (md.detection_tier IN ('screening_candidate', 'marginal')
       OR (md.detection_tier IS NULL AND md.detection_sigma >= 2.0 AND COALESCE(md.hitran_match_count, 0) >= 2))
ORDER BY md.detection_sigma DESC
""")

PLANET_GAPS = text("""
SELECT op.predicted_period_days, op.stability_confidence, op.model_version,
       op.mass_min_earth, op.mass_max_earth, op.detection_method_hint
FROM orbital_predictions op
JOIN stars s ON op.star_id = s.star_id
JOIN planets p ON p.star_id = s.star_id
WHERE p.planet_name = :planet_name AND op.model_version = :pred_version
ORDER BY op.predicted_period_days ASC
""")

SYSTEM_PLANETS = text("""
SELECT p_sib.planet_name, p_sib.status,
       MAX(CASE WHEN pp.param_name='semi_major_axis_au' THEN pp.value END) AS semi_major_axis_au,
       MAX(CASE WHEN pp.param_name='period_days' THEN pp.value END) AS period_days,
       MAX(CASE WHEN pp.param_name='mass_earth' THEN pp.value END) AS mass_earth,
       MAX(CASE WHEN pp.param_name='radius_earth' THEN pp.value END) AS radius_earth
FROM planets p_target
JOIN stars s ON p_target.star_id = s.star_id
JOIN planets p_sib ON p_sib.star_id = s.star_id
LEFT JOIN planet_parameters pp ON p_sib.planet_id = pp.planet_id AND pp.is_default = true AND pp.valid_to IS NULL
WHERE p_target.planet_name = :planet_name AND p_sib.status = 'confirmed'
GROUP BY p_sib.planet_id, p_sib.planet_name, p_sib.status
ORDER BY period_days ASC NULLS LAST
""")

STAR_LIST = text("""
SELECT
    s.star_id::text,
    s.hip_name,
    s.ra,
    s.dec,
    s.distance_pc,
    COUNT(p.planet_id) AS planet_count
FROM stars s
LEFT JOIN planets p ON p.star_id = s.star_id AND p.status = 'confirmed'
GROUP BY s.star_id, s.hip_name, s.ra, s.dec, s.distance_pc
ORDER BY s.distance_pc NULLS LAST
LIMIT :limit OFFSET :offset
""")

STAR_LIST_COUNT = text("""
SELECT COUNT(*) FROM stars
""")

SPECTRA_FOR_PLANET = text("""
SELECT
    a.spec_id,
    a.instrument,
    a.facility,
    a.obs_type,
    COUNT(a.depth_ppm) as point_count
FROM atmospheric_spectra a
JOIN planets p ON a.planet_id = p.planet_id
WHERE p.planet_name = :planet_name AND a.depth_ppm IS NOT NULL
GROUP BY a.spec_id, a.instrument, a.facility, a.obs_type
ORDER BY point_count DESC
""")

SPECTRUM_POINTS = text("""
SELECT wavelength_um, depth_ppm, depth_err_upper, depth_err_lower
FROM atmospheric_spectra
WHERE spec_id = :spec_id AND depth_ppm IS NOT NULL
ORDER BY wavelength_um
""")

SPECTRUM_DETECTIONS = text("""
SELECT md.molecule, md.detection_sigma, md.wavelength_um, md.hitran_match_count,
       md.abiotic_ruled_out, md.instrument, md.facility, md.method_notes,
       md.detection_tier,
       md.biosig_model_version
FROM molecule_detections md
JOIN planets p ON md.planet_id = p.planet_id
WHERE p.planet_name = :planet_name
  AND md.spec_id = :spec_id
  AND md.detection_tier IN ('screening_candidate', 'marginal')
ORDER BY md.detection_sigma DESC
""")

HITRAN_LINES_FOR_PLANET = text("""
SELECT DISTINCT h.wavelength_um, h.intensity, h.molecule
FROM hitran_lines h
JOIN molecule_detections md ON h.molecule = md.molecule
JOIN planets p ON md.planet_id = p.planet_id
WHERE p.planet_name = :planet_name
  AND md.spec_id = :spec_id
  AND md.detection_tier IN ('screening_candidate', 'marginal')
ORDER BY h.intensity DESC LIMIT 500
""")

RANKINGS_TOP_HABITABLE = text(f"""
SELECT
    p.planet_name,
    s.hip_name AS hostname,
    COALESCE(mvs.discovery_score, 0) AS discovery_score,
    mvs.observability_index,
    mvs.physical_triage_index,
    mvs.characterization_index,
    'Top Discovery' AS category,
    tc.cluster_name AS detail
FROM habitability_scores hs
JOIN planets p ON hs.planet_id = p.planet_id
JOIN stars s ON p.star_id = s.star_id
LEFT JOIN (
    SELECT DISTINCT ON (planet_id) planet_id, cluster_name
    FROM taxonomy_clusters ORDER BY planet_id, run_at DESC
) tc ON tc.planet_id = p.planet_id
LEFT JOIN mv_discovery_scores mvs ON mvs.planet_id = p.planet_id
WHERE hs.model_version = :score_version AND hs.composite_score IS NOT NULL
ORDER BY mvs.physical_triage_index DESC NULLS LAST
LIMIT :limit
""")

RANKINGS_ANOMALOUS = text(f"""
SELECT
    p.planet_name,
    s.hip_name AS hostname,
    COALESCE(mvs.discovery_score, 0) AS discovery_score,
    'Anomalous' AS category,
    af.anomaly_type AS detail
FROM anomaly_flags af
JOIN planets p ON af.planet_id = p.planet_id
JOIN stars s ON p.star_id = s.star_id
LEFT JOIN habitability_scores hs
    ON hs.planet_id = p.planet_id AND hs.model_version = :score_version
LEFT JOIN mv_discovery_scores mvs ON mvs.planet_id = p.planet_id
WHERE af.deviation_sigma >= 3.0
ORDER BY mvs.observability_index DESC NULLS LAST, af.deviation_sigma DESC
LIMIT :limit
""")

RANKINGS_NOVEL = text(f"""
SELECT
    p.planet_name,
    s.hip_name AS hostname,
    COALESCE(mvs.discovery_score, 0) AS discovery_score,
    'Novel Taxonomy' AS category,
    tc.cluster_name AS detail
FROM (
    WITH latest_tax AS (
        SELECT DISTINCT ON (planet_id) planet_id, cluster_label, cluster_name
        FROM taxonomy_clusters
        ORDER BY planet_id, run_at DESC, cluster_label DESC
    )
    SELECT planet_id, cluster_name
    FROM latest_tax
    WHERE cluster_label >= 0
      AND NOT (
          LOWER(cluster_name) LIKE '%giant%'
          OR LOWER(cluster_name) LIKE '%neptune%'
          OR LOWER(cluster_name) LIKE '%rocky%'
          OR LOWER(cluster_name) LIKE '%earth%'
          OR LOWER(cluster_name) LIKE '%jupiter%'
          OR LOWER(cluster_name) LIKE '%saturn%'
          OR LOWER(cluster_name) LIKE '%water world%'
          OR LOWER(cluster_name) LIKE '%ocean%'
          OR LOWER(cluster_name) LIKE '%terrestrial%'
      )
) tc
JOIN planets p ON tc.planet_id = p.planet_id
JOIN stars s ON p.star_id = s.star_id
LEFT JOIN habitability_scores hs
    ON hs.planet_id = p.planet_id AND hs.model_version = :score_version
LEFT JOIN mv_discovery_scores mvs ON mvs.planet_id = p.planet_id
ORDER BY mvs.physical_triage_index DESC NULLS LAST
LIMIT :limit
""")

RANKINGS_BIOSIGNATURES = text(f"""
SELECT
    p.planet_name,
    s.hip_name AS hostname,
    COALESCE(mvs.discovery_score, 0) AS discovery_score,
    mvs.observability_index,
    mvs.physical_triage_index,
    mvs.characterization_index,
    CASE 
        WHEN md.detection_tier = 'screening_candidate' THEN 'Screening Candidate'
        ELSE 'Marginal Detection'
    END AS category,
    md.molecule AS detail
FROM molecule_detections md
JOIN planets p ON md.planet_id = p.planet_id
JOIN stars s ON p.star_id = s.star_id
LEFT JOIN mv_discovery_scores mvs ON mvs.planet_id = p.planet_id
WHERE md.detection_tier IN ('screening_candidate', 'marginal')
  AND md.biosig_model_version = :biosig_version
GROUP BY p.planet_id, mvs.discovery_score, mvs.observability_index, mvs.physical_triage_index, mvs.characterization_index, p.planet_name, s.hip_name, s.star_id, md.molecule, md.detection_tier, md.detection_sigma, md.hitran_match_count
ORDER BY mvs.characterization_index DESC NULLS LAST, MAX(md.detection_sigma) DESC
LIMIT :limit
""")

RANKINGS_GAPS = text(f"""
SELECT
    p.planet_name,
    s.hip_name AS hostname,
    COALESCE(mvs.discovery_score, 0) AS discovery_score,
    'Gap System' AS category,
    op.predicted_period_days::text || ' d' AS detail
FROM (
    SELECT DISTINCT ON (star_id) star_id, predicted_period_days, stability_confidence
    FROM orbital_predictions
    WHERE model_version = :pred_version
    ORDER BY star_id, stability_confidence DESC
) op
JOIN stars s ON op.star_id = s.star_id
JOIN planets p ON p.star_id = s.star_id
LEFT JOIN habitability_scores hs
    ON hs.planet_id = p.planet_id AND hs.model_version = :score_version
LEFT JOIN mv_discovery_scores mvs ON mvs.planet_id = p.planet_id
ORDER BY mvs.observability_index DESC NULLS LAST, op.stability_confidence DESC, p.planet_name
LIMIT :limit
""")

ALERTS = text("""
(
    SELECT
        'Anomaly + Habitable' AS alert_type,
        p.planet_name,
        s.hip_name AS hostname,
        af.anomaly_type AS detail,
        hs.composite_score AS score,
        CASE WHEN hs.composite_score >= 0.70 THEN 'high' ELSE 'medium' END AS severity,
        af.flagged_at AS created_at
    FROM anomaly_flags af
    JOIN planets p ON af.planet_id = p.planet_id
    JOIN stars s ON p.star_id = s.star_id
    JOIN habitability_scores hs
        ON hs.planet_id = p.planet_id AND hs.model_version = :score_version
    WHERE af.deviation_sigma >= 3.0
      AND hs.composite_score IS NOT NULL
      AND hs.composite_score >= 0.60
)
UNION ALL
(
    SELECT
        'Novel Taxonomy' AS alert_type,
        p.planet_name,
        s.hip_name AS hostname,
        tc.cluster_name AS detail,
        hs.composite_score AS score,
        'medium' AS severity,
        tc.run_at AS created_at
    FROM (
        WITH latest_tax AS (
            SELECT DISTINCT ON (planet_id) planet_id, cluster_label, cluster_name, run_at
            FROM taxonomy_clusters
            ORDER BY planet_id, run_at DESC, cluster_label DESC
        )
        SELECT planet_id, cluster_name, run_at
        FROM latest_tax
        WHERE cluster_label >= 0
          AND NOT (
              LOWER(cluster_name) LIKE '%giant%'
              OR LOWER(cluster_name) LIKE '%neptune%'
              OR LOWER(cluster_name) LIKE '%rocky%'
              OR LOWER(cluster_name) LIKE '%earth%'
              OR LOWER(cluster_name) LIKE '%jupiter%'
              OR LOWER(cluster_name) LIKE '%saturn%'
              OR LOWER(cluster_name) LIKE '%water world%'
              OR LOWER(cluster_name) LIKE '%ocean%'
              OR LOWER(cluster_name) LIKE '%terrestrial%'
          )
    ) tc
    JOIN planets p ON tc.planet_id = p.planet_id
    JOIN stars s ON p.star_id = s.star_id
    LEFT JOIN habitability_scores hs
        ON hs.planet_id = p.planet_id AND hs.model_version = :score_version
)
UNION ALL
(
    SELECT
        'Gap + Biosig' AS alert_type,
        p2.planet_name,
        s.hip_name AS hostname,
        md.molecule AS detail,
        hs.composite_score AS score,
        'high' AS severity,
        md.flagged_at AS created_at
    FROM orbital_predictions op
    JOIN stars s ON op.star_id = s.star_id
    JOIN planets p2 ON p2.star_id = s.star_id
    JOIN molecule_detections md ON md.planet_id = p2.planet_id
    LEFT JOIN habitability_scores hs
        ON hs.planet_id = p2.planet_id AND hs.model_version = :score_version
    WHERE md.detection_tier IN ('screening_candidate', 'marginal')
      AND md.biosig_model_version = :biosig_version
      AND op.model_version = :pred_version
)
ORDER BY created_at DESC
LIMIT :limit
""")

PLATFORM_STATS = text("""
SELECT
    (SELECT COUNT(*) FROM stars) AS stars,
    (SELECT COUNT(*) FROM planets WHERE status = 'confirmed') AS planets,
    (SELECT COUNT(*) FROM habitability_scores WHERE model_version = :score_version) AS habitability_scores,
    (SELECT COUNT(*) FROM orbital_predictions WHERE model_version = :pred_version) AS orbital_predictions,
    (SELECT COUNT(*) FROM molecule_detections) AS molecule_detections,
    (SELECT COUNT(*) FROM atmospheric_spectra) AS atmospheric_spectra,
    (SELECT COUNT(*) FROM anomaly_flags) AS anomaly_flags,
    (SELECT COUNT(DISTINCT planet_id) FROM taxonomy_clusters) AS taxonomy_clusters
""")


# ── Star Positions (3D Map) ─────────────────────────────────────────────────

STAR_POSITIONS = text("""
SELECT
    s.star_id::text AS id,
    s.hip_name,
    s.ra,
    s.dec,
    s.distance_pc,
    s.spectral_type,
    MAX(CASE WHEN sp.param_name = 'teff_best_k' THEN sp.value END) AS teff,
    MAX(CASE WHEN sp.param_name = 'radius_solar' THEN sp.value END) AS radius_solar,
    COUNT(DISTINCT p.planet_id) AS n_planets,
    COALESCE(MAX(hs.composite_score), 0) AS hab_score_max,
    EXISTS(
        SELECT 1 FROM orbital_predictions op WHERE op.star_id = s.star_id
    ) AS has_prediction,
    EXISTS(
        SELECT 1 FROM molecule_detections md
        JOIN planets p2 ON md.planet_id = p2.planet_id
        WHERE p2.star_id = s.star_id
          AND (md.detection_tier IN ('screening_candidate', 'marginal')
               OR (md.detection_tier IS NULL AND md.detection_sigma >= 2.0 AND COALESCE(md.hitran_match_count, 0) >= 2))
    ) AS has_biosig
FROM stars s
LEFT JOIN star_parameters sp
    ON sp.star_id = s.star_id
    AND sp.param_name IN ('teff_best_k', 'radius_solar')
    AND sp.is_default = true
    AND sp.valid_to IS NULL
LEFT JOIN planets p
    ON p.star_id = s.star_id AND p.status = 'confirmed'
LEFT JOIN habitability_scores hs
    ON hs.planet_id = p.planet_id AND hs.model_version = :score_version
GROUP BY s.star_id, s.hip_name, s.ra, s.dec, s.distance_pc, s.spectral_type
ORDER BY s.distance_pc NULLS LAST
LIMIT :limit
""")


# ── Priority Target (Dashboard Hero) ────────────────────────────────────────

PRIORITY_TARGET = text(f"""
SELECT
    p.planet_name,
    s.hip_name AS hostname,
    COALESCE(mvs.discovery_score, 0) AS discovery_score,
    mvs.observability_index,
    mvs.physical_triage_index,
    mvs.characterization_index,
    hs.hz_score,
    tc.cluster_name,
    MAX(CASE WHEN pp.param_name = 'radius_earth' THEN pp.value END) AS radius_earth,
    MAX(CASE WHEN pp.param_name = 'mass_earth' THEN pp.value END) AS mass_earth,
    MAX(CASE WHEN pp.param_name = 'eq_temperature_k' THEN pp.value END) AS eq_temperature_k,
    (SELECT COUNT(*) FROM molecule_detections md
     WHERE md.planet_id = p.planet_id
       AND (md.detection_tier IN ('screening_candidate', 'marginal')
            OR (md.detection_tier IS NULL AND md.detection_sigma >= 2.0 AND COALESCE(md.hitran_match_count, 0) >= 2))) AS biosig_count,
    (SELECT string_agg(DISTINCT md.molecule, ', ')
     FROM molecule_detections md
     WHERE md.planet_id = p.planet_id
       AND (md.detection_tier IN ('screening_candidate', 'marginal')
            OR (md.detection_tier IS NULL AND md.detection_sigma >= 2.0 AND COALESCE(md.hitran_match_count, 0) >= 2))) AS molecules_detected,
    (SELECT COUNT(*) FROM anomaly_flags af WHERE af.planet_id = p.planet_id) AS anomaly_count
FROM habitability_scores hs
JOIN planets p ON hs.planet_id = p.planet_id
JOIN stars s ON p.star_id = s.star_id
LEFT JOIN mv_discovery_scores mvs ON mvs.planet_id = p.planet_id
LEFT JOIN planet_parameters pp
    ON pp.planet_id = p.planet_id AND pp.is_default = true AND pp.valid_to IS NULL
LEFT JOIN (
    SELECT DISTINCT ON (planet_id) planet_id, cluster_name
    FROM taxonomy_clusters ORDER BY planet_id, run_at DESC
) tc ON tc.planet_id = p.planet_id
WHERE hs.model_version = :score_version AND hs.composite_score IS NOT NULL
GROUP BY p.planet_id, p.planet_name, s.hip_name, mvs.discovery_score, mvs.observability_index, mvs.physical_triage_index, mvs.characterization_index,
         hs.composite_score, hs.hz_score, tc.cluster_name
ORDER BY discovery_score DESC
LIMIT 1
""")


# ── Star System Detail (Zoom View) ──────────────────────────────────────────

STAR_SYSTEM = text("""
SELECT
    s.star_id::text,
    s.hip_name,
    s.ra,
    s.dec,
    s.distance_pc,
    MAX(CASE WHEN sp.param_name = 'teff_best_k' THEN sp.value END) AS teff,
    MAX(CASE WHEN sp.param_name = 'radius_solar' THEN sp.value END) AS radius_solar,
    MAX(CASE WHEN sp.param_name = 'mass_solar' THEN sp.value END) AS mass_solar
FROM stars s
LEFT JOIN star_parameters sp
    ON sp.star_id = s.star_id AND sp.is_default = true AND sp.valid_to IS NULL
WHERE s.star_id = CAST(:star_id AS uuid)
GROUP BY s.star_id, s.hip_name, s.ra, s.dec, s.distance_pc
""")

STAR_SYSTEM_PLANETS = text("""
SELECT
    p.planet_name,
    MAX(CASE WHEN pp.param_name = 'radius_earth' THEN pp.value END) AS radius_earth,
    MAX(CASE WHEN pp.param_name = 'mass_earth' THEN pp.value END) AS mass_earth,
    MAX(CASE WHEN pp.param_name = 'semi_major_axis_au' THEN pp.value END) AS semi_major_axis_au,
    MAX(CASE WHEN pp.param_name = 'period_days' THEN pp.value END) AS period_days,
    MAX(CASE WHEN pp.param_name = 'eccentricity' THEN pp.value END) AS eccentricity,
    MAX(CASE WHEN pp.param_name = 'eq_temperature_k' THEN pp.value END) AS eq_temperature_k,
    hs.composite_score,
    tc.cluster_name
FROM planets p
LEFT JOIN planet_parameters pp
    ON pp.planet_id = p.planet_id AND pp.is_default = true AND pp.valid_to IS NULL
LEFT JOIN habitability_scores hs
    ON hs.planet_id = p.planet_id AND hs.model_version = :score_version
LEFT JOIN (
    SELECT DISTINCT ON (planet_id) planet_id, cluster_name
    FROM taxonomy_clusters ORDER BY planet_id, run_at DESC
) tc ON tc.planet_id = p.planet_id
WHERE p.star_id = CAST(:star_id AS uuid) AND p.status = 'confirmed'
GROUP BY p.planet_id, p.planet_name, hs.composite_score, tc.cluster_name
ORDER BY semi_major_axis_au NULLS LAST
""")
