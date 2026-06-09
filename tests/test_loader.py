"""Unit tests for thermal_hotspot.loader — pure functions only (no exiftool needed)."""

import numpy as np
import pytest

from thermal_hotspot.loader import (
    CAMERA_PROFILES,
    DEFAULT_PROFILE,
    LUT_SENTINEL_U16,
    CameraProfile,
    _match_camera_profile,
    _parse_gps_dms,
    _safe_float,
    decode_dji_temperature,
)


# ─── Camera profile lookup ─────────────────────────────────────────────────────
class TestMatchCameraProfile:
    def test_known_zh20t(self):
        profile, known = _match_camera_profile("ZH20T")
        assert known is True
        assert profile is CAMERA_PROFILES["ZH20T"]

    def test_known_case_insensitive(self):
        profile, known = _match_camera_profile("zh20t")
        assert known is True
        assert profile is CAMERA_PROFILES["ZH20T"]

    def test_known_substring_match(self):
        # Real EXIF strings often contain extra qualifiers.
        profile, known = _match_camera_profile("Zenmuse H20T")
        assert known is True
        assert profile is CAMERA_PROFILES["H20T"]

    def test_xt2_recognized(self):
        profile, known = _match_camera_profile("XT2")
        assert known is True
        assert profile is CAMERA_PROFILES["XT2"]

    def test_unknown_falls_back(self):
        profile, known = _match_camera_profile("FLIR Tau 2")
        assert known is False
        assert profile is DEFAULT_PROFILE

    def test_empty_string(self):
        profile, known = _match_camera_profile("")
        assert known is False
        assert profile is DEFAULT_PROFILE

    def test_none_safe(self):
        # Some EXIF parsers can yield None for missing tags.
        profile, known = _match_camera_profile(None)  # type: ignore[arg-type]
        assert known is False
        assert profile is DEFAULT_PROFILE

    def test_profile_has_optical_fields(self):
        prof = CAMERA_PROFILES["ZH20T"]
        assert isinstance(prof, CameraProfile)
        assert prof.dn_per_lut_idx > 0
        assert 0 < prof.hfov_deg < 180
        assert 0 < prof.vfov_deg < 180


# ─── decode_dji_temperature ────────────────────────────────────────────────────
def _build_linear_lut(size: int = 1000, slope_tenths: int = 10) -> np.ndarray:
    """LUT where lut[i] = i * slope_tenths (so temp = i * slope_tenths / 10 °C)."""
    return (np.arange(size, dtype=np.int32) * slope_tenths).astype(np.int16)


class TestDecodeDjiTemperature:
    def test_simple_linear_round_trip(self):
        # LUT: temp(°C) = i * 1.0 -> stored as i * 10 in 0.1°C units.
        cal_lut = _build_linear_lut(size=200, slope_tenths=10)

        # raw_dn = [100, 110, 120] with dn_per_lut_idx=1.0 -> offsets 0, 10, 20.
        # reflected_temp_c = 5.0 -> reflected_tenths = 50 -> idx_cold = 5.
        # lut_idx = [5, 15, 25]; temps before correction = [5, 15, 25] °C.
        # emissivity = 1.0 -> no correction applied.
        raw_dn = np.array([100, 110, 120], dtype=np.uint16)
        temp, valid = decode_dji_temperature(
            raw_dn=raw_dn,
            cal_lut=cal_lut,
            reflected_temp_c=5.0,
            emissivity=1.0,
            dn_per_lut_idx=1.0,
        )
        assert valid.all()
        np.testing.assert_allclose(temp, [5.0, 15.0, 25.0], atol=1e-5)

    def test_emissivity_correction_math(self):
        # T_obj = (T_rad - (1 - ε) * T_refl) / ε
        # With ε=0.5 and T_refl=20, a radiance reading of 30°C should give
        # T_obj = (30 - 0.5*20) / 0.5 = 40°C.
        cal_lut = _build_linear_lut(size=500, slope_tenths=10)
        raw_dn = np.array([100], dtype=np.uint16)  # single pixel, anchors to idx_cold

        # reflected_temp = 30 -> idx_cold = 30. With dn_per=1, lut_idx = 30.
        # cal_lut[30] = 300 -> T_rad = 30°C. With ε=0.5, T_refl=30 ->
        # T_obj = (30 - 0.5*30) / 0.5 = 30. (Anchor case: same temp out.)
        temp, valid = decode_dji_temperature(
            raw_dn=raw_dn,
            cal_lut=cal_lut,
            reflected_temp_c=30.0,
            emissivity=0.5,
            dn_per_lut_idx=1.0,
        )
        assert valid[0]
        assert temp[0] == pytest.approx(30.0, abs=1e-4)

        # Now offset: raw_dn = 110, lut_idx = 40, cal_lut[40] = 400 -> T_rad = 40°C.
        # T_obj = (40 - 0.5*30) / 0.5 = 50°C.
        raw_dn2 = np.array([100, 110], dtype=np.uint16)
        temp2, valid2 = decode_dji_temperature(
            raw_dn=raw_dn2,
            cal_lut=cal_lut,
            reflected_temp_c=30.0,
            emissivity=0.5,
            dn_per_lut_idx=1.0,
        )
        assert valid2.all()
        assert temp2[0] == pytest.approx(30.0, abs=1e-4)
        assert temp2[1] == pytest.approx(50.0, abs=1e-4)

    def test_non_monotonic_lut_uses_argmin(self):
        # Build a non-monotonic LUT: rises then falls.
        # Tenths values: 0, 100, 200, 300, 250, 200, 150, 100, 50.
        # Looking for reflected_temp_c=25 -> tenths 250 -> idx 4 (the peak-then-fall section).
        # searchsorted on this UNSORTED array would give nonsense; argmin must give 4.
        cal_lut = np.array([0, 100, 200, 300, 250, 200, 150, 100, 50], dtype=np.int16)
        raw_dn = np.array([0], dtype=np.uint16)  # anchors to idx_cold

        temp, valid = decode_dji_temperature(
            raw_dn=raw_dn,
            cal_lut=cal_lut,
            reflected_temp_c=25.0,
            emissivity=1.0,
            dn_per_lut_idx=1.0,
        )
        assert valid[0]
        # idx_cold should be 4 -> cal_lut[4]/10 = 25.0 °C.
        assert temp[0] == pytest.approx(25.0, abs=1e-4)

    def test_sentinel_entries_skipped_when_anchoring(self):
        # Sentinel value (uint16=65089) viewed as int16 is -447 (i.e. -44.7°C).
        # Searching for reflected_temp_c = -45.0 °C (tenths = -450):
        #   - sentinel at idx 0 has diff 3 (closest unfiltered)
        #   - valid idx 2 has diff 10 (closest after filtering)
        # The decoder must pick idx 2 -> -44.0°C, not the sentinel's -44.7°C.
        cal_lut = np.array(
            [
                np.int16(LUT_SENTINEL_U16 - 65536),   # sentinel (would read as -44.7°C)
                -500,                                  # -50.0 °C  (diff 50)
                -440,                                  # -44.0 °C  (diff 10) ← closest valid
                0,                                     # 0.0 °C
                100,                                   # 10.0 °C
            ],
            dtype=np.int16,
        )
        raw_dn = np.array([0], dtype=np.uint16)  # single pixel, anchors to idx_cold

        temp, valid = decode_dji_temperature(
            raw_dn=raw_dn,
            cal_lut=cal_lut,
            reflected_temp_c=-45.0,
            emissivity=1.0,
            dn_per_lut_idx=1.0,
        )
        assert valid[0]
        assert temp[0] == pytest.approx(-44.0, abs=1e-4)

    def test_sentinel_entries_skipped_in_lookup(self):
        # If a pixel's raw_dn would index INTO a sentinel, that pixel is invalid.
        cal_lut = np.array([0, 100, np.int16(LUT_SENTINEL_U16 - 65536), 300, 400],
                           dtype=np.int16)
        # reflected_temp_c=0 -> idx_cold=0. raw_dn = [100, 102, 104]
        # with dn_per=1 -> lut_idx = [0, 2, 4]. idx 2 is the sentinel.
        raw_dn = np.array([100, 102, 104], dtype=np.uint16)

        temp, valid = decode_dji_temperature(
            raw_dn=raw_dn,
            cal_lut=cal_lut,
            reflected_temp_c=0.0,
            emissivity=1.0,
            dn_per_lut_idx=1.0,
        )
        assert valid[0] is np.True_ or valid[0] == True
        assert valid[1] == False  # sentinel hit
        assert valid[2] == True
        assert np.isnan(temp[1])
        assert temp[0] == pytest.approx(0.0, abs=1e-4)
        assert temp[2] == pytest.approx(40.0, abs=1e-4)

    def test_out_of_range_lut_index_marked_invalid(self):
        cal_lut = _build_linear_lut(size=10, slope_tenths=10)
        # reflected_temp=0 -> idx_cold=0. raw_dn[0]=100 (anchor). raw_dn[1]=200
        # with dn_per=1 -> lut_idx=100, well past LUT size 10.
        raw_dn = np.array([100, 200], dtype=np.uint16)

        temp, valid = decode_dji_temperature(
            raw_dn=raw_dn,
            cal_lut=cal_lut,
            reflected_temp_c=0.0,
            emissivity=1.0,
            dn_per_lut_idx=1.0,
        )
        assert valid[0] == True
        assert valid[1] == False
        assert np.isnan(temp[1])

    def test_empty_inputs(self):
        empty_dn = np.array([], dtype=np.uint16)
        cal_lut = _build_linear_lut(size=10)
        temp, valid = decode_dji_temperature(empty_dn, cal_lut, 20.0, 0.95, 1.0)
        assert temp.size == 0
        assert valid.size == 0

        raw_dn = np.array([100, 110], dtype=np.uint16)
        empty_lut = np.array([], dtype=np.int16)
        temp, valid = decode_dji_temperature(raw_dn, empty_lut, 20.0, 0.95, 1.0)
        assert temp.shape == (2,)
        assert valid.shape == (2,)
        assert not valid.any()

    def test_all_sentinel_lut(self):
        sentinel_i16 = np.int16(LUT_SENTINEL_U16 - 65536)
        cal_lut = np.full(50, sentinel_i16, dtype=np.int16)
        raw_dn = np.array([100, 110, 120], dtype=np.uint16)

        temp, valid = decode_dji_temperature(raw_dn, cal_lut, 20.0, 0.95, 1.0)
        assert not valid.any()
        assert np.isnan(temp).all()

    def test_emissivity_clamped_to_floor(self):
        # ε=0 would divide by zero; decoder must clamp internally to >= 0.01.
        cal_lut = _build_linear_lut(size=500, slope_tenths=10)
        raw_dn = np.array([100, 110], dtype=np.uint16)
        temp, valid = decode_dji_temperature(
            raw_dn=raw_dn,
            cal_lut=cal_lut,
            reflected_temp_c=10.0,
            emissivity=0.0,    # invalid input, must not crash
            dn_per_lut_idx=1.0,
        )
        assert valid.all()
        assert np.isfinite(temp).all()


# ─── _safe_float ───────────────────────────────────────────────────────────────
class TestSafeFloat:
    def test_simple_number(self):
        assert _safe_float({"X": "42.5"}, "X") == 42.5

    def test_strips_units(self):
        assert _safe_float({"X": "42.5 m"}, "X") == 42.5
        assert _safe_float({"X": "23 deg"}, "X") == 23.0
        assert _safe_float({"X": "70 %"}, "X") == 70.0

    def test_strips_leading_plus(self):
        assert _safe_float({"X": "+5.0"}, "X") == 5.0

    def test_falls_through_keys(self):
        tags = {"B": "7"}
        assert _safe_float(tags, "A", "B") == 7.0

    def test_returns_none_when_unparseable(self):
        assert _safe_float({"X": "not a number"}, "X") is None
        assert _safe_float({}, "X") is None


# ─── _parse_gps_dms ────────────────────────────────────────────────────────────
class TestParseGpsDms:
    def test_north_positive(self):
        tags = {
            "GPSLatitudeRef": "N",
            "GPSLatitude": "13 deg 53' 30.22\"",
        }
        result = _parse_gps_dms(tags, "GPSLatitudeRef", "GPSLatitude")
        # 13 + 53/60 + 30.22/3600 ≈ 13.89172777
        assert result == pytest.approx(13.89172778, abs=1e-6)

    def test_south_negated(self):
        tags = {
            "GPSLatitudeRef": "S",
            "GPSLatitude": "13 deg 53' 30.22\"",
        }
        result = _parse_gps_dms(tags, "GPSLatitudeRef", "GPSLatitude")
        assert result == pytest.approx(-13.89172778, abs=1e-6)

    def test_west_negated(self):
        tags = {
            "GPSLongitudeRef": "W",
            "GPSLongitude": "100 deg 0' 0\"",
        }
        result = _parse_gps_dms(tags, "GPSLongitudeRef", "GPSLongitude")
        assert result == pytest.approx(-100.0, abs=1e-6)

    def test_lowercase_ref(self):
        # Refs should be normalized to uppercase before comparison.
        tags = {
            "GPSLatitudeRef": "s",
            "GPSLatitude": "10 deg 0' 0\"",
        }
        assert _parse_gps_dms(tags, "GPSLatitudeRef", "GPSLatitude") == pytest.approx(-10.0)

    def test_missing_returns_none(self):
        assert _parse_gps_dms({}, "GPSLatitudeRef", "GPSLatitude") is None

    def test_garbled_returns_none(self):
        tags = {"GPSLatitudeRef": "N", "GPSLatitude": "garbage"}
        assert _parse_gps_dms(tags, "GPSLatitudeRef", "GPSLatitude") is None
