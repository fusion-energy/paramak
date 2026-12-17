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
    resolve_assembly_color,
    sum_before_after_plasma,
    validate_build_lengths,
    validate_plasma_radial_build,
    validate_rotation_angle,
    validate_rotation_start_angle,
    validate_unique_assembly_names,
    validate_vertical_build_names,
)
from ..workplanes.blanket_from_plasma import (
    blanket_from_plasma_points,
    offset_curve_coordinates,
    poloidal_arc_length_table,
)
from ..workplanes.plasma_simplified import plasma_simplified_points
from .assembly import Assembly
from .cross_section import moved_part, named_part, profile_face, rectangle_face, revolve_cross_section
from .poloidal import (
    SegmentBuild,
    get_poloidal_segment_angles,
    cut_with_shapes,
    intersect_with_each_part,
    resolve_vertical_build,
    validate_segment_build,
)
from .spherical_tokamak import get_plasma_value
from .toroidal import apply_toroidal_sectors_to_layers, get_toroidal_build_sectors
from .vacuum import VACUUM_NAME, cut_vacuum, vacuum_profile

def count_cylinder_layers(radial_build):
    before_plasma = 0
    after_plasma = 0
    found_plasma = False

    for item in radial_build:
        if item[0] == LayerType.PLASMA:
            found_plasma = True
        elif item[0] == LayerType.SOLID:
            if not found_plasma:
                before_plasma += 1
            else:
                after_plasma += 1

    return before_plasma - after_plasma


def center_column_profiles(radial_build, vertical_build):
    """Returns the (name, profile faces) of the centre column cylinders, the
    inboard solid layers that have no outboard partner. They reach from the
    bottom to the top of the vertical build."""
    profiles = []
    total_sum = 0
    layer_count = 0

    number_of_cylinder_layers = count_cylinder_layers(radial_build)
    # the vertical_build is ordered from the top, so the column goes from -below
    # the plasma to +above it, the same as the blanket layers
    _, below = sum_before_after_plasma(vertical_build)
    center_column_shield_height = sum(item[1] for item in vertical_build)

    for _, item in enumerate(radial_build):
        if item[0] == LayerType.PLASMA:
            break

        if item[0] == LayerType.GAP:
            total_sum += item[1]
            continue

        thickness = item[1]
        layer_count += 1

        if layer_count > number_of_cylinder_layers:
            break

        layer_name = get_layer_name(item, layer_count)
        face = rectangle_face(total_sum, total_sum + thickness, -below, -below + center_column_shield_height)
        profiles.append((layer_name, [face]))
        total_sum += thickness
    return profiles


def distance_to_plasma(radial_build, index):
    distance = 0
    for item in radial_build[index + 1 :]:
        if item[0] == LayerType.PLASMA:
            break
        distance += item[1]
    return distance


def get_layer_pairs(radial_build, vertical_build, layer_count=0):
    """Describes each inboard/outboard pair of layers, ordered from the plasma
    outwards. This is the ordering used by poloidal_build.

    Returns:
        list of dict: one entry per pair with the keys "type" (the LayerType
        of the outboard entry), "name" (None for GAP pairs), "offsets" and
        "thicknesses". The offsets and thicknesses are tuples of values at the
        outboard midplane, top, inboard midplane and bottom of the plasma.
    """
    plasma_index_rb = get_plasma_index(radial_build)
    plasma_index_vb = get_plasma_index(vertical_build)

    pairs = []
    cumulative_thickness_orb = 0
    cumulative_thickness_irb = 0
    cumulative_thickness_uvb = 0
    cumulative_thickness_lvb = 0

    for index_delta in range(1, len(radial_build) - plasma_index_rb):
        outer_entry = radial_build[plasma_index_rb + index_delta]
        inner_entry = radial_build[plasma_index_rb - index_delta]
        outer_layer_thickness = outer_entry[1]
        inner_layer_thickness = inner_entry[1]
        upper_layer_thickness = vertical_build[plasma_index_vb - index_delta][1]
        lower_layer_thickness = vertical_build[plasma_index_vb + index_delta][1]

        if outer_entry[0] == LayerType.GAP:
            layer_name = None
        else:
            layer_count += 1
            if len(inner_entry) == 3:
                layer_name = inner_entry[2]
            elif len(outer_entry) == 3:
                layer_name = outer_entry[2]
            else:
                layer_name = f"layer_{layer_count}"

        pairs.append(
            {
                "type": outer_entry[0],
                "name": layer_name,
                "offsets": (
                    cumulative_thickness_orb,
                    cumulative_thickness_uvb,
                    cumulative_thickness_irb,
                    cumulative_thickness_lvb,
                ),
                "thicknesses": (
                    outer_layer_thickness,
                    upper_layer_thickness,
                    inner_layer_thickness,
                    lower_layer_thickness,
                ),
            }
        )

        cumulative_thickness_orb += outer_layer_thickness
        cumulative_thickness_irb += inner_layer_thickness
        cumulative_thickness_uvb += upper_layer_thickness
        cumulative_thickness_lvb += lower_layer_thickness

    return pairs


def poloidal_profile(outer, upper, inner, lower):
    """Returns a function of poloidal angle (degrees, measured counter
    clockwise from the outboard midplane) that varies smoothly between the
    values at the outboard midplane, top, inboard midplane and bottom, so the
    layer has no corners where the radial and vertical builds differ. Used for
    the thickness and offset of every layer."""

    return smooth_profile([0, 90, 180, 270, 360], [outer, upper, inner, lower, outer], period=360)


def layer_profile(pair, minor_radius, major_radius, triangularity, elongation):
    """Returns the profile faces of the full (unsegmented) layer of a layer
    pair, made from an outboard and an inboard half."""
    thickness = poloidal_profile(*pair["thicknesses"])
    offset = poloidal_profile(*pair["offsets"])
    halves = [
        profile_face(
            blanket_from_plasma_points(
                minor_radius=minor_radius,
                major_radius=major_radius,
                triangularity=triangularity,
                elongation=elongation,
                thickness=thickness,
                offset_from_plasma=offset,
                start_angle=start_angle,
                stop_angle=stop_angle,
                allow_overlapping_shape=True,
            )
        )
        for start_angle, stop_angle in ((90, -90), (-90, -270))
    ]
    return halves[0].fuse(halves[1]).clean().Faces()


def poloidal_segment_profiles(pair, segment_angles, minor_radius, major_radius, triangularity, elongation):
    """Returns the (name, profile faces) of each poloidal segment of a layer
    pair.

    Each segment is cut out of the profile of the full layer, so its edges
    are the edges of the full layer and line up with the neighbouring layers.
    """
    layer = layer_profile(pair, minor_radius, major_radius, triangularity, elongation)

    # a single segment covering the whole loop is the full layer
    if len(segment_angles) == 1 and segment_angles[0][2] - segment_angles[0][1] >= 360.0 - 1e-9:
        return [(f"{pair['name']}_{segment_angles[0][0]}", layer)]

    offset = poloidal_profile(*pair["offsets"])
    thickness = poloidal_profile(*pair["thicknesses"])
    # the cutting regions extend past the inner and outer surfaces of the layer
    margin = 0.05 * minor_radius

    layer_compound = cq.Compound.makeCompound(layer)
    profiles = []
    for segment_name, start_angle, stop_angle in segment_angles:
        # the sides of the cutting region follow the normal to the plasma surface
        # at the start and stop angles, the same direction the layers are offset in
        thetas = np.linspace(start_angle, stop_angle, max(10, math.ceil(400 * (stop_angle - start_angle) / 360)))
        inner_r, inner_z = offset_curve_coordinates(
            major_radius, minor_radius, triangularity, elongation, 0.0, thetas, offset(thetas) - margin
        )
        outer_r, outer_z = offset_curve_coordinates(
            major_radius,
            minor_radius,
            triangularity,
            elongation,
            0.0,
            thetas[::-1],
            offset(thetas[::-1]) + thickness(thetas[::-1]) + margin,
        )
        # the region must not cross the axis it is revolved around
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


def blanket_layer_profiles(
    radial_build,
    vertical_build,
    minor_radius,
    major_radius,
    triangularity,
    elongation,
    layer_count=0,
    poloidal_segment_angles=None,
):
    """Returns (name, profile faces, layer name) for each solid layer after
    the plasma, or for each of its poloidal segments. The layer name is the
    radial layer the profile came from."""
    pairs = get_layer_pairs(radial_build, vertical_build, layer_count)
    if poloidal_segment_angles is None:
        poloidal_segment_angles = [None] * len(pairs)

    profiles = []
    for pair, segment_angles in zip(pairs, poloidal_segment_angles):
        if pair["type"] != LayerType.SOLID:
            continue
        if segment_angles is not None:
            pair_profiles = poloidal_segment_profiles(
                pair, segment_angles, minor_radius, major_radius, triangularity, elongation
            )
        else:
            pair_profiles = [(pair["name"], layer_profile(pair, minor_radius, major_radius, triangularity, elongation))]
        profiles.extend((name, faces, pair["name"]) for name, faces in pair_profiles)
    return profiles


def vertical_build_from_radial_build(radial_build, elongation):
    """Makes the vertical build used by tokamak_from_plasma, where the layers
    above and below the plasma have the same thickness as the inboard layers."""
    minor_radius = get_plasma_value(radial_build) / 2

    # make vertical build from inner radial build
    pi = get_plasma_index(radial_build)
    rbi = len(radial_build) - 1 - pi  # number of unique entries in outer or inner radial build
    # drop any layer names, they are only supported in radial_build not vertical_build
    upper_vertical_build = [(item[0], item[1]) for item in radial_build[pi - rbi : pi][::-1]]  # get the inner radial build

    plasma_height = 2 * minor_radius * elongation
    # slice operation reverses the list and removes the last value to avoid two plasmas
    return upper_vertical_build[::-1] + [(LayerType.PLASMA, plasma_height)] + upper_vertical_build


def get_reference_arc_length_table(radial_build, vertical_build, triangularity):
    """Returns the (angles, cumulative arc lengths) table of the reference
    surface that poloidal_build arc lengths are measured on. This is the
    plasma facing surface, the inner surface of the first solid layer after
    the plasma."""
    for pair in get_layer_pairs(radial_build, vertical_build):
        if pair["type"] == LayerType.SOLID:
            major_radius, minor_radius, elongation = get_plasma_geometry(radial_build, vertical_build)
            return poloidal_arc_length_table(
                major_radius=major_radius,
                minor_radius=minor_radius,
                triangularity=triangularity,
                elongation=elongation,
                offset=poloidal_profile(*pair["offsets"]),
            )
    raise ValueError("The radial_build has no LayerType.SOLID entries after the plasma to segment.")


def get_poloidal_build_segment_angles(
    poloidal_build, radial_build, vertical_build, triangularity, layer_count=0
):
    """Validates poloidal_build and converts the segment arc lengths into
    poloidal angles for each layer pair. All arc lengths are measured on the
    same reference surface, so layers with the same segments line up."""
    pairs = get_layer_pairs(radial_build, vertical_build, layer_count)
    validate_segment_build(poloidal_build, pairs)
    if all(segments is None for segments in poloidal_build):
        return list(poloidal_build)

    arc_thetas, arc_lengths = get_reference_arc_length_table(radial_build, vertical_build, triangularity)
    return [
        None if segments is None else get_poloidal_segment_angles(segments, arc_thetas, arc_lengths, index, "poloidal_arc_length")
        for index, segments in enumerate(poloidal_build)
    ]


def poloidal_arc_length(
    radial_build: Sequence[tuple[LayerType, float] | tuple[LayerType, float, str]],
    elongation: float | None = None,
    triangularity: float = 0.55,
    vertical_build: Sequence[tuple[LayerType, float]] | None = None,
) -> float:
    """Returns the poloidal arc length that the segments in a poloidal_build
    must sum to.

    The arc length is measured around the full poloidal loop of the plasma
    facing surface, which is the inner surface of the first solid layer after
    the plasma. All poloidal_build entries are measured on this surface, so
    layers given the same segments line up.

    Args:
        radial_build: the radial build of the reactor, as passed to
            tokamak_from_plasma or tokamak.
        elongation: the elongation of the plasma, as passed to
            tokamak_from_plasma. Defaults to 2.0. Must not be set when a
            vertical_build is provided, as the elongation is then calculated
            from the builds.
        triangularity: the triangularity of the plasma. Defaults to 0.55.
        vertical_build: the vertical build of the reactor, as passed to
            tokamak. Leave as None for tokamak_from_plasma.

    Returns:
        float: the poloidal arc length of the plasma facing surface.
    """
    vertical_build = resolve_vertical_build(
        radial_build, elongation, vertical_build, vertical_build_from_radial_build
    )
    _, arc_lengths = get_reference_arc_length_table(radial_build, vertical_build, triangularity)
    return float(arc_lengths[-1])


def tokamak_from_plasma(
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
) -> Assembly:
    """
    Creates a tokamak fusion reactor from a radial build and plasma parameters.

    Args:
        radial_build: sequence of tuples containing the radial build of the
            reactor. Each tuple should contain a LayerType, a float and a string.
        elongation: The elongation of the plasma. Defaults to 2.0.
        triangularity: The triangularity of the plasma. Defaults to 0.55.
        rotation_angle: The rotation angle of the plasma. Defaults to 180.0.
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
        extra_intersect_shapes: A list of extra shapes to intersect the reactor with. Defaults to [].
            The intersect shapes are also cut out of the layers, so they can split a
            layer or segment into numbered parts in the same way as extra_cut_shapes.
        colors (dict, optional): the colors to assign to the assembly parts. Defaults to {}.
            Each dictionary entry should be a key that matches the assembly part name
            (e.g. 'plasma', or 'layer_1') and a tuple of 3 or 4 floats between 0 and 1
            representing the RGB or RGBA values. For split parts, use the original
            name (for example, ``layer_3`` colors all ``layer_3_N`` parts).
        poloidal_build: optional poloidal segmentation of the layers. A list
            with one entry per radial_build entry after the plasma, ordered
            from the plasma outwards, so each entry covers the matching
            inboard and outboard layer pair. Entries are None for layers that
            are not segmented (and must be None for LayerType.GAP entries),
            otherwise a list of segments in the same format as radial_build
            entries: (paramak.LayerType.SOLID, arc_length, name) for a solid
            segment (the name is optional) or (paramak.LayerType.GAP,
            arc_length) for a gap that produces no solid. Arc lengths are
            measured along the plasma facing surface (the inner surface of
            the first solid layer after the plasma) for every layer, starting
            at the outboard midplane and proceeding counter clockwise
            (upwards on the outboard side). Each entry must sum to the arc
            length returned by paramak.poloidal_arc_length (within 0.1
            percent). Cuts between segments follow the normal to the plasma
            surface, so layers given the same segments line up. Solid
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
        CadQuery.Assembly: A CadQuery Assembly object representing the tokamak fusion reactor.
    """

    if extra_cut_shapes is None:
        extra_cut_shapes = []
    if extra_intersect_shapes is None:
        extra_intersect_shapes = []
    if colors is None:
        colors = {}

    validate_plasma_radial_build(radial_build, "radial_build")
    # the vertical build is made from the inboard radial build
    validate_build_lengths(radial_build, radial_build, "tokamak_from_plasma()")
    vertical_build = vertical_build_from_radial_build(radial_build, elongation)

    return tokamak(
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
    )


def tokamak(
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
) -> Assembly:
    """
    Creates a tokamak fusion reactor from a radial and vertical build.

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
        rotation_angle: The rotation angle of the plasma. Defaults to 180.0.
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
        extra_intersect_shapes: A list of extra shapes to intersect the reactor with. Defaults to [].
            The intersect shapes are also cut out of the layers, so they can split a
            layer or segment into numbered parts in the same way as extra_cut_shapes.
        colors (dict, optional): the colors to assign to the assembly parts. Defaults to {}.
            Each dictionary entry should be a key that matches the assembly part name
            (e.g. 'plasma', or 'layer_1') and a tuple of 3 or 4 floats between 0 and 1
            representing the RGB or RGBA values. For split parts, use the original
            name (for example, ``layer_3`` colors all ``layer_3_N`` parts).
        poloidal_build: optional poloidal segmentation of the layers. A list
            with one entry per radial_build entry after the plasma, ordered
            from the plasma outwards, so each entry covers the matching
            inboard and outboard layer pair. Entries are None for layers that
            are not segmented (and must be None for LayerType.GAP entries),
            otherwise a list of segments in the same format as radial_build
            entries: (paramak.LayerType.SOLID, arc_length, name) for a solid
            segment (the name is optional) or (paramak.LayerType.GAP,
            arc_length) for a gap that produces no solid. Arc lengths are
            measured along the plasma facing surface (the inner surface of
            the first solid layer after the plasma) for every layer, starting
            at the outboard midplane and proceeding counter clockwise
            (upwards on the outboard side). Each entry must sum to the arc
            length returned by paramak.poloidal_arc_length (within 0.1
            percent). Cuts between segments follow the normal to the plasma
            surface, so layers given the same segments line up. Solid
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
        CadQuery.Assembly: A CadQuery Assembly object representing the tokamak fusion reactor.
    """

    if extra_cut_shapes is None:
        extra_cut_shapes = []
    if extra_intersect_shapes is None:
        extra_intersect_shapes = []
    if colors is None:
        colors = {}

    validate_plasma_radial_build(radial_build, "radial_build")
    validate_plasma_radial_build(vertical_build, "vertical_build")
    validate_build_lengths(radial_build, vertical_build, "tokamak()")
    validate_vertical_build_names(vertical_build, "tokamak()")
    validate_rotation_start_angle(rotation_start_angle)
    validate_rotation_angle(rotation_angle)

    major_radius, minor_radius, elongation = get_plasma_geometry(radial_build, vertical_build)
    blanket_rear_wall_end_height = sum([item[1] for item in vertical_build])

    column_profiles = center_column_profiles(radial_build, vertical_build)

    # validated before the blanket layers are built so errors are raised quickly
    poloidal_segment_angles = None
    if poloidal_build is not None:
        poloidal_segment_angles = get_poloidal_build_segment_angles(
            poloidal_build, radial_build, vertical_build, triangularity, layer_count=len(column_profiles)
        )
    toroidal_sectors = None
    if toroidal_build is not None:
        toroidal_sectors = get_toroidal_build_sectors(
            toroidal_build, get_layer_pairs(radial_build, vertical_build), radial_build, rotation_angle
        )

    layer_profiles = blanket_layer_profiles(
        radial_build=radial_build,
        vertical_build=vertical_build,
        minor_radius=minor_radius,
        major_radius=major_radius,
        triangularity=triangularity,
        elongation=elongation,
        layer_count=len(column_profiles),
        poloidal_segment_angles=poloidal_segment_angles,
    )
    plasma_profile = profile_face(
        plasma_simplified_points(
            major_radius=major_radius, minor_radius=minor_radius, elongation=elongation, triangularity=triangularity
        )
    )

    # the vacuum fills the space between the plasma and the first wall, the
    # first solid layer after the plasma. The full first wall is used, so the
    # vacuum stops at the plasma facing surface even where there are gaps
    # between poloidal segments.
    first_wall = next(
        pair
        for pair in get_layer_pairs(radial_build, vertical_build, len(column_profiles))
        if pair["type"] == LayerType.SOLID
    )
    vacuum_2d = vacuum_profile(
        [plasma_profile], layer_profile(first_wall, minor_radius, major_radius, triangularity, elongation)
    )

    # the parts are made from one cross section so that neighbours share
    # their faces, listed in the order that keeps any small overlap: the
    # centre column, the blanket layers from the plasma outwards, the plasma
    # and the vacuum
    profiles = (
        [faces for _, faces in column_profiles] + [faces for _, faces, _ in layer_profiles] + [[plasma_profile], vacuum_2d]
    )
    solids = revolve_cross_section(dict(enumerate(profiles)), rotation_angle)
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
            get_layer_pairs(radial_build, vertical_build, len(column_profiles)),
            toroidal_sectors,
            rotation_angle,
            4 * max(sum(item[1] for item in radial_build), blanket_rear_wall_end_height),
        )

    # the reactor is built from 0 degrees then moved to rotation_start_angle,
    # before the extra shapes are applied as they are given in their final position
    rotation = cq.Location(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), rotation_start_angle)
    plasma = moved_part(plasma, rotation)
    vacuum = moved_part(vacuum, rotation)
    inner_radial_build = [moved_part(entry, rotation) for entry in inner_radial_build]
    blanket_layers = [moved_part(entry, rotation) for entry in blanket_layers]

    cut_names, intersect_names, layer_names = get_assembly_names(
        extra_cut_shapes, extra_intersect_shapes, inner_radial_build, blanket_layers
    )

    validate_unique_assembly_names([*cut_names, *intersect_names, *layer_names, "plasma", VACUUM_NAME], "tokamak()")

    my_assembly = Assembly()

    for entry, name in zip(extra_cut_shapes, cut_names):
        if not isinstance(entry, cq.Workplane):
            raise TypeError(f"extra_cut_shapes should only contain cadquery Workplanes, not {type(entry)}")
        my_assembly.add(entry, name=name, color=cq.Color(*resolve_assembly_color(name, None, colors)))

    # builds up the intersect shapes
    segmented = poloidal_build is not None or toroidal_build is not None
    if len(extra_intersect_shapes) > 0:
        if not segmented:
            # makes a union of the the radial build to use as a base for the intersect shapes
            # there may be no centre column cylinders, so all the parts are used
            all_parts = inner_radial_build + blanket_layers
            reactor_compound = all_parts[0]
            for entry in all_parts[1:]:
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
    pairs = get_layer_pairs(radial_build, vertical_build, len(column_profiles))
    layer_name_to_pair_index = {pair["name"]: index for index, pair in enumerate(pairs) if pair["type"] == LayerType.SOLID}
    column_name_set = {name for name, _ in column_profiles}
    center_column_names = set()
    protected_names = set(cut_names) | set(intersect_names) | {"plasma", VACUUM_NAME}
    part_pair_indices = {}
    part_2d = {}
    track_2d = not extra_cut_shapes and not extra_intersect_shapes and toroidal_build is None

    cutters = extra_cut_shapes + extra_intersect_shapes
    radial_layer_names = []
    for index, (entry, name) in enumerate(zip(inner_radial_build + blanket_layers, layer_names)):
        # pieces of a segmented layer share the color of the layer they came from
        radial_layer_name = getattr(entry, "layer_name", name)
        if radial_layer_name not in radial_layer_names:
            radial_layer_names.append(radial_layer_name)
        color = resolve_assembly_color(
            name, radial_layer_names.index(radial_layer_name), colors, layer_name=radial_layer_name
        )
        for cutter in cutters:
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
                part_2d[next(iter(added_names))] = list(layer_profiles[blanket_index][1])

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
    my_assembly._tokamak_build = {
        "reactor_type": "tokamak",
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
