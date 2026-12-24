from __future__ import annotations

import math
from typing import Sequence

import cadquery as cq
import numpy as np

from ..utils import (
    get_plasma_geometry,
    smooth_profile,
    LayerType,
    get_assembly_names,
    get_layer_name,
    get_plasma_index,
    get_plasma_value,
    resolve_assembly_color,
    sum_before_after_plasma,
    sum_up_to_gap_before_plasma,
    validate_build_lengths,
    validate_plasma_radial_build,
    validate_rotation_angle,
    validate_rotation_start_angle,
    validate_unique_assembly_names,
    validate_vertical_build_names,
)
from ..workplanes.blanket_from_plasma import blanket_from_plasma_points, offset_curve_coordinates
from ..workplanes.plasma_simplified import plasma_simplified_points
from .assembly import Assembly
from .cross_section import (
    moved_part, named_part, pf_coil_profiles, profile_face, rectangle_face, revolve_cross_section,
    validate_pf_coil_extra_shapes,
)
from .poloidal import (
    SegmentBuild,
    get_poloidal_segment_angles,
    cut_with_shapes,
    intersect_with_each_part,
    resolve_vertical_build,
    validate_segment_build,
)
from .toroidal import apply_toroidal_sectors_to_layers, get_toroidal_build_sectors
from .vacuum import VACUUM_NAME, cut_vacuum, vacuum_profile


def get_spherical_layer_pairs(radial_build, vertical_build, layer_count=0):
    """Describes each layer after the plasma, ordered from the plasma outwards.
    This is the ordering used by poloidal_build.

    Returns:
        list of dict: one entry per radial_build entry after the plasma with the
        keys "type", "name" (None for GAP entries), "offsets" and "thicknesses".
        The offsets and thicknesses are tuples of values at poloidal angles of
        -90, 0 and 90 degrees.
    """
    plasma_index_radial = get_plasma_index(radial_build)
    plasma_index_vertical = get_plasma_index(vertical_build)

    pairs = []
    cumulative_thickness_rb = 0
    cumulative_thickness_uvb = 0
    cumulative_thickness_lvb = 0

    for i, item in enumerate(radial_build[plasma_index_radial + 1 :]):
        # the vertical_build is ordered from the top of the reactor to the bottom
        upper_thickness = vertical_build[plasma_index_vertical - 1 - i][1]
        lower_thickness = vertical_build[plasma_index_vertical + 1 + i][1]
        radial_thickness = item[1]

        if item[0] == LayerType.GAP:
            layer_name = None
        else:
            layer_count += 1
            layer_name = get_layer_name(item, layer_count)

        pairs.append(
            {
                "type": item[0],
                "name": layer_name,
                "offsets": (cumulative_thickness_lvb, cumulative_thickness_rb, cumulative_thickness_uvb),
                "thicknesses": (lower_thickness, radial_thickness, upper_thickness),
            }
        )

        cumulative_thickness_rb += radial_thickness
        cumulative_thickness_uvb += upper_thickness
        cumulative_thickness_lvb += lower_thickness

    return pairs


def spherical_profile(lower, outboard, upper):
    """Returns a function of poloidal angle (degrees, -90 to 90) that varies
    smoothly between the values at -90, 0 and 90 degrees, so the layer has no
    corners where the radial and vertical builds differ and meets the flat
    top and bottom smoothly. Used for the thickness and offset of every
    layer."""
    return smooth_profile([-90, 0, 90], [lower, outboard, upper])


def spherical_path_coordinates(path_positions, offset, geometry):
    """R and Z coordinates along the open path followed by a spherical tokamak
    layer, offset from the plasma by the offset function of poloidal angle.

    The path runs from the centre column along the bottom of the layer
    (positions 0 to 1), around the outboard side of the plasma from -90 to 90
    degrees (positions 1 to 2) and back along the top to the centre column
    (positions 2 to 3). The top and bottom are flat, so the radius at a given
    position is the same for every layer, which keeps segments with the same
    boundaries lined up.
    """
    major_radius, minor_radius, triangularity, elongation, column_radius = geometry
    path_positions = np.asarray(path_positions, dtype=float)
    thetas = np.clip(-90.0 + 180.0 * (path_positions - 1.0), -90.0, 90.0)
    offsets = offset(thetas)
    curve_r, curve_z = offset_curve_coordinates(
        major_radius, minor_radius, triangularity, elongation, 0.0, thetas, offsets
    )
    # radius of the plasma surface at the top and bottom, where the normal is vertical
    edge_radius = major_radius + minor_radius * math.cos(math.pi / 2 + triangularity)
    flat_length = edge_radius - column_radius
    r = np.where(
        path_positions < 1.0,
        column_radius + path_positions * flat_length,
        np.where(path_positions > 2.0, edge_radius - (path_positions - 2.0) * flat_length, curve_r),
    )
    z = np.where(
        path_positions < 1.0,
        -elongation * minor_radius - offsets,
        np.where(path_positions > 2.0, elongation * minor_radius + offsets, curve_z),
    )
    return r, z


def spherical_arc_length_table(offset, geometry):
    """Positions along the spherical tokamak layer path and the cumulative arc
    length at each position."""
    path_positions = np.concatenate(
        [np.linspace(0.0, 1.0, 51), np.linspace(1.0, 2.0, 3601)[1:], np.linspace(2.0, 3.0, 51)[1:]]
    )
    r, z = spherical_path_coordinates(path_positions, offset, geometry)
    arc_lengths = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(r), np.diff(z)))])
    return path_positions, arc_lengths


def spherical_layer_profile(pair, minor_radius, major_radius, triangularity, elongation, center_column):
    """Returns the profile faces of the full (unsegmented) layer of a
    spherical tokamak, closed towards the Z axis and cut back to the centre
    column profile."""
    face = profile_face(
        blanket_from_plasma_points(
            minor_radius=minor_radius,
            major_radius=major_radius,
            triangularity=triangularity,
            elongation=elongation,
            thickness=spherical_profile(*pair["thicknesses"]),
            offset_from_plasma=spherical_profile(*pair["offsets"]),
            start_angle=-90,
            stop_angle=90,
            allow_overlapping_shape=True,
            connect_to_center=True,
        )
    )
    return face.cut(center_column).Faces()


def spherical_poloidal_segment_profiles(pair, segment_positions, geometry, center_column):
    """Returns the (name, profile faces) of each poloidal segment of a
    spherical tokamak layer, each cut out of the profile of the full layer so
    its edges are the edges of the full layer."""
    major_radius, minor_radius, triangularity, elongation, column_radius = geometry
    layer = spherical_layer_profile(pair, minor_radius, major_radius, triangularity, elongation, center_column)

    # a single segment covering the whole path is the full layer
    if len(segment_positions) == 1 and segment_positions[0][2] - segment_positions[0][1] >= 3.0 - 1e-9:
        return [(f"{pair['name']}_{segment_positions[0][0]}", layer)]

    offset = spherical_profile(*pair["offsets"])
    thickness = spherical_profile(*pair["thicknesses"])
    # the cutting regions extend past the surfaces of the layer
    margin = 0.05 * minor_radius

    def inner_offset(theta):
        return offset(theta) - margin

    def outer_offset(theta):
        return offset(theta) + thickness(theta) + margin

    layer_compound = cq.Compound.makeCompound(layer)
    profiles = []
    for segment_name, start, stop in segment_positions:
        path_positions = np.linspace(start, stop, max(10, math.ceil(400 * (stop - start) / 2)))
        inner_r, inner_z = spherical_path_coordinates(path_positions, inner_offset, geometry)
        outer_r, outer_z = spherical_path_coordinates(path_positions[::-1], outer_offset, geometry)
        # segments that reach the centre column extend past it so the layer end is included
        # the region must not cross the axis it is revolved around
        column_end = max(column_radius - margin, 0.0)
        if start <= 1e-9:
            inner_r[0] = column_end
            outer_r[-1] = column_end
        if stop >= 3.0 - 1e-9:
            inner_r[-1] = column_end
            outer_r[0] = column_end
        points = list(zip(np.maximum(np.concatenate([inner_r, outer_r]), 0.0), np.concatenate([inner_z, outer_z])))
        cutting_region = profile_face([(r, z, "straight") for r, z in points + points[:1]])

        name = f"{pair['name']}_{segment_name}"
        faces = layer_compound.intersect(cutting_region).Faces()
        if not faces:
            raise ValueError(
                f"Poloidal segment {name} is empty, the gaps around it remove all of it. "
                "Use smaller gaps or fewer segments."
            )
        profiles.append((name, faces))
    return profiles


def spherical_blanket_layer_profiles(
    radial_build,
    vertical_build,
    minor_radius,
    major_radius,
    triangularity,
    elongation,
    center_column,
    layer_count=0,
    poloidal_segment_positions=None,
):
    """Returns (name, profile faces, layer name) for each solid layer after
    the plasma, or for each of its poloidal segments. The layer name is the
    radial layer the profile came from."""
    pairs = get_spherical_layer_pairs(radial_build, vertical_build, layer_count)
    if poloidal_segment_positions is None:
        poloidal_segment_positions = [None] * len(pairs)
    geometry = (major_radius, minor_radius, triangularity, elongation, sum_up_to_gap_before_plasma(radial_build))

    profiles = []
    for pair, segment_positions in zip(pairs, poloidal_segment_positions):
        if pair["type"] == LayerType.GAP:
            continue
        if segment_positions is not None:
            pair_profiles = spherical_poloidal_segment_profiles(pair, segment_positions, geometry, center_column)
        else:
            pair_profiles = [
                (
                    pair["name"],
                    spherical_layer_profile(
                        pair, minor_radius, major_radius, triangularity, elongation, center_column
                    ),
                )
            ]
        profiles.extend((name, faces, pair["name"]) for name, faces in pair_profiles)
    return profiles


def spherical_vertical_build_from_radial_build(radial_build, elongation):
    """Makes the vertical build used by spherical_tokamak_from_plasma, where
    the layers above and below the plasma have the same thickness as the
    outboard layers."""
    minor_radius = get_plasma_value(radial_build) / 2
    pi = get_plasma_index(radial_build)
    # drop any layer names, they are only supported in radial_build not vertical_build
    upper_vertical_build = [(item[0], item[1]) for item in radial_build[pi:]]
    plasma_height = 2 * minor_radius * elongation
    # slice operation reverses the list and removes the last value to avoid two plasmas
    return upper_vertical_build[::-1][:-1] + [(LayerType.PLASMA, plasma_height)] + upper_vertical_build[1:]


def get_spherical_reference_arc_length_table(radial_build, vertical_build, triangularity):
    """Returns the (path positions, cumulative arc lengths) table of the plasma
    facing surface, the inner surface of the first solid layer after the
    plasma, which poloidal_build arc lengths are measured on."""
    major_radius, minor_radius, elongation = get_plasma_geometry(radial_build, vertical_build)
    geometry = (major_radius, minor_radius, triangularity, elongation, sum_up_to_gap_before_plasma(radial_build))
    for pair in get_spherical_layer_pairs(radial_build, vertical_build):
        if pair["type"] == LayerType.SOLID:
            return spherical_arc_length_table(spherical_profile(*pair["offsets"]), geometry)
    raise ValueError("The radial_build has no LayerType.SOLID entries after the plasma to segment.")


def get_spherical_poloidal_build_segment_positions(
    poloidal_build, radial_build, vertical_build, triangularity, layer_count=0
):
    """Validates poloidal_build and converts the segment arc lengths into
    positions along the layer path for each layer."""
    pairs = get_spherical_layer_pairs(radial_build, vertical_build, layer_count)
    validate_segment_build(poloidal_build, pairs)
    if all(segments is None for segments in poloidal_build):
        return list(poloidal_build)

    path_positions, arc_lengths = get_spherical_reference_arc_length_table(radial_build, vertical_build, triangularity)
    return [
        None
        if segments is None
        else get_poloidal_segment_angles(
            segments, path_positions, arc_lengths, index, "spherical_poloidal_arc_length"
        )
        for index, segments in enumerate(poloidal_build)
    ]


def spherical_poloidal_arc_length(
    radial_build: Sequence[tuple[LayerType, float] | tuple[LayerType, float, str]],
    elongation: float | None = None,
    triangularity: float = 0.55,
    vertical_build: Sequence[tuple[LayerType, float]] | None = None,
) -> float:
    """Returns the arc length that the segments in a spherical tokamak
    poloidal_build must sum to.

    The arc length is measured along the plasma facing surface, which is the
    inner surface of the first solid layer after the plasma. This surface runs
    from the centre column along the bottom of the layer, around the outboard
    side of the plasma and back along the top of the layer to the centre
    column. All poloidal_build entries are measured on this surface, so layers
    given the same segments line up.

    Args:
        radial_build: the radial build of the reactor, as passed to
            spherical_tokamak_from_plasma or spherical_tokamak.
        elongation: the elongation of the plasma, as passed to
            spherical_tokamak_from_plasma. Defaults to 2.0. Must not be set
            when a vertical_build is provided, as the elongation is then
            calculated from the builds.
        triangularity: the triangularity of the plasma. Defaults to 0.55.
        vertical_build: the vertical build of the reactor, as passed to
            spherical_tokamak. Leave as None for spherical_tokamak_from_plasma.

    Returns:
        float: the arc length of the plasma facing surface.
    """
    vertical_build = resolve_vertical_build(
        radial_build, elongation, vertical_build, spherical_vertical_build_from_radial_build
    )
    _, arc_lengths = get_spherical_reference_arc_length_table(radial_build, vertical_build, triangularity)
    return float(arc_lengths[-1])


def center_column_profiles(radial_build, vertical_build):
    """Returns the (name, profile faces) of the centre column cylinders, the
    solid layers before the gap next to the plasma. They reach from the
    bottom to the top of the vertical build."""
    profiles = []
    total_sum = 0
    layer_count = 0

    # the entries after the plasma are below it, so the column starts at -below
    _, below = sum_before_after_plasma(vertical_build)
    center_column_shield_height = sum([item[1] for item in vertical_build])

    for index, item in enumerate(radial_build):
        if item[0] == LayerType.PLASMA:
            break
        if item[0] == LayerType.GAP and radial_build[index + 1][0] == LayerType.PLASMA:
            break
        if item[0] == LayerType.GAP:
            total_sum += item[1]
            continue

        layer_count += 1
        layer_name = get_layer_name(item, layer_count)
        face = rectangle_face(total_sum, total_sum + item[1], -below, -below + center_column_shield_height)
        profiles.append((layer_name, [face]))
        total_sum += item[1]

    return profiles


def spherical_tokamak_from_plasma(
    radial_build: Sequence[tuple[LayerType, float] | tuple[LayerType, float, str]],
    elongation: float = 2.0,
    triangularity: float = 0.55,
    rotation_angle: float = 180.0,
    extra_cut_shapes: Sequence[cq.Workplane] | None = None,
    extra_intersect_shapes: Sequence[cq.Workplane] | None = None,
    colors: dict | None = None,
    poloidal_build: SegmentBuild | None = None,
    toroidal_build: SegmentBuild | None = None,
    rotation_start_angle: float = 0.0,
    poloidal_field_coils: Sequence[tuple[tuple[float, float], float, float, float]] | None = None,
) -> Assembly:
    """Creates a spherical tokamak fusion reactor from a radial build and plasma parameters.

    Args:
        radial_build: sequence of tuples containing the radial build of the
            reactor. Each tuple should contain a LayerType, a float and the string is optional.
        elongation: The elongation of the plasma. Defaults to 2.0.
        triangularity: The triangularity of the plasma. Defaults to 0.55.
        rotation_angle: The rotation angle of the reactor in degrees. Defaults to 180.0.
        rotation_start_angle: The angle in degrees the reactor starts from, measured
            around the Z axis from the XZ plane in the direction the reactor is
            revolved, so the reactor covers rotation_start_angle to
            rotation_start_angle + rotation_angle. extra_cut_shapes and
            extra_intersect_shapes are used where they are and are not rotated.
            Must be between -360 and 360. Defaults to 0.
        extra_cut_shapes: A list of extra shapes to cut the reactor with. Defaults to [].
            When cutting splits a layer or segment into multiple solids, the parts
            are named "<original part name>_1", "<original part name>_2", and so on,
            numbered by height, then distance from the z axis, then angle around it.
            The vacuum remains one assembly part even if a cut leaves it with multiple solids.
        poloidal_field_coils: Optional rectangular coils specified as
            ((radius, height), winding_width, winding_height, casing_thickness).
            Dimensions are in cm. Each coil and its case are revolved with the
            reactor and named pf_coil_N and pf_coil_case_N. Coils must not
            overlap each other, the plasma, or extra shapes. Their rotation follows the reactor.
        extra_intersect_shapes: A list of extra shapes to intersect the reactor with. Defaults to [].
            The intersect shapes are also cut out of the layers, so they can split a
            layer or segment into numbered parts in the same way as extra_cut_shapes.
        colors: the colors to assign to the assembly parts. Defaults to {}.
            Each dictionary entry should be a key that matches the assembly part name
            (e.g. 'plasma', or 'layer_1') and a tuple of 3 or 4 floats between 0 and 1
            representing the RGB or RGBA values. For split parts, use the original
            name (for example, ``layer_3`` colors all ``layer_3_N`` parts).
        poloidal_build: optional poloidal segmentation of the layers after
            the plasma. A list with one entry per radial_build entry after the
            plasma, ordered from the plasma outwards. Entries are None for
            layers that are not segmented (and must be None for
            LayerType.GAP entries), otherwise a list of segments in the same
            format as radial_build entries: (paramak.LayerType.SOLID,
            arc_length, name) for a solid segment (the name is optional) or
            (paramak.LayerType.GAP, arc_length) for a gap that produces no
            solid. Arc lengths are measured along the plasma facing surface
            (the inner surface of the first solid layer after the plasma) for
            every layer, starting where the layer meets the centre column at
            the bottom and going along the bottom, up the outboard side and
            along the top back to the centre column. Each entry must sum to
            the arc length returned by paramak.spherical_poloidal_arc_length
            (within 0.1 percent). Cuts between segments are vertical along the
            top and bottom and follow the normal to the plasma surface on the
            outboard side, so layers given the same segments line up. Solid
            segments are named "<layer name>_<segment name>", unnamed solid
            segments are called "segment", and repeated names within a layer
            get a "_1", "_2" suffix. Defaults to None.
        toroidal_build: optional toroidal segmentation of the layers, for
            example into sectors separated by assembly gaps. A list with one
            entry per radial_build entry after the plasma, ordered from the
            plasma outwards, like poloidal_build. Entries are None for layers
            that are not segmented (and must be None for LayerType.GAP
            entries), otherwise a list of segments: (paramak.LayerType.SOLID,
            arc_length, name) for a sector (the name is optional) or
            (paramak.LayerType.GAP, width) for a gap. Arc lengths are measured
            around the plasma facing surface at the outboard midplane,
            starting at rotation_start_angle (the XZ plane by default) and
            going in the direction the reactor is revolved, and each entry
            must sum to the arc length returned by paramak.toroidal_arc_length
            (within 0.1 percent). Gaps are slots
            with parallel sides, so a gap has the same width at every radius.
            Sectors are named "<layer name>_<sector name>", or
            "<layer name>_<poloidal segment name>_<sector name>" when the
            layer also has a poloidal_build entry. Defaults to None.

    Returns:
        CadQuery.Assembly: A CadQuery Assembly object representing the spherical tokamak fusion reactor.
    """

    if extra_cut_shapes is None:
        extra_cut_shapes = []
    if extra_intersect_shapes is None:
        extra_intersect_shapes = []
    if colors is None:
        colors = {}

    validate_plasma_radial_build(radial_build, "radial_build")
    vertical_build = spherical_vertical_build_from_radial_build(radial_build, elongation)

    return spherical_tokamak(
        radial_build=radial_build,
        vertical_build=vertical_build,
        triangularity=triangularity,
        rotation_angle=rotation_angle,
        rotation_start_angle=rotation_start_angle,
        extra_cut_shapes=extra_cut_shapes,
        extra_intersect_shapes=extra_intersect_shapes,
        colors=colors,
        poloidal_build=poloidal_build,
        toroidal_build=toroidal_build,
        poloidal_field_coils=poloidal_field_coils,
    )


def spherical_tokamak(
    radial_build: Sequence[tuple[LayerType, float] | tuple[LayerType, float, str]],
    vertical_build: Sequence[tuple[LayerType, float] | tuple[LayerType, float, str]],
    triangularity: float = 0.55,
    rotation_angle: float = 180.0,
    extra_cut_shapes: Sequence[cq.Workplane] | None = None,
    extra_intersect_shapes: Sequence[cq.Workplane] | None = None,
    colors: dict | None = None,
    poloidal_build: SegmentBuild | None = None,
    toroidal_build: SegmentBuild | None = None,
    rotation_start_angle: float = 0.0,
    poloidal_field_coils: Sequence[tuple[tuple[float, float], float, float, float]] | None = None,
) -> Assembly:
    """Creates a spherical tokamak fusion reactor from a radial build and vertical build.

    Args:
        radial_build: sequence of tuples containing the radial build of the
            reactor. Each tuple should contain a LayerType, a float and the string is optional.
        vertical_build: sequence of tuples containing the vertical build of the
            reactor. Each tuple should contain a LayerType, a float and the string is optional.
            Entries are ordered from the top of the reactor to the bottom, so
            the entries before the plasma are above it. There must be at
            least one entry above and below the plasma for each radial_build
            entry after the plasma.
        triangularity: The triangularity of the plasma. Defaults to 0.55.
        rotation_angle: The rotation angle of the reactor in degrees. Defaults to 180.0.
        rotation_start_angle: The angle in degrees the reactor starts from, measured
            around the Z axis from the XZ plane in the direction the reactor is
            revolved, so the reactor covers rotation_start_angle to
            rotation_start_angle + rotation_angle. extra_cut_shapes and
            extra_intersect_shapes are used where they are and are not rotated.
            Must be between -360 and 360. Defaults to 0.
        extra_cut_shapes: A list of extra shapes to cut the reactor with. Defaults to [].
            When cutting splits a layer or segment into multiple solids, the parts
            are named "<original part name>_1", "<original part name>_2", and so on,
            numbered by height, then distance from the z axis, then angle around it.
            The vacuum remains one assembly part even if a cut leaves it with multiple solids.
        poloidal_field_coils: Optional rectangular coils specified as
            ((radius, height), winding_width, winding_height, casing_thickness).
            Dimensions are in cm. Coils and cases are named pf_coil_N and
            pf_coil_case_N and follow the reactor's rotation. They must not
            overlap each other, the plasma, or extra shapes.
        extra_intersect_shapes: A list of extra shapes to intersect the reactor with. Defaults to [].
            The intersect shapes are also cut out of the layers, so they can split a
            layer or segment into numbered parts in the same way as extra_cut_shapes.
        colors: the colors to assign to the assembly parts. Defaults to {}.
            Each dictionary entry should be a key that matches the assembly part name
            (e.g. 'plasma', or 'layer_1') and a tuple of 3 or 4 floats between 0 and 1
            representing the RGB or RGBA values. For split parts, use the original
            name (for example, ``layer_3`` colors all ``layer_3_N`` parts).
        poloidal_build: optional poloidal segmentation of the layers after
            the plasma. A list with one entry per radial_build entry after the
            plasma, ordered from the plasma outwards. Entries are None for
            layers that are not segmented (and must be None for
            LayerType.GAP entries), otherwise a list of segments in the same
            format as radial_build entries: (paramak.LayerType.SOLID,
            arc_length, name) for a solid segment (the name is optional) or
            (paramak.LayerType.GAP, arc_length) for a gap that produces no
            solid. Arc lengths are measured along the plasma facing surface
            (the inner surface of the first solid layer after the plasma) for
            every layer, starting where the layer meets the centre column at
            the bottom and going along the bottom, up the outboard side and
            along the top back to the centre column. Each entry must sum to
            the arc length returned by paramak.spherical_poloidal_arc_length
            (within 0.1 percent). Cuts between segments are vertical along the
            top and bottom and follow the normal to the plasma surface on the
            outboard side, so layers given the same segments line up. Solid
            segments are named "<layer name>_<segment name>", unnamed solid
            segments are called "segment", and repeated names within a layer
            get a "_1", "_2" suffix. Defaults to None.
        toroidal_build: optional toroidal segmentation of the layers, for
            example into sectors separated by assembly gaps. A list with one
            entry per radial_build entry after the plasma, ordered from the
            plasma outwards, like poloidal_build. Entries are None for layers
            that are not segmented (and must be None for LayerType.GAP
            entries), otherwise a list of segments: (paramak.LayerType.SOLID,
            arc_length, name) for a sector (the name is optional) or
            (paramak.LayerType.GAP, width) for a gap. Arc lengths are measured
            around the plasma facing surface at the outboard midplane,
            starting at rotation_start_angle (the XZ plane by default) and
            going in the direction the reactor is revolved, and each entry
            must sum to the arc length returned by paramak.toroidal_arc_length
            (within 0.1 percent). Gaps are slots
            with parallel sides, so a gap has the same width at every radius.
            Sectors are named "<layer name>_<sector name>", or
            "<layer name>_<poloidal segment name>_<sector name>" when the
            layer also has a poloidal_build entry. Defaults to None.

    Returns:
        CadQuery.Assembly: A CadQuery Assembly object representing the spherical tokamak fusion reactor.
    """

    if extra_cut_shapes is None:
        extra_cut_shapes = []
    if extra_intersect_shapes is None:
        extra_intersect_shapes = []
    if colors is None:
        colors = {}

    validate_plasma_radial_build(radial_build, "radial_build")
    validate_plasma_radial_build(vertical_build, "vertical_build")
    validate_build_lengths(radial_build, vertical_build, "spherical_tokamak()", inboard_layers=False)
    if not any(item[0] == LayerType.SOLID for item in radial_build[: get_plasma_index(radial_build)]):
        raise ValueError(
            "The radial_build for spherical_tokamak() needs at least one LayerType.SOLID before the "
            "LayerType.GAP next to the plasma, as the blanket layers are joined to the centre column."
        )
    validate_vertical_build_names(vertical_build, "spherical_tokamak()")
    validate_rotation_start_angle(rotation_start_angle)
    validate_rotation_angle(rotation_angle)

    major_radius, minor_radius, elongation = get_plasma_geometry(radial_build, vertical_build)
    blanket_rear_wall_end_height = sum([item[1] for item in vertical_build])

    column_profiles = center_column_profiles(radial_build, vertical_build)

    # the blanket layers are closed towards the Z axis and cut back to the
    # outer radius of the centre column
    blanket_cutting_cylinder = rectangle_face(
        0, sum_up_to_gap_before_plasma(radial_build), -blanket_rear_wall_end_height, blanket_rear_wall_end_height
    )

    # validated before the blanket layers are built so errors are raised quickly
    poloidal_segment_positions = None
    if poloidal_build is not None:
        poloidal_segment_positions = get_spherical_poloidal_build_segment_positions(
            poloidal_build, radial_build, vertical_build, triangularity, layer_count=len(column_profiles)
        )
    toroidal_sectors = None
    if toroidal_build is not None:
        toroidal_sectors = get_toroidal_build_sectors(
            toroidal_build, get_spherical_layer_pairs(radial_build, vertical_build), radial_build, rotation_angle
        )

    layer_profiles = spherical_blanket_layer_profiles(
        radial_build=radial_build,
        vertical_build=vertical_build,
        minor_radius=minor_radius,
        major_radius=major_radius,
        triangularity=triangularity,
        elongation=elongation,
        center_column=blanket_cutting_cylinder,
        layer_count=len(column_profiles),
        poloidal_segment_positions=poloidal_segment_positions,
    )
    plasma_profile = profile_face(
        plasma_simplified_points(
            major_radius=major_radius, minor_radius=minor_radius, elongation=elongation, triangularity=triangularity
        )
    )

    # the vacuum fills the space between the plasma, the centre column and the
    # first wall, the first solid layer after the plasma. The full first wall
    # is used, so the vacuum stops at the plasma facing surface even where
    # there are gaps between poloidal segments.
    first_wall = next(
        pair
        for pair in get_spherical_layer_pairs(radial_build, vertical_build, len(column_profiles))
        if pair["type"] == LayerType.SOLID
    )
    vacuum = vacuum_profile(
        [plasma_profile],
        [
            *spherical_layer_profile(
                first_wall, minor_radius, major_radius, triangularity, elongation, blanket_cutting_cylinder
            ),
            *(face for _, faces in column_profiles for face in faces),
        ],
    )

    # the parts are made from one cross section so that neighbours share
    # their faces, listed in the order that keeps any small overlap: the
    # centre column, the blanket layers from the plasma outwards, the plasma
    # and the vacuum
    profiles = (
        [faces for _, faces in column_profiles] + [faces for _, faces, _ in layer_profiles] + [[plasma_profile], vacuum]
    )
    coil_profiles = pf_coil_profiles(poloidal_field_coils, plasma_profile)
    cross_section = {name: faces for name, faces in coil_profiles}
    cross_section.update(enumerate(profiles))
    solids = revolve_cross_section(cross_section, rotation_angle)
    coils = [named_part(solids[name], name) for name, _ in coil_profiles]
    inner_radial_build = [named_part(solids[index], name) for index, (name, _) in enumerate(column_profiles)]
    blanket_layers = [
        named_part(solids[len(column_profiles) + index], name, layer_name)
        for index, (name, _, layer_name) in enumerate(layer_profiles)
    ]
    plasma = named_part(solids[len(profiles) - 2], "plasma")
    vacuum = named_part(solids[len(profiles) - 1], VACUUM_NAME)

    if toroidal_sectors is not None:
        blanket_layers = apply_toroidal_sectors_to_layers(
            blanket_layers,
            get_spherical_layer_pairs(radial_build, vertical_build, len(column_profiles)),
            toroidal_sectors,
            rotation_angle,
            4 * max(sum(item[1] for item in radial_build), blanket_rear_wall_end_height),
        )

    # the reactor is built from 0 degrees then moved to rotation_start_angle,
    # before the extra shapes are applied as they are given in their final position
    rotation = cq.Location(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), rotation_start_angle)
    coils = [moved_part(entry, rotation) for entry in coils]
    validate_pf_coil_extra_shapes(coils, [*extra_cut_shapes, *extra_intersect_shapes])
    plasma = moved_part(plasma, rotation)
    vacuum = moved_part(vacuum, rotation)
    inner_radial_build = [moved_part(entry, rotation) for entry in inner_radial_build]
    blanket_layers = [moved_part(entry, rotation) for entry in blanket_layers]

    cut_names, intersect_names, layer_names = get_assembly_names(
        extra_cut_shapes, extra_intersect_shapes, inner_radial_build, blanket_layers
    )

    validate_unique_assembly_names(
        [*(entry.name for entry in coils), *cut_names, *intersect_names, *layer_names, "plasma", VACUUM_NAME],
        "spherical_tokamak()",
    )

    my_assembly = Assembly()

    for entry in coils:
        my_assembly.add(entry, name=entry.name, color=cq.Color(*resolve_assembly_color(entry.name, None, colors)))

    for entry, name in zip(extra_cut_shapes, cut_names):
        if not isinstance(entry, cq.Workplane):
            raise TypeError(f"extra_cut_shapes should only contain cadquery Workplanes, not {type(entry)}")
        my_assembly.add(entry, name=name, color=cq.Color(*resolve_assembly_color(name, None, colors)))

    # builds up the intersect shapes
    segmented = poloidal_build is not None or toroidal_build is not None
    if len(extra_intersect_shapes) > 0:
        if not segmented:
            # makes a union of the the radial build to use as a base for the intersect shapes
            reactor_compound = inner_radial_build[0]
            for entry in inner_radial_build[1:] + blanket_layers:
                reactor_compound = reactor_compound.union(entry)

        # adds the extra intersect shapes to the assembly
        for index, (entry, name) in enumerate(zip(extra_intersect_shapes, intersect_names)):
            if not segmented:
                reactor_entry_intersection = entry.intersect(reactor_compound)
            else:
                # segments share many faces with their neighbours, which
                # makes fusing all the parts unreliable, so the shape is intersected
                # with each part and the pieces are kept together in a compound
                reactor_entry_intersection = intersect_with_each_part(entry, inner_radial_build + blanket_layers)
            # the cut shapes are parts of the assembly and the earlier intersect shapes have
            # already taken their share of the reactor, so both are removed to avoid overlaps
            reactor_entry_intersection = cut_with_shapes(
                reactor_entry_intersection, [*extra_cut_shapes, *extra_intersect_shapes[:index]]
            )
            my_assembly.add(reactor_entry_intersection, name=name, color=cq.Color(*resolve_assembly_color(name, None, colors)))

    # cut the core layers with any extra shapes (a no-op when there are none)
    cutters = extra_cut_shapes + extra_intersect_shapes
    radial_layer_names = []
    for entry, name in zip(inner_radial_build + blanket_layers, layer_names):
        # pieces of a segmented layer share the color of the layer they came from
        radial_layer_name = getattr(entry, "layer_name", name)
        if radial_layer_name not in radial_layer_names:
            radial_layer_names.append(radial_layer_name)
        color = resolve_assembly_color(
            name, radial_layer_names.index(radial_layer_name), colors, layer_name=radial_layer_name
        )
        for cutter in cutters:
            entry = entry.cut(cutter)
        my_assembly._add_split_solids(entry, name=name, color=cq.Color(*color), number_by_position=True)

    my_assembly.add(plasma, name="plasma", color=cq.Color(*resolve_assembly_color("plasma", None, colors)))
    # the extra cut shapes are added whole and can reach into the vacuum, the
    # extra intersect shapes only take parts of the layers. Keep the vacuum as
    # one semantic part even if a cutter gives it several solids.
    vacuum = named_part(cut_vacuum(vacuum.vals(), extra_cut_shapes, plasma), VACUUM_NAME)
    my_assembly.add(vacuum, name=VACUUM_NAME, color=cq.Color(*resolve_assembly_color(VACUUM_NAME, None, colors)))

    my_assembly.elongation = elongation
    my_assembly.triangularity = triangularity
    my_assembly.major_radius = major_radius
    my_assembly.minor_radius = minor_radius

    return my_assembly
