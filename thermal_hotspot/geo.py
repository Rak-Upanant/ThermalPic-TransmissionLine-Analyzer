"""
geo.py — Pixel-to-world projection for thermal hotspots.

Given a hotspot's pixel position plus the drone's GPS, altitude, gimbal
attitude, and camera FOV, compute (lat, lon) of the ground point the pixel
is looking at. Assumes a flat earth at altitude 0 below the drone (no DEM)
and a pinhole camera (no lens distortion).

Conventions
-----------
- World frame: X = east, Y = north, Z = up.
- Drone body: X = right, Y = forward, Z = up.
- Camera frame: X = image right, Y = image down, Z = optical axis (out of lens).
- Gimbal pitch (DJI): 0° = horizontal forward, -90° = straight down.
- Gimbal yaw (DJI): 0° = facing north, +90° = facing east.

Accuracy
--------
Typical error 1–5 m at 30–50 m flight altitude on flat-ish terrain. Sources
of error: DEM unmodelled, lens distortion ignored, gimbal roll ignored,
relative_altitude is "above launch point" rather than true AGL.
"""

from __future__ import annotations

import math
from typing import Optional

from .loader import CAMERA_PROFILES, DEFAULT_PROFILE, _match_camera_profile

EARTH_RADIUS_M = 6378137.0  # WGS84 equatorial radius

# Per-camera horizontal/vertical FOV of the THERMAL sensor, in degrees.
# Single source of truth is loader.CAMERA_PROFILES — this is just a derived
# (model -> (hfov, vfov)) view of it, kept for backwards compatibility.
THERMAL_FOV: dict[str, tuple[float, float]] = {
    name: (p.hfov_deg, p.vfov_deg) for name, p in CAMERA_PROFILES.items()
}
DEFAULT_THERMAL_FOV = (DEFAULT_PROFILE.hfov_deg, DEFAULT_PROFILE.vfov_deg)


def _match_fov(camera_model: str) -> tuple[float, float]:
    """Return (hfov_deg, vfov_deg) for a camera model string.

    Delegates the model matching to loader._match_camera_profile so the FOV
    lookup and the LUT-calibration lookup can never disagree.
    """
    profile, _ = _match_camera_profile(camera_model)
    return (profile.hfov_deg, profile.vfov_deg)


def hotspot_world_coords(
    pixel_x: int,
    pixel_y: int,
    drone_lat: Optional[float],
    drone_lon: Optional[float],
    altitude_agl_m: Optional[float],
    gimbal_pitch_deg: Optional[float],
    gimbal_yaw_deg: Optional[float],
    image_width: int,
    image_height: int,
    camera_model: str = "",
) -> Optional[tuple[float, float]]:
    """
    Backproject a thermal-image pixel to (lat, lon) on the ground plane.

    Args:
        pixel_x, pixel_y:    pixel position (origin top-left, x→right, y→down).
        drone_lat, drone_lon: WGS84 coords of the drone when the shot was taken.
        altitude_agl_m:      height above the ground plane in meters.
        gimbal_pitch_deg:    DJI convention — 0=horizontal, -90=down.
        gimbal_yaw_deg:      DJI convention — 0=north, +90=east. Defaults to 0
                             if missing (still useful for nadir shots).
        image_width, image_height: pixels.
        camera_model:        EXIF model string for FOV lookup.

    Returns:
        (lat, lon) of the ground intersection, or None when essential inputs
        are missing or the ray doesn't hit the ground in front of the camera.
    """
    if drone_lat is None or drone_lon is None:
        return None
    if altitude_agl_m is None or altitude_agl_m <= 0:
        return None
    if gimbal_pitch_deg is None:
        return None
    if image_width <= 0 or image_height <= 0:
        return None

    yaw_deg = 0.0 if gimbal_yaw_deg is None else float(gimbal_yaw_deg)

    fov_h_deg, fov_v_deg = _match_fov(camera_model)
    fov_h = math.radians(fov_h_deg)
    fov_v = math.radians(fov_v_deg)

    # Pixel offset normalized to [-1, +1] from center.
    nx = (pixel_x - image_width / 2.0) / (image_width / 2.0)
    ny = (pixel_y - image_height / 2.0) / (image_height / 2.0)

    # Camera-frame ray (pinhole). Center pixel -> +Z. Right pixel -> +X. Bottom -> +Y.
    # Don't normalize — we'll intersect a plane in world coords.
    rx_cam = math.tan(nx * fov_h / 2.0)
    ry_cam = math.tan(ny * fov_v / 2.0)
    rz_cam = 1.0

    # Apply gimbal pitch (rotation around body X). DJI: 0=horizontal, -90=down.
    # Convert to "angle below horizontal" (positive = looking down).
    p_down = math.radians(-gimbal_pitch_deg)
    sp, cp = math.sin(p_down), math.cos(p_down)

    # Body axes in terms of camera axes when gimbal looks down by p_down:
    #   p_down=0  (horizontal): cam +Z = body +Y; cam +Y (image-down) = body -Z (down)
    #   p_down=90 (straight down): cam +Z = body -Z (down); cam +Y = body -Y (back)
    body_x =  rx_cam
    body_y =  rz_cam * cp - ry_cam * sp
    body_z = -rz_cam * sp - ry_cam * cp

    # Apply yaw (rotation around world Z). DJI: 0=north, +90=east (clockwise from above).
    yaw = math.radians(yaw_deg)
    sy, cy = math.sin(yaw), math.cos(yaw)
    world_east  = body_x * cy + body_y * sy
    world_north = -body_x * sy + body_y * cy
    world_up    = body_z

    # Ground intersection. Drone is at altitude h above z=0 ground.
    if world_up >= 0:
        # Ray points up or horizontal — never hits the ground in front.
        return None
    t = -altitude_agl_m / world_up
    east_m  = t * world_east
    north_m = t * world_north

    # ENU → lat/lon (small-area flat-earth approximation)
    delta_lat_deg = math.degrees(north_m / EARTH_RADIUS_M)
    delta_lon_deg = math.degrees(
        east_m / (EARTH_RADIUS_M * math.cos(math.radians(drone_lat)))
    )
    return (drone_lat + delta_lat_deg, drone_lon + delta_lon_deg)


def hotspot_world_coords_from_stats(hotspot, stats) -> Optional[tuple[float, float]]:
    """Convenience wrapper — pulls all the inputs out of a Hotspot + ImageStats."""
    return hotspot_world_coords(
        pixel_x=hotspot.centroid_x,
        pixel_y=hotspot.centroid_y,
        drone_lat=stats.gps_lat,
        drone_lon=stats.gps_lon,
        altitude_agl_m=stats.relative_altitude_m,
        gimbal_pitch_deg=stats.gimbal_pitch_deg,
        gimbal_yaw_deg=stats.gimbal_yaw_deg,
        image_width=stats.image_width,
        image_height=stats.image_height,
        camera_model=stats.drone_model,
    )
