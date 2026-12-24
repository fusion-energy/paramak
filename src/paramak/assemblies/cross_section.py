"""Builds the axisymmetric parts of a reactor from one 2D cross section.

Each part is described by its profile, one or more faces in the XZ plane (R
along X, Z up). The profiles of all the parts are split against each other in
one go, so where two parts touch they share the same edges. The whole cross
section is then revolved around the Z axis in one operation, which turns each
shared edge into a face shared by the solids on either side of it.

Neighbouring parts therefore share their faces exactly, rather than having
separately made faces that only coincide. DAGMC needs shared faces, and when
they are only coincident they have to be found and matched by imprinting,
which does not work for every surface (for example a face made separately
from the plasma surface leaves a zero volume solid when imprinted).
"""

from __future__ import annotations

import math

import cadquery as cq
from OCP.BOPAlgo import BOPAlgo_Builder
from OCP.BRep import BRep_Builder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeRevol
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt
from OCP.ShapeUpgrade import ShapeUpgrade_ShapeDivideClosedEdges
from OCP.TopoDS import TopoDS_Compound, TopoDS_Iterator

from ..utils import create_wire_workplane_from_points
from .poloidal import bounding_boxes_overlap


def profile_face(points) -> cq.Face:
    """Returns a face in the XZ plane from a closed profile of
    (R, Z, connection) points, with the first point repeated at the end, as
    used by create_wire_workplane_from_points. Every face is given the same
    orientation, so the profiles split against each other consistently."""
    wire = create_wire_workplane_from_points(points=points, plane="XZ").val()
    face = cq.Face.makeFromWires(wire)
    if face.normalAt().y < 0:
        face = cq.Face(face.wrapped.Reversed())
    return face


def rectangle_face(r_min: float, r_max: float, z_min: float, z_max: float) -> cq.Face:
    """Returns a rectangular profile in the XZ plane."""
    corners = [(r_min, z_max), (r_max, z_max), (r_max, z_min), (r_min, z_min)]
    return profile_face([(r, z, "straight") for r, z in corners + corners[:1]])


def axisymmetric_part(
    faces: list[cq.Face], name: str, color, rotation_angle: float, rotation_start_angle: float
) -> cq.Workplane:
    """Revolves profile faces in the XZ plane around the Z axis and returns
    the solid as a Workplane that keeps the faces and the angles.

    The reactor builders take a shape with a profile and the same
    rotation_angle and rotation_start_angle as the reactor out of
    extra_cut_shapes, and revolve its profile with the rest of their cross
    section instead, so it shares faces with the parts it touches. The profile
    is not used once the shape is moved or changed by a CadQuery operation,
    so it is then cut from the reactor in 3D like any other extra cut shape.

    Args:
        faces: the profile faces in the XZ plane.
        name: the name of the part.
        color: the RGB(A) color of the part.
        rotation_angle: the angle in degrees to revolve by.
        rotation_start_angle: the angle in degrees the revolution starts from,
            measured around the Z axis from the XZ plane.
    """
    part = named_part(revolve_cross_section({name: faces}, rotation_angle, rotation_start_angle)[name], name)
    part.color = color
    part._xz_profile = list(faces)
    part._revolution = (rotation_angle, rotation_start_angle)
    part._revolved_shapes = list(part.vals())
    return part


def _xz_profile(shape) -> list[cq.Face] | None:
    """Returns the profile faces a shape was revolved from, or None if it was
    not made by axisymmetric_part. Workplane.add changes a Workplane in place,
    so the profile is only used while the shape still holds just the solids
    that were revolved from it."""
    faces = getattr(shape, "_xz_profile", None)
    if faces is None:
        return None
    current, revolved = shape.vals(), shape._revolved_shapes
    if len(current) != len(revolved) or any(a is not b for a, b in zip(current, revolved)):
        return None
    return faces


def _revolved_like_reactor(shape, rotation_angle: float, rotation_start_angle: float) -> bool:
    """Whether a shape was revolved by the same angles as the reactor, so its
    profile can be revolved with the reactor cross section."""
    angle, start = shape._revolution
    if not math.isclose(angle, rotation_angle, abs_tol=1e-9):
        return False
    # a full revolution covers every start angle
    return rotation_angle >= 360 or math.isclose(math.remainder(start - rotation_start_angle, 360), 0, abs_tol=1e-9)


def _extra_cut_shape_key(index: int) -> str:
    return f"extra_cut_shapes[{index}]"


def _describe_extra_cut_shape(shape, index: int) -> str:
    name = getattr(shape, "name", None)
    return f"{_extra_cut_shape_key(index)} ({name})" if name else _extra_cut_shape_key(index)


def extra_cut_profiles(
    extra_cut_shapes, plasma_profile: cq.Face, rotation_angle: float, rotation_start_angle: float
) -> dict[str, list[cq.Face]]:
    """Returns the profiles of the extra cut shapes made by revolving one,
    such as poloidal_field_coil() and poloidal_field_coil_case(), that have
    the same rotation_angle and rotation_start_angle as the reactor, keyed by
    their place in extra_cut_shapes. A shape revolved by other angles is left
    out and cut from the reactor in 3D as it was made.
    Listed before the other parts in revolve_cross_section, the profiles keep
    any overlap with the layers, the centre column and the vacuum, which are
    cut back to them.

    Raises:
        TypeError: if an extra cut shape is not a Workplane.
        ValueError: if a profile overlaps the plasma or another profile, as
            the plasma and the coils are added whole.
    """
    profiles = {}
    regions = []
    for index, shape in enumerate(extra_cut_shapes):
        if not isinstance(shape, cq.Workplane):
            raise TypeError(f"extra_cut_shapes should only contain cadquery Workplanes, not {type(shape)}")
        faces = _xz_profile(shape)
        if faces is None or not _revolved_like_reactor(shape, rotation_angle, rotation_start_angle):
            continue
        description = _describe_extra_cut_shape(shape, index)
        region = cq.Compound.makeCompound(faces)
        if region.intersect(plasma_profile).Area() > 1e-6:
            raise ValueError(f"{description} overlaps the plasma.")
        for other_description, other_region in regions:
            if region.intersect(other_region).Area() > 1e-6:
                raise ValueError(f"{description} overlaps {other_description}.")
        regions.append((description, region))
        profiles[_extra_cut_shape_key(index)] = list(faces)
    return profiles


def place_extra_cut_shapes(extra_cut_shapes, solids, location: cq.Location, plasma: cq.Workplane):
    """Swaps each extra cut shape that was revolved with the cross section
    for its solids from it, moved by location.

    Returns:
        the extra cut shapes, to add to the assembly, and the ones that were
        not revolved with the cross section, which are still cut from the
        reactor in 3D.

    Raises:
        ValueError: if a coil (a shape with a profile) overlaps the plasma or
            another extra cut shape, as they are all added whole. The coils
            revolved with the cross section were already checked against the
            plasma and each other by extra_cut_profiles.
    """
    placed, cutters, coils, others = [], [], [], []
    for index, shape in enumerate(extra_cut_shapes):
        key = _extra_cut_shape_key(index)
        in_cross_section = key in solids
        if in_cross_section:
            part = moved_part(named_part(solids[key], getattr(shape, "name", None)), location)
        else:
            part = shape
            cutters.append(shape)
        placed.append(part)
        values = [value for value in part.vals() if isinstance(value, cq.Shape)]
        entry = (_describe_extra_cut_shape(shape, index), values, in_cross_section)
        if in_cross_section or _xz_profile(shape) is not None:
            coils.append(entry)
        else:
            others.append(entry)

    for index, (description, values, in_cross_section) in enumerate(coils):
        if not in_cross_section and _overlap(values, plasma.vals()):
            raise ValueError(f"{description} overlaps the plasma.")
        for other_description, other_values, other_in_cross_section in coils[:index]:
            if not (in_cross_section and other_in_cross_section) and _overlap(values, other_values):
                raise ValueError(f"{description} overlaps {other_description}.")
        for other_description, other_values, _ in others:
            if _overlap(other_values, values):
                raise ValueError(f"{other_description} overlaps {description}.")
    return placed, cutters


def _overlap(first, second) -> bool:
    """Whether any of the first shapes share volume with any of the second."""
    return any(
        bounding_boxes_overlap(a.BoundingBox(), b.BoundingBox()) and a.intersect(b).Volume() > 1e-6
        for a in first
        for b in second
    )


def _compound(shapes) -> TopoDS_Compound:
    compound = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(compound)
    for shape in shapes:
        builder.Add(compound, shape)
    return compound


def _children(shape) -> list:
    iterator = TopoDS_Iterator(shape)
    children = []
    while iterator.More():
        children.append(iterator.Value())
        iterator.Next()
    return children


def _area(faces) -> float:
    return sum(face.Area() for face in faces)


def _split(names, faces):
    """Splits the faces against each other with a general fuse.

    Returns the pieces in order with the name of the part each belongs to,
    and the pairs of parts (earlier, later) whose profiles overlap. A piece
    in an overlap is given to the part listed first."""
    if len(faces) == 1:
        return [faces[0].wrapped], [names[0]], set()
    builder = BOPAlgo_Builder()
    for face in faces:
        builder.AddArgument(face.wrapped)
    builder.Perform()
    if builder.HasErrors():
        raise RuntimeError("Splitting the 2D profiles of the reactor parts against each other failed.")
    pieces, owners, overlaps = [], [], set()
    for name, face in zip(names, faces):
        if builder.IsDeleted(face.wrapped):
            continue
        modified = builder.Modified(face.wrapped)
        for piece in list(modified) if modified.Size() else [face.wrapped]:
            earlier = next((i for i, other in enumerate(pieces) if piece.IsSame(other)), None)
            if earlier is None:
                pieces.append(piece)
                owners.append(name)
            elif owners[earlier] != name:
                overlaps.add((owners[earlier], name))
    return pieces, owners, overlaps


def revolve_cross_section(
    parts: dict[str, list[cq.Face]], rotation_angle: float, rotation_start_angle: float = 0.0
) -> dict[str, list[cq.Solid]]:
    """Revolves the profiles of the parts together, so neighbouring parts
    share their faces.

    Args:
        parts: the faces of the profile of each part in the XZ plane, keyed
            by part name. Where two profiles overlap, the part listed first
            keeps the overlap and it is cut from the later part.
        rotation_angle: the angle in degrees to revolve the profiles by,
            around the Z axis.
        rotation_start_angle: the angle in degrees the revolution starts
            from, measured around the Z axis from the XZ plane.

    Returns:
        the solids of each part, keyed by part name.
    """
    parts = {name: list(faces) for name, faces in parts.items()}

    def flatten():
        names = [name for name, faces in parts.items() for _ in faces]
        faces = [face for faces in parts.values() for face in faces]
        return names, faces

    pieces, owners, overlaps = _split(*flatten())
    if overlaps:
        # the profiles were made separately and can overlap slightly, for
        # example where a curved layer meets a straight centre column, so the
        # overlap is cut from the later part and the profiles split again
        for earlier, later in overlaps:
            cutter = cq.Compound.makeCompound(parts[earlier])
            remaining = cq.Compound.makeCompound(parts[later]).cut(cutter).Faces()
            if _area(remaining) <= 0:
                raise ValueError(f"The profile of {later} lies inside the profile of {earlier}.")
            parts[later] = remaining
        pieces, owners, overlaps = _split(*flatten())
        if overlaps:
            raise RuntimeError(f"The 2D profiles of these parts still overlap: {sorted(overlaps, key=str)}")

    compound = _compound(pieces)
    if rotation_angle >= 360:
        # a closed edge, such as the plasma outline, revolved through 360
        # degrees gives a surface that is periodic in both directions, which
        # can not be meshed, so closed edges are split in two. This is done on
        # the whole compound so the edges stay shared.
        divider = ShapeUpgrade_ShapeDivideClosedEdges(compound)
        divider.SetNbSplitPoints(1)
        divider.Perform()
        compound = divider.Result()
    revolved_faces = _children(compound)
    for piece, face in zip(pieces, revolved_faces):
        # the pieces keep their order, which is how the solids are matched
        # to their parts, this checks it
        before, after = cq.Shape.cast(piece).BoundingBox(), cq.Shape.cast(face).BoundingBox()
        if any(abs(getattr(before, a) - getattr(after, a)) > 1e-6 for a in ("xmin", "xmax", "zmin", "zmax")):
            raise RuntimeError("The 2D profiles changed order while splitting closed edges.")

    axis = gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1))
    revolved = BRepPrimAPI_MakeRevol(compound, axis, math.radians(min(rotation_angle, 360.0)), False).Shape()
    solids = _children(revolved)
    if len(solids) != len(pieces):
        raise RuntimeError(f"Revolving {len(pieces)} profiles gave {len(solids)} solids.")

    # a location keeps the shared faces shared, rotating each solid would copy them
    rotation = cq.Location(cq.Vector(0, 0, 0), cq.Vector(0, 0, 1), rotation_start_angle)
    result = {name: [] for name in parts}
    for name, solid in zip(owners, solids):
        result[name].append(cq.Solid(solid).moved(rotation))
    return result


def named_part(solids, name, layer_name=None):
    """Returns a Workplane holding the solids of a part, with the name and
    layer_name attributes that paramak sets on the parts of a reactor."""
    part = cq.Workplane("XY").add(solids[0] if len(solids) == 1 else cq.Compound.makeCompound(solids))
    part.name = name
    if layer_name is not None:
        part.layer_name = layer_name
    return part


def moved_part(part, location):
    """Moves a part by a location, keeping its name and layer_name. Moving
    keeps the faces it shares with its neighbours, rotating would copy them."""
    moved = cq.Workplane("XY").add([shape.moved(location) for shape in part.vals()])
    for attribute in ("name", "layer_name"):
        if hasattr(part, attribute):
            setattr(moved, attribute, getattr(part, attribute))
    return moved
