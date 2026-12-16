"""Parametric divertor generation for tokamak assemblies."""

from __future__ import annotations

import math
import warnings
from typing import Sequence

import cadquery as cq
import numpy as np

from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffset
from OCP.GeomAbs import GeomAbs_Arc

from ..utils import (
    LayerType,
    resolve_assembly_color,
    smooth_profile,
    validate_non_negative,
    validate_number,
    validate_positive,
)
from ..workplanes.blanket_from_plasma import blanket_from_plasma_points, offset_curve_coordinates
from .cross_section import profile_face, revolve_cross_section
from .poloidal import bounding_boxes_overlap
from .toroidal import sector_region
from .vacuum import VACUUM_NAME, cut_vacuum

ISLAND_PARAM_KEYS = {
    "dome_height",
    "dome_width",
    "throat_depth",
    "throat_width",
    "inner_throat_width",
    "outer_throat_width",
    "inner_target_height",
    "outer_target_height",
    "corner_radius",
}

V_SHAPED_PARAM_KEYS = {
    "slot_depth",
    "tilt_angle",
    "apex_position",
    "apex_width",
    "inner_shoulder_width",
    "outer_shoulder_width",
    "inner_lip_height",
    "outer_lip_height",
    "corner_radius",
}

SHAPE_PARAM_KEYS = {
    "island": ISLAND_PARAM_KEYS,
    "v-shaped": V_SHAPED_PARAM_KEYS,
}


def _poloidal_profile(outer, upper, inner, lower):
    """Smooth poloidal profile matching tokamak.poloidal_profile."""
    return smooth_profile([0, 90, 180, 270, 360], [outer, upper, inner, lower, outer], period=360)


def _pair_surface_functions(pair):
    """Returns (inner_offset_fn, outer_offset_fn) for a layer pair."""
    inner_fn = _poloidal_profile(*pair["offsets"])
    thickness_fn = _poloidal_profile(*pair["thicknesses"])

    def outer_fn(theta):
        return inner_fn(theta) + thickness_fn(theta)

    return inner_fn, outer_fn


def _validate_divertor_inputs(
    assembly,
    poloidal_start,
    poloidal_extent,
    layer_thickness,
    layer_names,
    rotate_clockwise,
    adjust_layer,
    adjust_layer_with,
    toroidal_start,
    toroidal_extent,
    toroidal_full_extent,
    colors,
    shape,
    shape_params,
):
    """Validates all inputs to Assembly.add_divertor() and returns normalized values."""
    build = getattr(assembly, "_tokamak_build", None)
    if build is None or build.get("reactor_type") != "tokamak":
        raise NotImplementedError(
            "add_divertor() is only supported on assemblies created by "
            "paramak.tokamak() or paramak.tokamak_from_plasma()."
        )

    validate_number(poloidal_start, "poloidal_start")
    validate_positive(poloidal_extent, "poloidal_extent")
    if poloidal_extent > 360:
        raise ValueError(f"poloidal_extent must be at most 360 degrees, got {poloidal_extent}.")

    if not isinstance(rotate_clockwise, bool):
        raise TypeError(f"rotate_clockwise must be a bool, not {type(rotate_clockwise).__name__}.")
    if not isinstance(adjust_layer, bool):
        raise TypeError(f"adjust_layer must be a bool, not {type(adjust_layer).__name__}.")
    if not isinstance(toroidal_full_extent, bool):
        raise TypeError(f"toroidal_full_extent must be a bool, not {type(toroidal_full_extent).__name__}.")
    if adjust_layer_with not in ("outer", "inner"):
        raise ValueError(f"adjust_layer_with must be 'outer' or 'inner', not {adjust_layer_with!r}.")

    if not isinstance(layer_thickness, (list, tuple)) or len(layer_thickness) == 0:
        raise TypeError("layer_thickness must be a non-empty list or tuple of positive numbers.")
    thicknesses = []
    for index, value in enumerate(layer_thickness):
        validate_positive(value, f"layer_thickness[{index}]")
        thicknesses.append(float(value))

    if layer_names is None:
        names = [f"divertor_layer_{index}" for index in range(1, len(thicknesses) + 1)]
    else:
        if not isinstance(layer_names, (list, tuple)) or len(layer_names) != len(thicknesses):
            raise ValueError(
                f"layer_names must have the same length as layer_thickness ({len(thicknesses)}), "
                f"got {len(layer_names) if isinstance(layer_names, (list, tuple)) else type(layer_names).__name__}."
            )
        names = []
        for index, name in enumerate(layer_names):
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"layer_names[{index}] must be a non-empty string, not {name!r}.")
            names.append(name)

    rotation_angle = float(build["rotation_angle"])
    if toroidal_full_extent:
        if toroidal_start is not None or toroidal_extent is not None:
            warnings.warn(
                "toroidal_start and toroidal_extent are ignored when toroidal_full_extent=True.",
                UserWarning,
                stacklevel=3,
            )
        t_start = 0.0
        t_extent = rotation_angle
    else:
        if toroidal_start is None or toroidal_extent is None:
            raise ValueError(
                "toroidal_start and toroidal_extent must both be provided when toroidal_full_extent=False."
            )
        validate_non_negative(toroidal_start, "toroidal_start")
        validate_positive(toroidal_extent, "toroidal_extent")
        if toroidal_start >= rotation_angle:
            raise ValueError(
                f"toroidal_start ({toroidal_start}) must be less than rotation_angle ({rotation_angle})."
            )
        if toroidal_start + toroidal_extent > rotation_angle + 1e-9:
            raise ValueError(
                f"toroidal_start + toroidal_extent ({toroidal_start + toroidal_extent}) exceeds "
                f"rotation_angle ({rotation_angle})."
            )
        t_start = float(toroidal_start)
        t_extent = min(float(toroidal_extent), rotation_angle - t_start)

    if colors is None:
        colors = {}
    elif not isinstance(colors, dict):
        raise TypeError(f"colors must be a dict or None, not {type(colors).__name__}.")

    if not isinstance(shape, str) or shape not in ("conformal", "island", "v-shaped"):
        raise ValueError(f"shape must be 'conformal', 'island', or 'v-shaped', not {shape!r}.")
    if shape_params is not None and not isinstance(shape_params, dict):
        raise TypeError(f"shape_params must be a dict or None, not {type(shape_params).__name__}.")
    if shape == "conformal" and shape_params:
        raise ValueError("shape_params is only supported when shape is 'island' or 'v-shaped'.")
    if shape in SHAPE_PARAM_KEYS and shape_params:
        valid_keys = SHAPE_PARAM_KEYS[shape]
        unknown = sorted(set(shape_params) - valid_keys)
        if unknown:
            raise ValueError(
                f"Unknown shape_params keys for shape={shape!r}: {', '.join(unknown)}. "
                f"Valid keys are: {', '.join(sorted(valid_keys))}."
            )

    if rotate_clockwise:
        theta_a = float(poloidal_start) - float(poloidal_extent)
        theta_b = float(poloidal_start)
    else:
        theta_a = float(poloidal_start)
        theta_b = float(poloidal_start) + float(poloidal_extent)

    return build, theta_a, theta_b, thicknesses, names, t_start, t_extent, colors, shape_params or {}


def _resolve_layer_offsets(pairs, theta_a, theta_b, thicknesses, adjust_layer, adjust_layer_with):
    """Computes (inner_offset_fn, outer_offset_fn) for each divertor layer,
    plus the cutter outer surface function and optional cut_end_pair_index."""
    first_solid_index = next((i for i, pair in enumerate(pairs) if pair["type"] == LayerType.SOLID), None)
    if first_solid_index is None:
        raise ValueError("The reactor radial_build has no LayerType.SOLID entries after the plasma.")

    pfs_offset_fn = _poloidal_profile(*pairs[first_solid_index]["offsets"])

    cumulative = [0.0]
    for thickness in thicknesses:
        cumulative.append(cumulative[-1] + thickness)

    if not adjust_layer:
        layer_fns = [
            (
                lambda theta, d=d_in: pfs_offset_fn(theta) + d,
                lambda theta, d=d_out: pfs_offset_fn(theta) + d,
            )
            for d_in, d_out in zip(cumulative[:-1], cumulative[1:])
        ]
        def cutter_outer_fn(theta, d=cumulative[-1]):
            return pfs_offset_fn(theta) + d

        return first_solid_index, pfs_offset_fn, layer_fns, cutter_outer_fn, None

    solid_pairs = [(i, pair) for i, pair in enumerate(pairs) if i >= first_solid_index and pair["type"] == LayerType.SOLID]
    outermost_idx, outermost_pair = solid_pairs[-1]
    outermost_in_fn, outermost_out_fn = _pair_surface_functions(outermost_pair)

    theta_mid = 0.5 * (theta_a + theta_b)
    pfs_mid = float(pfs_offset_fn(theta_mid))
    total_requested = cumulative[-1]
    total_blanket_mid = float(outermost_out_fn(theta_mid) - pfs_mid)

    target_outer_fn = None
    cut_end_pair_index = None

    if total_requested > total_blanket_mid + 1e-9:
        warnings.warn(
            f"Total divertor thickness ({total_requested:g}) exceeds the blanket thickness ({total_blanket_mid:g}); "
            f"adjusting the last divertor layer to the {adjust_layer_with} surface of the outermost blanket layer.",
            UserWarning,
            stacklevel=3,
        )
        if adjust_layer_with == "outer":
            target_outer_fn = outermost_out_fn
            cut_end_pair_index = outermost_idx + 1
        else:
            target_outer_fn = outermost_in_fn
            cut_end_pair_index = outermost_idx
    else:
        for idx in range(first_solid_index, outermost_idx + 1):
            pair = pairs[idx]
            in_fn, out_fn = _pair_surface_functions(pair)
            depth_out = float(out_fn(theta_mid) - pfs_mid)
            if total_requested > depth_out + 1e-9:
                continue

            if pair["type"] == LayerType.SOLID:
                if abs(total_requested - depth_out) <= 1e-9 or adjust_layer_with == "outer":
                    target_outer_fn = out_fn
                    cut_end_pair_index = idx + 1
                else:
                    target_outer_fn = in_fn
                    cut_end_pair_index = idx
            else:
                prev_idx, prev_pair = max((i, p) for i, p in solid_pairs if i < idx)
                next_idx, next_pair = min((i, p) for i, p in solid_pairs if i > idx)
                if adjust_layer_with == "outer":
                    next_in_fn, _ = _pair_surface_functions(next_pair)
                    target_outer_fn = next_in_fn
                    cut_end_pair_index = next_idx
                else:
                    _, prev_out_fn = _pair_surface_functions(prev_pair)
                    target_outer_fn = prev_out_fn
                    cut_end_pair_index = prev_idx + 1
            break

    prev_depth = cumulative[-2]
    check_thetas = np.linspace(theta_a, theta_b, 200)
    min_last_thickness = float(np.min(target_outer_fn(check_thetas) - (pfs_offset_fn(check_thetas) + prev_depth)))
    if min_last_thickness <= 1e-9:
        raise ValueError(
            "adjust_layer leaves zero or negative thickness for the last divertor layer. "
            "Use adjust_layer_with='outer' or reduce earlier divertor layer thicknesses."
        )

    layer_fns = [
        (
            lambda theta, d=d_in: pfs_offset_fn(theta) + d,
            lambda theta, d=d_out: pfs_offset_fn(theta) + d,
        )
        for d_in, d_out in zip(cumulative[:-2], cumulative[1:-1])
    ]
    layer_fns.append((lambda theta, d=prev_depth: pfs_offset_fn(theta) + d, target_outer_fn))
    return first_solid_index, pfs_offset_fn, layer_fns, target_outer_fn, cut_end_pair_index


def _profile_faces_for_span(
    theta_a,
    theta_b,
    inner_offset_fn,
    outer_offset_fn,
    major_radius,
    minor_radius,
    triangularity,
    elongation,
):
    """Builds 2D XZ profile face(s) between theta_a and theta_b."""
    span = theta_b - theta_a
    if span >= 360.0 - 1e-9:
        spans = [(theta_a, theta_a + 180.0), (theta_a + 180.0, theta_b)]
    else:
        spans = [(theta_a, theta_b)]

    faces = []
    for start, stop in spans:
        num_points = max(20, math.ceil(400 * (stop - start) / 360.0))

        def thickness_fn(theta):
            return outer_offset_fn(theta) - inner_offset_fn(theta)

        faces.append(
            profile_face(
                blanket_from_plasma_points(
                    minor_radius=minor_radius,
                    major_radius=major_radius,
                    triangularity=triangularity,
                    elongation=elongation,
                    thickness=thickness_fn,
                    offset_from_plasma=inner_offset_fn,
                    start_angle=start,
                    stop_angle=stop,
                    num_points=num_points,
                    allow_overlapping_shape=True,
                )
            )
        )

    if len(faces) == 1:
        return faces
    return faces[0].fuse(faces[1]).clean().Faces()


def _next_free_suffixed_name(base_name, taken):
    index = 1
    while f"{base_name}_{index}" in taken:
        index += 1
    return f"{base_name}_{index}"


def _resolve_divertor_names(layer_names, existing_names, existing_divertor_names):
    """Resolves unique assembly names for divertor layers, auto-suffixing collisions with a warning."""
    taken = set(existing_names)
    divertor_names = set(existing_divertor_names)
    existing_remaps = {}
    resolved = []
    counts = {}
    for name in layer_names:
        counts[name] = counts.get(name, 0) + 1

    for raw_name in layer_names:
        has_existing_group = any(
            existing == raw_name or existing.startswith(f"{raw_name}_") and existing[len(raw_name) + 1 :].isdigit()
            for existing in divertor_names
        )

        if raw_name not in taken and not has_existing_group and counts[raw_name] == 1:
            resolved.append((raw_name, raw_name))
            taken.add(raw_name)
            continue

        if raw_name in divertor_names and raw_name not in existing_remaps:
            renamed_existing = _next_free_suffixed_name(raw_name, taken)
            existing_remaps[raw_name] = renamed_existing
            taken.remove(raw_name)
            taken.add(renamed_existing)
            divertor_names.remove(raw_name)
            divertor_names.add(renamed_existing)

        suffixed = _next_free_suffixed_name(raw_name, taken)
        warnings.warn(
            f"Divertor layer name {raw_name!r} conflicts with an existing or repeated name; using {suffixed!r}.",
            UserWarning,
            stacklevel=3,
        )
        resolved.append((suffixed, raw_name))
        taken.add(suffixed)
        divertor_names.add(suffixed)

    return resolved, existing_remaps


def _part_world_shape(obj, loc):
    """Returns a Shape in world coordinates for an Assembly part."""
    shape = cq.Compound.makeCompound(obj.vals()) if isinstance(obj, cq.Workplane) else obj
    if loc is not None:
        shape = shape.moved(loc)
    return shape


def _resolve_island_params(shape_params, min_pfs, min_total_depth, thicknesses):
    """Validates and resolves defaults for shape='island' parameters."""
    coating_thickness = float(sum(thicknesses[:-1]))
    available_cassette = min_total_depth - coating_thickness
    if available_cassette <= 1e-3:
        raise ValueError(
            "Divertor coating layers already reach or exceed the total divertor depth, "
            "leaving no room for the island cassette body."
        )

    def _get(key, default):
        val = shape_params.get(key)
        return default if val is None else val

    dome_height = float(_get("dome_height", min(0.35 * min_pfs, 20.0)))
    dome_width = float(_get("dome_width", 0.32))
    throat_width = float(_get("throat_width", 0.20))
    inner_throat_width = float(_get("inner_throat_width", throat_width))
    outer_throat_width = float(_get("outer_throat_width", throat_width))
    throat_depth = float(_get("throat_depth", min(0.35 * available_cassette, 15.0)))
    inner_target_height = float(_get("inner_target_height", 0.0))
    outer_target_height = float(_get("outer_target_height", 0.0))
    corner_radius = float(_get("corner_radius", 3.0))

    for key, val in (
        ("dome_height", dome_height),
        ("throat_depth", throat_depth),
        ("inner_target_height", inner_target_height),
        ("outer_target_height", outer_target_height),
        ("corner_radius", corner_radius),
    ):
        validate_non_negative(val, f"shape_params[{key!r}]")

    for key, val in (
        ("dome_width", dome_width),
        ("throat_width", throat_width),
        ("inner_throat_width", inner_throat_width),
        ("outer_throat_width", outer_throat_width),
    ):
        validate_positive(val, f"shape_params[{key!r}]")

    total_span_frac = dome_width + inner_throat_width + outer_throat_width
    if total_span_frac >= 0.98:
        raise ValueError(
            f"shape_params['dome_width'] + inner_throat_width + outer_throat_width "
            f"({total_span_frac:g}) must be less than 0.98."
        )

    margin_s = 0.5 * (1.0 - total_span_frac)
    if (inner_target_height > 0 or outer_target_height > 0) and margin_s < 0.04:
        raise ValueError(
            "Not enough shoulder width (1 - dome_width - inner_throat_width - outer_throat_width) "
            "for raised target heights."
        )

    for key, val in (
        ("dome_height", dome_height),
        ("inner_target_height", inner_target_height),
        ("outer_target_height", outer_target_height),
    ):
        if val >= min_pfs - 1.0:
            raise ValueError(
                f"shape_params[{key!r}] ({val:g}) must stay clear of the plasma (gap is {min_pfs:g})."
            )

    if throat_depth + coating_thickness >= min_total_depth - 1e-3:
        raise ValueError(
            f"shape_params['throat_depth'] + coating thickness ({throat_depth + coating_thickness:g}) "
            f"must be less than total divertor depth ({min_total_depth:g})."
        )

    return {
        "dome_height": dome_height,
        "dome_width": dome_width,
        "throat_depth": throat_depth,
        "throat_width": throat_width,
        "inner_throat_width": inner_throat_width,
        "outer_throat_width": outer_throat_width,
        "inner_target_height": inner_target_height,
        "outer_target_height": outer_target_height,
        "corner_radius": corner_radius,
    }


def _rounded_open_wire(pts, corner_radius):
    """Creates an open Wire in the XZ plane with optional circular arc fillets."""
    if corner_radius <= 0:
        edges = [
            cq.Edge.makeLine(cq.Vector(a[0], 0, a[1]), cq.Vector(b[0], 0, b[1]))
            for a, b in zip(pts, pts[1:])
        ]
        return cq.Wire.assembleEdges(edges)

    edges = []
    cur = cq.Vector(pts[0][0], 0, pts[0][1])
    for i in range(1, len(pts) - 1):
        p0, p1, p2 = [cq.Vector(pts[j][0], 0, pts[j][1]) for j in (i - 1, i, i + 1)]
        v1, v2 = p0 - p1, p2 - p1
        if v1.Length < 1e-6 or v2.Length < 1e-6:
            continue
        u1, u2 = v1.normalized(), v2.normalized()
        cos_a = max(-0.9999, min(0.9999, u1.dot(u2)))
        half_ang = 0.5 * math.acos(cos_a)
        tan_half = math.tan(half_ang)
        if tan_half < 1e-6 or half_ang > math.pi / 2 - 1e-4:
            if (p1 - cur).Length > 1e-6:
                edges.append(cq.Edge.makeLine(cur, p1))
                cur = p1
            continue
        trim = min(corner_radius / tan_half, 0.42 * v1.Length, 0.42 * v2.Length)
        t1 = p1 + u1 * trim
        t2 = p1 + u2 * trim
        bis = (u1 + u2).normalized()
        eff_r = trim * tan_half
        mid = p1 + bis * (eff_r / math.sin(half_ang) - eff_r)
        if (t1 - cur).Length > 1e-6:
            edges.append(cq.Edge.makeLine(cur, t1))
        edges.append(cq.Edge.makeThreePointArc(t1, mid, t2))
        cur = t2

    end = cq.Vector(pts[-1][0], 0, pts[-1][1])
    if (end - cur).Length > 1e-6:
        edges.append(cq.Edge.makeLine(cur, end))
    return cq.Wire.assembleEdges(edges)


def _offset_open_wire(wire, dist, outward_dir):
    """Offsets an open XZ wire outward (away from the plasma) by dist."""
    probe = BRepOffsetAPI_MakeOffset(wire.wrapped, GeomAbs_Arc, True)
    probe.Perform(0.05)
    probe_wires = cq.Shape(probe.Shape()).Wires()
    if probe_wires and (probe_wires[0].positionAt(0.0) - wire.positionAt(0.0)).dot(outward_dir) > 0:
        sign = 1.0
    else:
        sign = -1.0
    off = BRepOffsetAPI_MakeOffset(wire.wrapped, GeomAbs_Arc, True)
    off.Perform(sign * dist)
    wires = cq.Shape(off.Shape()).Wires()
    if not wires:
        raise ValueError("Failed to offset divertor contour wire outward.")
    return wires[0]


def _wire_strip_face(wire_a, wire_b):
    """Connects two open XZ wires into a closed oriented Face."""
    edges = (
        list(wire_a.Edges())
        + [cq.Edge.makeLine(wire_a.endPoint(), wire_b.endPoint())]
        + list(reversed([cq.Edge(e.wrapped.Reversed()) for e in wire_b.Edges()]))
        + [cq.Edge.makeLine(wire_b.startPoint(), wire_a.startPoint())]
    )
    face = cq.Face.makeFromWires(cq.Wire.assembleEdges(edges))
    if face.normalAt().y < 0:
        face = cq.Face(face.wrapped.Reversed())
    return face


def _build_pfs_contour(
    ctrl,
    theta_a,
    theta_b,
    pfs_offset_fn,
    inward_margin,
    corner_radius,
    major_radius,
    minor_radius,
    triangularity,
    elongation,
):
    """Builds the shaped plasma-facing XZ wire w_0, outward normal, inner guide wire w_in,
    and plasma_cut strip between them from normalized (s, d) control points."""
    s_vals = np.array([c[0] for c in ctrl])
    d_vals = np.array([c[1] for c in ctrl])
    thetas = theta_a + s_vals * (theta_b - theta_a)
    rs, zs = offset_curve_coordinates(
        major_radius, minor_radius, triangularity, elongation, 0.0, thetas, pfs_offset_fn(thetas) + d_vals
    )
    w_0 = _rounded_open_wire(list(zip(rs.tolist(), zs.tolist())), corner_radius)

    r0, z0 = offset_curve_coordinates(
        major_radius, minor_radius, triangularity, elongation, 0.0, np.array([theta_a]), np.array([float(pfs_offset_fn(theta_a))])
    )
    r1, z1 = offset_curve_coordinates(
        major_radius, minor_radius, triangularity, elongation, 0.0, np.array([theta_a]), np.array([float(pfs_offset_fn(theta_a)) + 5.0])
    )
    outward_dir = cq.Vector(float(r1[0] - r0[0]), 0, float(z1[0] - z0[0])).normalized()

    in_thetas = theta_a + np.linspace(-0.08, 1.08, 30) * (theta_b - theta_a)
    in_r, in_z = offset_curve_coordinates(
        major_radius, minor_radius, triangularity, elongation, 0.0, in_thetas, pfs_offset_fn(in_thetas) - inward_margin - 5.0
    )
    w_in = _rounded_open_wire(list(zip(in_r.tolist(), in_z.tolist())), 0.0)
    plasma_cut = _wire_strip_face(w_in, w_0)
    return w_0, outward_dir, w_in, plasma_cut


def _resolve_v_shaped_params(shape_params, min_pfs, total_blanket_mid, liner_thickness):
    """Validates and resolves defaults for shape='v-shaped' parameters."""

    def _get(key, default):
        val = shape_params.get(key)
        return default if val is None else val

    headroom = total_blanket_mid - liner_thickness
    default_depth = min(0.55 * headroom, 25.0) if headroom > 2.0 else max(0.5 * total_blanket_mid, 5.0)
    slot_depth = float(_get("slot_depth", default_depth))
    tilt_angle = float(_get("tilt_angle", 0.0))
    apex_position = float(_get("apex_position", 0.5))
    apex_width = float(_get("apex_width", 0.0))
    inner_shoulder_width = float(_get("inner_shoulder_width", 0.15))
    outer_shoulder_width = float(_get("outer_shoulder_width", 0.15))
    inner_lip_height = float(_get("inner_lip_height", 0.0))
    outer_lip_height = float(_get("outer_lip_height", 0.0))
    corner_radius = float(_get("corner_radius", 2.0))

    validate_positive(slot_depth, "shape_params['slot_depth']")
    validate_number(tilt_angle, "shape_params['tilt_angle']")
    if not (-75.0 <= tilt_angle <= 75.0):
        raise ValueError(f"shape_params['tilt_angle'] ({tilt_angle:g}) must be between -75 and 75 degrees.")
    validate_number(apex_position, "shape_params['apex_position']")
    if not (0.0 <= apex_position <= 1.0):
        raise ValueError(f"shape_params['apex_position'] ({apex_position:g}) must be between 0 and 1.")

    for key, val in (
        ("apex_width", apex_width),
        ("inner_shoulder_width", inner_shoulder_width),
        ("outer_shoulder_width", outer_shoulder_width),
        ("inner_lip_height", inner_lip_height),
        ("outer_lip_height", outer_lip_height),
        ("corner_radius", corner_radius),
    ):
        validate_non_negative(val, f"shape_params[{key!r}]")

    total_span_frac = inner_shoulder_width + outer_shoulder_width + apex_width
    if total_span_frac >= 0.96:
        raise ValueError(
            "shape_params['inner_shoulder_width'] + outer_shoulder_width + apex_width "
            f"({total_span_frac:g}) must be less than 0.96."
        )

    if inner_lip_height > 0 and inner_shoulder_width < 0.04:
        raise ValueError("shape_params['inner_shoulder_width'] must be at least 0.04 when inner_lip_height > 0.")
    if outer_lip_height > 0 and outer_shoulder_width < 0.04:
        raise ValueError("shape_params['outer_shoulder_width'] must be at least 0.04 when outer_lip_height > 0.")

    for key, val in (
        ("inner_lip_height", inner_lip_height),
        ("outer_lip_height", outer_lip_height),
    ):
        if val >= min_pfs - 1.0:
            raise ValueError(
                f"shape_params[{key!r}] ({val:g}) must stay clear of the plasma (gap is {min_pfs:g})."
            )

    return {
        "slot_depth": slot_depth,
        "tilt_angle": tilt_angle,
        "apex_position": apex_position,
        "apex_width": apex_width,
        "inner_shoulder_width": inner_shoulder_width,
        "outer_shoulder_width": outer_shoulder_width,
        "inner_lip_height": inner_lip_height,
        "outer_lip_height": outer_lip_height,
        "corner_radius": corner_radius,
    }


def _sample_pfs_segment(s_start, s_end, theta_a, theta_b, pfs_offset_fn, major_radius, minor_radius, triangularity, elongation, max_step=0.08):
    """Samples points cleanly along the curved PFS between normalized positions s_start and s_end."""
    n = max(2, math.ceil(abs(s_end - s_start) / max_step) + 1)
    s_vals = np.linspace(s_start, s_end, n)
    thetas = theta_a + s_vals * (theta_b - theta_a)
    rs, zs = offset_curve_coordinates(
        major_radius, minor_radius, triangularity, elongation, 0.0, thetas, pfs_offset_fn(thetas)
    )
    return list(zip(rs.tolist(), zs.tolist()))


def _build_v_shaped_profiles(
    theta_a,
    theta_b,
    pfs_offset_fn,
    pairs,
    first_solid_index,
    adjust_layer,
    adjust_layer_with,
    thicknesses,
    resolved_names,
    shape_params,
    major_radius,
    minor_radius,
    triangularity,
    elongation,
    margin,
):
    """Builds 2D XZ profiles for a conformal V-shaped pocket liner divertor,
    plus cutter faces and vacuum delta faces."""
    solid_pairs = [(i, pair) for i, pair in enumerate(pairs) if i >= first_solid_index and pair["type"] == LayerType.SOLID]
    _, outermost_out_fn = _pair_surface_functions(solid_pairs[-1][1])
    check_thetas = np.linspace(theta_a, theta_b, 200)
    min_pfs = float(np.min(pfs_offset_fn(check_thetas)))
    theta_mid = 0.5 * (theta_a + theta_b)
    total_blanket_mid = float(outermost_out_fn(theta_mid) - pfs_offset_fn(theta_mid))
    liner_thickness = float(sum(thicknesses))

    params = _resolve_v_shaped_params(shape_params, min_pfs, total_blanket_mid, liner_thickness)
    slot_depth = params["slot_depth"]
    tilt_rad = math.radians(params["tilt_angle"])
    in_sh = params["inner_shoulder_width"]
    out_sh = params["outer_shoulder_width"]
    in_lip = params["inner_lip_height"]
    out_lip = params["outer_lip_height"]
    apex_pos = params["apex_position"]
    apex_w = params["apex_width"]

    mouth_start = in_sh
    mouth_end = 1.0 - out_sh

    if adjust_layer:
        radial_guess = slot_depth * math.cos(tilt_rad)
        _, _, _, target_outer_fn, _ = _resolve_layer_offsets(
            pairs=pairs,
            theta_a=theta_a,
            theta_b=theta_b,
            thicknesses=[liner_thickness, radial_guess],
            adjust_layer=True,
            adjust_layer_with=adjust_layer_with,
        )
        radial_target = float(target_outer_fn(theta_mid) - pfs_offset_fn(theta_mid)) - liner_thickness
        slot_depth = radial_target / max(math.cos(tilt_rad), 0.25)

    def _eval_point(s_val, d_val):
        th = np.array([theta_a + s_val * (theta_b - theta_a)])
        r, z = offset_curve_coordinates(
            major_radius, minor_radius, triangularity, elongation, 0.0, th, pfs_offset_fn(th) + d_val
        )
        return (float(r[0]), float(z[0]))

    in_lip_base = max(0.0, mouth_start - min(0.08, 0.5 * in_sh)) if in_lip > 0 else mouth_start
    out_lip_base = min(1.0, mouth_end + min(0.08, 0.5 * out_sh)) if out_lip > 0 else mouth_end

    pts = _sample_pfs_segment(
        -0.08, in_lip_base, theta_a, theta_b, pfs_offset_fn, major_radius, minor_radius, triangularity, elongation
    )
    p_in = _eval_point(mouth_start, -in_lip)
    p_out = _eval_point(mouth_end, -out_lip)
    if in_lip > 0 or in_sh <= 1e-4:
        pts.append(p_in)

    t_vec = np.array([p_out[0] - p_in[0], p_out[1] - p_in[1]])
    mouth_len = float(np.linalg.norm(t_vec))
    t_unit = t_vec / mouth_len

    s_mid = 0.5 * (mouth_start + mouth_end)
    m0 = _eval_point(s_mid, 0.0)
    m1 = _eval_point(s_mid, 5.0)
    n_pfs = np.array([m1[0] - m0[0], m1[1] - m0[1]])
    n_unit = np.array([t_unit[1], -t_unit[0]])
    if float(np.dot(n_unit, n_pfs)) < 0:
        n_unit = -n_unit

    floor_width = (apex_w / max(mouth_end - mouth_start, 0.05)) * mouth_len
    floor_half = 0.5 * min(floor_width, 0.9 * mouth_len)
    base_center = np.array(p_in) + (floor_half + apex_pos * max(mouth_len - 2.0 * floor_half, 0.0)) * t_unit
    leg_dir = math.cos(tilt_rad) * n_unit + math.sin(tilt_rad) * t_unit
    apex_center = base_center + slot_depth * leg_dir

    if floor_half > 1e-4:
        pts.append((float(apex_center[0] - floor_half * t_unit[0]), float(apex_center[1] - floor_half * t_unit[1])))
        pts.append((float(apex_center[0] + floor_half * t_unit[0]), float(apex_center[1] + floor_half * t_unit[1])))
    else:
        pts.append((float(apex_center[0]), float(apex_center[1])))

    if out_lip > 0 or out_sh <= 1e-4:
        pts.append(p_out)
    pts.extend(
        _sample_pfs_segment(
            out_lip_base, 1.08, theta_a, theta_b, pfs_offset_fn, major_radius, minor_radius, triangularity, elongation
        )
    )

    w_0 = _rounded_open_wire(pts, params["corner_radius"])
    r0, z0 = _eval_point(0.0, 0.0)
    r1, z1 = _eval_point(0.0, 5.0)
    outward_dir = cq.Vector(r1 - r0, 0, z1 - z0).normalized()

    max_inward = max(in_lip, out_lip)
    inward_margin = max_inward + 0.5 * (min_pfs - max_inward)
    in_thetas = theta_a + np.linspace(-0.08, 1.08, 30) * (theta_b - theta_a)
    in_r, in_z = offset_curve_coordinates(
        major_radius, minor_radius, triangularity, elongation, 0.0, in_thetas, pfs_offset_fn(in_thetas) - inward_margin - 5.0
    )
    w_in = _rounded_open_wire(list(zip(in_r.tolist(), in_z.tolist())), 0.0)
    plasma_cut = _wire_strip_face(w_in, w_0)

    cumulative = []
    running = 0.0
    for thickness in thicknesses:
        running += thickness
        cumulative.append(running)
    offset_wires = [_offset_open_wire(w_0, dist, outward_dir) for dist in cumulative]
    wires = [w_0, *offset_wires]

    max_depth = slot_depth + 2.0 * liner_thickness + margin + 10.0
    sector_raw = _profile_faces_for_span(
        theta_a,
        theta_b,
        lambda theta: pfs_offset_fn(theta) - inward_margin,
        lambda theta: pfs_offset_fn(theta) + max_depth,
        major_radius,
        minor_radius,
        triangularity,
        elongation,
    )
    sector_band = sector_raw[0] if len(sector_raw) == 1 else sector_raw[0].fuse(*sector_raw[1:]).clean()

    pfs_raw = _profile_faces_for_span(
        theta_a,
        theta_b,
        pfs_offset_fn,
        lambda theta: pfs_offset_fn(theta) + max_depth,
        major_radius,
        minor_radius,
        triangularity,
        elongation,
    )
    pfs_outward_band = pfs_raw[0] if len(pfs_raw) == 1 else pfs_raw[0].fuse(*pfs_raw[1:]).clean()

    divertor_profiles = {}
    for index, (new_name, _) in enumerate(resolved_names):
        strip = _wire_strip_face(wires[index], wires[index + 1])
        faces = sector_band.intersect(strip).Faces()
        if not faces:
            raise ValueError(f"V-shaped divertor layer {new_name!r} has zero area.")
        divertor_profiles[new_name] = faces

    cutter_faces = sector_band.intersect(_wire_strip_face(w_in, wires[-1])).Faces()
    liner_band = _wire_strip_face(w_0, wires[-1])
    inward_protrusion_faces = [
        f for f in sector_band.intersect(liner_band).cut(pfs_outward_band).Faces() if f.Area() > 1e-4
    ]
    pumping_throats_faces = [f for f in pfs_outward_band.intersect(plasma_cut).Faces() if f.Area() > 1e-4]
    return divertor_profiles, cutter_faces, inward_protrusion_faces, pumping_throats_faces


def _build_island_profiles(
    theta_a,
    theta_b,
    pfs_offset_fn,
    cutter_outer_fn,
    pairs,
    first_solid_index,
    cut_end_pair_index,
    adjust_layer,
    thicknesses,
    resolved_names,
    shape_params,
    major_radius,
    minor_radius,
    triangularity,
    elongation,
    margin,
):
    """Builds 2D XZ profiles for an island (W-shaped dome + targets) divertor,
    plus inward/pumping vacuum delta faces."""
    from .tokamak import layer_profile

    check_thetas = np.linspace(theta_a, theta_b, 200)
    min_pfs = float(np.min(pfs_offset_fn(check_thetas)))
    min_total_depth = float(np.min(cutter_outer_fn(check_thetas) - pfs_offset_fn(check_thetas)))
    params = _resolve_island_params(shape_params, min_pfs, min_total_depth, thicknesses)

    dome_h = params["dome_height"]
    dome_w = params["dome_width"]
    throat_d = params["throat_depth"]
    in_throat_w = params["inner_throat_width"]
    out_throat_w = params["outer_throat_width"]
    in_h = params["inner_target_height"]
    out_h = params["outer_target_height"]
    margin_s = 0.5 * (1.0 - dome_w - in_throat_w - out_throat_w)
    dome_center_s = margin_s + in_throat_w + 0.5 * dome_w

    ctrl = [(-0.08, 0.0), (0.0, 0.0)]
    if in_h > 0:
        ctrl.append((margin_s, -in_h))
    elif margin_s > 1e-4:
        ctrl.append((margin_s, 0.0))
    ctrl.append((margin_s + 0.5 * in_throat_w, throat_d))
    ctrl.append((dome_center_s - 0.25 * dome_w, -dome_h))
    ctrl.append((dome_center_s + 0.25 * dome_w, -dome_h))
    ctrl.append((1.0 - margin_s - 0.5 * out_throat_w, throat_d))
    if out_h > 0:
        ctrl.append((1.0 - margin_s, -out_h))
    elif margin_s > 1e-4:
        ctrl.append((1.0 - margin_s, 0.0))
    ctrl.extend([(1.0, 0.0), (1.08, 0.0)])

    max_inward = max(dome_h, in_h, out_h)
    inward_margin = max_inward + 0.5 * (min_pfs - max_inward)

    w_0, outward_dir, _, plasma_cut = _build_pfs_contour(
        ctrl=ctrl,
        theta_a=theta_a,
        theta_b=theta_b,
        pfs_offset_fn=pfs_offset_fn,
        inward_margin=inward_margin,
        corner_radius=params["corner_radius"],
        major_radius=major_radius,
        minor_radius=minor_radius,
        triangularity=triangularity,
        elongation=elongation,
    )

    def band_in_fn(theta):
        return pfs_offset_fn(theta) - inward_margin

    if adjust_layer:
        def band_out_fn(theta):
            return cutter_outer_fn(theta) + margin

        raw_band = _profile_faces_for_span(
            theta_a, theta_b, band_in_fn, band_out_fn, major_radius, minor_radius, triangularity, elongation
        )
        envelope_pair = {
            "offsets": tuple(val - inward_margin for val in pairs[first_solid_index]["offsets"]),
            "thicknesses": tuple(
                inward_margin + sum(pairs[idx]["thicknesses"][side] for idx in range(first_solid_index, cut_end_pair_index))
                for side in range(4)
            ),
        }
        env_faces = layer_profile(envelope_pair, minor_radius, major_radius, triangularity, elongation)
        envelope = env_faces[0].fuse(*env_faces[1:]).clean() if len(env_faces) > 1 else env_faces[0]
        outer_band_faces = cq.Compound.makeCompound(raw_band).intersect(envelope).Faces()
        outer_band = (
            outer_band_faces[0].fuse(*outer_band_faces[1:]).clean()
            if len(outer_band_faces) > 1
            else outer_band_faces[0]
        )

        # Blanket-side band (from pfs_offset to outer boundary) for vacuum pocket/protrusion split
        pfs_env_pair = {
            "offsets": pairs[first_solid_index]["offsets"],
            "thicknesses": tuple(
                sum(pairs[idx]["thicknesses"][side] for idx in range(first_solid_index, cut_end_pair_index))
                for side in range(4)
            ),
        }
        pfs_env_faces = layer_profile(pfs_env_pair, minor_radius, major_radius, triangularity, elongation)
        pfs_env = pfs_env_faces[0].fuse(*pfs_env_faces[1:]).clean() if len(pfs_env_faces) > 1 else pfs_env_faces[0]
        pfs_raw = _profile_faces_for_span(
            theta_a, theta_b, band_in_fn, band_out_fn, major_radius, minor_radius, triangularity, elongation
        )
        pfs_band_faces = cq.Compound.makeCompound(pfs_raw).intersect(pfs_env).Faces()
        pfs_outward_band = (
            pfs_band_faces[0].fuse(*pfs_band_faces[1:]).clean()
            if len(pfs_band_faces) > 1
            else pfs_band_faces[0]
        )
    else:
        raw_band = _profile_faces_for_span(
            theta_a, theta_b, band_in_fn, cutter_outer_fn, major_radius, minor_radius, triangularity, elongation
        )
        outer_band = raw_band[0] if len(raw_band) == 1 else raw_band[0].fuse(*raw_band[1:]).clean()
        pfs_raw = _profile_faces_for_span(
            theta_a, theta_b, pfs_offset_fn, cutter_outer_fn, major_radius, minor_radius, triangularity, elongation
        )
        pfs_outward_band = pfs_raw[0] if len(pfs_raw) == 1 else pfs_raw[0].fuse(*pfs_raw[1:]).clean()

    cassette = outer_band.cut(plasma_cut)

    divertor_profiles = {}
    if len(thicknesses) == 1:
        divertor_profiles[resolved_names[0][0]] = cassette.Faces()
    else:
        cumulative = []
        running = 0.0
        for t in thicknesses[:-1]:
            running += t
            cumulative.append(running)
        coating_wires = [_offset_open_wire(w_0, dist, outward_dir) for dist in cumulative]
        wires = [w_0, *coating_wires]
        for index, (new_name, _) in enumerate(resolved_names[:-1]):
            strip = _wire_strip_face(wires[index], wires[index + 1])
            faces = cassette.intersect(strip).Faces()
            if not faces:
                raise ValueError(f"Island divertor layer {new_name!r} has zero area.")
            divertor_profiles[new_name] = faces

        all_coatings = _wire_strip_face(w_0, coating_wires[-1])
        body_name = resolved_names[-1][0]
        body_faces = cassette.cut(all_coatings).Faces()
        if not body_faces:
            raise ValueError(f"Island divertor layer {body_name!r} has zero area.")
        divertor_profiles[body_name] = body_faces

    inward_protrusion_faces = cassette.cut(pfs_outward_band).Faces()
    pumping_throats_faces = pfs_outward_band.intersect(plasma_cut).Faces()
    return divertor_profiles, inward_protrusion_faces, pumping_throats_faces


def add_divertor_to_assembly(
    assembly,
    poloidal_start: float,
    poloidal_extent: float,
    layer_thickness: Sequence[float],
    layer_names: Sequence[str] | None = None,
    rotate_clockwise: bool = False,
    adjust_layer: bool = False,
    adjust_layer_with: str = "outer",
    toroidal_start: float | None = None,
    toroidal_extent: float | None = None,
    toroidal_full_extent: bool = True,
    colors: dict | None = None,
    shape: str = "conformal",
    shape_params: dict | None = None,
):
    """Builds divertor layers, cuts them from blanket layers, and returns a new Assembly."""
    from .assembly import Assembly
    from .tokamak import get_layer_pairs, layer_profile

    (
        build,
        theta_a,
        theta_b,
        thicknesses,
        raw_names,
        t_start,
        t_extent,
        colors,
        shape_params,
    ) = _validate_divertor_inputs(
        assembly=assembly,
        poloidal_start=poloidal_start,
        poloidal_extent=poloidal_extent,
        layer_thickness=layer_thickness,
        layer_names=layer_names,
        rotate_clockwise=rotate_clockwise,
        adjust_layer=adjust_layer,
        adjust_layer_with=adjust_layer_with,
        toroidal_start=toroidal_start,
        toroidal_extent=toroidal_extent,
        toroidal_full_extent=toroidal_full_extent,
        colors=colors,
        shape=shape,
        shape_params=shape_params,
    )

    pairs = get_layer_pairs(build["radial_build"], build["vertical_build"], build["layer_count"])
    if shape == "v-shaped":
        first_solid_index = next((i for i, pair in enumerate(pairs) if pair["type"] == LayerType.SOLID), None)
        if first_solid_index is None:
            raise ValueError("The reactor radial_build has no LayerType.SOLID entries after the plasma.")
        pfs_offset_fn = _poloidal_profile(*pairs[first_solid_index]["offsets"])
        layer_fns = None
        cutter_outer_fn = None
        cut_end_pair_index = None
    else:
        first_solid_index, pfs_offset_fn, layer_fns, cutter_outer_fn, cut_end_pair_index = _resolve_layer_offsets(
            pairs=pairs,
            theta_a=theta_a,
            theta_b=theta_b,
            thicknesses=thicknesses,
            adjust_layer=adjust_layer,
            adjust_layer_with=adjust_layer_with,
        )

    resolved_names, existing_remaps = _resolve_divertor_names(
        raw_names, assembly.names(), build.get("divertor_names", set())
    )

    major_radius = build["major_radius"]
    minor_radius = build["minor_radius"]
    triangularity = build["triangularity"]
    elongation = build["elongation"]
    revolve_start = build["rotation_start_angle"] + t_start

    check_thetas = np.linspace(theta_a, theta_b, 200)
    min_pfs = float(np.min(pfs_offset_fn(check_thetas)))
    margin = min(0.05 * minor_radius, 0.5 * min_pfs)

    cutter_faces = None
    inward_protrusion_faces = []
    pumping_throats_faces = []

    if shape == "v-shaped":
        divertor_profiles, cutter_faces, inward_protrusion_faces, pumping_throats_faces = _build_v_shaped_profiles(
            theta_a=theta_a,
            theta_b=theta_b,
            pfs_offset_fn=pfs_offset_fn,
            pairs=pairs,
            first_solid_index=first_solid_index,
            adjust_layer=adjust_layer,
            adjust_layer_with=adjust_layer_with,
            thicknesses=thicknesses,
            resolved_names=resolved_names,
            shape_params=shape_params,
            major_radius=major_radius,
            minor_radius=minor_radius,
            triangularity=triangularity,
            elongation=elongation,
            margin=margin,
        )
    elif shape == "island":
        divertor_profiles, inward_protrusion_faces, pumping_throats_faces = _build_island_profiles(
            theta_a=theta_a,
            theta_b=theta_b,
            pfs_offset_fn=pfs_offset_fn,
            cutter_outer_fn=cutter_outer_fn,
            pairs=pairs,
            first_solid_index=first_solid_index,
            cut_end_pair_index=cut_end_pair_index,
            adjust_layer=adjust_layer,
            thicknesses=thicknesses,
            resolved_names=resolved_names,
            shape_params=shape_params,
            major_radius=major_radius,
            minor_radius=minor_radius,
            triangularity=triangularity,
            elongation=elongation,
            margin=margin,
        )
    elif adjust_layer:
        # Clip the divertor 2D faces against a single blanket-envelope profile
        # whose inner/outer curves match layer_profile() identically with no internal seams.
        envelope_pair = {
            "offsets": pairs[first_solid_index]["offsets"],
            "thicknesses": tuple(
                sum(pairs[idx]["thicknesses"][side] for idx in range(first_solid_index, cut_end_pair_index))
                for side in range(4)
            ),
        }
        envelope_faces = layer_profile(envelope_pair, minor_radius, major_radius, triangularity, elongation)
        envelope = envelope_faces[0].fuse(*envelope_faces[1:]).clean() if len(envelope_faces) > 1 else envelope_faces[0]

        divertor_profiles = {}
        for index, ((new_name, _), (inner_fn, outer_fn)) in enumerate(zip(resolved_names, layer_fns)):
            in_fn = (lambda theta, fn=inner_fn: fn(theta) - margin) if index == 0 else inner_fn
            out_fn = (
                (lambda theta, fn=outer_fn: fn(theta) + margin)
                if index == len(layer_fns) - 1
                else outer_fn
            )
            raw_faces = _profile_faces_for_span(
                theta_a, theta_b, in_fn, out_fn, major_radius, minor_radius, triangularity, elongation
            )
            clipped = cq.Compound.makeCompound(raw_faces).intersect(envelope).Faces()
            if len(clipped) > 1:
                clipped = clipped[0].fuse(*clipped[1:]).clean().Faces()
            divertor_profiles[new_name] = clipped
    else:
        divertor_profiles = {
            new_name: _profile_faces_for_span(
                theta_a, theta_b, inner_fn, outer_fn, major_radius, minor_radius, triangularity, elongation
            )
            for (new_name, _), (inner_fn, outer_fn) in zip(resolved_names, layer_fns)
        }
    # Extend the cutter slightly past the plasma-facing surface (and past the
    # adjusted outer boundary) so spline tolerances never leave thin slivers.
    if cutter_faces is None:
        def cutter_inner_fn(theta):
            return pfs_offset_fn(theta) - margin

        if adjust_layer:
            def cutter_outer_with_margin_fn(theta):
                return cutter_outer_fn(theta) + margin
        else:
            cutter_outer_with_margin_fn = cutter_outer_fn

        cutter_faces = _profile_faces_for_span(
            theta_a,
            theta_b,
            cutter_inner_fn,
            cutter_outer_with_margin_fn,
            major_radius,
            minor_radius,
            triangularity,
            elongation,
        )

    cutter_comp_2d = cq.Compound.makeCompound(cutter_faces)
    cutter_box_2d = cutter_comp_2d.BoundingBox()

    protected_names = set(build.get("protected_names", set()))
    old_part_pair_indices = dict(build.get("part_pair_indices", {}))
    old_part_2d = dict(build.get("part_2d", {}))
    old_divertor_names = set(build.get("divertor_names", set()))

    # Process blanket parts first, then previously added divertor parts, so any
    # blanket split names (<layer>_1, <layer>_2) are claimed before divertor parts.
    ordered_parts = sorted(
        list(assembly),
        key=lambda part: part[1].split("/")[-1] in old_divertor_names,
    )

    cut_2d_by_part = {}
    need_3d_cutter = False
    to_revolve = dict(divertor_profiles)

    for part_idx, (obj, full_path, loc, _color) in enumerate(ordered_parts):
        leaf = full_path.split("/")[-1]
        if leaf in protected_names:
            continue
        pair_index = old_part_pair_indices.get(leaf)
        if cut_end_pair_index is not None and pair_index is not None and pair_index >= cut_end_pair_index:
            continue
        if leaf in old_part_2d:
            faces_2d = old_part_2d[leaf]
            part_comp_2d = cq.Compound.makeCompound(faces_2d)
            part_box_2d = part_comp_2d.BoundingBox()
            if not (
                part_box_2d.xmax < cutter_box_2d.xmin - 1e-6
                or cutter_box_2d.xmax < part_box_2d.xmin - 1e-6
                or part_box_2d.zmax < cutter_box_2d.zmin - 1e-6
                or cutter_box_2d.zmax < part_box_2d.zmin - 1e-6
            ):
                remaining_2d = [f for f in part_comp_2d.cut(cutter_comp_2d).Faces() if f.Area() > 1e-4]
                entry_keys = []
                for face_idx, face in enumerate(remaining_2d):
                    key = f"__part2d_{part_idx}_{face_idx}"
                    to_revolve[key] = [face]
                    entry_keys.append((key, face))
                cut_2d_by_part[leaf] = entry_keys
        else:
            need_3d_cutter = True

    new_vacuum_2d = list(build.get("vacuum_2d", []))
    plasma_2d = build.get("plasma_2d")
    full_toroidal = t_extent >= float(build["rotation_angle"]) - 1e-9
    sector_vac_solids = None
    sector_plasma_solids = None
    if shape in ("island", "v-shaped") and new_vacuum_2d:
        vac_comp = cq.Compound.makeCompound(new_vacuum_2d)
        if pumping_throats_faces:
            vac_comp = vac_comp.fuse(cq.Compound.makeCompound(pumping_throats_faces))
        if inward_protrusion_faces:
            vac_comp = vac_comp.cut(cq.Compound.makeCompound(inward_protrusion_faces))
        new_vacuum_2d = [f for f in vac_comp.clean().Faces() if f.Area() > 1e-4]
        if full_toroidal and plasma_2d is not None:
            to_revolve["plasma"] = [plasma_2d]
        to_revolve[VACUUM_NAME] = new_vacuum_2d

    revolved = revolve_cross_section(to_revolve, t_extent, revolve_start)
    if VACUUM_NAME in revolved:
        sector_vac_solids = revolved.pop(VACUUM_NAME)
    if "plasma" in revolved:
        sector_plasma_solids = revolved.pop("plasma")

    revolved_part_2d_solids = {}
    for leaf, entry_keys in cut_2d_by_part.items():
        solids_and_faces = []
        for key, face in entry_keys:
            for sol in revolved.pop(key, []):
                solids_and_faces.append((sol, face))
        revolved_part_2d_solids[leaf] = solids_and_faces

    divertor_solids = revolved

    cutter_shape = None
    cutter_box = None
    if need_3d_cutter:
        cutter_solids = revolve_cross_section({"cutter": cutter_faces}, t_extent, revolve_start)["cutter"]
        cutter_shape = cutter_solids[0] if len(cutter_solids) == 1 else cq.Compound.makeCompound(cutter_solids)
        cutter_box = cutter_shape.BoundingBox()

    all_divertor_solids = [solid for solids in divertor_solids.values() for solid in solids]
    bbox_shapes = list(all_divertor_solids)
    if cutter_shape is not None:
        bbox_shapes.append(cutter_shape)
    divertor_box = cq.Compound.makeCompound(bbox_shapes).BoundingBox()

    # Centre column parts must never be cut; trim the divertor (and pumping pockets) against them if they touch.
    center_column_names = build.get("center_column_names", set())
    center_column_shapes = []
    for obj, full_path, loc, _color in assembly:
        leaf = full_path.split("/")[-1]
        if leaf in center_column_names:
            col_shape = _part_world_shape(obj, loc)
            if bounding_boxes_overlap(divertor_box, col_shape.BoundingBox()):
                center_column_shapes.append(col_shape)

    divertor_trimmed_by_cc = False
    if center_column_shapes:
        divertor_trimmed_by_cc = True
        for new_name, _ in resolved_names:
            solids = divertor_solids[new_name]
            compound = solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids)
            for column_shape in center_column_shapes:
                compound = compound.cut(column_shape)
            remaining = compound.Solids()
            if not remaining:
                raise ValueError(
                    f"Divertor layer {new_name!r} lies completely inside the centre column and has zero volume."
                )
            divertor_solids[new_name] = remaining
        if sector_vac_solids is not None:
            vac_compound = (
                sector_vac_solids[0]
                if len(sector_vac_solids) == 1
                else cq.Compound.makeCompound(sector_vac_solids)
            )
            for column_shape in center_column_shapes:
                vac_compound = vac_compound.cut(column_shape)
            sector_vac_solids = vac_compound.Solids()

    sector_wedge = None
    if not full_toroidal:
        ref_bbox = None
        for obj, _path, loc, _color in assembly:
            b = _part_world_shape(obj, loc).BoundingBox()
            if ref_bbox is None:
                ref_bbox = b
            else:
                ref_bbox.add(b)
        size = 4.0 * max(
            abs(ref_bbox.xmax), abs(ref_bbox.xmin), abs(ref_bbox.ymax),
            abs(ref_bbox.ymin), abs(ref_bbox.zmax), abs(ref_bbox.zmin),
        )
        sector_wedge = (
            sector_region((t_start, 0.0), (t_start + t_extent, 0.0), size)
            .val()
            .rotate((0, 0, 0), (0, 0, 1), build["rotation_start_angle"])
        )

    new_part_pair_indices = {}
    new_part_2d = {}
    new_divertor_names = set()

    new_assembly = Assembly()

    for obj, full_path, loc, color in ordered_parts:
        leaf = full_path.split("/")[-1]
        target_name = existing_remaps.get(leaf, leaf)

        if leaf in protected_names:
            if leaf == "plasma" and sector_plasma_solids is not None:
                plasma_obj = cq.Workplane("XY").add(
                    sector_plasma_solids[0]
                    if len(sector_plasma_solids) == 1
                    else cq.Compound.makeCompound(sector_plasma_solids)
                )
                new_assembly.add(plasma_obj, name=target_name, color=color)
            elif leaf == VACUUM_NAME and sector_vac_solids is not None:
                extra_cuts = build.get("extra_cut_shapes", [])
                plasma_obj = next(
                    (p_obj for p_obj, p_path, _, _ in assembly if p_path.split("/")[-1] == "plasma"), None
                )
                vac_sector_list = (
                    cut_vacuum(sector_vac_solids, extra_cuts, plasma_obj)
                    if extra_cuts and plasma_obj is not None
                    else list(sector_vac_solids)
                )
                if full_toroidal:
                    vac_solids = vac_sector_list
                else:
                    vac_shape = _part_world_shape(obj, loc)
                    outside = vac_shape.cut(sector_wedge)
                    vac_fused = outside.fuse(*vac_sector_list).clean()
                    vac_solids = vac_fused.Solids()
                vac_obj = cq.Workplane("XY").add(
                    vac_solids[0] if len(vac_solids) == 1 else cq.Compound.makeCompound(vac_solids)
                )
                new_assembly.add(vac_obj, name=target_name, color=color)
            else:
                new_assembly.add(obj, name=target_name, color=color, loc=loc)
            continue

        if leaf in old_divertor_names and target_name in new_assembly.objects:
            bumped = _next_free_suffixed_name(target_name.rsplit("_", 1)[0], set(new_assembly.objects))
            warnings.warn(
                f"Divertor part {target_name!r} conflicts with a split blanket part; using {bumped!r}.",
                UserWarning,
                stacklevel=2,
            )
            target_name = bumped

        pair_index = old_part_pair_indices.get(leaf)
        if cut_end_pair_index is not None and pair_index is not None and pair_index >= cut_end_pair_index:
            new_assembly.add(obj, name=target_name, color=color, loc=loc)
            new_part_pair_indices[target_name] = pair_index
            if full_toroidal and leaf in old_part_2d:
                new_part_2d[target_name] = old_part_2d[leaf]
            continue

        if leaf in old_part_2d:
            if leaf not in cut_2d_by_part:
                new_assembly.add(obj, name=target_name, color=color, loc=loc)
                if pair_index is not None:
                    new_part_pair_indices[target_name] = pair_index
                if leaf in old_divertor_names:
                    new_divertor_names.add(target_name)
                if full_toroidal:
                    new_part_2d[target_name] = old_part_2d[leaf]
                continue

            solids_and_faces = revolved_part_2d_solids[leaf]
            if full_toroidal:
                remaining_solids = [sol for sol, _ in solids_and_faces]
            else:
                part_shape = _part_world_shape(obj, loc)
                outside = part_shape.cut(sector_wedge)
                sector_sols = [sol for sol, _ in solids_and_faces]
                fused = outside.fuse(*sector_sols).clean() if sector_sols else outside
                remaining_solids = fused.Solids()

            if not remaining_solids:
                continue

            cut_workplane = cq.Workplane("XY").add(
                remaining_solids[0] if len(remaining_solids) == 1 else cq.Compound.makeCompound(remaining_solids)
            )
            before_names = set(new_assembly.objects)
            new_assembly._add_split_solids(cut_workplane, name=target_name, color=color, number_by_position=True)
            added = sorted(set(new_assembly.objects) - before_names)
            if pair_index is not None:
                for added_name in added:
                    new_part_pair_indices[added_name] = pair_index
            if leaf in old_divertor_names:
                new_divertor_names.update(added)
            if full_toroidal and len(solids_and_faces) == len(added):
                for added_name in added:
                    added_obj = new_assembly.objects[added_name].obj
                    added_sol = added_obj.val() if isinstance(added_obj, cq.Workplane) else added_obj
                    matched_faces = [f for sol, f in solids_and_faces if sol.wrapped.IsSame(added_sol.wrapped)]
                    if matched_faces:
                        new_part_2d[added_name] = matched_faces
            continue

        part_shape = _part_world_shape(obj, loc)
        if not bounding_boxes_overlap(cutter_box, part_shape.BoundingBox()):
            new_assembly.add(obj, name=target_name, color=color, loc=loc)
            if pair_index is not None:
                new_part_pair_indices[target_name] = pair_index
            if leaf in old_divertor_names:
                new_divertor_names.add(target_name)
            continue

        cut_result = part_shape.cut(cutter_shape)
        remaining_solids = cut_result.Solids()
        if not remaining_solids:
            continue

        cut_workplane = cq.Workplane("XY").add(
            remaining_solids[0] if len(remaining_solids) == 1 else cq.Compound.makeCompound(remaining_solids)
        )
        before_names = set(new_assembly.objects)
        new_assembly._add_split_solids(cut_workplane, name=target_name, color=color, number_by_position=True)
        added = set(new_assembly.objects) - before_names
        if pair_index is not None:
            for added_name in added:
                new_part_pair_indices[added_name] = pair_index
        if leaf in old_divertor_names:
            new_divertor_names.update(added)

    for index, (new_name, orig_name) in enumerate(resolved_names):
        solids = divertor_solids[new_name]
        if new_name in new_assembly.objects:
            bumped = _next_free_suffixed_name(orig_name, set(new_assembly.objects))
            warnings.warn(
                f"Divertor layer name {new_name!r} conflicts with a split blanket part; using {bumped!r}.",
                UserWarning,
                stacklevel=2,
            )
            new_name = bumped
        part = cq.Workplane("XY").add(solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids))
        color = resolve_assembly_color(new_name, index, colors, layer_name=orig_name)
        before_names = set(new_assembly.objects)
        new_assembly._add_split_solids(part, name=new_name, color=cq.Color(*color), number_by_position=True)
        added = set(new_assembly.objects) - before_names
        new_divertor_names.update(added)
        if full_toroidal and not divertor_trimmed_by_cc and len(added) == 1:
            new_part_2d[next(iter(added))] = list(divertor_profiles[resolved_names[index][0]])

    assembly._copy_metadata(new_assembly)
    new_build = dict(build)
    new_build["center_column_names"] = set(center_column_names)
    new_build["protected_names"] = protected_names
    new_build["divertor_names"] = new_divertor_names
    new_build["part_pair_indices"] = new_part_pair_indices
    new_build["part_2d"] = new_part_2d if full_toroidal else {}
    if full_toroidal:
        new_build["vacuum_2d"] = list(new_vacuum_2d)
    new_assembly._tokamak_build = new_build

    return new_assembly
