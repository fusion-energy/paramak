from __future__ import annotations

import cadquery as cq

from ..assemblies.cross_section import axisymmetric_part, rectangle_face
from ..utils import validate_number, validate_positive, validate_rotation_angle, validate_rotation_start_angle


def poloidal_field_coil_case(
    coil_height: float,
    coil_width: float,
    casing_thickness: float,
    center_point: tuple[float, float],
    name: str = "poloidal_field_coil_case",
    color: tuple[float, float, float, float | None] = (1.0, 1.0, 0.498),
    rotation_angle: float = 180.0,
    rotation_start_angle: float = 0.0,
) -> cq.Workplane:
    """Constant thickness casing for a rectangular poloidal field coil,
    revolved around the Z axis.

    Passed in extra_cut_shapes to tokamak(), tokamak_from_plasma(),
    spherical_tokamak() or spherical_tokamak_from_plasma() with the same
    rotation_angle and rotation_start_angle as the reactor, the case is built
    from its profile with the rest of the reactor cross section, so it shares
    faces with its coil and the layers it touches. Revolved by other angles, or
    moved or changed after it is made, it is cut from the reactor in 3D as
    it is.

    Args:
        coil_height: the vertical (z axis) height of the coil inside the
            case (cm).
        coil_width: the horizontal (x axis) width of the coil inside the
            case (cm).
        casing_thickness: the thickness of the coil casing (cm).
        center_point: the center of the coil (x,z) values (cm).
        name: the name of the case in a reactor, numbered by its place in
            extra_cut_shapes. Defaults to "poloidal_field_coil_case".
        color: the RGB(A) color of the case.
        rotation_angle: the angle in degrees the case is revolved by. Defaults
            to 180, the same as the reactors.
        rotation_start_angle: the angle in degrees the revolution starts from,
            measured around the Z axis from the XZ plane. The case covers
            rotation_start_angle to rotation_start_angle + rotation_angle.
            Defaults to 0.

    Returns:
        the revolved case.
    """
    validate_positive(casing_thickness, "casing_thickness")
    validate_rotation_angle(rotation_angle)
    validate_rotation_start_angle(rotation_start_angle)
    validate_positive(coil_height, "coil_height")
    validate_positive(coil_width, "coil_width")
    r, z = center_point
    validate_number(r, "center_point x")
    validate_number(z, "center_point z")
    half_width = coil_width / 2 + casing_thickness
    half_height = coil_height / 2 + casing_thickness
    if r - half_width < 0:
        raise ValueError(
            f"The poloidal field coil case crosses the Z axis, its inner radius "
            f"center_point[0] - coil_width / 2 - casing_thickness is {r - half_width}."
        )
    coil = rectangle_face(r - coil_width / 2, r + coil_width / 2, z - coil_height / 2, z + coil_height / 2)
    outer = rectangle_face(r - half_width, r + half_width, z - half_height, z + half_height)
    return axisymmetric_part(outer.cut(coil).Faces(), name, color, rotation_angle, rotation_start_angle)
