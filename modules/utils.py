"""Shared numeric, limit-flag, and provenance parsing helpers."""
import json
import math
from typing import Any

import pandas as pd


def is_missing(val: Any) -> bool:
    """Return True if val is None, NaN, inf, or pandas NA/NaT without raising TypeError."""
    if val is None:
        return True
    if isinstance(val, float):
        return math.isnan(val) or math.isinf(val)
    try:
        na_check = pd.isna(val)
        if isinstance(na_check, bool) and na_check:
            return True
        if hasattr(na_check, "__bool__") and not hasattr(na_check, "__len__"):
            if bool(na_check):
                return True
    except (TypeError, ValueError):
        pass
    try:
        if isinstance(val, int) or isinstance(val, bool):
            return False
        f = float(val)
        return math.isnan(f) or math.isinf(f)
    except (TypeError, ValueError):
        return False


def nv(val: Any) -> float | None:
    """Convert numeric scalar to float, returning None for None/NaN/inf/pd.NA."""
    if is_missing(val):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return f


def is_limit_flag(limit_flag: Any) -> bool:
    """
    Return True ONLY when limit_flag represents a non-zero inequality flag (-1 or +1).
    Missing / None / NaN / pd.NA / inf / empty values return False (never treated as limits).
    """
    if is_missing(limit_flag):
        return False
    if isinstance(limit_flag, bool):
        return limit_flag
    if isinstance(limit_flag, str):
        s = limit_flag.strip()
        if not s:
            return False
        try:
            f = float(s)
            if math.isnan(f) or math.isinf(f):
                return False
            return int(round(f)) != 0
        except (TypeError, ValueError):
            return False
    try:
        f = float(limit_flag)
        if math.isnan(f) or math.isinf(f):
            return False
        return int(round(f)) != 0
    except (TypeError, ValueError):
        return False


def optional_int_flag(limit_flag: Any) -> int | None:
    """Return clean Python int (-1, 0, 1, ...) for JSON serialization, or None when missing."""
    if is_missing(limit_flag):
        return None
    if isinstance(limit_flag, bool):
        return int(limit_flag)
    try:
        f = float(limit_flag)
        if math.isnan(f) or math.isinf(f):
            return None
        return int(round(f))
    except (TypeError, ValueError):
        return None


def is_truthy_flag(val: Any) -> bool:
    """
    Safely convert boolean / 0-1 / nullable pandas scalar to Python bool.
    Missing / None / NaN / pd.NA always return False without raising TypeError.
    """
    if is_missing(val):
        return False
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("", "0", "0.0", "false", "f", "no", "n", "none", "null", "nan", "<na>"):
            return False
        if s in ("1", "1.0", "true", "t", "yes", "y"):
            return True
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return False
        return f != 0.0
    except (TypeError, ValueError):
        return bool(val)


def parse_raw_source(val: Any) -> dict:
    """Safely parse raw_source JSON/dict metadata from DB or DataFrame, returning {} on NA/NULL."""
    if val is None:
        return {}
    if isinstance(val, dict):
        return dict(val)
    if is_missing(val):
        return {}
    if isinstance(val, str):
        s = val.strip()
        if not s or s.lower() in ("null", "none", "nan", "<na>"):
            return {}
        try:
            parsed = json.loads(s)
            return dict(parsed) if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def val_or_none_if_limit(val: Any, limit_flag: Any = None) -> float | None:
    """
    Shared Rule across Exo platform:
    A parameter value with a non-zero limit flag (lower limit -1 or upper limit +1)
    represents an inequality constraint, NOT an empirical measurement.
    It must be treated as missing (None) in all physical calculations:
    scorer, HZ and its Monte Carlo, safety scores, retrieval, anomaly detection, taxonomy.
    Missing / NaN / pd.NA limit flags do NOT nullify the value.
    """
    v = nv(val)
    if v is None:
        return None
    if is_limit_flag(limit_flag):
        return None
    return v
