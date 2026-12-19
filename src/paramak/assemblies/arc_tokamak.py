"""Parametric ARC-type tokamak assembly with liquid immersion blanket and outer tank layers."""

from __future__ import annotations

import math
import warnings
from typing import Sequence

import cadquery as cq

from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffset
from OCP.GeomAbs import GeomAbs_Arc, GeomAbs_Intersection

from ..utils import (
    LayerType,
    get_assembly_names,
    get_plasma_geometry,
    resolve_assembly_color,
    validate_build_lengths,
    validate_non_negative,
    validate_plasma_radial_build,
    validate_positive,
    validate_rotation_angle,
    validate_rotation_start_angle,
    validate_unique_assembly_names,
    validate_vertical_build_names,
)
from ..workplanes.plasma_simplified import plasma_simplified_points
from .assembly import Assembly
from .cross_section import moved_part, named_part, profile_face, rectangle_face, revolve_cross_section
from .poloidal import bounding_boxes_overlap, cut_with_shapes
from .tokamak import (
    blanket_layer_profiles,
    center_column_profiles,
    get_layer_pairs,
    layer_profile,
    vertical_build_from_radial_build,
)
from .vacuum import VACUUM_NAME, cut_vacuum, vacuum_profile

ARC_TANK_PARAM_KEYS = {
    "inboard_thickness",
    "outboard_thickness",
    "top_thickness",
    "bottom_thickness",
    "inboard_flat_fraction",
    "bulge_depth",
    "bulge_height_fraction",
    "shelf_height_fraction",
    "top_slope_fraction",
    "inboard_corner_chamfer",
    "outboard_corner_chamfer",
    "corner_radius",
    "tank_points",
    "neutron_shield_thickness",
    "neutron_shield_min_thickness",
    "neutron_shield_name",
    "neutron_shield_flibe_gap",
    "neutron_shield_taper",
    "neutron_shield_vertical_fraction",
    "neutron_shield_uniform",
    "neutron_shield_poloidal_start",
    "neutron_shield_poloidal_end",
}

# keys that shape the stepped D-tank and its tapered neutron shield, which have no
# effect when a custom tank_points perimeter is given
ARC_STEPPED_TANK_ONLY_KEYS = {
    "inboard_thickness",
    "outboard_thickness",
    "top_thickness",
    "bottom_thickness",
    "inboard_flat_fraction",
    "bulge_depth",
    "bulge_height_fraction",
    "shelf_height_fraction",
    "top_slope_fraction",
    "inboard_corner_chamfer",
    "outboard_corner_chamfer",
    "neutron_shield_taper",
    "neutron_shield_min_thickness",
    "neutron_shield_vertical_fraction",
}


def _validate_tank_layers(tank_layers):
    """Validates and normalizes outer tank shell layer entries."""
    if tank_layers is None:
        return []
    if not isinstance(tank_layers, (list, tuple)):
        raise TypeError("tank_layers must be a sequence of (LayerType, thickness[, name]) tuples or None.")
    normalized = []
    for index, entry in enumerate(tank_layers):
        if not isinstance(entry, (list, tuple)) or len(entry) not in (2, 3):
            raise ValueError(
                f"tank_layers[{index}] must be (LayerType, thickness) or (LayerType, thickness, name), got {entry!r}."
            )
        layer_type = entry[0]
        if layer_type not in (LayerType.SOLID, LayerType.GAP):
            raise ValueError(
                f"tank_layers[{index}] LayerType must be LayerType.SOLID or LayerType.GAP, not {layer_type!r}."
            )
        validate_positive(entry[1], f"tank_layers[{index}][1]")
        name = None
        if len(entry) == 3:
            if not isinstance(entry[2], str) or not entry[2].strip():
                raise ValueError(f"tank_layers[{index}][2] must be a non-empty string, not {entry[2]!r}.")
            name = entry[2]
        normalized.append((layer_type, float(entry[1]), name))
    return normalized


def _parse_corner_chamfer(raw_chamfer, key):
    """Validates a chamfer parameter given as distance >= 0 or (distance, angle_deg)."""
    if raw_chamfer is None:
        return None
    if isinstance(raw_chamfer, (int, float)) and not isinstance(raw_chamfer, bool):
        dist = float(raw_chamfer)
        validate_non_negative(dist, f"tank_params[{key!r}]")
        return (dist, 45.0) if dist > 0.0 else None
    if isinstance(raw_chamfer, (list, tuple)) and len(raw_chamfer) == 2:
        dist_raw, angle_raw = raw_chamfer
        if isinstance(dist_raw, bool) or not isinstance(dist_raw, (int, float)):
            raise ValueError(f"tank_params[{key!r}][0] must be a non-negative number.")
        dist = float(dist_raw)
        validate_non_negative(dist, f"tank_params[{key!r}][0]")
        if angle_raw is None:
            angle = 45.0
        elif isinstance(angle_raw, bool) or not isinstance(angle_raw, (int, float)):
            raise ValueError(f"tank_params[{key!r}][1] must be a number in (0, 90) or None.")
        else:
            angle = float(angle_raw)
        if not math.isfinite(angle) or not (0.0 < angle < 90.0):
            raise ValueError(f"tank_params[{key!r}] angle must be strictly between 0 and 90 degrees.")
        return (dist, angle) if dist > 0.0 else None
    raise ValueError(f"tank_params[{key!r}] must be a non-negative number or a (distance, angle_deg) pair.")


def _resolve_tank_params(tank_params, minor_radius, r_v_min, r_v_max, z_v_min, z_v_max, inboard_space=None):
    """Validates and resolves defaults for tank_params. inboard_space is the radial
    space between the centre column and the inner conformal vessel that is left
    once the outer tank_layers are taken out, or None when there is no centre column."""
    if tank_params is None:
        params_in = {}
    elif not isinstance(tank_params, dict):
        raise TypeError(f"tank_params must be a dict or None, not {type(tank_params).__name__}.")
    else:
        params_in = tank_params

    unknown = sorted(set(params_in) - ARC_TANK_PARAM_KEYS)
    if unknown:
        raise ValueError(
            f"Unknown tank_params keys: {', '.join(unknown)}. "
            f"Valid keys are: {', '.join(sorted(ARC_TANK_PARAM_KEYS))}."
        )

    def _get(key, default):
        val = params_in.get(key)
        return default if val is None else val

    tank_points = params_in.get("tank_points")
    corner_radius = float(_get("corner_radius", 0.0))
    validate_non_negative(corner_radius, "tank_params['corner_radius']")

    neutron_shield_thickness = float(_get("neutron_shield_thickness", 0.0))
    validate_non_negative(neutron_shield_thickness, "tank_params['neutron_shield_thickness']")
    raw_min_t = params_in.get("neutron_shield_min_thickness")
    neutron_shield_min_thickness = 0.0
    if raw_min_t is not None:
        if isinstance(raw_min_t, bool) or not isinstance(raw_min_t, (int, float)):
            raise ValueError("tank_params['neutron_shield_min_thickness'] must be a non-negative number.")
        neutron_shield_min_thickness = float(raw_min_t)
        validate_non_negative(neutron_shield_min_thickness, "tank_params['neutron_shield_min_thickness']")
    if neutron_shield_min_thickness > neutron_shield_thickness + 1e-9:
        raise ValueError(
            "tank_params['neutron_shield_min_thickness'] cannot exceed tank_params['neutron_shield_thickness']."
        )
    neutron_shield_name = _get("neutron_shield_name", "neutron_shield")
    if not isinstance(neutron_shield_name, str) or not neutron_shield_name.strip():
        raise ValueError("tank_params['neutron_shield_name'] must be a non-empty string.")
    neutron_shield_flibe_gap_raw = params_in.get("neutron_shield_flibe_gap")
    neutron_shield_flibe_gap = None
    if neutron_shield_flibe_gap_raw is not None:
        neutron_shield_flibe_gap = float(neutron_shield_flibe_gap_raw)
        validate_non_negative(neutron_shield_flibe_gap, "tank_params['neutron_shield_flibe_gap']")
    neutron_shield_taper = float(_get("neutron_shield_taper", 3.0))
    validate_non_negative(neutron_shield_taper, "tank_params['neutron_shield_taper']")
    neutron_shield_vertical_fraction = float(_get("neutron_shield_vertical_fraction", 1.0))
    if not (0.0 < neutron_shield_vertical_fraction <= 1.0) or not math.isfinite(neutron_shield_vertical_fraction):
        raise ValueError("tank_params['neutron_shield_vertical_fraction'] must be in (0.0, 1.0].")

    raw_uniform = params_in.get("neutron_shield_uniform")
    if raw_uniform is not None and not isinstance(raw_uniform, bool):
        raise TypeError(
            f"tank_params['neutron_shield_uniform'] must be a bool or None, not {type(raw_uniform).__name__}."
        )

    raw_p_start = params_in.get("neutron_shield_poloidal_start")
    raw_p_end = params_in.get("neutron_shield_poloidal_end")
    if (raw_p_start is None) != (raw_p_end is None):
        raise ValueError(
            "tank_params['neutron_shield_poloidal_start'] and "
            "tank_params['neutron_shield_poloidal_end'] must both be provided together."
        )
    poloidal_start = None
    poloidal_end = None
    if raw_p_start is not None:
        if params_in.get("neutron_shield_vertical_fraction") is not None:
            raise ValueError(
                "tank_params['neutron_shield_vertical_fraction'] cannot be combined with "
                "neutron_shield_poloidal_start / neutron_shield_poloidal_end."
            )
        poloidal_start = float(raw_p_start)
        poloidal_end = float(raw_p_end)
        validate_number_safe(poloidal_start, "tank_params['neutron_shield_poloidal_start']")
        validate_number_safe(poloidal_end, "tank_params['neutron_shield_poloidal_end']")
        poloidal_span = poloidal_end - poloidal_start
        if not (0.0 < poloidal_span <= 360.0 + 1e-9):
            raise ValueError(
                "tank_params['neutron_shield_poloidal_end'] must be greater than "
                "neutron_shield_poloidal_start by at most 360 degrees."
            )

    taper_supplied = params_in.get("neutron_shield_taper") is not None
    min_t_supplied = raw_min_t is not None
    if raw_uniform is not None:
        neutron_shield_uniform = raw_uniform
        if neutron_shield_uniform and taper_supplied:
            warnings.warn(
                "tank_params['neutron_shield_taper'] is ignored when neutron_shield_uniform=True.",
                UserWarning,
                stacklevel=3,
            )
        if neutron_shield_uniform and min_t_supplied:
            warnings.warn(
                "tank_params['neutron_shield_min_thickness'] is ignored when neutron_shield_uniform=True.",
                UserWarning,
                stacklevel=3,
            )
    elif poloidal_start is not None and not taper_supplied and not min_t_supplied:
        neutron_shield_uniform = True
    else:
        neutron_shield_uniform = False

    if tank_points is not None:
        disallowed = set(ARC_STEPPED_TANK_ONLY_KEYS)
        if poloidal_start is not None and not neutron_shield_uniform:
            disallowed.discard("neutron_shield_taper")
            disallowed.discard("neutron_shield_min_thickness")
        unused = sorted(key for key in disallowed if params_in.get(key) is not None)
        if unused:
            raise ValueError(
                "tank_params['tank_points'] replaces the stepped D-tank, so these keys would have no "
                f"effect and can not be combined with it: {', '.join(unused)}."
            )
        if not isinstance(tank_points, (list, tuple)) or len(tank_points) < 3:
            raise ValueError("tank_params['tank_points'] must be a sequence of at least 3 (R, Z) coordinates.")
        cleaned_pts = []
        for idx, pt in enumerate(tank_points):
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                raise ValueError(f"tank_params['tank_points'][{idx}] must be an (R, Z) tuple.")
            r_val, z_val = float(pt[0]), float(pt[1])
            validate_non_negative(r_val, f"tank_params['tank_points'][{idx}][0]")
            validate_number_safe(z_val, f"tank_params['tank_points'][{idx}][1]")
            cleaned_pts.append((r_val, z_val))
        return {
            "tank_points": cleaned_pts,
            "corner_radius": corner_radius,
            "neutron_shield_thickness": neutron_shield_thickness,
            "neutron_shield_min_thickness": neutron_shield_min_thickness,
            "neutron_shield_name": neutron_shield_name,
            "neutron_shield_flibe_gap": neutron_shield_flibe_gap,
            "neutron_shield_taper": neutron_shield_taper,
            "neutron_shield_vertical_fraction": neutron_shield_vertical_fraction,
            "neutron_shield_uniform": neutron_shield_uniform,
            "neutron_shield_poloidal_start": poloidal_start,
            "neutron_shield_poloidal_end": poloidal_end,
        }

    default_inboard = min(max(0.35 * minor_radius, 30.0), max(0.75 * r_v_min, 10.0))
    if inboard_space is not None and 0.0 < inboard_space < default_inboard:
        # the default tank and its outer tank_layers stop at the centre column
        default_inboard = inboard_space
    default_outboard = max(0.85 * minor_radius, 80.0)
    default_top = max(0.45 * minor_radius, 45.0)

    inboard_thickness = float(_get("inboard_thickness", default_inboard))
    outboard_thickness = float(_get("outboard_thickness", default_outboard))
    top_thickness = float(_get("top_thickness", default_top))
    bottom_thickness = float(_get("bottom_thickness", top_thickness))
    inboard_flat_fraction = float(_get("inboard_flat_fraction", 0.30))
    bulge_depth_supplied = "bulge_depth" in params_in and params_in["bulge_depth"] is not None
    bulge_depth = float(_get("bulge_depth", 0.55 * outboard_thickness))
    bulge_height_fraction = float(_get("bulge_height_fraction", 0.24))
    shelf_height_fraction = float(_get("shelf_height_fraction", 0.38))
    top_slope_fraction = float(_get("top_slope_fraction", 0.02))
    inboard_corner_chamfer = _parse_corner_chamfer(params_in.get("inboard_corner_chamfer"), "inboard_corner_chamfer")
    outboard_corner_chamfer = _parse_corner_chamfer(params_in.get("outboard_corner_chamfer"), "outboard_corner_chamfer")

    for key, val in (
        ("inboard_thickness", inboard_thickness),
        ("outboard_thickness", outboard_thickness),
        ("top_thickness", top_thickness),
        ("bottom_thickness", bottom_thickness),
    ):
        validate_positive(val, f"tank_params[{key!r}]")

    validate_non_negative(bulge_depth, "tank_params['bulge_depth']")
    if not (0.0 <= inboard_flat_fraction <= 0.80):
        raise ValueError("tank_params['inboard_flat_fraction'] must be between 0.0 and 0.80.")
    if not (0.05 <= bulge_height_fraction <= 0.80):
        raise ValueError("tank_params['bulge_height_fraction'] must be between 0.05 and 0.80.")
    if not (bulge_height_fraction < shelf_height_fraction <= 0.90):
        raise ValueError(
            "tank_params['shelf_height_fraction'] must be greater than bulge_height_fraction and at most 0.90."
        )
    if not (0.0 <= top_slope_fraction < 1.0) or not math.isfinite(top_slope_fraction):
        raise ValueError("tank_params['top_slope_fraction'] must be in [0.0, 1.0).")
    if r_v_min - inboard_thickness <= 0:
        raise ValueError(
            f"tank_params['inboard_thickness'] ({inboard_thickness:g}) leaves no positive inboard radius "
            f"(inner conformal vessel starts at R={r_v_min:g})."
        )

    return {
        "tank_points": None,
        "inboard_thickness": inboard_thickness,
        "outboard_thickness": outboard_thickness,
        "top_thickness": top_thickness,
        "bottom_thickness": bottom_thickness,
        "inboard_flat_fraction": inboard_flat_fraction,
        "bulge_depth": bulge_depth,
        "bulge_depth_supplied": bulge_depth_supplied,
        "bulge_height_fraction": bulge_height_fraction,
        "shelf_height_fraction": shelf_height_fraction,
        "top_slope_fraction": top_slope_fraction,
        "inboard_corner_chamfer": inboard_corner_chamfer,
        "outboard_corner_chamfer": outboard_corner_chamfer,
        "corner_radius": corner_radius,
        "neutron_shield_thickness": neutron_shield_thickness,
        "neutron_shield_min_thickness": neutron_shield_min_thickness,
        "neutron_shield_name": neutron_shield_name,
        "neutron_shield_flibe_gap": neutron_shield_flibe_gap,
        "neutron_shield_taper": neutron_shield_taper,
        "neutron_shield_vertical_fraction": neutron_shield_vertical_fraction,
        "neutron_shield_uniform": neutron_shield_uniform,
        "neutron_shield_poloidal_start": poloidal_start,
        "neutron_shield_poloidal_end": poloidal_end,
    }


def validate_number_safe(val, name):
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {val!r}.")


def _rounded_closed_face(pts, corner_radius):
    """Builds an oriented XZ Face from a closed sequence of (R, Z) points with optional arc fillets."""
    dedup = []
    for pt in pts:
        if not dedup or math.hypot(pt[0] - dedup[-1][0], pt[1] - dedup[-1][1]) >= 1e-6:
            dedup.append(pt)
    if len(dedup) > 1 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) < 1e-6:
        dedup = dedup[:-1]
    if len(dedup) < 3:
        raise ValueError("Tank perimeter must contain at least 3 distinct (R, Z) points.")
    pts = dedup

    if corner_radius <= 0:
        face = profile_face([(r, z, "straight") for r, z in [*pts, pts[0]]])
        return face

    n = len(pts)
    edges = []
    start_pt = None
    cur = None
    for i in range(n):
        p0 = cq.Vector(pts[(i - 1) % n][0], 0, pts[(i - 1) % n][1])
        p1 = cq.Vector(pts[i][0], 0, pts[i][1])
        p2 = cq.Vector(pts[(i + 1) % n][0], 0, pts[(i + 1) % n][1])
        v1, v2 = p0 - p1, p2 - p1
        if v1.Length < 1e-6 or v2.Length < 1e-6:
            continue
        u1, u2 = v1.normalized(), v2.normalized()
        # clamped only to the domain of acos, so straight (collinear) vertices reach the
        # half_ang check below and are skipped rather than giving a zero length bisector
        cos_a = max(-1.0, min(1.0, u1.dot(u2)))
        half_ang = 0.5 * math.acos(cos_a)
        tan_half = math.tan(half_ang)
        if tan_half < 1e-6 or half_ang > math.pi / 2 - 1e-4:
            if cur is not None and (p1 - cur).Length > 1e-6:
                edges.append(cq.Edge.makeLine(cur, p1))
            if start_pt is None:
                start_pt = p1
            cur = p1
            continue
        trim = min(corner_radius / tan_half, 0.42 * v1.Length, 0.42 * v2.Length)
        t1 = p1 + u1 * trim
        t2 = p1 + u2 * trim
        bis = (u1 + u2).normalized()
        eff_r = trim * tan_half
        mid = p1 + bis * (eff_r / math.sin(half_ang) - eff_r)
        if cur is not None and (t1 - cur).Length > 1e-6:
            edges.append(cq.Edge.makeLine(cur, t1))
        if start_pt is None:
            start_pt = t1
        edges.append(cq.Edge.makeThreePointArc(t1, mid, t2))
        cur = t2

    if start_pt is not None and cur is not None and (start_pt - cur).Length > 1e-6:
        edges.append(cq.Edge.makeLine(cur, start_pt))
    face = cq.Face.makeFromWires(cq.Wire.assembleEdges(edges))
    if face.normalAt().y < 0:
        face = cq.Face(face.wrapped.Reversed())
    return face


def _offset_or_inset_face(face, dist, join_type, outward=True):
    """Offsets a closed XZ Face outward (to larger area) or inward (to smaller area) by dist."""
    def _faces_from_offset(offset_dist):
        try:
            off = BRepOffsetAPI_MakeOffset(face.wrapped, join_type)
            off.Perform(offset_dist)
            wires = cq.Shape(off.Shape()).Wires()
            return [f for w in wires if (f := cq.Face.makeFromWires(w)).Area() > 1e-4]
        except Exception:
            return []

    orig_area = face.Area()
    candidates = (_faces_from_offset(dist), _faces_from_offset(-dist))
    if not outward:
        candidates = (candidates[1], candidates[0])

    result_faces = None
    for cand in candidates:
        area = sum(f.Area() for f in cand)
        if cand and ((outward and area > orig_area) or (not outward and area < orig_area - 1e-4)):
            result_faces = [cand[0]] if len(cand) == 1 else cand[0].fuse(*cand[1:]).clean().Faces()
            break
    if result_faces is None:
        if outward:
            raise ValueError(f"Failed to offset ARC tank profile outward by {dist:g} cm.")
        return None

    # an inset of a tank with a narrow neck splits into several faces, so each one is
    # fixed up on its own and they are returned together as a compound
    fixed_faces = []
    for result in result_faces:
        if any(edge.geomType() == "OFFSET" for edge in result.Edges()):
            # Convert Geom_OffsetCurve edges to NURBS so revolved STEP exports keep closed shells
            result = cq.Face(BRepBuilderAPI_NurbsConvert(result.wrapped, False).Shape())
        if result.normalAt().y < 0:
            result = cq.Face(result.wrapped.Reversed())
        fixed_faces.append(result)
    return fixed_faces[0] if len(fixed_faces) == 1 else cq.Compound.makeCompound(fixed_faces)


def _offset_closed_face(face, dist, join_type):
    """Offsets a closed XZ Face outward (to strictly larger area) by dist."""
    return _offset_or_inset_face(face, dist, join_type, outward=True)


def _inset_closed_face(face, dist, join_type):
    """Offsets a closed XZ Face inward (to strictly smaller area) by dist, or None if collapsed."""
    inset = _offset_or_inset_face(face, dist, join_type, outward=False)
    if inset is None and join_type != GeomAbs_Arc:
        # OCC can fail to inset with intersection joins where the inset splits apart,
        # while arc joins (the exact inset) still work there
        inset = _offset_or_inset_face(face, dist, GeomAbs_Arc, outward=False)
    return inset


def _wall_band(tank_inner_face, shield_t, join_type):
    """Returns the band of the tank that is within shield_t of the tank wall."""
    inset = _inset_closed_face(tank_inner_face, shield_t, join_type)
    if inset is None:
        # also reached if the inward offset fails, so say that the whole tank is used
        warnings.warn(
            f"tank_params['neutron_shield_thickness'] ({shield_t:g} cm) could not be inset from the tank "
            "wall, so the neutron shield fills the whole tank inside its bounds.",
            UserWarning,
            stacklevel=4,
        )
        return tank_inner_face
    return tank_inner_face.cut(inset)


def _build_arc_tank_points(params, minor_radius, r_v_min, r_v_max, z_v_min, z_v_max, outer_vessel_face):
    """Generates the ARC-like stepped D-tank inner perimeter points in the XZ plane."""
    if params["tank_points"] is not None:
        return params["tank_points"], None

    r_in = r_v_min - params["inboard_thickness"]
    r_out = r_v_max + params["outboard_thickness"]
    z_top = z_v_max + params["top_thickness"]
    z_bot = z_v_min - params["bottom_thickness"]

    z_in_top = params["inboard_flat_fraction"] * z_top
    z_in_bot = params["inboard_flat_fraction"] * z_bot

    in_chamfer = params.get("inboard_corner_chamfer")
    chamfer = params.get("outboard_corner_chamfer")
    shelf_z_top = params["shelf_height_fraction"] * z_top
    shelf_z_bot = params["shelf_height_fraction"] * z_bot
    bulge_z_top = params["bulge_height_fraction"] * z_top
    bulge_z_bot = params["bulge_height_fraction"] * z_bot

    # Check the outboard extent of the inner vessel at shelf_z_top / shelf_z_bot so a recessed
    # PF shelf clears the sloped vessel cleanly.
    upper_vessel = outer_vessel_face.intersect(
        profile_face([(r_in, shelf_z_top, "straight"), (r_out, shelf_z_top, "straight"), (r_out, z_top, "straight"), (r_in, z_top, "straight"), (r_in, shelf_z_top, "straight")])
    )
    lower_vessel = outer_vessel_face.intersect(
        profile_face([(r_in, z_bot, "straight"), (r_out, z_bot, "straight"), (r_out, shelf_z_bot, "straight"), (r_in, shelf_z_bot, "straight"), (r_in, z_bot, "straight")])
    )
    min_shelf_r = max(
        upper_vessel.BoundingBox().xmax if upper_vessel.Faces() else r_v_max,
        lower_vessel.BoundingBox().xmax if lower_vessel.Faces() else r_v_max,
    ) + max(0.08 * minor_radius, 5.0)
    raw_r_shelf = r_out - params["bulge_depth"]
    r_shelf = min(max(raw_r_shelf, min_shelf_r), r_out)
    if params.get("bulge_depth_supplied") and raw_r_shelf < min_shelf_r - 1e-6:
        warnings.warn(
            f"tank_params['bulge_depth'] ({params['bulge_depth']:g} cm) was clamped to "
            f"{r_out - r_shelf:g} cm so the upper/lower shelf clears the inner conformal vessel.",
            UserWarning,
            stacklevel=3,
        )

    if in_chamfer is not None:
        r_in_c, ang_in_deg = in_chamfer
        z_in_c = r_in_c * math.tan(math.radians(ang_in_deg))
        z_in_top = z_top - z_in_c
        z_in_bot = z_bot + z_in_c
        if z_in_top < z_in_bot - 1e-6:
            raise ValueError(
                "tank_params['inboard_corner_chamfer'] vertical drop exceeds half the inboard tank height."
            )
        r_peak_top = r_in + r_in_c
        r_peak_bot = r_in + r_in_c
        if r_peak_top >= r_shelf - 1e-3:
            raise ValueError(
                "tank_params['inboard_corner_chamfer'] leaves no radial space for the top/bottom tank roof."
            )
        upper_shoulder = [(r_in, z_in_top), (r_peak_top, z_top)]
        lower_shoulder = [(r_peak_bot, z_bot), (r_in, z_in_bot)]
    else:
        # Find the radius of the top/bottom-most part of the inner conformal vessel
        # so the tank reaches full vertical clearance above the X-point shoulder.
        top_slice = outer_vessel_face.intersect(
            profile_face([
                (r_in, z_v_max - 2.0, "straight"),
                (r_out, z_v_max - 2.0, "straight"),
                (r_out, z_v_max + 2.0, "straight"),
                (r_in, z_v_max + 2.0, "straight"),
                (r_in, z_v_max - 2.0, "straight"),
            ])
        )
        bot_slice = outer_vessel_face.intersect(
            profile_face([
                (r_in, z_v_min - 2.0, "straight"),
                (r_out, z_v_min - 2.0, "straight"),
                (r_out, z_v_min + 2.0, "straight"),
                (r_in, z_v_min + 2.0, "straight"),
                (r_in, z_v_min - 2.0, "straight"),
            ])
        )
        r_v_top = top_slice.BoundingBox().xmax if top_slice.Faces() else 0.5 * (r_v_min + r_v_max)
        r_v_bot = bot_slice.BoundingBox().xmax if bot_slice.Faces() else 0.5 * (r_v_min + r_v_max)

        r_peak_top = min(max(r_v_top + 0.35 * minor_radius, r_in + 0.35 * (r_shelf - r_in)), r_shelf - 0.1 * minor_radius)
        r_peak_bot = min(max(r_v_bot + 0.35 * minor_radius, r_in + 0.35 * (r_shelf - r_in)), r_shelf - 0.1 * minor_radius)
        if r_peak_top <= r_in + 1e-3:
            r_peak_top = 0.5 * (r_in + r_shelf)
        if r_peak_bot <= r_in + 1e-3:
            r_peak_bot = 0.5 * (r_in + r_shelf)

        # Faceted inboard-to-top and bottom-to-inboard D-shoulders approximating ARC V3A
        angles_deg = [0.0, 18.0, 36.0, 54.0, 72.0, 90.0]
        upper_shoulder = [
            (
                r_in + (1.0 - math.cos(math.radians(a))) * (r_peak_top - r_in),
                z_in_top + math.sin(math.radians(a)) * (z_top - z_in_top),
            )
            for a in angles_deg
        ]
        lower_shoulder = [
            (
                r_in + (1.0 - math.cos(math.radians(a))) * (r_peak_bot - r_in),
                z_in_bot + math.sin(math.radians(a)) * (z_bot - z_in_bot),
            )
            for a in reversed(angles_deg)
        ]

    z_shelf_corner_top = z_top - params["top_slope_fraction"] * (z_top - z_in_top)
    z_shelf_corner_bot = z_bot - params["top_slope_fraction"] * (z_bot - z_in_bot)
    if z_shelf_corner_top <= shelf_z_top + 1e-3 or z_shelf_corner_bot >= shelf_z_bot - 1e-3:
        raise ValueError(
            "tank_params['top_slope_fraction'] lowers the outboard corner below shelf_height_fraction; "
            "reduce top_slope_fraction or shelf_height_fraction."
        )

    pts = list(upper_shoulder)
    if chamfer is not None and r_out - r_shelf > 1.0:
        # Clip the 2 protruding outboard corners of the baseline midplane bulge at bulge_z_top / bulge_z_bot
        r_chamfer, angle_deg = chamfer
        r_bulge_knee = 0.5 * (r_shelf + r_out)
        flat_len = r_out - r_bulge_knee
        if r_chamfer > flat_len + 1e-6:
            warnings.warn(
                f"tank_params['outboard_corner_chamfer'] ({r_chamfer:g} cm) radial setback was clamped to "
                f"{flat_len:g} cm to fit the flat outboard bulge top.",
                UserWarning,
                stacklevel=3,
            )
            r_chamfer = flat_len
        z_chamfer = r_chamfer * math.tan(math.radians(angle_deg))
        z_out_top = bulge_z_top - z_chamfer
        z_out_bot = bulge_z_bot + z_chamfer
        if z_out_top < z_out_bot - 1e-6:
            raise ValueError(
                "tank_params['outboard_corner_chamfer'] vertical drop exceeds half the outboard bulge height."
            )
        r_chamfer_start = r_out - r_chamfer
        pts.extend([
            (r_shelf, z_shelf_corner_top),
            (r_shelf, shelf_z_top),
            (r_bulge_knee, bulge_z_top),
            (r_chamfer_start, bulge_z_top),
            (r_out, z_out_top),
            (r_out, z_out_bot),
            (r_chamfer_start, bulge_z_bot),
            (r_bulge_knee, bulge_z_bot),
            (r_shelf, shelf_z_bot),
            (r_shelf, z_shelf_corner_bot),
        ])
    elif chamfer is not None:
        # No stepped PF shelf (bulge_depth == 0): clip the 2 upper/lower outboard tank corners
        r_chamfer, angle_deg = chamfer
        z_chamfer = r_chamfer * math.tan(math.radians(angle_deg))
        r_roof_outer = r_out - r_chamfer
        # both roofs need room, the bottom D-shoulder can end further out than the top one
        if r_roof_outer <= max(r_peak_top, r_peak_bot) + 1e-3:
            raise ValueError("tank_params['outboard_corner_chamfer'] leaves no radial space for the top/bottom tank roof.")
        z_out_top = z_shelf_corner_top - z_chamfer
        z_out_bot = z_shelf_corner_bot + z_chamfer
        if z_out_top < z_out_bot - 1e-6:
            raise ValueError(
                "tank_params['outboard_corner_chamfer'] vertical drop exceeds half the outboard tank height."
            )
        t_top = (r_roof_outer - r_peak_top) / max(r_out - r_peak_top, 1e-9)
        t_bot = (r_roof_outer - r_peak_bot) / max(r_out - r_peak_bot, 1e-9)
        z_roof_top = z_top + t_top * (z_shelf_corner_top - z_top)
        z_roof_bot = z_bot + t_bot * (z_shelf_corner_bot - z_bot)
        pts.extend([
            (r_roof_outer, z_roof_top),
            (r_out, z_out_top),
            (r_out, z_out_bot),
            (r_roof_outer, z_roof_bot),
        ])
    else:
        pts.append((r_shelf, z_shelf_corner_top))
        if r_out - r_shelf > 1.0:
            r_bulge_knee = 0.5 * (r_shelf + r_out)
            pts.extend([
                (r_shelf, shelf_z_top),
                (r_bulge_knee, bulge_z_top),
                (r_out, bulge_z_top),
                (r_out, bulge_z_bot),
                (r_bulge_knee, bulge_z_bot),
                (r_shelf, shelf_z_bot),
            ])
        else:
            pts.extend([(r_out, shelf_z_top), (r_out, shelf_z_bot)])
        pts.append((r_shelf, z_shelf_corner_bot))
    pts.extend(lower_shoulder)

    return pts, {
        "inboard_chain": [*lower_shoulder, *upper_shoulder],
        "r_in": r_in,
        "z_in_bot": z_in_bot,
        "z_in_top": z_in_top,
    }


def _remove_offset_loops(pts):
    """Cuts the loops out of an open (R, Z) polyline that crosses itself, keeping the
    crossing points, as an offset polyline does where it folds over at a convex corner."""

    def _crossing(p1, p2, q1, q2):
        d1r, d1z = p2[0] - p1[0], p2[1] - p1[1]
        d2r, d2z = q2[0] - q1[0], q2[1] - q1[1]
        denom = d1r * d2z - d1z * d2r
        if abs(denom) < 1e-12:
            return None
        s = ((q1[0] - p1[0]) * d2z - (q1[1] - p1[1]) * d2r) / denom
        u = ((q1[0] - p1[0]) * d1z - (q1[1] - p1[1]) * d1r) / denom
        if 0.0 <= s <= 1.0 and 0.0 <= u <= 1.0:
            return (p1[0] + s * d1r, p1[1] + s * d1z)
        return None

    out = list(pts)
    idx = 0
    while idx < len(out) - 3:
        # the furthest later segment crossing this one closes the largest loop
        for jdx in range(len(out) - 2, idx + 1, -1):
            hit = _crossing(out[idx], out[idx + 1], out[jdx], out[jdx + 1])
            if hit is not None:
                out = [*out[: idx + 1], hit, *out[jdx + 1 :]]
                break
        idx += 1
    return out


def _clip_inboard_chain(chain, z_lo, z_hi):
    """Clips a Z-ascending (R, Z) chain to [z_lo, z_hi], interpolating exact endpoints."""
    clipped = []
    for p0, p1 in zip(chain[:-1], chain[1:]):
        r0, z0 = p0
        r1, z1 = p1
        if z1 < z_lo - 1e-9 or z0 > z_hi + 1e-9:
            continue
        if z0 < z_lo - 1e-9 and z1 >= z_lo - 1e-9:
            t = (z_lo - z0) / max(z1 - z0, 1e-9)
            clipped.append((r0 + t * (r1 - r0), z_lo))
        elif z0 >= z_lo - 1e-9 and z0 <= z_hi + 1e-9:
            clipped.append(p0)
        if z1 > z_hi + 1e-9 and z0 <= z_hi + 1e-9:
            t = (z_hi - z0) / max(z1 - z0, 1e-9)
            clipped.append((r0 + t * (r1 - r0), z_hi))
    if chain[-1][1] <= z_hi + 1e-9 and chain[-1][1] >= z_lo - 1e-9:
        clipped.append(chain[-1])
    dedup = [clipped[0]] if clipped else []
    for pt in clipped[1:]:
        if math.hypot(pt[0] - dedup[-1][0], pt[1] - dedup[-1][1]) > 1e-6:
            dedup.append(pt)
    return dedup


def _poloidal_wedge_face(major_radius, theta_a, theta_b, tb):
    """Builds an XZ sector face centered at (major_radius, 0) covering [theta_a, theta_b]."""
    span = theta_b - theta_a
    if span >= 360.0 - 1e-6:
        return rectangle_face(0.0, tb.xmax + 50.0, tb.zmin - 50.0, tb.zmax + 50.0)
    radius = max(tb.xmax - major_radius, major_radius - tb.xmin, abs(tb.zmax), abs(tb.zmin)) * 2.0 + 50.0
    n_arc = max(4, math.ceil(span / 5.0) + 1)
    pts = [(major_radius, 0.0)]
    for idx in range(n_arc):
        angle = math.radians(theta_a + span * idx / (n_arc - 1))
        pts.append((major_radius + radius * math.cos(angle), radius * math.sin(angle)))
    pts.append((major_radius, 0.0))
    return profile_face([(r, z, "straight") for r, z in pts])


def _tapered_poloidal_shield_face(tank_inner_face, major_radius, theta_a, theta_b, shield_t, taper, min_t=0.0):
    """Builds a tapered 2D shield profile along tank_inner_face over [theta_a, theta_b]."""
    span = theta_b - theta_a
    full_turn = span >= 360.0 - 1e-6
    theta_mid = 0.5 * (theta_a + theta_b)
    tb = tank_inner_face.BoundingBox()
    ray_rad = max(tb.xmax - major_radius, major_radius - tb.xmin, abs(tb.zmax), abs(tb.zmin)) * 2.0 + 50.0
    wire = tank_inner_face.outerWire()
    centre = cq.Vector(major_radius, 0, 0)

    def _unwrap(deg):
        return theta_mid + ((deg - theta_mid + 180.0) % 360.0 - 180.0)

    def _ray_hits(angle_deg):
        rad = math.radians(angle_deg)
        ray = cq.Edge.makeLine(
            centre,
            cq.Vector(major_radius + ray_rad * math.cos(rad), 0, ray_rad * math.sin(rad)),
        )
        # the common part of the face and the ray is the segment inside the tank, so its
        # nearest vertex away from the centre is where the ray meets the wall (a Wire and
        # an Edge that only cross have no common part, so the wire can not be used here)
        dists = [(v.Center() - centre).Length for v in tank_inner_face.intersect(ray).Vertices()]
        dists = [dist for dist in dists if dist > 1e-6]
        if not dists:
            return []
        dist = min(dists)
        return [(angle_deg, major_radius + dist * math.cos(rad), dist * math.sin(rad))]

    samples = []
    if not full_turn:
        samples.extend(_ray_hits(theta_a))
        samples.extend(_ray_hits(theta_b))
    for edge in wire.Edges():
        n_sub = max(6, math.ceil(edge.Length() / 12.0)) if edge.geomType() == "LINE" else max(8, math.ceil(edge.Length() / 6.0))
        for i in range(n_sub + 1):
            pt = edge.positionAt(i / n_sub)
            ang = _unwrap(math.degrees(math.atan2(pt.z, pt.x - major_radius)))
            if theta_a - 1e-3 <= ang <= theta_b + 1e-3:
                samples.append((ang, pt.x, pt.z))

    if not samples:
        return None
    samples.sort(key=lambda item: item[0])
    chain = [samples[0]]
    for ang, r_val, z_val in samples[1:]:
        if math.hypot(r_val - chain[-1][1], z_val - chain[-1][2]) > 1e-4:
            chain.append((ang, r_val, z_val))
    if len(chain) < 3:
        return None

    # Every profile point is placed on the ray from the centre through its wall sample, so
    # both the inner edge and the outer edge stay in angle order and the profile can not
    # fold over itself at convex tank corners (offsetting along the wall normals does).
    # The outer edge sits a little outside the wall so the later intersection with the
    # blanket puts the shield exactly on the (possibly filleted) wall.
    outer_margin = 10.0
    half_span = max(0.5 * span, 1e-6)
    outer_pts = []
    inner_pts = []
    for idx in range(len(chain)):
        p_prev = chain[max(0, idx - 1)]
        p_cur = chain[idx]
        p_next = chain[min(len(chain) - 1, idx + 1)]
        tr = p_next[1] - p_prev[1]
        tz = p_next[2] - p_prev[2]
        norm = math.hypot(tr, tz)
        dr, dz = p_cur[1] - major_radius, p_cur[2]
        dist = math.hypot(dr, dz)
        if norm < 1e-9 or dist < 1e-9:
            continue
        ur, uz = dr / dist, dz / dist
        # dividing by the angle between the ray and the wall normal keeps the thickness
        # measured normal to the wall at t_local
        cos_inc = abs(-tz * ur + tr * uz) / norm
        u = min(1.0, abs(p_cur[0] - theta_mid) / half_span)
        t_local = max(min_t, shield_t * math.exp(-taper * u * u) * max(0.0, 1.0 - u * u))
        depth = min(t_local / max(cos_inc, 0.25), 0.9 * dist)
        outer_pts.append((p_cur[1] + outer_margin * ur, p_cur[2] + outer_margin * uz))
        inner_pts.append((p_cur[1] - depth * ur, p_cur[2] - depth * uz))

    if len(outer_pts) < 3:
        return None

    def _closed_face(pts):
        return profile_face([(r_val, z_val, "straight") for r_val, z_val in [*pts, pts[0]]])

    if full_turn and min_t > 0.0:
        # a closed ring, otherwise the open profile leaves a gap where its two ends meet
        return _closed_face(outer_pts).cut(_closed_face(inner_pts))
    return _closed_face(outer_pts + list(reversed(inner_pts)))


def _build_inboard_neutron_shield(
    bulk_faces, tank_inner_face, outer_conformal_face, shield_t, inboard_ref, join_type, params, major_radius
):
    """Carves a neutron shield inside the tank (tapered ARC inboard by default, or uniform / poloidal)."""
    bulk_comp = cq.Compound.makeCompound(bulk_faces)
    tb = tank_inner_face.BoundingBox()
    cb = outer_conformal_face.BoundingBox()

    explicit_gap = params.get("neutron_shield_flibe_gap")
    if explicit_gap is not None:
        flibe_gap = explicit_gap
    elif inboard_ref is not None:
        inboard_clear = max(0.0, params["inboard_thickness"] - shield_t)
        min_gap = min(2.0, 0.25 * params["inboard_thickness"])
        flibe_gap = max(min_gap, min(15.0, 0.5 * inboard_clear))
    else:
        flibe_gap = 2.0

    ov_cleared = (
        outer_conformal_face
        if flibe_gap == 0.0
        else _offset_closed_face(outer_conformal_face, flibe_gap, join_type)
    )

    p_start = params.get("neutron_shield_poloidal_start")
    p_end = params.get("neutron_shield_poloidal_end")
    is_uniform = params.get("neutron_shield_uniform", False)

    if p_start is not None:
        wedge = _poloidal_wedge_face(major_radius, p_start, p_end, tb)
        if is_uniform:
            band = _wall_band(tank_inner_face, shield_t, join_type)
            shield_region = bulk_comp.intersect(band).intersect(wedge).cut(ov_cleared)
        else:
            shield_raw = _tapered_poloidal_shield_face(
                tank_inner_face,
                major_radius,
                p_start,
                p_end,
                shield_t,
                params["neutron_shield_taper"],
                min_t=params["neutron_shield_min_thickness"],
            )
            shield_region = (
                bulk_comp.intersect(shield_raw).intersect(wedge).cut(ov_cleared)
                if shield_raw is not None
                else cq.Compound.makeCompound([])
            )
        shield_faces = [f for f in shield_region.Faces() if f.Area() > 1e-4]
        if shield_faces:
            bulk_faces = [
                f for f in bulk_comp.cut(cq.Compound.makeCompound(shield_faces)).Faces() if f.Area() > 1e-4
            ]
        else:
            warnings.warn(
                "tank_params['neutron_shield_thickness'] produced no shield geometry "
                "(check neutron_shield_flibe_gap vs. available tank space).",
                UserWarning,
                stacklevel=3,
            )
        return shield_faces, bulk_faces

    if inboard_ref is None:
        clearance = 1.0 if explicit_gap is None else explicit_gap
        r_limit = min(tb.xmin + shield_t, cb.xmin - clearance)
        if r_limit <= tb.xmin + 1e-3:
            warnings.warn(
                "tank_params['neutron_shield_thickness'] produced no shield geometry "
                "(check neutron_shield_flibe_gap vs. available inboard tank space).",
                UserWarning,
                stacklevel=3,
            )
            return [], bulk_faces
        shield_box = profile_face([
            (tb.xmin - 5.0, tb.zmin - 5.0, "straight"),
            (r_limit, tb.zmin - 5.0, "straight"),
            (r_limit, tb.zmax + 5.0, "straight"),
            (tb.xmin - 5.0, tb.zmax + 5.0, "straight"),
            (tb.xmin - 5.0, tb.zmin - 5.0, "straight"),
        ])
        shield_faces = [f for f in bulk_comp.intersect(shield_box).Faces() if f.Area() > 1e-4]
        if shield_faces:
            bulk_faces = [f for f in bulk_comp.cut(cq.Compound.makeCompound(shield_faces)).Faces() if f.Area() > 1e-4]
        return shield_faces, bulk_faces

    inboard_chain = inboard_ref["inboard_chain"]
    # Refine the flat inboard segment and clip to vertical_fraction around plasma midplane z = 0
    dense_chain = [inboard_chain[0]]
    for pt in inboard_chain[1:]:
        if math.hypot(pt[0] - dense_chain[-1][0], pt[1] - dense_chain[-1][1]) > 1e-6:
            dense_chain.append(pt)

    mid_idx = len(dense_chain) // 2
    if mid_idx > 0 and abs(dense_chain[mid_idx][0] - dense_chain[mid_idx - 1][0]) < 1e-6:
        p_lo, p_hi = dense_chain[mid_idx - 1], dense_chain[mid_idx]
        if abs(p_hi[1] - p_lo[1]) > 1e-6:
            mids = [(p_lo[0], p_lo[1] + frac * (p_hi[1] - p_lo[1])) for frac in (0.25, 0.5, 0.75)]
            dense_chain = [*dense_chain[:mid_idx], *mids, *dense_chain[mid_idx:]]

    z_bot_full, z_top_full = dense_chain[0][1], dense_chain[-1][1]
    # the plasma is centred on z = 0, so the shield peaks there even when the tank
    # extends further above the plasma than below it (top_thickness != bottom_thickness)
    z_mid = 0.0
    v_frac = params["neutron_shield_vertical_fraction"]
    if v_frac < 1.0 - 1e-9:
        z_lo = z_mid - v_frac * (z_mid - z_bot_full)
        z_hi = z_mid + v_frac * (z_top_full - z_mid)
        dense_chain = _clip_inboard_chain(dense_chain, z_lo, z_hi)

    if len(dense_chain) < 3:
        return [], bulk_faces

    z_bot, z_top = dense_chain[0][1], dense_chain[-1][1]
    taper = params["neutron_shield_taper"]
    ray_length = tb.xmax - tb.xmin

    def _wall_inset(point, nr, nz):
        """Distance along the inward normal from a perimeter point to the tank wall.
        It is zero on straight walls and positive at vertices rounded by corner_radius,
        where the fillet arc sits inside the unrounded perimeter point."""
        if params["corner_radius"] <= 0:
            return 0.0
        start = cq.Vector(point[0], 0, point[1])
        ray = cq.Edge.makeLine(start, start + cq.Vector(nr, 0, nz) * ray_length)
        vertices = tank_inner_face.intersect(ray).Vertices()
        if not vertices:
            return 0.0
        return min((vertex.Center() - start).Length for vertex in vertices)

    if is_uniform:
        band = _wall_band(tank_inner_face, shield_t, join_type)
        # Keep only the part of the wall band along the inboard chain: the clip runs
        # from each chain end along its inward normal and follows the chain at a depth
        # just past the band, so it neither stops short of the D-shoulders nor reaches
        # the outboard wall.
        cut_depth = 1.5 * shield_t + 10.0
        offset_pts = []
        for idx in range(len(dense_chain)):
            p_prev = dense_chain[max(0, idx - 1)]
            p_cur = dense_chain[idx]
            p_next = dense_chain[min(len(dense_chain) - 1, idx + 1)]
            tr = p_next[0] - p_prev[0]
            tz = p_next[1] - p_prev[1]
            norm = math.hypot(tr, tz)
            if norm < 1e-9:
                continue
            # Moving from bottom peak to top peak, (tz, -tr) points inward into the tank.
            nr, nz = tz / norm, -tr / norm
            offset_pts.append((p_cur[0] + cut_depth * nr, p_cur[1] + cut_depth * nz))

        x_left = tb.xmin - 10.0
        p0, p_e = dense_chain[0], dense_chain[-1]
        clip_pts = [(x_left, p0[1]), p0, *offset_pts, p_e, (x_left, p_e[1])]
        inboard_clip = profile_face([(r, z, "straight") for r, z in [*clip_pts, clip_pts[0]]])
        shield_region = bulk_comp.intersect(band).intersect(inboard_clip).cut(ov_cleared)
    else:
        min_t = params["neutron_shield_min_thickness"]
        if min_t > 0.0:
            fine_chain = [dense_chain[0]]
            for pt in dense_chain[1:]:
                seg_len = math.hypot(pt[0] - fine_chain[-1][0], pt[1] - fine_chain[-1][1])
                n_steps = max(1, math.ceil(seg_len / 12.0))
                p0 = fine_chain[-1]
                for step in range(1, n_steps + 1):
                    frac = step / n_steps
                    fine_chain.append((p0[0] + frac * (pt[0] - p0[0]), p0[1] + frac * (pt[1] - p0[1])))
            dense_chain = fine_chain

        start_idx = 0 if min_t > 0.0 else 1
        end_idx = len(dense_chain) if min_t > 0.0 else len(dense_chain) - 1
        right_pts = []
        for idx in range(start_idx, end_idx):
            p_prev = dense_chain[max(0, idx - 1)]
            p_cur = dense_chain[idx]
            p_next = dense_chain[min(len(dense_chain) - 1, idx + 1)]
            tr = p_next[0] - p_prev[0]
            tz = p_next[1] - p_prev[1]
            norm = math.hypot(tr, tz)
            if norm < 1e-9:
                continue
            # Moving from bottom peak to top peak, (tz, -tr) points inward into the tank.
            nr, nz = tz / norm, -tr / norm
            half_span = max(z_top - z_mid, 1e-6) if p_cur[1] >= z_mid else max(z_mid - z_bot, 1e-6)
            u = min(1.0, abs(p_cur[1] - z_mid) / half_span)
            t_local = max(min_t, shield_t * math.exp(-taper * u * u) * max(0.0, 1.0 - u * u))
            # measure the thickness from the (possibly filleted) wall, otherwise a fillet
            # deeper than the thin tapered shield cuts it into separate sliver solids
            offset = _wall_inset(p_cur, nr, nz) + t_local
            right_pts.append((p_cur[0] + offset * nr, p_cur[1] + offset * nz))

        if min_t > 0.0:
            # the finely spaced offset points fold over each other at convex corners such
            # as the inboard chamfers, which would make the shield face self-intersecting
            poly = [*dense_chain, *reversed(_remove_offset_loops(right_pts))]
        else:
            poly = [dense_chain[0], *right_pts, dense_chain[-1], *reversed(dense_chain[:-1])]
        shield_raw = profile_face([(r, z, "straight") for r, z in [*poly, poly[0]]])
        shield_region = bulk_comp.intersect(shield_raw).cut(ov_cleared)

    shield_faces = [f for f in shield_region.Faces() if f.Area() > 1e-4]
    if shield_faces:
        bulk_faces = [
            f for f in bulk_comp.cut(cq.Compound.makeCompound(shield_faces)).Faces() if f.Area() > 1e-4
        ]
    else:
        warnings.warn(
            "tank_params['neutron_shield_thickness'] produced no shield geometry "
            "(check neutron_shield_flibe_gap vs. inboard_thickness).",
            UserWarning,
            stacklevel=3,
        )
    return shield_faces, bulk_faces


def arc_tokamak_from_plasma(
    radial_build: Sequence[tuple[LayerType, float] | tuple[LayerType, float, str]],
    elongation: float = 2.0,
    triangularity: float = 0.55,
    rotation_angle: float = 180.0,
    blanket_name: str = "blanket",
    tank_layers: Sequence[tuple[LayerType, float] | tuple[LayerType, float, str]] | None = (
        (LayerType.SOLID, 2.0, "tank_wall"),
    ),
    tank_params: dict | None = None,
    extra_cut_shapes: Sequence[cq.Workplane] | None = None,
    extra_intersect_shapes: Sequence[cq.Workplane] | None = None,
    colors: dict | None = None,
    rotation_start_angle: float = 0.0,
) -> Assembly:
    """Creates an ARC-type immersion-blanket tokamak from an inner radial build and plasma parameters.

    The vertical thickness of each plasma-surrounding layer is derived
    automatically from ``radial_build`` and ``elongation`` (matching
    :func:`tokamak_from_plasma`), while the outer bulk blanket tank and tank
    shells follow :func:`arc_tokamak`.

    Args:
        radial_build: sequence of ``(LayerType, thickness[, name])`` entries
            defining center column cylinders (extra inboard layers before the
            matching vessel shells) and conformal inner layers around the plasma.
        elongation: plasma vertical elongation. Defaults to ``2.0``.
        triangularity: plasma triangularity. Defaults to ``0.55``.
        rotation_angle: toroidal sector angle in degrees (``-360`` to ``360``).
            Defaults to ``180.0``.
        blanket_name: name assigned to the bulk liquid immersion blanket part.
            Defaults to ``"blanket"``.
        tank_layers: optional sequence of ``(LayerType.SOLID | LayerType.GAP,
            thickness[, name])`` tuples extruded outward around the stepped
            blanket tank perimeter. Defaults to ``((LayerType.SOLID, 2.0, "tank_wall"),)``.
        tank_params: optional dict controlling the stepped D-tank perimeter,
            corner fillets, and optional tapered inboard neutron shield (see
            :func:`arc_tokamak` for all keys).
        extra_cut_shapes: optional sequence of CadQuery workplanes included in
            the assembly and cut from intersecting core layers and vacuum.
        extra_intersect_shapes: optional sequence of CadQuery workplanes
            intersected with the core layers and cut from the layers.
        colors: optional dict mapping part or layer names to RGB(A) color tuples.
        rotation_start_angle: starting toroidal angle in degrees. Defaults to ``0.0``.

    Returns:
        A :class:`paramak.assemblies.assembly.Assembly` containing the plasma,
        vacuum, inner conformal layers, bulk liquid blanket, optional neutron
        shield, outer tank layers, and any centre-column or extra shapes.
    """
    validate_plasma_radial_build(radial_build, "radial_build")
    validate_build_lengths(radial_build, radial_build, "arc_tokamak_from_plasma()")
    vertical_build = vertical_build_from_radial_build(radial_build, elongation)

    return arc_tokamak(
        radial_build=radial_build,
        vertical_build=vertical_build,
        triangularity=triangularity,
        rotation_angle=rotation_angle,
        blanket_name=blanket_name,
        tank_layers=tank_layers,
        tank_params=tank_params,
        extra_cut_shapes=extra_cut_shapes,
        extra_intersect_shapes=extra_intersect_shapes,
        colors=colors,
        rotation_start_angle=rotation_start_angle,
    )


def arc_tokamak(
    radial_build: Sequence[tuple[LayerType, float] | tuple[LayerType, float, str]],
    vertical_build: Sequence[tuple[LayerType, float] | tuple[LayerType, float, str]],
    triangularity: float = 0.55,
    rotation_angle: float = 180.0,
    blanket_name: str = "blanket",
    tank_layers: Sequence[tuple[LayerType, float] | tuple[LayerType, float, str]] | None = (
        (LayerType.SOLID, 2.0, "tank_wall"),
    ),
    tank_params: dict | None = None,
    extra_cut_shapes: Sequence[cq.Workplane] | None = None,
    extra_intersect_shapes: Sequence[cq.Workplane] | None = None,
    colors: dict | None = None,
    rotation_start_angle: float = 0.0,
) -> Assembly:
    """Creates an ARC-type tokamak assembly with conformal inner vessel layers,
    a bulk liquid immersion blanket inside a stepped D-tank perimeter, and
    multi-layer outer tank shells.

    Args:
        radial_build: sequence of ``(LayerType, thickness[, name])`` tuples
            defining optional inboard cylinders, plasma gap, plasma radial
            diameter, and conformal inner layers (e.g. first wall, vacuum
            vessel, coolant channel).
        vertical_build: sequence of ``(LayerType, thickness[, name])`` tuples
            for the lower layers, plasma vertical height, and upper layers.
        triangularity: plasma triangularity. Defaults to ``0.55``.
        rotation_angle: toroidal sector angle in degrees (``-360`` to ``360``).
            Defaults to ``180.0``.
        blanket_name: name of the bulk liquid immersion blanket volume filling
            the region between the outer conformal layer and the stepped tank.
            Defaults to ``"blanket"``.
        tank_layers: sequence of ``(LayerType.SOLID | LayerType.GAP, thickness[,
            name])`` tuples defining outer structural/shielding shells around
            the tank perimeter, or ``None`` / ``[]`` for no outer shells.
            Defaults to ``((LayerType.SOLID, 2.0, "tank_wall"),)``.
        tank_params: optional dict configuring the tank geometry and optional
            inboard neutron shield. Supported keys:

            - ``inboard_thickness`` (float): tank inward extent from the
              inboard outer conformal layer (cm). The default is reduced so
              the tank and ``tank_layers`` stop at any centre column.
            - ``outboard_thickness`` (float): tank outward extent from the
              outboard outer conformal layer to the midplane bulge (cm).
            - ``top_thickness`` / ``bottom_thickness`` (float): vertical tank
              clearance above/below the outer conformal layer (cm).
            - ``inboard_flat_fraction`` (0.0–0.80): fraction of tank half-height
              that remains vertical on the inboard wall before the D-shoulders
              (default ``0.30``).
            - ``bulge_depth`` (float >= 0): radial recess from the midplane
              outboard bulge to the upper/lower PF coil shelves (cm).
            - ``bulge_height_fraction`` (0.05–0.80): half-height fraction of the
              flat outboard midplane bulge (default ``0.24``).
            - ``shelf_height_fraction`` (``bulge_height_fraction``–0.90):
              half-height fraction where the sloped bulge meets the recessed PF
              shelf wall (default ``0.38``).
            - ``top_slope_fraction`` (0.0–1.0): downward slope drop at the outer
              upper/lower shelf corners relative to the D-shoulder vertical span
              (default ``0.02``).
            - ``inboard_corner_chamfer`` (float >= 0 or ``(distance, angle_deg)``):
              optional diagonal chamfer (cm, default ``0.0``) clipping the upper
              and lower inboard tank corners with single straight diagonals
              instead of the multi-segment curved D-shoulders. A scalar defaults
              ``angle_deg`` to ``45.0`` degrees; a tuple ``(distance, angle_deg)``
              with ``0 < angle_deg < 90`` sets the slope angle measured from the
              horizontal top/bottom roof (vertical drop
              ``distance * tan(angle_deg)``).
            - ``outboard_corner_chamfer`` (float >= 0 or ``(distance, angle_deg)``):
              optional diagonal chamfer (cm, default ``0.0``) clipping the two
              protruding outboard corners of the midplane bulge (at
              ``bulge_height_fraction``) while preserving upper/lower PF coil
              shelves (or clipping the upper/lower outboard tank corners when
              ``bulge_depth == 0``). Passing a scalar defaults ``angle_deg`` to
              ``45.0`` degrees; passing ``(distance, angle_deg)`` with
              ``0 < angle_deg < 90`` sets the slope angle measured from the
              horizontal bulge top (vertical drop ``distance * tan(angle_deg)``).
            - ``corner_radius`` (float >= 0): fillet radius on tank corners (cm).
            - ``neutron_shield_thickness`` (float >= 0): midplane radial
              thickness (cm) of the tapered inboard neutron shield (default ``0.0``).
            - ``neutron_shield_min_thickness`` (float >= 0): optional minimum
              thickness floor (cm, default ``0.0``) for tapered neutron shields
              (``0 <= val <= neutron_shield_thickness``). Once the tapered
              profile drops to this thickness it stays flat to the shield ends.
            - ``neutron_shield_name`` (str): part name for the neutron shield
              (default ``"neutron_shield"``).
            - ``neutron_shield_flibe_gap`` (float >= 0 or ``None``): explicit
              FLiBe clearance (cm) preserved between ``outer_vessel`` and the
              neutron shield. Defaults to ``None`` (adaptive ``2–15`` cm gap).
            - ``neutron_shield_taper`` (float >= 0): exponential axial falloff
              exponent controlling how fast the neutron shield thins away from
              the midplane (default ``3.0``).
            - ``neutron_shield_vertical_fraction`` (0.0 < val <= 1.0): fraction
              of the upper/lower inboard tank half-height spanned by the neutron
              shield (default ``1.0``).
            - ``neutron_shield_uniform`` (bool or ``None``): when ``True``,
              builds a constant-thickness shield lining the tank wall rather than
              tapering to zero at the ends. Defaults to ``True`` when
              ``neutron_shield_poloidal_start`` / ``neutron_shield_poloidal_end``
              are set without ``neutron_shield_taper`` or
              ``neutron_shield_min_thickness``, and ``False`` otherwise.
            - ``neutron_shield_poloidal_start``, ``neutron_shield_poloidal_end``
              (float or ``None``): optional poloidal start and end angles in
              degrees (measured anti-clockwise from outboard midplane around
              ``(major_radius, 0)``, with ``0 < end - start <= 360``) restricting
              the neutron shield to that poloidal arc around the tank.
            - ``tank_points`` (sequence of ``(R, Z)``): optional custom closed
              polygon overriding the parameterized stepped D-tank perimeter.
              The neutron shield is then a full height slab, and the stepped
              D-tank keys above plus ``neutron_shield_taper`` and
              ``neutron_shield_vertical_fraction`` can not be combined with it.
        extra_cut_shapes: optional sequence of CadQuery workplanes included in
            the assembly and cut from overlapping core layers and vacuum.
        extra_intersect_shapes: optional sequence of CadQuery workplanes
            intersected with and cut from the core layers.
        colors: optional dict mapping part or layer names to RGB(A) color tuples.
        rotation_start_angle: starting toroidal angle in degrees. Defaults to ``0.0``.

    Returns:
        A :class:`paramak.assemblies.assembly.Assembly` for the reactor.
    """
    if extra_cut_shapes is None:
        extra_cut_shapes = []
    if extra_intersect_shapes is None:
        extra_intersect_shapes = []
    if colors is None:
        colors = {}

    if not isinstance(blanket_name, str) or not blanket_name.strip():
        raise ValueError(f"blanket_name must be a non-empty string, not {blanket_name!r}.")

    validate_plasma_radial_build(radial_build, "radial_build")
    validate_plasma_radial_build(vertical_build, "vertical_build")
    validate_build_lengths(radial_build, vertical_build, "arc_tokamak()")
    validate_vertical_build_names(vertical_build, "arc_tokamak()")
    validate_rotation_start_angle(rotation_start_angle)
    validate_rotation_angle(rotation_angle)

    normalized_tank_layers = _validate_tank_layers(tank_layers)
    major_radius, minor_radius, elongation = get_plasma_geometry(radial_build, vertical_build)

    column_profiles = center_column_profiles(radial_build, vertical_build)
    inner_pairs = get_layer_pairs(radial_build, vertical_build, len(column_profiles))
    inner_profiles = blanket_layer_profiles(
        radial_build=radial_build,
        vertical_build=vertical_build,
        minor_radius=minor_radius,
        major_radius=major_radius,
        triangularity=triangularity,
        elongation=elongation,
        layer_count=len(column_profiles),
    )

    if not inner_profiles:
        raise ValueError("radial_build must contain at least one LayerType.SOLID layer after the plasma.")

    outer_ring_faces = inner_profiles[-1][1]
    outer_ring = (
        outer_ring_faces[0]
        if len(outer_ring_faces) == 1
        else outer_ring_faces[0].fuse(*outer_ring_faces[1:]).clean()
    )
    outer_conformal_face = cq.Face.makeFromWires(outer_ring.outerWire())
    if outer_conformal_face.normalAt().y < 0:
        outer_conformal_face = cq.Face(outer_conformal_face.wrapped.Reversed())
    conformal_bbox = outer_conformal_face.BoundingBox()

    inboard_space = None
    if column_profiles:
        column_r_max = max(face.BoundingBox().xmax for _, faces in column_profiles for face in faces)
        tank_layers_thickness = sum(thickness for _, thickness, _ in normalized_tank_layers)
        inboard_space = conformal_bbox.xmin - column_r_max - tank_layers_thickness

    params = _resolve_tank_params(
        tank_params,
        minor_radius,
        conformal_bbox.xmin,
        conformal_bbox.xmax,
        conformal_bbox.zmin,
        conformal_bbox.zmax,
        inboard_space=inboard_space,
    )
    tank_pts, inboard_ref = _build_arc_tank_points(
        params,
        minor_radius,
        conformal_bbox.xmin,
        conformal_bbox.xmax,
        conformal_bbox.zmin,
        conformal_bbox.zmax,
        outer_conformal_face,
    )
    tank_inner_face = _rounded_closed_face(tank_pts, params["corner_radius"])

    uncovered = outer_conformal_face.cut(tank_inner_face).Faces()
    if sum(f.Area() for f in uncovered) > 1e-4:
        raise ValueError(
            "The ARC tank outer boundary does not enclose all inner conformal layers; "
            "increase tank thicknesses or adjust tank_params['tank_points']."
        )

    bulk_faces = [f for f in tank_inner_face.cut(outer_conformal_face).Faces() if f.Area() > 1e-4]
    if not bulk_faces:
        raise ValueError("The bulk ARC blanket region has zero cross-sectional area.")

    tank_layer_profiles = []
    join_type = GeomAbs_Intersection if params["corner_radius"] == 0.0 else GeomAbs_Arc

    shield_t = params["neutron_shield_thickness"]
    shield_faces = []
    if shield_t > 0:
        shield_faces, bulk_faces = _build_inboard_neutron_shield(
            bulk_faces=bulk_faces,
            tank_inner_face=tank_inner_face,
            outer_conformal_face=outer_conformal_face,
            shield_t=shield_t,
            inboard_ref=inboard_ref,
            join_type=join_type,
            params=params,
            major_radius=major_radius,
        )

    if shield_faces:
        tank_layer_profiles.append((params["neutron_shield_name"], shield_faces, params["neutron_shield_name"]))
    tank_layer_profiles.append((blanket_name, bulk_faces, blanket_name))

    cumulative_outer = 0.0
    prev_outer_face = tank_inner_face
    outer_layer_index = 0
    for layer_type, thickness, custom_name in normalized_tank_layers:
        next_dist = cumulative_outer + thickness
        next_face = _offset_closed_face(tank_inner_face, next_dist, join_type)
        if layer_type == LayerType.SOLID:
            outer_layer_index += 1
            layer_name = custom_name or f"tank_layer_{outer_layer_index}"
            shell_faces = [f for f in next_face.cut(prev_outer_face).Faces() if f.Area() > 1e-4]
            if not shell_faces:
                raise ValueError(f"Outer tank layer {layer_name!r} has zero cross-sectional area.")
            tank_layer_profiles.append((layer_name, shell_faces, layer_name))
        cumulative_outer = next_dist
        prev_outer_face = next_face

    if prev_outer_face.BoundingBox().xmin <= 0.0:
        raise ValueError(
            "The ARC tank or outer tank layers reach R <= 0; "
            "reduce inboard_thickness or outer tank_layers thicknesses, or adjust tank_params['tank_points']."
        )

    # Extend central column cylinders to span the full outer tank height and guard against overlaps
    if column_profiles:
        tank_outer_bbox = prev_outer_face.BoundingBox()
        extended_columns = []
        for col_name, col_faces in column_profiles:
            new_faces = []
            for face in col_faces:
                cb = face.BoundingBox()
                # only ever extended, a vertical_build taller than the tank keeps its column height
                new_faces.append(
                    rectangle_face(
                        cb.xmin,
                        cb.xmax,
                        min(cb.zmin, tank_outer_bbox.zmin),
                        max(cb.zmax, tank_outer_bbox.zmax),
                    )
                )
            extended_columns.append((col_name, new_faces))
        column_profiles = extended_columns

        col_comp = cq.Compound.makeCompound([f for _, faces in column_profiles for f in faces])
        outer_shell_faces = [f for _, faces, _ in tank_layer_profiles for f in faces]
        if sum(f.Area() for f in cq.Compound.makeCompound(outer_shell_faces).intersect(col_comp).Faces()) > 1e-4:
            raise ValueError(
                "The ARC tank or outer tank layers overlap the centre column cylinders; "
                "reduce inboard_thickness or outer tank_layers thicknesses, or increase the inboard gap."
            )

    plasma_profile = profile_face(
        plasma_simplified_points(
            major_radius=major_radius, minor_radius=minor_radius, elongation=elongation, triangularity=triangularity
        )
    )
    first_wall = next(pair for pair in inner_pairs if pair["type"] == LayerType.SOLID)
    vacuum_2d = vacuum_profile(
        [plasma_profile], layer_profile(first_wall, minor_radius, major_radius, triangularity, elongation)
    )

    all_blanket_profiles = [*inner_profiles, *tank_layer_profiles]
    profiles = (
        [faces for _, faces in column_profiles]
        + [faces for _, faces, _ in all_blanket_profiles]
        + [[plasma_profile], vacuum_2d]
    )
    solids = revolve_cross_section(dict(enumerate(profiles)), rotation_angle)

    inner_radial_build = [named_part(solids[index], name) for index, (name, _) in enumerate(column_profiles)]
    blanket_layers = [
        named_part(solids[len(column_profiles) + index], name, layer_name)
        for index, (name, _, layer_name) in enumerate(all_blanket_profiles)
    ]
    plasma = named_part(solids[len(profiles) - 2], "plasma")
    vacuum = named_part(solids[len(profiles) - 1], VACUUM_NAME)

    rotation = cq.Location(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), rotation_start_angle)
    plasma = moved_part(plasma, rotation)
    vacuum = moved_part(vacuum, rotation)
    inner_radial_build = [moved_part(entry, rotation) for entry in inner_radial_build]
    blanket_layers = [moved_part(entry, rotation) for entry in blanket_layers]

    cut_names, intersect_names, layer_names = get_assembly_names(
        extra_cut_shapes, extra_intersect_shapes, inner_radial_build, blanket_layers
    )
    validate_unique_assembly_names([*cut_names, *intersect_names, *layer_names, "plasma", VACUUM_NAME], "arc_tokamak()")

    my_assembly = Assembly()

    for entry, name in zip(extra_cut_shapes, cut_names):
        if not isinstance(entry, cq.Workplane):
            raise TypeError(f"extra_cut_shapes should only contain cadquery Workplanes, not {type(entry)}")
        my_assembly.add(entry, name=name, color=cq.Color(*resolve_assembly_color(name, None, colors)))

    if len(extra_intersect_shapes) > 0:
        all_parts = inner_radial_build + blanket_layers
        reactor_compound = all_parts[0]
        for entry in all_parts[1:]:
            reactor_compound = reactor_compound.union(entry)
        for index, (entry, name) in enumerate(zip(extra_intersect_shapes, intersect_names)):
            reactor_entry_intersection = cut_with_shapes(
                entry.intersect(reactor_compound), [*extra_cut_shapes, *extra_intersect_shapes[:index]]
            )
            my_assembly.add(
                reactor_entry_intersection, name=name, color=cq.Color(*resolve_assembly_color(name, None, colors))
            )

    layer_name_to_pair_index = {
        pair["name"]: index for index, pair in enumerate(inner_pairs) if pair["type"] == LayerType.SOLID
    }
    tank_pair_offset = len(inner_pairs)
    for t_idx, (t_name, _, _) in enumerate(tank_layer_profiles):
        layer_name_to_pair_index[t_name] = tank_pair_offset + t_idx

    column_name_set = {name for name, _ in column_profiles}
    center_column_names = set()
    protected_names = set(cut_names) | set(intersect_names) | {"plasma", VACUUM_NAME}
    part_pair_indices = {}
    part_2d = {}
    track_2d = not extra_cut_shapes and not extra_intersect_shapes

    cutters = extra_cut_shapes + extra_intersect_shapes
    radial_layer_names = []
    for index, (entry, name) in enumerate(zip(inner_radial_build + blanket_layers, layer_names)):
        radial_layer_name = getattr(entry, "layer_name", name)
        if radial_layer_name not in radial_layer_names:
            radial_layer_names.append(radial_layer_name)
        color = resolve_assembly_color(
            name, radial_layer_names.index(radial_layer_name), colors, layer_name=radial_layer_name
        )
        entry_box = cq.Compound.makeCompound(entry.vals()).BoundingBox()
        for cutter in cutters:
            cutter_box = cq.Compound.makeCompound(cutter.vals()).BoundingBox()
            if bounding_boxes_overlap(entry_box, cutter_box):
                entry = entry.cut(cutter)
        existing_names = set(my_assembly.objects)
        my_assembly._add_split_solids(entry, name=name, color=cq.Color(*color), number_by_position=True)
        added_names = set(my_assembly.objects) - existing_names
        if name in column_name_set:
            center_column_names.update(added_names)
            protected_names.update(added_names)
        else:
            pair_index = layer_name_to_pair_index[radial_layer_name]
            for added_name in added_names:
                part_pair_indices[added_name] = pair_index
            if track_2d and len(added_names) == 1:
                blanket_index = index - len(inner_radial_build)
                part_2d[next(iter(added_names))] = list(all_blanket_profiles[blanket_index][1])

    my_assembly.add(plasma, name="plasma", color=cq.Color(*resolve_assembly_color("plasma", None, colors)))
    vacuum = named_part(cut_vacuum(vacuum.vals(), extra_cut_shapes, plasma), VACUUM_NAME)
    my_assembly.add(vacuum, name=VACUUM_NAME, color=cq.Color(*resolve_assembly_color(VACUUM_NAME, None, colors)))

    my_assembly.elongation = elongation
    my_assembly.triangularity = triangularity
    my_assembly.major_radius = major_radius
    my_assembly.minor_radius = minor_radius
    my_assembly._tokamak_build = {
        "reactor_type": "arc_tokamak",
        "radial_build": list(radial_build),
        "vertical_build": list(vertical_build),
        "triangularity": triangularity,
        "elongation": elongation,
        "major_radius": major_radius,
        "minor_radius": minor_radius,
        "rotation_angle": rotation_angle,
        "rotation_start_angle": rotation_start_angle,
        "layer_count": len(column_profiles),
        "center_column_names": center_column_names,
        "protected_names": protected_names,
        "divertor_names": set(),
        "part_pair_indices": part_pair_indices,
        "part_2d": part_2d,
        "vacuum_2d": list(vacuum_2d),
        "plasma_2d": plasma_profile,
        "extra_cut_shapes": list(extra_cut_shapes),
    }

    return my_assembly
