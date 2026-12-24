"""PF coils given as extra cut shapes are built with the reactor cross section
and share their interfaces."""

import math

import cadquery as cq
import pytest
from cadquery.occ_impl.assembly import imprint

import paramak
from paramak.assemblies.cross_section import _revolved_like_reactor

from .test_cross_section import parts, share_a_face, volume
from .test_imprint import SPHERICAL_RADIAL_BUILD, TOKAMAK_FROM_PLASMA_RADIAL_BUILD


def coil_and_case(center_point, size=30, casing_thickness=8, **angles):
    return [
        paramak.poloidal_field_coil(height=size, width=size, center_point=center_point, **angles),
        paramak.poloidal_field_coil_case(
            coil_height=size, coil_width=size, casing_thickness=casing_thickness, center_point=center_point, **angles
        ),
    ]


def assert_imprints_without_overlaps(reactor):
    shapes = parts(reactor)
    result, origins = imprint(reactor)
    assert len(result.Solids()) == sum(len(shape.Solids()) for shape in shapes.values())
    assert not any(len(origin) > 1 for origin in origins.values())


@pytest.mark.parametrize(
    "builder, radial_build, center, layer",
    [
        (paramak.tokamak_from_plasma, TOKAMAK_FROM_PLASMA_RADIAL_BUILD, (800, 0), "layer_5"),
        (paramak.spherical_tokamak_from_plasma, SPHERICAL_RADIAL_BUILD, (560, 100), "layer_4"),
    ],
)
@pytest.mark.parametrize("rotation_angle, rotation_start_angle", [(180, 0), (90, 25), (360, 0)])
def test_coils_share_faces_with_case_and_layer(
    builder, radial_build, center, layer, rotation_angle, rotation_start_angle
):
    reactor = builder(
        radial_build=radial_build,
        elongation=2,
        rotation_angle=rotation_angle,
        rotation_start_angle=rotation_start_angle,
        extra_cut_shapes=coil_and_case(
            center, rotation_angle=rotation_angle, rotation_start_angle=rotation_start_angle
        ),
    )
    shapes = parts(reactor)
    coil, case = shapes["poloidal_field_coil_1"], shapes["poloidal_field_coil_case_2"]
    assert coil.isValid() and case.isValid()
    assert share_a_face(coil, case)
    assert share_a_face(case, shapes[layer])
    assert volume(coil) == pytest.approx(30 * 30 * center[0] * math.radians(rotation_angle))
    assert_imprints_without_overlaps(reactor)


def test_multiple_coils_cross_layer_boundaries():
    reactor = paramak.tokamak_from_plasma(
        radial_build=TOKAMAK_FROM_PLASMA_RADIAL_BUILD,
        elongation=2,
        rotation_angle=180,
        extra_cut_shapes=[*coil_and_case((800, 0)), *coil_and_case((733, 238))],
    )
    shapes = parts(reactor)
    for coil, case in (
        ("poloidal_field_coil_1", "poloidal_field_coil_case_2"),
        ("poloidal_field_coil_3", "poloidal_field_coil_case_4"),
    ):
        assert share_a_face(shapes[coil], shapes[case])
        for layer in ("layer_4", "layer_5"):
            assert any(
                share_a_face(shapes[case], shape)
                for name, shape in shapes.items()
                if name == layer or name.startswith(f"{layer}_")
            )
    assert_imprints_without_overlaps(reactor)


def test_coil_without_case():
    reactor = paramak.tokamak_from_plasma(
        radial_build=TOKAMAK_FROM_PLASMA_RADIAL_BUILD,
        elongation=2,
        rotation_angle=90,
        extra_cut_shapes=[paramak.poloidal_field_coil(height=30, width=30, center_point=(800, 0), rotation_angle=90)],
    )
    shapes = parts(reactor)
    assert share_a_face(shapes["poloidal_field_coil_1"], shapes["layer_5"])
    assert_imprints_without_overlaps(reactor)


def test_moved_coil_is_cut_in_3d():
    "a CadQuery operation drops the profile (and the name), so the coil is kept whole and cut from the layers"
    coil = paramak.poloidal_field_coil(height=30, width=30, center_point=(800, 0)).translate((0, 0, 10))
    reactor = paramak.tokamak_from_plasma(
        radial_build=TOKAMAK_FROM_PLASMA_RADIAL_BUILD, elongation=2, rotation_angle=90, extra_cut_shapes=[coil]
    )
    shapes = parts(reactor)
    assert volume(shapes["add_extra_cut_shape_1"]) == pytest.approx(30 * 30 * 800 * math.pi)
    assert_imprints_without_overlaps(reactor)


def test_coil_changed_in_place_keeps_the_added_shape():
    "Workplane.add changes the coil itself, so its profile no longer describes all of it"
    coil = paramak.poloidal_field_coil(height=30, width=30, center_point=(800, 0))
    coil.add(paramak.poloidal_field_coil(height=30, width=30, center_point=(733, 238)))
    reactor = paramak.tokamak_from_plasma(
        radial_build=TOKAMAK_FROM_PLASMA_RADIAL_BUILD, elongation=2, rotation_angle=180, extra_cut_shapes=[coil]
    )
    shapes = parts(reactor)
    assert volume(shapes["poloidal_field_coil_1"]) == pytest.approx(30 * 30 * (800 + 733) * math.pi)
    assert_imprints_without_overlaps(reactor)


@pytest.mark.parametrize("move", [False, True])
def test_vacuum_pocket_sealed_off_by_a_coil_is_dropped(move):
    "the vacuum is the same whether the coil is built in the cross section or cut in 3D"
    # reaches from the centre column to the first wall, above the plasma
    coil = paramak.poloidal_field_coil(height=8, width=300, center_point=(223, 315))
    if move:
        coil = coil.translate((0, 0, 0))
    reactor = paramak.spherical_tokamak_from_plasma(
        radial_build=SPHERICAL_RADIAL_BUILD, elongation=2, rotation_angle=180, extra_cut_shapes=[coil]
    )
    vacuum = parts(reactor)["vacuum"]
    assert len(vacuum.Solids()) == 1
    assert vacuum.BoundingBox().zmax == pytest.approx(315 - 8 / 2, abs=1e-3)


def test_intersect_shape_next_to_a_coil_is_allowed():
    "intersect shapes only take from the layers, which already have the coil cut out"
    divertor = cq.Workplane("XY").box(200, 200, 200).translate((800, 0, 0))
    reactor = paramak.tokamak_from_plasma(
        radial_build=TOKAMAK_FROM_PLASMA_RADIAL_BUILD,
        elongation=2,
        rotation_angle=90,
        extra_cut_shapes=coil_and_case((800, 0), rotation_angle=90),
        extra_intersect_shapes=[divertor],
    )
    assert "extra_intersect_shapes_1" in reactor.names()
    assert_imprints_without_overlaps(reactor)


def test_coil_with_its_own_angle_is_cut_in_3d():
    "a 180 degree coil in a 270 degree reactor keeps its angle and its name"
    reactor = paramak.tokamak_from_plasma(
        radial_build=TOKAMAK_FROM_PLASMA_RADIAL_BUILD,
        elongation=2,
        rotation_angle=270,
        extra_cut_shapes=coil_and_case((800, 0), rotation_angle=180),
    )
    shapes = parts(reactor)
    assert volume(shapes["poloidal_field_coil_1"]) == pytest.approx(30 * 30 * 800 * math.pi)
    assert "poloidal_field_coil_case_2" in shapes
    assert_imprints_without_overlaps(reactor)


@pytest.mark.parametrize(
    "coil_angles, reactor_angles, expected",
    [
        ((180, 0), (180, 0), True),
        ((90, 25), (90, 25), True),
        ((90, -335), (90, 25), True),
        ((360, 40), (360, 0), True),
        ((180, 0), (270, 0), False),
        ((90, 0), (90, 25), False),
    ],
)
def test_revolved_like_reactor(coil_angles, reactor_angles, expected):
    coil = paramak.poloidal_field_coil(
        height=10, width=10, center_point=(100, 0), rotation_angle=coil_angles[0], rotation_start_angle=coil_angles[1]
    )
    assert _revolved_like_reactor(coil, *reactor_angles) is expected


@pytest.mark.parametrize(
    "extra_cut_shapes, message",
    [
        (lambda: [*coil_and_case((800, 0)), *coil_and_case((810, 0))], r"extra_cut_shapes\[2\].*overlaps"),
        (lambda: coil_and_case((450, 0)), "overlaps the plasma"),
        # coils with their own angles are cut in 3D and checked in the same way
        (lambda: coil_and_case((450, 0), rotation_angle=90), "overlaps the plasma"),
        (
            lambda: [*coil_and_case((800, 0)), *coil_and_case((810, 0), rotation_angle=90)],
            r"extra_cut_shapes\[2\].*overlaps",
        ),
        (
            lambda: [*coil_and_case((800, 0), rotation_angle=90), *coil_and_case((810, 0), rotation_angle=90)],
            r"extra_cut_shapes\[2\].*overlaps",
        ),
        (
            lambda: [*coil_and_case((800, 0)), cq.Workplane("XY").box(50, 50, 50).translate((0, 800, 0))],
            r"extra_cut_shapes\[2\] overlaps extra_cut_shapes\[0\] \(poloidal_field_coil\)",
        ),
    ],
)
def test_overlapping_coils_are_rejected(extra_cut_shapes, message):
    with pytest.raises(ValueError, match=message):
        paramak.tokamak_from_plasma(
            radial_build=TOKAMAK_FROM_PLASMA_RADIAL_BUILD,
            elongation=2,
            rotation_angle=180,
            extra_cut_shapes=extra_cut_shapes(),
        )


@pytest.mark.parametrize(
    "function, kwargs, message",
    [
        (paramak.poloidal_field_coil, {"height": 10, "width": 10, "center_point": (2, 0)}, "crosses the Z axis"),
        (
            paramak.poloidal_field_coil_case,
            {"coil_height": 10, "coil_width": 10, "casing_thickness": 1, "center_point": (5.5, 0)},
            "crosses the Z axis",
        ),
        (
            paramak.poloidal_field_coil_case,
            {"coil_height": 10, "coil_width": 10, "casing_thickness": 0, "center_point": (100, 0)},
            "casing_thickness must be positive",
        ),
    ],
)
def test_invalid_coils(function, kwargs, message):
    with pytest.raises(ValueError, match=message):
        function(**kwargs)
