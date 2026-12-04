from math import isfinite

from geographiclib.geodesic import Geodesic


MAX_FIX_AGE_MS = 30_000
MAX_FIX_ACCURACY_M = 30


def fix_problem(latitude, longitude, accuracy, age_ms, mocked, radius_m, *, allow_unknown_mock=False):
    if latitude is None or longitude is None or accuracy is None:
        return "위치를 가져온 뒤 다시 시도해 주세요."
    if mocked:
        return "모의 위치가 감지됐습니다. 실제 위치에서 다시 시도해 주세요."
    if age_ms is None or (mocked is None and not allow_unknown_mock):
        return "위치 정보가 불완전합니다. 위치를 다시 확인해 주세요."
    if age_ms < 0 or age_ms > MAX_FIX_AGE_MS:
        return "오래된 위치입니다. 현재 위치를 다시 확인해 주세요."
    if not isfinite(accuracy) or not 0 < accuracy <= min(MAX_FIX_ACCURACY_M, radius_m):
        return "정확한 위치를 확보하기 어렵습니다. 위치를 다시 확인해 주세요."
    return None


def distance_m(lat1, lon1, lat2, lon2):
    return Geodesic.WGS84.Inverse(lat1, lon1, lat2, lon2, Geodesic.DISTANCE)["s12"]
