import math

from cadquery import exporters

import paramak


def test_construction():
    poloidal_field_coil_case = paramak.poloidal_field_coil_case(
        coil_height=20, coil_width=10, center_point=(100, 50), casing_thickness=10
    )

    exporters.export(poloidal_field_coil_case, "poloidal_field_coil_case.step")


def test_volume():
    poloidal_field_coil_case = paramak.poloidal_field_coil_case(
        coil_height=20, coil_width=10, center_point=(100, 50), casing_thickness=10
    )

    case_area = (20 + 2 * 10) * (10 + 2 * 10) - 20 * 10
    assert math.isclose(poloidal_field_coil_case.val().Volume(), case_area * 2 * math.pi * 100)
