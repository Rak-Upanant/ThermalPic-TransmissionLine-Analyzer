"""Unit tests for thermal_hotspot.geo.hotspot_world_coords."""

import math
import pytest

from thermal_hotspot.geo import (
    DEFAULT_THERMAL_FOV,
    THERMAL_FOV,
    _match_fov,
    hotspot_world_coords,
)


# ─── FOV lookup ────────────────────────────────────────────────────────────────
class TestMatchFov:
    def test_zh20t_recognised(self):
        assert _match_fov("ZH20T") == THERMAL_FOV["ZH20T"]
        assert _match_fov("Zenmuse H20T") == THERMAL_FOV["H20T"]
        assert _match_fov("zenmuse xt2") == THERMAL_FOV["XT2"]

    def test_unknown_falls_back(self):
        assert _match_fov("FLIR Tau 2") == DEFAULT_THERMAL_FOV
        assert _match_fov("") == DEFAULT_THERMAL_FOV


# ─── Geometric checks ──────────────────────────────────────────────────────────
SITE_LAT = 13.7563   # Bangkok-ish — pick a non-equator latitude so the
SITE_LON = 100.5018  # cos(lat) factor is exercised.

# Convert meters to lat/lon degrees at SITE_LAT (used in expectations).
def _m_to_dlat(m): return math.degrees(m / 6378137.0)
def _m_to_dlon(m): return math.degrees(m / (6378137.0 * math.cos(math.radians(SITE_LAT))))


class TestHotspotWorldCoords:
    def test_center_pixel_nadir_returns_drone_position(self):
        # Camera straight down, pixel at center → ground point directly below drone.
        lat, lon = hotspot_world_coords(
            pixel_x=320, pixel_y=256,
            drone_lat=SITE_LAT, drone_lon=SITE_LON,
            altitude_agl_m=50.0,
            gimbal_pitch_deg=-90.0, gimbal_yaw_deg=0.0,
            image_width=640, image_height=512,
            camera_model="ZH20T",
        )
        assert lat == pytest.approx(SITE_LAT, abs=1e-7)
        assert lon == pytest.approx(SITE_LON, abs=1e-7)

    def test_right_edge_pixel_offsets_east_when_facing_north(self):
        # Yaw 0 = facing north. With camera straight down, right edge of image
        # corresponds to east on the ground.
        # Image center maps to drone position; right edge at half-HFOV from optical axis.
        # Ground offset = altitude * tan(half_HFOV).
        # For ZH20T HFOV=32.2°, alt=50m → 50 * tan(16.1°) ≈ 14.43 m east.
        lat, lon = hotspot_world_coords(
            pixel_x=640 - 1, pixel_y=256,         # right edge, vertically centered
            drone_lat=SITE_LAT, drone_lon=SITE_LON,
            altitude_agl_m=50.0,
            gimbal_pitch_deg=-90.0, gimbal_yaw_deg=0.0,
            image_width=640, image_height=512,
            camera_model="ZH20T",
        )
        # Lat shouldn't have shifted — the pixel was on the horizontal axis.
        assert lat == pytest.approx(SITE_LAT, abs=1e-6)
        # Lon offset: ~14.4 m east. Allow some tolerance because the rightmost
        # pixel sits at nx slightly less than +1 (it's index 639 of [0..639]).
        expected_lon_offset = _m_to_dlon(50.0 * math.tan(math.radians(32.2 / 2)))
        # Use a relative tolerance — rightmost pixel is at nx=(639-320)/320=0.997
        assert lon > SITE_LON, "east offset should be positive"
        assert lon == pytest.approx(SITE_LON + expected_lon_offset, rel=0.01)

    def test_top_edge_pixel_offsets_north_when_facing_north(self):
        # Yaw 0 = facing north. Camera straight down. Top edge of image points
        # north on the ground. (image-y points DOWN in pixels, but image-top
        # corresponds to body-forward when looking nadir.)
        lat, lon = hotspot_world_coords(
            pixel_x=320, pixel_y=0,                # top edge, horizontally centered
            drone_lat=SITE_LAT, drone_lon=SITE_LON,
            altitude_agl_m=50.0,
            gimbal_pitch_deg=-90.0, gimbal_yaw_deg=0.0,
            image_width=640, image_height=512,
            camera_model="ZH20T",
        )
        # Lon shouldn't have shifted.
        assert lon == pytest.approx(SITE_LON, abs=1e-6)
        # Lat should have moved north (positive).
        assert lat > SITE_LAT
        expected_lat_offset = _m_to_dlat(50.0 * math.tan(math.radians(26.0 / 2)))
        assert lat == pytest.approx(SITE_LAT + expected_lat_offset, rel=0.01)

    def test_yaw_90_swaps_pixel_axes(self):
        # Same right-edge pixel, but now yaw=90° (facing east). The "right edge"
        # of the image now corresponds to SOUTH on the ground (right of east-facing
        # is south).
        lat, lon = hotspot_world_coords(
            pixel_x=640 - 1, pixel_y=256,
            drone_lat=SITE_LAT, drone_lon=SITE_LON,
            altitude_agl_m=50.0,
            gimbal_pitch_deg=-90.0, gimbal_yaw_deg=90.0,
            image_width=640, image_height=512,
            camera_model="ZH20T",
        )
        # Now lon is unchanged, lat moved south.
        assert lon == pytest.approx(SITE_LON, abs=1e-6)
        assert lat < SITE_LAT

    def test_horizontal_camera_top_pixel_projects_far_forward(self):
        # Camera horizontal (pitch 0), facing north. The center pixel ray
        # is parallel to the ground — no intersection. But a pixel slightly
        # below center will project a long way forward.
        # pitch=0 + slight downward offset => projects well in front.
        lat, lon = hotspot_world_coords(
            pixel_x=320, pixel_y=256 + 50,        # 50 px below center
            drone_lat=SITE_LAT, drone_lon=SITE_LON,
            altitude_agl_m=50.0,
            gimbal_pitch_deg=0.0, gimbal_yaw_deg=0.0,
            image_width=640, image_height=512,
            camera_model="ZH20T",
        )
        assert lat is not None and lon is not None
        # Should project significantly to the north (much more than altitude).
        assert lat > SITE_LAT + _m_to_dlat(50.0)
        assert lon == pytest.approx(SITE_LON, abs=1e-5)

    def test_ray_pointing_up_returns_none(self):
        # Camera pitched +30° (above horizontal). Center pixel ray goes up.
        result = hotspot_world_coords(
            pixel_x=320, pixel_y=256,
            drone_lat=SITE_LAT, drone_lon=SITE_LON,
            altitude_agl_m=50.0,
            gimbal_pitch_deg=30.0, gimbal_yaw_deg=0.0,
            image_width=640, image_height=512,
            camera_model="ZH20T",
        )
        assert result is None

    @pytest.mark.parametrize("missing_kwargs", [
        {"drone_lat": None},
        {"drone_lon": None},
        {"altitude_agl_m": None},
        {"altitude_agl_m": 0.0},
        {"altitude_agl_m": -5.0},
        {"gimbal_pitch_deg": None},
    ])
    def test_missing_or_invalid_inputs_return_none(self, missing_kwargs):
        kwargs = dict(
            pixel_x=320, pixel_y=256,
            drone_lat=SITE_LAT, drone_lon=SITE_LON,
            altitude_agl_m=50.0,
            gimbal_pitch_deg=-90.0, gimbal_yaw_deg=0.0,
            image_width=640, image_height=512,
            camera_model="ZH20T",
        )
        kwargs.update(missing_kwargs)
        assert hotspot_world_coords(**kwargs) is None

    def test_missing_yaw_treated_as_north(self):
        # yaw=None should default to 0 (facing north) and still return a result.
        result = hotspot_world_coords(
            pixel_x=320, pixel_y=256,
            drone_lat=SITE_LAT, drone_lon=SITE_LON,
            altitude_agl_m=50.0,
            gimbal_pitch_deg=-90.0, gimbal_yaw_deg=None,
            image_width=640, image_height=512,
            camera_model="ZH20T",
        )
        assert result is not None
        lat, lon = result
        assert lat == pytest.approx(SITE_LAT, abs=1e-7)
        assert lon == pytest.approx(SITE_LON, abs=1e-7)
