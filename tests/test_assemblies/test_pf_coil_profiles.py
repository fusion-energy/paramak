"""PF coils built with the reactor cross section share their interfaces."""

import math

import cadquery as cq
import pytest
from cadquery.occ_impl.assembly import imprint

import paramak
from paramak.assemblies.cross_section import named_part, pf_coil_profiles, rectangle_face, validate_pf_coil_extra_shapes

from .test_cross_section import parts, share_a_face, volume
from .test_imprint import SPHERICAL_RADIAL_BUILD, TOKAMAK_FROM_PLASMA_RADIAL_BUILD


@pytest.mark.parametrize(
    "builder, radial_build, center, layer",
    [
        (paramak.tokamak_from_plasma, TOKAMAK_FROM_PLASMA_RADIAL_BUILD, (800, 0), "layer_5"),
        (paramak.spherical_tokamak_from_plasma, SPHERICAL_RADIAL_BUILD, (560, 100), "layer_4"),
    ],
)
@pytest.mark.parametrize("rotation_angle, rotation_start_angle", [(180, 0), (90, 25), (360, 0)])
def test_coils_share_faces_with_case_and_layer(builder, radial_build, center, layer, rotation_angle, rotation_start_angle):
    reactor = builder(
        radial_build=radial_build,
        elongation=2,
        rotation_angle=rotation_angle,
        rotation_start_angle=rotation_start_angle,
        poloidal_field_coils=[(center, 30, 30, 8)],
    )
    shapes = parts(reactor)
    coil, case = shapes["pf_coil_1"], shapes["pf_coil_case_1"]
    assert coil.isValid() and case.isValid()
    assert share_a_face(coil, case)
    assert share_a_face(case, shapes[layer])
    assert volume(coil) == pytest.approx(30 * 30 * center[0] * math.radians(rotation_angle))
    result, origins = imprint(reactor)
    assert len(result.Solids()) == sum(len(shape.Solids()) for shape in shapes.values())
    assert not any(len(origin) > 1 for origin in origins.values())


@pytest.mark.parametrize(
    "coils, message",
    [
        ([((2, 0), 10, 10, 1)], "rotation axis"),
        ([((100, 0), 10, 10, 0)], "positive"),
        ([((100, 0), 10, 10, 1), ((105, 0), 10, 10, 1)], "another PF coil"),
        ([((200, 0), 10, 10, 1)], "plasma"),
    ],
)
def test_invalid_coil_profiles(coils, message):
    with pytest.raises(ValueError, match=message):
        pf_coil_profiles(coils, rectangle_face(190, 210, -20, 20))


def test_extra_shape_overlap_rejected():
    coil = named_part([cq.Workplane("XY").box(10, 10, 10).val()], "pf_coil_1")
    separate = cq.Workplane("XY").transformed(offset=(20, 0, 0)).box(5, 5, 5)
    overlapping = cq.Workplane("XY").box(5, 5, 5)
    validate_pf_coil_extra_shapes([coil], [separate])
    with pytest.raises(ValueError, match="overlaps pf_coil_1"):
        validate_pf_coil_extra_shapes([coil], [overlapping])
    with pytest.raises(ValueError, match="overlaps pf_coil_1"):
        validate_pf_coil_extra_shapes([coil], [cq.Workplane("XY").add([separate.val(), overlapping.val()])])


def test_multiple_coils_cross_layer_boundaries():
    reactor = paramak.tokamak_from_plasma(
        radial_build=TOKAMAK_FROM_PLASMA_RADIAL_BUILD,
        elongation=2,
        rotation_angle=180,
        poloidal_field_coils=[((800, 0), 30, 30, 8), ((733, 238), 30, 30, 8)],
    )
    shapes = parts(reactor)
    for index in (1, 2):
        assert share_a_face(shapes[f"pf_coil_{index}"], shapes[f"pf_coil_case_{index}"])
        for layer in ("layer_4", "layer_5"):
            assert any(
                share_a_face(shapes[f"pf_coil_case_{index}"], shape)
                for name, shape in shapes.items() if name == layer or name.startswith(f"{layer}_")
            )
    result, origins = imprint(reactor)
    assert len(result.Solids()) == sum(len(shape.Solids()) for shape in shapes.values())
    assert not any(len(origin) > 1 for origin in origins.values())
