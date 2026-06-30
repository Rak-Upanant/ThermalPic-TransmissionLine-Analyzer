"""
loader.py — DJI RJPEG Thermal Data Loader
Extracts radiometric temperature matrices and flight metadata from
DJI thermal JPEG images (ZH20T / H20T / XT2 / Mavic 3T series).
"""

import atexit
import logging
import os
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from typing import Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)


# ─── Persistent ExifTool session ─────────────────────────────────────────────
# ExifTool's `-stay_open` protocol lets one long-lived process handle thousands
# of files. Each command is followed by `-executeNNN` and the response is
# terminated by `{readyNNN}` on its own line. Per-batch this eliminates ~3
# process spawns per image. On Windows, Perl's default STDOUT translates `\n`
# to `\r\n`, so the line terminator is platform-dependent.

_EXIFTOOL_LINE_END = b"\r\n" if sys.platform == "win32" else b"\n"

# Shown whenever exiftool can't be found on PATH.
_EXIFTOOL_MISSING_MSG = (
    "ExifTool was not found. This tool reads DJI thermal data with ExifTool, "
    "which must be installed separately and on your PATH.\n"
    "  • Windows: download from https://exiftool.org/ , rename the .exe to "
    "'exiftool.exe', and put it in a folder on your PATH.\n"
    "  • macOS:   brew install exiftool\n"
    "  • Linux:   sudo apt-get install libimage-exiftool-perl"
)


class ExifToolNotFoundError(RuntimeError):
    """Raised when the exiftool executable is not available on PATH."""


def check_exiftool() -> str:
    """
    Return the installed ExifTool version, or raise ExifToolNotFoundError with
    install instructions. Use this for an up-front, friendly pre-flight check.
    """
    try:
        out = subprocess.run(
            ["exiftool", "-ver"],
            capture_output=True, text=True, timeout=15,
        )
    except FileNotFoundError:
        raise ExifToolNotFoundError(_EXIFTOOL_MISSING_MSG) from None
    return out.stdout.strip()


class _ExifToolSession:
    """Persistent exiftool process speaking the -stay_open protocol."""

    def __init__(self) -> None:
        self.proc: Optional[subprocess.Popen] = None
        self._counter = 0
        self._lock = threading.Lock()

    def _start(self) -> None:
        if self.proc and self.proc.poll() is None:
            return
        try:
            self.proc = subprocess.Popen(
                ["exiftool", "-stay_open", "True", "-@", "-"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except FileNotFoundError:
            raise ExifToolNotFoundError(_EXIFTOOL_MISSING_MSG) from None

    def execute(self, args: list[str]) -> bytes:
        with self._lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            assert self.proc is not None and self.proc.stdin and self.proc.stdout

            self._counter += 1
            n = self._counter
            # exiftool prints "{readyN}<linesep>" directly after the output
            # (no leading newline). On Windows that's CRLF.
            marker = f"{{ready{n}}}".encode() + _EXIFTOOL_LINE_END

            lines = [a.encode() for a in args]
            lines.append(f"-execute{n}".encode())
            self.proc.stdin.write(b"\n".join(lines) + b"\n")
            self.proc.stdin.flush()

            out = bytearray()
            while not out.endswith(marker):
                chunk = self.proc.stdout.read1(65536)
                if not chunk:
                    raise RuntimeError(
                        f"ExifTool process exited unexpectedly "
                        f"(returncode={self.proc.returncode})"
                    )
                out.extend(chunk)
            return bytes(out[: -len(marker)])

    def close(self) -> None:
        with self._lock:
            if self.proc is None or self.proc.poll() is not None:
                self.proc = None
                return
            try:
                if self.proc.stdin is not None:
                    self.proc.stdin.write(b"-stay_open\nFalse\n")
                    self.proc.stdin.flush()
                self.proc.wait(timeout=5)
            except Exception:
                self.proc.kill()
                self.proc.wait()
            finally:
                self.proc = None


_default_session: Optional[_ExifToolSession] = None
_default_session_lock = threading.Lock()


def _get_default_session() -> _ExifToolSession:
    global _default_session
    with _default_session_lock:
        if _default_session is None:
            _default_session = _ExifToolSession()
            atexit.register(_default_session.close)
        return _default_session

# Camera-specific calibration constants. Patterns match (case-insensitive
# substring) against the CameraModelName / Model EXIF tag.
@dataclass(frozen=True)
class CameraProfile:
    """Sensor calibration constants used by the LUT decoder and backprojection."""
    dn_per_lut_idx: float    # empirical ADC-to-LUT-index ratio (LUT decode)
    hfov_deg: float          # horizontal field of view, degrees
    vfov_deg: float          # vertical field of view, degrees


# Empirically calibrated profiles. dn_per_lut_idx for the ZH20T family comes
# from comparing decoded temperatures against the DJI Thermal Analysis Tool.
# hfov_deg / vfov_deg are the THERMAL sensor's HORIZONTAL / VERTICAL field of
# view (not the diagonal). These must stay in sync with
# thermal_hotspot.geo.THERMAL_FOV, which is what actually drives hotspot
# backprojection:
#   ZH20T / H20T: 640x512, diagonal FOV 40.6 deg -> HFOV 32.2, VFOV 26.0
#   XT2:          640x512 LWIR, ~45 deg diagonal -> HFOV 35.7, VFOV 28.7
CAMERA_PROFILES: dict[str, CameraProfile] = {
    "ZH20T": CameraProfile(dn_per_lut_idx=2.42, hfov_deg=32.2, vfov_deg=26.0),
    "H20T":  CameraProfile(dn_per_lut_idx=2.42, hfov_deg=32.2, vfov_deg=26.0),
    "XT2":   CameraProfile(dn_per_lut_idx=2.42, hfov_deg=35.7, vfov_deg=28.7),
}
DEFAULT_PROFILE = CAMERA_PROFILES["ZH20T"]   # fallback for unknown cameras

# DJI marks unused LUT entries with this sentinel (uint16 view).
LUT_SENTINEL_U16 = 65089


def _match_camera_profile(camera_model: str) -> tuple[CameraProfile, bool]:
    """Return (profile, is_known) for a camera model string."""
    if camera_model:
        upper = camera_model.upper()
        for pattern, profile in CAMERA_PROFILES.items():
            if pattern in upper:
                return profile, True
    return DEFAULT_PROFILE, False


@dataclass
class FlightMetadata:
    """Structured container for image + flight metadata."""
    filename: str = ""
    drone_model: str = ""
    serial_number: str = ""
    datetime: str = ""
    gps_lat: Optional[float] = None
    gps_lon: Optional[float] = None
    gps_altitude_m: Optional[float] = None
    relative_altitude_m: Optional[float] = None
    gimbal_pitch_deg: Optional[float] = None
    gimbal_yaw_deg: Optional[float] = None
    gimbal_roll_deg: Optional[float] = None
    emissivity: float = 0.95
    reflected_temp_c: float = 30.0
    ambient_temp_c: float = 30.0
    humidity_pct: float = 70.0
    object_distance_m: float = 25.0
    image_width: int = 640
    image_height: int = 512
    extra: dict = field(default_factory=dict)


@dataclass
class ThermalImage:
    """Container holding decoded thermal data + visible image + metadata."""
    filepath: str
    bgr: np.ndarray                     # HxWx3 uint8 visible image (BGR — cv2 native)
    temperature: np.ndarray             # HxW float32 temperature matrix (°C)
    metadata: FlightMetadata
    valid_mask: np.ndarray              # HxW bool – pixels with valid temps


def _run_exiftool(filepath: str, args: list[str]) -> bytes:
    """Run exiftool via the persistent session; return raw stdout bytes."""
    return _get_default_session().execute(list(args) + [filepath])


def _parse_exiftool_tags(filepath: str) -> dict:
    """Parse all exiftool tags into a key-value dict."""
    out = _run_exiftool(filepath, ["-s"])
    tags = {}
    for line in out.decode(errors="replace").splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            tags[key.strip()] = value.strip()
    return tags


def _safe_float(tags: dict, *keys) -> Optional[float]:
    """Try multiple tag names and return first parseable float."""
    for key in keys:
        val = tags.get(key, "")
        # Strip units like ' m', ' deg', ' %'
        val = val.split(" ")[0].strip("+")
        try:
            return float(val)
        except (ValueError, AttributeError):
            continue
    return None


def _parse_gps_dms(tags: dict, ref_key: str, coord_key: str) -> Optional[float]:
    """Parse GPS DMS string 'X deg Y' Z'' [N/S/E/W] -> decimal degrees."""
    val = tags.get(coord_key, "")
    ref = tags.get(ref_key, "").upper()
    try:
        # Format: "13 deg 53' 30.22\""
        parts = val.replace("deg", "").replace("'", "").replace('"', "").split()
        degrees = float(parts[0])
        minutes = float(parts[1])
        seconds = float(parts[2])
        decimal = degrees + minutes / 60.0 + seconds / 3600.0
        if ref in ("S", "W"):
            decimal = -decimal
        return decimal
    except Exception:
        return None


def _extract_metadata(filepath: str, tags: dict) -> FlightMetadata:
    """Build a FlightMetadata object from exiftool tag dict."""
    meta = FlightMetadata()
    meta.filename = os.path.basename(filepath)
    meta.drone_model = tags.get("CameraModelName", tags.get("Model", "Unknown"))
    meta.serial_number = tags.get("SerialNumber", "")
    meta.datetime = tags.get("DateTimeOriginal", tags.get("ModifyDate", ""))

    # GPS
    meta.gps_lat = _parse_gps_dms(tags, "GPSLatitudeRef", "GPSLatitude")
    meta.gps_lon = _parse_gps_dms(tags, "GPSLongitudeRef", "GPSLongitude")
    meta.gps_altitude_m = _safe_float(tags, "GPSAltitude", "AbsoluteAltitude")
    meta.relative_altitude_m = _safe_float(tags, "RelativeAltitude")

    # Gimbal
    meta.gimbal_pitch_deg = _safe_float(tags, "GimbalPitchDegree")
    meta.gimbal_yaw_deg = _safe_float(tags, "GimbalYawDegree")
    meta.gimbal_roll_deg = _safe_float(tags, "GimbalRollDegree")

    # Thermal params — DJI stores emissivity as 0-100 integer (divide by 100)
    raw_emissivity = _safe_float(tags, "Emissivity")
    if raw_emissivity is not None:
        meta.emissivity = raw_emissivity / 100.0 if raw_emissivity > 1.0 else raw_emissivity

    # Reflection is stored as integer representing °C (e.g., 230 → 23.0°C)
    raw_reflection = _safe_float(tags, "Reflection")
    if raw_reflection is not None:
        meta.reflected_temp_c = raw_reflection / 10.0 if raw_reflection > 100 else raw_reflection

    raw_ambient = _safe_float(tags, "AmbientTemperature")
    if raw_ambient is not None:
        meta.ambient_temp_c = raw_ambient

    # Use `is not None` (not `or`) so a genuine reading of 0 isn't replaced
    # by the fallback.
    humidity = _safe_float(tags, "RelativeHumidity")
    meta.humidity_pct = humidity if humidity is not None else 70.0
    distance = _safe_float(tags, "ObjectDistance", "LRFTargetDistance")
    meta.object_distance_m = distance if distance is not None else 25.0

    meta.image_width = int(_safe_float(tags, "ExifImageWidth", "ImageWidth") or 640)
    meta.image_height = int(_safe_float(tags, "ExifImageHeight", "ImageHeight") or 512)

    return meta


def decode_dji_temperature(
    raw_dn: np.ndarray,
    cal_lut: np.ndarray,
    reflected_temp_c: float,
    emissivity: float,
    dn_per_lut_idx: float,
    sentinel_u16: int = LUT_SENTINEL_U16,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Pure-function DJI thermal LUT decode (no I/O, fully testable).

    Args:
        raw_dn:           uint16 1-D array of raw thermal DN values (one per pixel).
        cal_lut:          int16 1-D calibration LUT (values in 0.1°C units).
        reflected_temp_c: reflected/ambient temperature anchor (°C).
        emissivity:       surface emissivity (clamped to >= 0.01).
        dn_per_lut_idx:   sensor-specific DN-to-LUT-index ratio.
        sentinel_u16:     LUT entry value (uint16 view) marking unused slots.

    Returns:
        temp_flat:  float32 1-D temperatures (°C); NaN where invalid.
        valid:      bool 1-D mask (True where temp_flat is valid).
    """
    n = raw_dn.size
    if n == 0 or cal_lut.size == 0:
        return np.full(n, np.nan, dtype=np.float32), np.zeros(n, dtype=bool)

    # Sentinel detection works on the unsigned view of the LUT entries.
    cal_u16_view = cal_lut.view(np.uint16)
    valid_lut = cal_u16_view != np.uint16(sentinel_u16)
    valid_lut_indices = np.where(valid_lut)[0]
    if valid_lut_indices.size == 0:
        return np.full(n, np.nan, dtype=np.float32), np.zeros(n, dtype=bool)

    # Anchor: pick the LUT index whose temperature is closest to reflected_temp_c.
    # argmin (not searchsorted) — works on non-monotonic LUTs and ignores sentinels.
    reflected_tenths = int(round(reflected_temp_c * 10))
    diffs = np.abs(cal_lut[valid_lut_indices].astype(np.int32) - reflected_tenths)
    idx_cold = int(valid_lut_indices[np.argmin(diffs)])

    # Map raw DN -> LUT index. The coldest pixel anchors to idx_cold.
    dn_min = int(raw_dn.min())
    lut_idx = np.round(
        (raw_dn.astype(np.float32) - dn_min) / dn_per_lut_idx + idx_cold
    ).astype(np.int32)

    in_range = (lut_idx >= 0) & (lut_idx < cal_lut.size)
    safe_idx = np.clip(lut_idx, 0, cal_lut.size - 1)
    looked_up = cal_lut[safe_idx]
    sentinel_hit = cal_u16_view[safe_idx] == np.uint16(sentinel_u16)

    valid = in_range & ~sentinel_hit

    t_rad = np.full(n, np.nan, dtype=np.float32)
    t_rad[valid] = looked_up[valid].astype(np.float32) / 10.0

    # Emissivity + reflection correction: T_obj = (T_rad - (1 - ε)·T_refl) / ε
    e = max(emissivity, 0.01)
    temp_flat = (t_rad - (1.0 - e) * reflected_temp_c) / e

    return temp_flat, valid


def _extract_temperature_matrix(
    filepath: str,
    width: int,
    height: int,
    reflected_temp_c: float = 23.0,
    emissivity: float = 0.95,
    camera_model: str = "",
    strict: bool = True,
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Extract radiometric temperature data from a DJI RJPEG.

    Args:
        camera_model: drone/camera model from EXIF; used to pick the DN/LUT
            calibration ratio. Unknown models fall back to ZH20T with a warning.
        strict: if True (default), raise when the calibration LUT is missing.
            If False, use an uncalibrated linear rescale and mark all pixels invalid.

    Returns:
        temp_matrix: float32 HxW array in °C (NaN where invalid)
        valid_mask:  bool    HxW array
    """
    n_pixels = width * height

    # Step 1: raw thermal DN (2 bytes per pixel)
    raw_bytes = _run_exiftool(filepath, ["-b", "-ThermalData"])
    if len(raw_bytes) < n_pixels * 2:
        raise ValueError(
            f"ThermalData too short: got {len(raw_bytes)} bytes, "
            f"expected {n_pixels * 2} for {width}x{height}"
        )
    raw_dn = np.frombuffer(raw_bytes[: n_pixels * 2], dtype=np.uint16)

    # Step 2: calibration LUT
    cal_bytes = _run_exiftool(filepath, ["-b", "-ThermalCalibration"])
    has_lut = len(cal_bytes) >= 2

    if not has_lut:
        msg = (
            f"No ThermalCalibration LUT in {os.path.basename(filepath)} — "
            f"cannot produce calibrated temperatures."
        )
        if strict:
            raise ValueError(msg)
        logger.warning(f"{msg} Using linear rescale (UNCALIBRATED, valid_mask=False).")
        dn_min, dn_max = float(raw_dn.min()), float(raw_dn.max())
        temp_flat = ((raw_dn.astype(np.float32) - dn_min) /
                     max(dn_max - dn_min, 1.0)) * 80.0 + 20.0
        valid_flat = np.zeros(n_pixels, dtype=bool)  # mark uncalibrated explicitly
        return temp_flat.reshape(height, width), valid_flat.reshape(height, width)

    profile, is_known_camera = _match_camera_profile(camera_model)
    if not is_known_camera:
        logger.warning(
            f"Unknown camera model '{camera_model or '<empty>'}' — using default "
            f"profile {DEFAULT_PROFILE} (calibrated for ZH20T family). "
            f"Temperatures and backprojected hotspot positions may be inaccurate. "
            f"Add an entry to CAMERA_PROFILES once you have ground-truth measurements."
        )

    cal_u16 = np.frombuffer(cal_bytes, dtype=np.uint16)
    cal_i16 = cal_u16.view(np.int16)  # values in 0.1°C units

    temp_flat, valid_flat = decode_dji_temperature(
        raw_dn=raw_dn,
        cal_lut=cal_i16,
        reflected_temp_c=reflected_temp_c,
        emissivity=emissivity,
        dn_per_lut_idx=profile.dn_per_lut_idx,
    )

    if logger.isEnabledFor(logging.DEBUG) and valid_flat.any():
        logger.debug(
            f"LUT decode — model='{camera_model}' (known={is_known_camera}), "
            f"dn_per_lut={profile.dn_per_lut_idx}, refl={reflected_temp_c}°C, "
            f"e={emissivity:.2f}, T="
            f"{float(np.min(temp_flat[valid_flat])):.1f}–"
            f"{float(np.max(temp_flat[valid_flat])):.1f}°C"
        )

    return temp_flat.reshape(height, width), valid_flat.reshape(height, width)


def load_thermal_image(
    filepath: str,
    *,
    emissivity_override: Optional[float] = None,
    reflected_temp_override: Optional[float] = None,
) -> ThermalImage:
    """
    Load a DJI RJPEG thermal image and return a ThermalImage object.

    Args:
        filepath: path to a DJI _T.JPG radiometric JPEG.
        emissivity_override: if set, replaces the EXIF emissivity before
            decoding (and is reflected in the returned metadata).
        reflected_temp_override: same idea for reflected temperature in °C.

    Returns:
        ThermalImage with temperature matrix, RGB image, and metadata.
    """
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"File not found: {filepath}")

    ext = os.path.splitext(filepath)[1].lower()
    if ext not in (".jpg", ".jpeg"):
        raise ValueError(f"Expected a JPEG file, got: {ext}")

    logger.info(f"Loading: {os.path.basename(filepath)}")

    # Parse all EXIF/XMP metadata
    tags = _parse_exiftool_tags(filepath)
    metadata = _extract_metadata(filepath, tags)

    # User overrides win over EXIF — apply BEFORE decoding so the calibration
    # uses the final values.
    if emissivity_override is not None:
        metadata.emissivity = float(emissivity_override)
    if reflected_temp_override is not None:
        metadata.reflected_temp_c = float(reflected_temp_override)

    # Load visible JPEG. cv2.imread returns BGR — keep it that way; the
    # visualizer feeds the same array straight back to cv2.imwrite.
    bgr = cv2.imread(filepath)
    if bgr is None:
        raise RuntimeError(f"OpenCV could not read image: {filepath}")

    # Decode thermal temperature matrix using calibrated formula
    temp_matrix, valid_mask = _extract_temperature_matrix(
        filepath,
        metadata.image_width,
        metadata.image_height,
        reflected_temp_c=metadata.reflected_temp_c,
        emissivity=metadata.emissivity,
        camera_model=metadata.drone_model,
    )

    # Align visible image to thermal resolution if they differ
    if bgr.shape[:2] != (metadata.image_height, metadata.image_width):
        bgr = cv2.resize(bgr, (metadata.image_width, metadata.image_height))

    return ThermalImage(
        filepath=filepath,
        bgr=bgr,
        temperature=temp_matrix,
        metadata=metadata,
        valid_mask=valid_mask,
    )


def discover_images(folder: str, recursive: bool = False) -> list[str]:
    """
    Discover all DJI thermal JPEG files in a folder.
    DJI thermal images end in _T.JPG by convention.

    Args:
        folder: path to search
        recursive: if True, recurse into subdirectories

    Returns:
        Sorted list of absolute file paths
    """
    matches = []
    pattern_suffixes = ("_t.jpg", "_t.jpeg")

    if recursive:
        for root, _, files in os.walk(folder):
            for f in files:
                if f.lower().endswith(pattern_suffixes):
                    matches.append(os.path.join(root, f))
    else:
        for f in os.listdir(folder):
            if f.lower().endswith(pattern_suffixes):
                matches.append(os.path.join(folder, f))

    matches.sort()
    logger.info(f"Discovered {len(matches)} thermal images in: {folder}")
    return matches
