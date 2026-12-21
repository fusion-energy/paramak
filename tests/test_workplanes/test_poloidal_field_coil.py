import math

from cadquery import exporters

import paramak


def test_construction():
    poloidal_field_coil = paramak.poloidal_field_coil(height=20, width=10, center_point=(100, 50))

    exporters.export(poloidal_field_coil, "poloidal_field_coil.step")


def test_volume():
    poloidal_field_coil = paramak.poloidal_field_coil(height=20, width=10, center_point=(100, 50))

    assert math.isclose(poloidal_field_coil.val().Volume(), 20 * 10 * 2 * math.pi * 100)
