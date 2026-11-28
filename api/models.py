"""Pydantic response models."""
from datetime import datetime
from typing import Any, List, Optional, Union

from pydantic import BaseModel, ConfigDict


class ParamProvenance(BaseModel):
    """Per-parameter provenance metadata."""
    status: str  # "measured", "derived", "imputed", "heuristic"
    source: Optional[str] = None
    uncertainty: Optional[List[float]] = None  # [lower, upper] if available

class DataProvenance(BaseModel):
    """Provenance for key physical parameters and scores."""
    radius_earth: Optional[ParamProvenance] = None
    mass_earth: Optional[ParamProvenance] = None
    period_days: Optional[ParamProvenance] = None
    eq_temperature_k: Optional[ParamProvenance] = None
    semi_major_axis_au: Optional[ParamProvenance] = None
    eccentricity: Optional[ParamProvenance] = None
    composite_score: Optional[ParamProvenance] = None


class SystemPlanetItem(BaseModel):
    planet_name: str
    status: str
    semi_major_axis_au: Optional[float]
    period_days: Optional[float]
    mass_earth: Optional[float]
    radius_earth: Optional[float]

class OrbitalGapItem(BaseModel):
    predicted_period_days: float
    stability_confidence: float
    model_version: str
    mass_min_earth: Optional[float]
    mass_max_earth: Optional[float]
    detection_method_hint: Optional[str]

class PlanetListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    planet_name: str
    hostname: Optional[str]
    discovery_method: Optional[str]
    discovery_year: Optional[int]
    radius_earth: Optional[float]
    mass_earth: Optional[float]
    period_days: Optional[float]
    eq_temperature_k: Optional[float]
    semi_major_axis_au: Optional[float]
    composite_score: Optional[float]
    composite_score_iqr: Optional[float] = None
    is_imputed: Optional[bool] = False
    is_radius_imputed: Optional[bool] = False
    radius_provenance: Optional[str] = None
    mass_estimated_for_esi: Optional[bool] = False
    discovery_score: Optional[float]
    observability_index: Optional[float] = None
    physical_triage_index: Optional[float] = None
    characterization_index: Optional[float] = None
    hz_score: Optional[float]
    cluster_name: Optional[str]
    incident_stellar_flux: Optional[float] = None
    conservative_hz: Optional[bool] = None
    optimistic_hz: Optional[bool] = None
    hz_classification: Optional[str] = None
    prob_conservative: Optional[float] = None
    prob_optimistic: Optional[float] = None
    luminosity_source: Optional[str] = None


class ProfileHabitability(BaseModel):
    composite_score: Optional[float]
    composite_score_iqr: Optional[float] = None
    is_imputed: Optional[bool] = False
    is_radius_imputed: Optional[bool] = False
    radius_provenance: Optional[str] = None
    mass_estimated_for_esi: Optional[bool] = False
    similarity_score: Optional[float]
    hz_score: Optional[float]
    teq_score: Optional[float]
    radius_esi_score: Optional[float]
    mass_esi_score: Optional[float]
    eccentricity_score: Optional[float] = None
    age_score: Optional[float] = None
    incident_stellar_flux: Optional[float] = None
    incident_stellar_flux_err: Optional[float] = None
    flux_relative_to_earth: Optional[float] = None
    flux_at_semi_major_axis: Optional[float] = None
    flux_periastron: Optional[float] = None
    flux_apastron: Optional[float] = None
    is_circular_approximation: Optional[bool] = None
    conservative_hz: Optional[bool] = None
    optimistic_hz: Optional[bool] = None
    hz_classification: Optional[str] = None
    prob_conservative: Optional[float] = None
    prob_optimistic: Optional[float] = None
    probability_calculable: Optional[bool] = None
    invalid_draw_fraction: Optional[float] = None
    valid_draw_fraction: Optional[float] = None
    is_conditional_probability: Optional[bool] = None
    domain_crossing_heuristic_threshold: Optional[float] = None
    sampling_assumptions: Optional[dict] = None
    reference_mass_earth: Optional[float] = None
    mass_reference_note: Optional[str] = None
    luminosity_solar: Optional[float] = None
    luminosity_source: Optional[str] = None
    luminosity_err: Optional[float] = None
    hz_boundaries: Optional[dict] = None
    hz_warnings: Optional[List[str]] = None
    hz_scientific_notes: Optional[List[str]] = None

class ProfileBiosignatures(BaseModel):
    biosig_count: int
    molecules: List[str]
    max_sigma: Optional[float]

class ProfileConfidence(BaseModel):
    has_spectra: bool
    data_completeness: float
    instrument_best: Optional[str]

class ProfileAnomalyRisk(BaseModel):
    anomaly_count: int
    anomaly_types: List[str]
    safety_score: Optional[float] = None
    xuv_escape_score: Optional[float]
    tidal_lock_score: Optional[float]

class ScoreBreakdown(BaseModel):
    habitability: float = 0.0
    biosignature: float = 0.0
    data_quality: float = 0.0
    orbital_context: float = 0.0
    anomaly_penalty: float = 0.0
    data_confidence: float = 0.0

class PlanetProfileVector(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    planet_name: str
    planet_id: str
    hostname: Optional[str]
    star_id: Optional[str]
    status: str
    discovery_method: Optional[str]
    discovery_year: Optional[int]

    # Core Params
    radius_earth: Optional[float]
    mass_earth: Optional[float]
    period_days: Optional[float]
    eq_temperature_k: Optional[float]
    semi_major_axis_au: Optional[float]
    eccentricity: Optional[float]
    density_earth: Optional[float]

    # Cluster Info
    cluster_label: Optional[int]
    cluster_name: Optional[str]
    distance_to_centroid: Optional[float]

    # Unified Discovery Score (all modules combined)
    discovery_score: float = 0.0
    observability_index: Optional[float] = None
    physical_triage_index: Optional[float] = None
    characterization_index: Optional[float] = None
    score_breakdown: ScoreBreakdown = ScoreBreakdown()

    # The 4 Core Vectors
    habitability: ProfileHabitability
    biosignatures: ProfileBiosignatures
    confidence: ProfileConfidence
    anomaly_risk: ProfileAnomalyRisk

    # System Architecture
    system_planets: List[SystemPlanetItem] = []
    orbital_gaps: List[OrbitalGapItem] = []

    # Provenance metadata
    data_provenance: Optional[DataProvenance] = None


class StarItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    star_id: str
    hip_name: str
    ra: float
    dec: float
    distance_pc: Optional[float]
    planet_count: int


class SpectrumPoint(BaseModel):
    wavelength_um: float
    depth_ppm: Optional[float]
    depth_err_upper: Optional[float]
    depth_err_lower: Optional[float]


class HitranLineItem(BaseModel):
    wavelength_um: float
    intensity: Optional[float]
    molecule: str


class MoleculeDetectionItem(BaseModel):
    molecule: str
    detection_sigma: float
    wavelength_um: Optional[float] = None
    hitran_match_count: Optional[int] = None
    abiotic_ruled_out: Optional[bool] = None
    instrument: Optional[str] = None
    facility: Optional[str] = None
    log_evidence: Optional[float] = None
    is_muted: Optional[bool] = None
    method_notes: Optional[str] = None
    detection_tier: Optional[str] = None
    biosig_model_version: Optional[str] = None


class SpectrumView(BaseModel):
    spec_id: str
    instrument: Optional[str]
    facility: Optional[str]
    obs_type: Optional[str]
    points: List[SpectrumPoint]
    detections: List[MoleculeDetectionItem]
    hitran_lines: List[HitranLineItem]


class AtmosphericRetrievalItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    retrieval_id: str
    spec_id: str
    model_name: str
    status: str
    model_version: Optional[str] = None
    reproducibility_status: Optional[str] = "configuration_recorded"
    run_time_seconds: Optional[float] = None
    best_fit_params: Optional[dict] = None
    evidence_ln_z: Optional[float] = None
    configuration_record: Optional[Union[dict, list, Any]] = None
    opacity_provenance: Optional[Union[dict, list, Any]] = None
    sampler_name: Optional[str] = None
    sampler_version: Optional[str] = None
    random_seed: Optional[int] = None
    sampler_parameters: Optional[Union[dict, list, Any]] = None
    priors_record: Optional[Union[dict, list, Any]] = None
    temperature_profile_record: Optional[Union[dict, list, Any]] = None
    convergence_diagnostics: Optional[Union[dict, list, Any]] = None
    error_message: Optional[str] = None
    created_at: Optional[datetime] = None
    metadata_completeness: Optional[str] = "unverified"
    replay_reproducibility: Optional[str] = "not_attempted"
    convergence_status: Optional[str] = "not_evaluated"
    scientific_validation: Optional[str] = "not_validated"
    observational_provenance: Optional[str] = "unverified_observation"
    four_dimensional_classification: Optional[dict] = None


class RankingItem(BaseModel):
    planet_name: str
    hostname: Optional[str]
    discovery_score: Optional[float]
    observability_index: Optional[float] = None
    physical_triage_index: Optional[float] = None
    characterization_index: Optional[float] = None
    category: str
    detail: Optional[str]


class AlertItem(BaseModel):
    alert_type: str
    planet_name: Optional[str]
    hostname: Optional[str]
    detail: str
    score: Optional[float]
    severity: str
    created_at: Optional[datetime]


class PlatformStats(BaseModel):
    stars: int
    planets: int
    habitability_scores: int
    orbital_predictions: int
    molecule_detections: int
    atmospheric_spectra: int
    anomaly_flags: int
    taxonomy_clusters: int


class PaginatedResponse(BaseModel):
    items: List
    total: int
    page: int
    page_size: int
    pages: int


class StarPositionItem(BaseModel):
    id: str
    hip_name: str = ""
    x: float
    y: float
    z: float
    teff: Optional[float] = None
    radius_solar: Optional[float] = None
    distance_pc: Optional[float] = None
    spectral_type: Optional[str] = None
    n_planets: int
    hab_score_max: float
    has_prediction: bool
    has_biosig: bool


class StarPositionsResponse(BaseModel):
    stars: List[StarPositionItem]


class PriorityTarget(BaseModel):
    planet_name: str
    hostname: Optional[str] = None
    discovery_score: float
    observability_index: Optional[float] = None
    physical_triage_index: Optional[float] = None
    characterization_index: Optional[float] = None
    hz_score: Optional[float] = None
    cluster_name: Optional[str] = None
    radius_earth: Optional[float] = None
    mass_earth: Optional[float] = None
    eq_temperature_k: Optional[float] = None
    biosig_count: int = 0
    molecules_detected: Optional[str] = None
    anomaly_count: int = 0
    rationale: str = ""


class SystemPlanet(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    planet_name: str
    radius_earth: Optional[float] = None
    mass_earth: Optional[float] = None
    semi_major_axis_au: Optional[float] = None
    period_days: Optional[float] = None
    eccentricity: Optional[float] = None
    eq_temperature_k: Optional[float] = None
    composite_score: Optional[float] = None
    cluster_name: Optional[str] = None


class StarSystemResponse(BaseModel):
    star_id: str
    hip_name: str
    ra: Optional[float] = None
    dec: Optional[float] = None
    distance_pc: Optional[float] = None
    teff: Optional[float] = None
    radius_solar: Optional[float] = None
    mass_solar: Optional[float] = None
    planets: List[SystemPlanet] = []
