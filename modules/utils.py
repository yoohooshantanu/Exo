import math
import pandas as pd

def nv(val):
    if val is None: return None
    try:
        if isinstance(val, float) and (math.isnan(val) or math.isinf(val)): return None
        if pd.isna(val): return None
    except Exception: pass
    return float(val)

def val_or_none_if_limit(val, limit_flag=None):
    """
    Shared Rule across Exo platform:
    A parameter value with a non-zero limit flag (lower limit -1 or upper limit +1)
    represents an inequality constraint, NOT an empirical measurement.
    It must be treated as missing (None) in all physical calculations:
    scorer, HZ and its Monte Carlo, safety scores, retrieval, anomaly detection, taxonomy.
    """
    v = nv(val)
    if v is None:
        return None
    if limit_flag is not None:
        try:
            lim = int(limit_flag)
            if lim != 0:
                return None
        except (ValueError, TypeError):
            pass
    return v

