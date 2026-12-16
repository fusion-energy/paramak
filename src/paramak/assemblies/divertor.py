"""Parametric divertor generation for tokamak assemblies."""

from __future__ import annotations

import math
import warnings
from typing import Sequence

import cadquery as cq
import numpy as np

from ..utils import (
    LayerType,
    resolve_assembly_color,
    smooth_profile,
    validate_non_negative,
    validate_number,
    validate_positive,
)
from ..workplanes.blanket_from_plasma import blanket_from_plasma_points
from .cross_section import profile_face, revolve_cross_section
from .poloidal import bounding_boxes_overlap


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

    if rotate_clockwise:
        theta_a = float(poloidal_start) - float(poloidal_extent)
        theta_b = float(poloidal_start)
    else:
        theta_a = float(poloidal_start)
        theta_b = float(poloidal_start) + float(poloidal_extent)

    return build, theta_a, theta_b, thicknesses, names, t_start, t_extent, colors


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
    )

    pairs = get_layer_pairs(build["radial_build"], build["vertical_build"], build["layer_count"])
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

    if adjust_layer:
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
    divertor_solids = revolve_cross_section(divertor_profiles, t_extent, revolve_start)

    # Extend the cutter slightly past the plasma-facing surface (and past the
    # adjusted outer boundary) so spline tolerances never leave thin slivers.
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
    cutter_solids = revolve_cross_section({"cutter": cutter_faces}, t_extent, revolve_start)["cutter"]
    cutter_shape = cutter_solids[0] if len(cutter_solids) == 1 else cq.Compound.makeCompound(cutter_solids)
    cutter_box = cutter_shape.BoundingBox()

    # Centre column parts must never be cut; trim the divertor against them if they touch.
    center_column_names = build.get("center_column_names", set())
    center_column_shapes = []
    for obj, full_path, loc, _color in assembly:
        leaf = full_path.split("/")[-1]
        if leaf in center_column_names:
            shape = _part_world_shape(obj, loc)
            if bounding_boxes_overlap(cutter_box, shape.BoundingBox()):
                center_column_shapes.append(shape)

    if center_column_shapes:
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

    protected_names = set(build.get("protected_names", set()))
    old_part_pair_indices = dict(build.get("part_pair_indices", {}))
    old_divertor_names = set(build.get("divertor_names", set()))
    new_part_pair_indices = {}
    new_divertor_names = set()

    new_assembly = Assembly()

    # Process blanket parts first, then previously added divertor parts, so any
    # blanket split names (<layer>_1, <layer>_2) are claimed before divertor parts.
    ordered_parts = sorted(
        list(assembly),
        key=lambda part: part[1].split("/")[-1] in old_divertor_names,
    )

    for obj, full_path, loc, color in ordered_parts:
        leaf = full_path.split("/")[-1]
        target_name = existing_remaps.get(leaf, leaf)

        if leaf in protected_names:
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
        new_divertor_names.update(set(new_assembly.objects) - before_names)

    assembly._copy_metadata(new_assembly)
    new_build = dict(build)
    new_build["center_column_names"] = set(center_column_names)
    new_build["protected_names"] = protected_names
    new_build["divertor_names"] = new_divertor_names
    new_build["part_pair_indices"] = new_part_pair_indices
    new_assembly._tokamak_build = new_build

    return new_assembly
