import sys, urllib.request, json, uuid
from datetime import datetime, timezone
from pathlib import Path
import math

from sqlalchemy import text
from sqlalchemy.orm import sessionmaker
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "modules"))
load_dotenv(PROJECT_ROOT / ".env")

from modules.db_sync import create_sync_engine
from modules.db_url import assert_local_test_db

assert_local_test_db()
engine = create_sync_engine()
SessionLocal = sessionmaker(bind=engine)

def new_id(): return str(uuid.uuid4())

MANAGED_PLANET_PARAMS = (
    "radius_earth",
    "mass_earth",
    "period_days",
    "semi_major_axis_au",
    "eccentricity",
    "eq_temperature_k",
)
MANAGED_STAR_PARAMS = (
    "radius_solar",
    "teff_best_k",
    "log10_luminosity_solar",
    "mass_solar",
    "age_nasa_gyr",
)


def ingest_catalog_records(session, data, run_id: str, retire_unseen: bool = False) -> dict:
    """
    Ingest NASA Exoplanet Archive records into stars, planets, planet_parameters, and star_parameters.

    - Inserts new default rows and retires prior default rows for updated parameters.
    - When NASA returns NULL/NaN for a managed parameter on an existing planet or star,
      explicitly retires the stale active default row (is_default=false, valid_to=now).
    - When retire_unseen=True (full catalog refresh), also retires active default rows for
      managed parameters on records absent from the snapshot.
    """
    stars_cache = {r[0]: str(r[1]) for r in session.execute(text("SELECT hip_name, star_id FROM stars")).fetchall()}
    planets_cache = {r[0]: str(r[1]) for r in session.execute(text("SELECT planet_name, planet_id FROM planets")).fetchall()}

    records_affected = 0
    new_stars = []
    new_planets = []
    planet_params = []
    star_params = []
    seen_planet_slots = set()
    seen_star_slots = set()

    def is_missing_num(value) -> bool:
        if value is None:
            return True
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return True
        return False

    def add_param(lst, id_col, obj_id, param_name, value, unit, err1=None, err2=None, is_imputed=False, raw_source=None):
        if is_missing_num(value):
            return
        u_upper = abs(float(err1)) if not is_missing_num(err1) else None
        u_lower = abs(float(err2)) if not is_missing_num(err2) else None
        lst.append({
            id_col: obj_id,
            "rid": run_id,
            "pname": param_name,
            "val": float(value),
            "unit": unit,
            "u_upper": u_upper,
            "u_lower": u_lower,
            "is_imp": is_imputed,
            "raw_src": json.dumps(raw_source) if raw_source else None,
        })

    for row in data:
        hostname = row.get("hostname")
        planet_name = row.get("pl_name")
        if not hostname or not planet_name:
            continue

        star_id = stars_cache.get(hostname)
        if not star_id:
            star_id = new_id()
            new_stars.append({
                "sid": star_id,
                "hn": hostname,
                "ra": row.get("ra", 0),
                "dec": row.get("dec", 0),
                "dist": row.get("sy_dist"),
            })
            stars_cache[hostname] = star_id

        planet_id = planets_cache.get(planet_name)
        if not planet_id:
            planet_id = new_id()
            new_planets.append({
                "pid": planet_id,
                "sid": star_id,
                "pn": planet_name,
                "dm": row.get("discoverymethod"),
                "dy": row.get("disc_year"),
            })
            planets_cache[planet_name] = planet_id

        for pname in MANAGED_PLANET_PARAMS:
            seen_planet_slots.add((planet_id, pname))
        for pname in MANAGED_STAR_PARAMS:
            seen_star_slots.add((star_id, pname))

        rade_reflink = row.get("pl_rade_reflink")
        is_radius_imputed = bool(rade_reflink and "Calculated Value" in str(rade_reflink))
        radius_raw = {
            "limit_flag": row.get("pl_radelim"),
            "pl_rade_reflink": rade_reflink,
            "is_radius_imputed": is_radius_imputed,
        }

        bmassprov = row.get("pl_bmassprov")
        is_mass_imputed = (bmassprov == "M-R relationship")
        mass_raw = {
            "limit_flag": row.get("pl_bmasselim"),
            "pl_bmassprov": bmassprov,
            "is_minimum_mass": (bmassprov == "Msini"),
        }

        add_param(
            planet_params, "planet_id", planet_id, "radius_earth", row.get("pl_rade"), "Earth Radii",
            err1=row.get("pl_radeerr1"), err2=row.get("pl_radeerr2"),
            is_imputed=is_radius_imputed, raw_source=radius_raw,
        )
        add_param(
            planet_params, "planet_id", planet_id, "mass_earth", row.get("pl_bmasse"), "Earth Masses",
            err1=row.get("pl_bmasseerr1"), err2=row.get("pl_bmasseerr2"),
            is_imputed=is_mass_imputed, raw_source=mass_raw,
        )
        add_param(
            planet_params, "planet_id", planet_id, "period_days", row.get("pl_orbper"), "Days",
            err1=row.get("pl_orbpererr1"), err2=row.get("pl_orbpererr2"),
            raw_source={"limit_flag": row.get("pl_orbperlim")},
        )
        add_param(
            planet_params, "planet_id", planet_id, "semi_major_axis_au", row.get("pl_orbsmax"), "AU",
            err1=row.get("pl_orbsmaxerr1"), err2=row.get("pl_orbsmaxerr2"),
            raw_source={"limit_flag": row.get("pl_orbsmaxlim")},
        )
        add_param(
            planet_params, "planet_id", planet_id, "eccentricity", row.get("pl_orbeccen"), "Dimensionless",
            err1=row.get("pl_orbeccenerr1"), err2=row.get("pl_orbeccenerr2"),
            raw_source={"limit_flag": row.get("pl_orbeccenlim")},
        )
        add_param(
            planet_params, "planet_id", planet_id, "eq_temperature_k", row.get("pl_eqt"), "K",
            err1=row.get("pl_eqterr1"), err2=row.get("pl_eqterr2"),
            raw_source={"limit_flag": row.get("pl_eqtlim")},
        )

        add_param(
            star_params, "star_id", star_id, "radius_solar", row.get("st_rad"), "Solar Radii",
            err1=row.get("st_raderr1"), err2=row.get("st_raderr2"),
            raw_source={"limit_flag": row.get("st_radlim")},
        )
        add_param(
            star_params, "star_id", star_id, "teff_best_k", row.get("st_teff"), "K",
            err1=row.get("st_tefferr1"), err2=row.get("st_tefferr2"),
            raw_source={"limit_flag": row.get("st_tefflim")},
        )
        add_param(
            star_params, "star_id", star_id, "log10_luminosity_solar", row.get("st_lum"), "log10(solar_luminosities)",
            err1=row.get("st_lumerr1"), err2=row.get("st_lumerr2"),
            raw_source={"limit_flag": row.get("st_lumlim")},
        )
        add_param(
            star_params, "star_id", star_id, "mass_solar", row.get("st_mass"), "Solar Masses",
            err1=row.get("st_masserr1"), err2=row.get("st_masserr2"),
            raw_source={"limit_flag": row.get("st_masslim")},
        )
        add_param(
            star_params, "star_id", star_id, "age_nasa_gyr", row.get("st_age"), "Gyr",
            err1=row.get("st_ageerr1"), err2=row.get("st_ageerr2"),
            raw_source={"limit_flag": row.get("st_agelim")},
        )

        records_affected += 1

    # Deduplicate both planet_params and star_params deterministically keeping the first row
    deduped_planet_params = {}
    for pp in planet_params:
        key = (pp["planet_id"], pp["pname"])
        if key not in deduped_planet_params:
            deduped_planet_params[key] = pp
    planet_params_to_insert = list(deduped_planet_params.values())

    deduped_star_params = {}
    for sp in star_params:
        key = (sp["star_id"], sp["pname"])
        if key not in deduped_star_params:
            deduped_star_params[key] = sp
    star_params_to_insert = list(deduped_star_params.values())

    now_ts = datetime.now(timezone.utc)

    if new_stars:
        session.execute(text("""
            INSERT INTO stars (star_id, hip_name, ra, dec, distance_pc)
            VALUES (:sid, :hn, :ra, :dec, :dist)
        """), new_stars)

    if new_planets:
        session.execute(text("""
            INSERT INTO planets (planet_id, star_id, planet_name, status, discovery_method, discovery_year)
            VALUES (:pid, :sid, :pn, 'confirmed', :dm, :dy)
        """), new_planets)

    retired_planet_count = 0
    if seen_planet_slots:
        res_p_ret = session.execute(text("""
            UPDATE planet_parameters
            SET is_default = false, valid_to = :now
            WHERE planet_id = :planet_id AND param_name = :pname
              AND is_default = true AND valid_to IS NULL
        """), [{"planet_id": pid, "pname": pname, "now": now_ts} for pid, pname in seen_planet_slots])
        retired_planet_count += res_p_ret.rowcount or 0

    if planet_params_to_insert:
        session.execute(text("""
            INSERT INTO planet_parameters (
                planet_id, run_id, param_name, value, unit,
                uncertainty_upper, uncertainty_lower, is_imputed, raw_source, is_default
            )
            VALUES (
                :planet_id, :rid, :pname, :val, :unit,
                :u_upper, :u_lower, :is_imp, CAST(:raw_src AS jsonb), true
            )
        """), planet_params_to_insert)

    retired_star_count = 0
    if seen_star_slots:
        res_s_ret = session.execute(text("""
            UPDATE star_parameters
            SET is_default = false, valid_to = :now
            WHERE star_id = :star_id AND param_name = :pname
              AND is_default = true AND valid_to IS NULL
        """), [{"star_id": sid, "pname": pname, "now": now_ts} for sid, pname in seen_star_slots])
        retired_star_count += res_s_ret.rowcount or 0

    if star_params_to_insert:
        session.execute(text("""
            INSERT INTO star_parameters (
                star_id, run_id, param_name, value, unit,
                uncertainty_upper, uncertainty_lower, is_imputed, raw_source, is_default
            )
            VALUES (
                :star_id, :rid, :pname, :val, :unit,
                :u_upper, :u_lower, :is_imp, CAST(:raw_src AS jsonb), true
            )
        """), star_params_to_insert)

    if retire_unseen:
        res_p_unseen = session.execute(text("""
            UPDATE planet_parameters
            SET is_default = false, valid_to = :now
            WHERE param_name = ANY(CAST(:managed AS text[]))
              AND is_default = true AND valid_to IS NULL
              AND run_id != CAST(:rid AS uuid)
        """), {"managed": list(MANAGED_PLANET_PARAMS), "rid": run_id, "now": now_ts})
        retired_planet_count += res_p_unseen.rowcount or 0

        res_s_unseen = session.execute(text("""
            UPDATE star_parameters
            SET is_default = false, valid_to = :now
            WHERE param_name = ANY(CAST(:managed AS text[]))
              AND is_default = true AND valid_to IS NULL
              AND run_id != CAST(:rid AS uuid)
        """), {"managed": list(MANAGED_STAR_PARAMS), "rid": run_id, "now": now_ts})
        retired_star_count += res_s_unseen.rowcount or 0

    return {
        "records_affected": records_affected,
        "retired_planet_params": retired_planet_count,
        "retired_star_params": retired_star_count,
    }


def run_ingestion(limit=None):
    session = SessionLocal()
    print("Starting NASA Exoplanet Archive Ingestion...")
    
    # Create an ingestion run record
    run_id = new_id()
    session.execute(text("""
        INSERT INTO ingestion_runs (run_id, pipeline_version, source, status)
        VALUES (:rid, '3.0.0', 'nasa_exoplanet_archive', 'running')
    """), {"rid": run_id})
    session.commit()
    
    limit_clause = f"top+{limit}+" if limit else ""
    fields = [
        "pl_name", "hostname", "pl_rade", "pl_radeerr1", "pl_radeerr2", "pl_radelim", "pl_rade_reflink",
        "pl_bmasse", "pl_bmasseerr1", "pl_bmasseerr2", "pl_bmasselim", "pl_bmassprov",
        "pl_orbper", "pl_orbpererr1", "pl_orbpererr2", "pl_orbperlim",
        "pl_orbsmax", "pl_orbsmaxerr1", "pl_orbsmaxerr2", "pl_orbsmaxlim",
        "pl_orbeccen", "pl_orbeccenerr1", "pl_orbeccenerr2", "pl_orbeccenlim",
        "pl_eqt", "pl_eqterr1", "pl_eqterr2", "pl_eqtlim",
        "st_rad", "st_raderr1", "st_raderr2", "st_radlim",
        "st_teff", "st_tefferr1", "st_tefferr2", "st_tefflim",
        "st_lum", "st_lumerr1", "st_lumerr2", "st_lumlim",
        "st_mass", "st_masserr1", "st_masserr2", "st_masslim",
        "st_age", "st_ageerr1", "st_ageerr2", "st_agelim",
        "st_spectype", "sy_dist", "ra", "dec", "discoverymethod", "disc_year"
    ]
    f_str = ",".join(fields)
    url = f"https://exoplanetarchive.ipac.caltech.edu/TAP/sync?query=SELECT+{limit_clause}{f_str}+FROM+pscomppars&format=json"
    
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req) as response:
            data = json.loads(response.read().decode())
            
        print(f"Fetched {len(data)} records from NASA Exoplanet Archive.")
        summary = ingest_catalog_records(session, data, run_id=run_id, retire_unseen=(limit is None))
        records_affected = summary["records_affected"]

        session.execute(text("""
            UPDATE ingestion_runs 
            SET status = 'completed', finished_at = :now, records_affected = :ra
            WHERE run_id = :rid
        """), {"now": datetime.now(timezone.utc), "ra": records_affected, "rid": run_id})
        
        session.commit()
        print(f"NASA Ingestion completed successfully. {records_affected} records processed.")
        
    except Exception as e:
        session.rollback()
        print(f"Error during ingestion: {e}")
        session.execute(text("""
            UPDATE ingestion_runs 
            SET status = 'failed', error_detail = :err, finished_at = :now
            WHERE run_id = :rid
        """), {"err": str(e), "now": datetime.now(timezone.utc), "rid": run_id})
        session.commit()
    finally:
        session.close()

if __name__ == "__main__":
    limit = None
    if len(sys.argv) > 1 and sys.argv[1] == '--limit':
        limit = int(sys.argv[2])
    run_ingestion(limit)
