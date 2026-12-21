from __future__ import annotations

import cadquery as cq

from ..assemblies.cross_section import axisymmetric_part, rectangle_face
from ..utils import validate_number, validate_positive


def poloidal_field_coil(
    height: float,
    width: float,
    center_point: tuple[float, float],
    name: str = "poloidal_field_coil",
    color: tuple[float, float, float, float | None] = (
        0.0,
        0.333,
        0.0,
    ),
) -> cq.Workplane:
    """A rectangular poloidal field coil, revolved around the Z axis.

    Passed in extra_cut_shapes to tokamak(), tokamak_from_plasma(),
    spherical_tokamak() or spherical_tokamak_from_plasma(), the coil is built
    from its profile with the rest of the reactor cross section, so it shares
    faces with its case and the layers it touches and follows the reactor's
    rotation_angle and rotation_start_angle. Moving or changing the returned
    Workplane makes it an ordinary 3D shape that is cut from the reactor.

    Args:
        height: the vertical (z axis) height of the coil (cm).
        width: the horizontal (x axis) width of the coil (cm).
        center_point: the center of the coil (x,z) values (cm).
        name: the name of the coil in a reactor, numbered by its place in
            extra_cut_shapes. Defaults to "poloidal_field_coil".
        color: the RGB(A) color of the coil.

    Returns:
        the coil revolved through 360 degrees.
    """
    validate_positive(height, "height")
    validate_positive(width, "width")
    r, z = center_point
    validate_number(r, "center_point x")
    validate_number(z, "center_point z")
    if r - width / 2 < 0:
        raise ValueError(
            f"The poloidal field coil crosses the Z axis, its inner radius center_point[0] - width / 2 "
            f"is {r - width / 2}."
        )
    profile = rectangle_face(r - width / 2, r + width / 2, z - height / 2, z + height / 2)
    return axisymmetric_part([profile], name, color)
