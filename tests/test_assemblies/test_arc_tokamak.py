import math
import warnings
from collections import defaultdict

import cadquery as cq
import pytest
from cadquery.occ_impl.assembly import imprint

import paramak

L = paramak.LayerType


def _base_arc_radial_build():
    return [
        (L.GAP, 330),
        (L.SOLID, 3),
        (L.SOLID, 3),
        (L.SOLID, 2),
        (L.SOLID, 2),
        (L.GAP, 10),
        (L.PLASMA, 240),
        (L.GAP, 10),
        (L.SOLID, 2, "first_wall"),
        (L.SOLID, 2, "inner_vessel"),
        (L.SOLID, 3, "flibe_channel"),
        (L.SOLID, 3, "outer_vessel"),
    ]


def _base_arc_vertical_build():
    return [
        (L.SOLID, 3),
        (L.SOLID, 3),
        (L.SOLID, 2),
        (L.SOLID, 2),
        (L.GAP, 30),
        (L.PLASMA, 440),
        (L.GAP, 30),
        (L.SOLID, 2),
        (L.SOLID, 2),
        (L.SOLID, 3),
        (L.SOLID, 3),
    ]


def test_arc_tokamak_defaults_and_imprint():
    reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
    )

    assert reactor.names() == [
        "first_wall",
        "inner_vessel",
        "flibe_channel",
        "outer_vessel",
        "blanket",
        "tank_wall",
        "plasma",
        "vacuum",
    ]
    for obj, *_ in reactor:
        assert obj.isValid()

    solid_count = sum(len(obj.moved(loc).Solids()) for obj, _, loc, _ in reactor)
    shape, origins = imprint(reactor)
    assert len(shape.Solids()) == solid_count
    assert [orig for orig in origins.values() if len(orig) > 1] == []

    parts_on_face = defaultdict(set)
    for solid, solid_origins in origins.items():
        for face in solid.Faces():
            parts_on_face[face].update(origin.split("/")[-1] for origin in solid_origins)
    shared = {tuple(sorted(parts)) for parts in parts_on_face.values() if len(parts) == 2}
    assert ("first_wall", "vacuum") in shared
    assert ("blanket", "outer_vessel") in shared
    assert ("blanket", "tank_wall") in shared


def test_arc_tokamak_from_plasma_multi_layer_tank_and_gaps():
    reactor = paramak.arc_tokamak_from_plasma(
        radial_build=[
            (L.GAP, 330),
            (L.SOLID, 3),
            (L.SOLID, 2),
            (L.GAP, 15),
            (L.PLASMA, 240),
            (L.GAP, 15),
            (L.SOLID, 2, "first_wall"),
            (L.SOLID, 3, "vacuum_vessel"),
        ],
        elongation=1.9,
        triangularity=0.6,
        rotation_angle=90,
        blanket_name="flibe_blanket",
        tank_params={"corner_radius": 18.0},
        tank_layers=[
            (L.SOLID, 3, "tank_wall"),
            (L.GAP, 5),
            (L.SOLID, 10, "cryostat"),
        ],
    )

    assert reactor.names() == [
        "first_wall",
        "vacuum_vessel",
        "flibe_blanket",
        "tank_wall",
        "cryostat",
        "plasma",
        "vacuum",
    ]
    solid_count = sum(len(obj.moved(loc).Solids()) for obj, _, loc, _ in reactor)
    shape, origins = imprint(reactor)
    assert len(shape.Solids()) == solid_count
    assert [orig for orig in origins.values() if len(orig) > 1] == []


def test_arc_tokamak_neutron_shield_unstepped_and_no_tank_layers(tmp_path):
    reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_layers=None,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 100.0,
            "top_thickness": 55.0,
            "bulge_depth": 0.0,
            "neutron_shield_thickness": 40.0,
        },
    )

    assert "neutron_shield" in reactor.names()
    assert "blanket" in reactor.names()
    assert "tank_wall" not in reactor.names()
    shield_obj = next(obj.moved(loc) for obj, name, loc, _ in reactor if name.endswith("neutron_shield"))
    blanket_obj = next(obj.moved(loc) for obj, name, loc, _ in reactor if name.endswith("blanket"))
    # Neutron shield follows the upper/lower inboard D-shoulders up to the top/bottom peak
    assert shield_obj.BoundingBox().zmax > 0.9 * blanket_obj.BoundingBox().zmax
    # Midplane section is thickest and tapers thinner toward top/bottom shoulder edges
    mid_faces = reactor._tokamak_build["part_2d"]["neutron_shield"][0]
    mid_slice = mid_faces.intersect(paramak.assemblies.cross_section.rectangle_face(200.0, 450.0, -5.0, 5.0))
    top_slice = mid_faces.intersect(paramak.assemblies.cross_section.rectangle_face(200.0, 500.0, 220.0, 240.0))
    mid_width = mid_slice.BoundingBox().xmax - mid_slice.BoundingBox().xmin
    top_width = top_slice.BoundingBox().xmax - top_slice.BoundingBox().xmin
    assert mid_width > top_width > 0.0
    solid_count = sum(len(obj.moved(loc).Solids()) for obj, _, loc, _ in reactor)
    shape, origins = imprint(reactor)
    assert len(shape.Solids()) == solid_count
    assert [orig for orig in origins.values() if len(orig) > 1] == []

    step_file = tmp_path / "arc_neutron_shield.step"
    reactor.export(str(step_file))
    imported = cq.importers.importStep(str(step_file))
    assert len(imported.solids().vals()) == solid_count
    assert all(sh.Closed() for sh in imported.shells().vals())


def test_arc_tokamak_custom_tank_points_center_column_and_cut_shapes():
    pf_coil = paramak.poloidal_field_coil(
        height=30,
        width=30,
        center_point=(665, 190),
        rotation_angle=90,
        name="pf_coil",
    )
    reactor = paramak.arc_tokamak(
        radial_build=[
            (L.GAP, 100),
            (L.SOLID, 50, "central_column"),
            (L.GAP, 180),
            (L.SOLID, 3),
            (L.SOLID, 2),
            (L.GAP, 15),
            (L.PLASMA, 240),
            (L.GAP, 15),
            (L.SOLID, 2, "first_wall"),
            (L.SOLID, 3, "vacuum_vessel"),
        ],
        vertical_build=[
            (L.SOLID, 3),
            (L.SOLID, 2),
            (L.GAP, 30),
            (L.PLASMA, 440),
            (L.GAP, 30),
            (L.SOLID, 2),
            (L.SOLID, 3),
        ],
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "tank_points": [
                (270, -160),
                (270, 160),
                (380, 310),
                (630, 310),
                (630, 120),
                (700, 120),
                (700, -120),
                (630, -120),
                (630, -310),
                (380, -310),
            ],
            "corner_radius": 0.0,
        },
        tank_layers=[(L.SOLID, 2, "tank_wall")],
        extra_cut_shapes=[pf_coil],
    )

    assert "central_column" in reactor.names()
    assert "pf_coil_1" in reactor.names()
    assert "tank_wall" in reactor.names()
    for obj, *_ in reactor:
        assert obj.isValid()


def test_arc_tokamak_metadata_and_rotation_start_angle():
    reactor = paramak.arc_tokamak_from_plasma(
        radial_build=[
            (L.GAP, 330),
            (L.SOLID, 2),
            (L.GAP, 15),
            (L.PLASMA, 240),
            (L.GAP, 15),
            (L.SOLID, 2, "first_wall"),
        ],
        rotation_angle=90,
        rotation_start_angle=45,
        colors={"blanket": (0.2, 0.8, 0.3)},
    )

    build = reactor._tokamak_build
    assert build["reactor_type"] == "arc_tokamak"
    assert build["rotation_start_angle"] == 45
    assert "first_wall" in build["part_2d"]
    assert "blanket" in build["part_2d"]
    assert "tank_wall" in build["part_2d"]
    assert len(build["vacuum_2d"]) >= 1
    assert build["plasma_2d"] is not None

    blanket_obj = next(obj.moved(loc) for obj, name, loc, _ in reactor if name.endswith("blanket"))
    bbox = blanket_obj.BoundingBox()
    assert bbox.xmin < 0 < bbox.xmax
    assert bbox.ymin > 0


def test_arc_tokamak_full_360_with_fillets_and_neutron_shield():
    reactor = paramak.arc_tokamak_from_plasma(
        radial_build=[
            (L.GAP, 85),
            (L.SOLID, 60, "central_column"),
            (L.GAP, 185),
            (L.SOLID, 3),
            (L.SOLID, 2),
            (L.GAP, 15),
            (L.PLASMA, 240),
            (L.GAP, 15),
            (L.SOLID, 2, "first_wall"),
            (L.SOLID, 3, "outer_vessel"),
        ],
        rotation_angle=360,
        blanket_name="flibe_blanket",
        tank_params={"inboard_thickness": 80.0, "neutron_shield_thickness": 60.0, "corner_radius": 10.0},
        tank_layers=[(L.SOLID, 2, "tank_wall"), (L.SOLID, 8, "outer_shield")],
    )
    for obj, *_ in reactor:
        assert obj.isValid()
    solid_count = sum(len(obj.moved(loc).Solids()) for obj, _, loc, _ in reactor)
    shape, origins = imprint(reactor)
    assert len(shape.Solids()) == solid_count
    assert [orig for orig in origins.values() if len(orig) > 1] == []


def test_arc_tokamak_shield_taper_gap_vertical_fraction_and_top_slope():
    rb = _base_arc_radial_build()
    vb = _base_arc_vertical_build()

    # Custom neutron_shield_flibe_gap, taper, vertical_fraction < 1, and sloped top corner
    reactor_partial = paramak.arc_tokamak(
        radial_build=rb,
        vertical_build=vb,
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 100.0,
            "top_thickness": 100.0,
            "bulge_depth": 140.0,
            "bulge_height_fraction": 0.25,
            "shelf_height_fraction": 0.50,
            "top_slope_fraction": 0.15,
            "neutron_shield_thickness": 65.0,
            "neutron_shield_flibe_gap": 10.0,
            "neutron_shield_taper": 5.0,
            "neutron_shield_vertical_fraction": 0.65,
        },
    )
    shield_obj = next(obj.moved(loc) for obj, name, loc, _ in reactor_partial if name.endswith("neutron_shield"))
    blanket_obj = next(obj.moved(loc) for obj, name, loc, _ in reactor_partial if name.endswith("blanket"))
    assert 0.5 * blanket_obj.BoundingBox().zmax < shield_obj.BoundingBox().zmax < 0.85 * blanket_obj.BoundingBox().zmax

    # Verify explicit bulge_depth clamping emits a warning
    with pytest.warns(UserWarning, match="clamped"):
        paramak.arc_tokamak(
            radial_build=rb,
            vertical_build=vb,
            triangularity=0.6,
            rotation_angle=90,
            tank_params={"bulge_depth": 500.0},
        )

    # Validation for new tank_params keys
    with pytest.raises(ValueError, match="neutron_shield_vertical_fraction"):
        paramak.arc_tokamak(rb, vb, tank_params={"neutron_shield_vertical_fraction": 1.2})

    with pytest.raises(ValueError, match="top_slope_fraction"):
        paramak.arc_tokamak(rb, vb, tank_params={"shelf_height_fraction": 0.70, "top_slope_fraction": 0.60})

    with pytest.raises(ValueError, match="neutron_shield_taper"):
        paramak.arc_tokamak(rb, vb, tank_params={"neutron_shield_taper": -1.0})


def test_arc_tokamak_validation():
    rb = _base_arc_radial_build()
    vb = _base_arc_vertical_build()

    with pytest.raises(ValueError, match="Unknown tank_params"):
        paramak.arc_tokamak(rb, vb, tank_params={"unknown_key": 10})

    with pytest.raises(ValueError, match="blanket_name"):
        paramak.arc_tokamak(rb, vb, blanket_name="  ")

    with pytest.raises(ValueError, match="inboard radius"):
        paramak.arc_tokamak(rb, vb, tank_params={"inboard_thickness": 500.0})

    with pytest.raises(ValueError, match="does not enclose"):
        paramak.arc_tokamak(
            rb,
            vb,
            tank_params={
                "tank_points": [(350, -100), (350, 100), (500, 100), (500, -100)],
            },
        )

    with pytest.raises(ValueError, match="R <= 0"):
        paramak.arc_tokamak(
            rb,
            vb,
            tank_params={"inboard_thickness": 315.0},
            tank_layers=[(L.SOLID, 20, "tank_wall")],
        )

    with pytest.raises(ValueError, match="centre column"):
        paramak.arc_tokamak(
            radial_build=[
                (L.GAP, 100),
                (L.SOLID, 180, "cc"),
                (L.GAP, 50),
                (L.SOLID, 2),
                (L.GAP, 15),
                (L.PLASMA, 240),
                (L.GAP, 15),
                (L.SOLID, 2, "fw"),
            ],
            vertical_build=[
                (L.SOLID, 2),
                (L.GAP, 30),
                (L.PLASMA, 440),
                (L.GAP, 30),
                (L.SOLID, 2),
            ],
            tank_params={"inboard_thickness": 70.0},
        )


def test_arc_tokamak_fillets_on_straight_tank_vertices():
    # bulge_depth=0 leaves collinear vertices on the outboard wall, which a fillet must skip
    reactor = paramak.arc_tokamak(
        _base_arc_radial_build(),
        _base_arc_vertical_build(),
        rotation_angle=90,
        tank_params={"bulge_depth": 0.0, "corner_radius": 10.0},
    )
    assert "blanket" in reactor.names()

    reactor = paramak.arc_tokamak(
        _base_arc_radial_build(),
        _base_arc_vertical_build(),
        rotation_angle=90,
        tank_params={
            "tank_points": [(270, -320), (270, 0), (270, 320), (700, 320), (700, -320)],
            "corner_radius": 10.0,
        },
    )
    assert "blanket" in reactor.names()


def test_arc_tokamak_filleted_neutron_shield_is_one_solid():
    reactor = paramak.arc_tokamak(
        _base_arc_radial_build(),
        _base_arc_vertical_build(),
        rotation_angle=90,
        tank_params={"inboard_thickness": 80.0, "corner_radius": 30.0, "neutron_shield_thickness": 60.0},
    )
    assert "neutron_shield" in reactor.names()
    assert "neutron_shield_1" not in reactor.names()


def test_arc_tokamak_neutron_shield_peaks_near_midplane_for_asymmetric_tank():
    reactor = paramak.arc_tokamak(
        _base_arc_radial_build(),
        _base_arc_vertical_build(),
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "top_thickness": 160.0,
            "bottom_thickness": 50.0,
            "neutron_shield_thickness": 60.0,
        },
    )
    shield = reactor._tokamak_build["part_2d"]["neutron_shield"][0]

    def width_at(z):
        box = shield.intersect(paramak.assemblies.cross_section.rectangle_face(100.0, 500.0, z - 0.5, z + 0.5)).BoundingBox()
        return box.xmax - box.xmin

    assert width_at(0.0) > width_at(60.0)


def test_arc_tokamak_tank_points_rejects_stepped_tank_keys():
    with pytest.raises(ValueError, match="top_thickness"):
        paramak.arc_tokamak(
            _base_arc_radial_build(),
            _base_arc_vertical_build(),
            tank_params={
                "tank_points": [(270, -320), (270, 320), (700, 320), (700, -320)],
                "top_thickness": 100.0,
            },
        )


def test_arc_tokamak_default_inboard_thickness_fits_centre_column():
    reactor = paramak.arc_tokamak_from_plasma(
        radial_build=[
            (L.GAP, 10),
            (L.SOLID, 30, "cs"),
            (L.SOLID, 50, "tf"),
            (L.GAP, 10),
            (L.SOLID, 10),
            (L.SOLID, 60),
            (L.SOLID, 10),
            (L.GAP, 50),
            (L.PLASMA, 300),
            (L.GAP, 60),
            (L.SOLID, 10, "fw"),
            (L.SOLID, 60, "bb"),
            (L.SOLID, 10, "rw"),
        ],
        rotation_angle=90,
    )
    assert {"cs", "tf", "blanket", "tank_wall"} <= set(reactor.names())


def test_arc_tokamak_keeps_centre_column_taller_than_tank():
    # extra vertical_build entries set the centre column height, as in tokamak()
    reactor = paramak.arc_tokamak(
        radial_build=[
            (L.GAP, 100),
            (L.SOLID, 50, "cc"),
            (L.GAP, 180),
            (L.SOLID, 3),
            (L.SOLID, 2),
            (L.GAP, 15),
            (L.PLASMA, 240),
            (L.GAP, 15),
            (L.SOLID, 2, "fw"),
            (L.SOLID, 3, "vv"),
        ],
        vertical_build=[
            (L.SOLID, 400),
            (L.SOLID, 3),
            (L.SOLID, 2),
            (L.GAP, 30),
            (L.PLASMA, 440),
            (L.GAP, 30),
            (L.SOLID, 2),
            (L.SOLID, 3),
            (L.SOLID, 400),
        ],
        rotation_angle=90,
    )
    column = next(obj.moved(loc) for obj, name, loc, _ in reactor if name.endswith("cc"))
    assert column.BoundingBox().zmax == pytest.approx(655.0)
    assert column.BoundingBox().zmin == pytest.approx(-655.0)


def _assert_zero_imprint_overlaps(reactor):
    solid_count = sum(len(obj.moved(loc).Solids()) for obj, _, loc, _ in reactor)
    shape, origins = imprint(reactor)
    assert len(shape.Solids()) == solid_count
    assert [orig for orig in origins.values() if len(orig) > 1] == []


def test_arc_tokamak_neutron_shield_uniform_inboard():
    reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 100.0,
            "top_thickness": 55.0,
            "neutron_shield_thickness": 30.0,
            "neutron_shield_uniform": True,
        },
    )

    assert "neutron_shield" in reactor.names()
    shield_2d = reactor._tokamak_build["part_2d"]["neutron_shield"][0]
    assert shield_2d.isValid()

    def _radial_width_at_z(z_val: float) -> float:
        sl = shield_2d.intersect(
            paramak.assemblies.cross_section.rectangle_face(0.0, 500.0, z_val - 0.5, z_val + 0.5)
        )
        bb = sl.BoundingBox()
        return bb.xmax - bb.xmin

    assert _radial_width_at_z(0.0) == pytest.approx(30.0, abs=0.5)
    assert _radial_width_at_z(90.0) == pytest.approx(30.0, abs=0.5)
    _assert_zero_imprint_overlaps(reactor)


def test_arc_tokamak_neutron_shield_uniform_poloidal_inboard_and_outboard():
    inboard_reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 70.0,
            "neutron_shield_thickness": 25.0,
            "neutron_shield_poloidal_start": 120.0,
            "neutron_shield_poloidal_end": 240.0,
        },
    )
    major_radius = inboard_reactor._tokamak_build["major_radius"]
    inboard_shield_2d = inboard_reactor._tokamak_build["part_2d"]["neutron_shield"][0]
    assert inboard_shield_2d.isValid()
    assert inboard_shield_2d.BoundingBox().xmax < major_radius
    _assert_zero_imprint_overlaps(inboard_reactor)

    outboard_reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 70.0,
            "neutron_shield_thickness": 25.0,
            "neutron_shield_poloidal_start": -45.0,
            "neutron_shield_poloidal_end": 45.0,
        },
    )
    outboard_shield_2d = outboard_reactor._tokamak_build["part_2d"]["neutron_shield"][0]
    assert outboard_shield_2d.isValid()
    assert outboard_shield_2d.BoundingBox().xmin > major_radius
    _assert_zero_imprint_overlaps(outboard_reactor)


def test_arc_tokamak_neutron_shield_uniform_full_poloidal_filleted_and_step(tmp_path):
    reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 70.0,
            "corner_radius": 15.0,
            "neutron_shield_thickness": 20.0,
            "neutron_shield_poloidal_start": 0.0,
            "neutron_shield_poloidal_end": 360.0,
        },
    )

    shield_2d = reactor._tokamak_build["part_2d"]["neutron_shield"][0]
    assert shield_2d.isValid()
    assert len(shield_2d.Faces()) == 1
    _assert_zero_imprint_overlaps(reactor)

    step_path = tmp_path / "arc_full_uniform_shield.step"
    reactor.export(str(step_path))
    reimported = cq.importers.importStep(str(step_path))
    shells = reimported.shells().vals()
    assert shells and all(shell.Closed() for shell in shells)


def test_arc_tokamak_neutron_shield_tapered_poloidal_and_custom_tank_points():
    tapered_reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 70.0,
            "neutron_shield_thickness": 40.0,
            "neutron_shield_uniform": False,
            "neutron_shield_taper": 2.0,
            "neutron_shield_poloidal_start": 120.0,
            "neutron_shield_poloidal_end": 240.0,
        },
    )
    tapered_2d = tapered_reactor._tokamak_build["part_2d"]["neutron_shield"][0]
    assert tapered_2d.isValid()
    _assert_zero_imprint_overlaps(tapered_reactor)

    mid_bb = tapered_2d.intersect(
        paramak.assemblies.cross_section.rectangle_face(0.0, 500.0, -0.5, 0.5)
    ).BoundingBox()
    width_mid = mid_bb.xmax - mid_bb.xmin
    assert width_mid == pytest.approx(40.0, abs=1.0)

    hi_bb = tapered_2d.intersect(
        paramak.assemblies.cross_section.rectangle_face(0.0, 500.0, 119.5, 120.5)
    ).BoundingBox()
    width_hi = hi_bb.xmax - hi_bb.xmin
    assert 0.0 < width_hi < width_mid

    custom_pts = [
        (250.0, -320.0),
        (780.0, -320.0),
        (780.0, 320.0),
        (250.0, 320.0),
    ]
    custom_reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "tank_points": custom_pts,
            "neutron_shield_thickness": 25.0,
            "neutron_shield_poloidal_start": 120.0,
            "neutron_shield_poloidal_end": 240.0,
        },
    )
    assert custom_reactor._tokamak_build["part_2d"]["neutron_shield"][0].isValid()
    _assert_zero_imprint_overlaps(custom_reactor)


def test_arc_tokamak_neutron_shield_poloidal_validation():
    common = dict(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
    )

    with pytest.raises(ValueError, match="must both be provided together"):
        paramak.arc_tokamak(
            **common,
            tank_params={
                "neutron_shield_thickness": 20.0,
                "neutron_shield_poloidal_start": 120.0,
            },
        )

    with pytest.raises(ValueError, match="at most 360 degrees"):
        paramak.arc_tokamak(
            **common,
            tank_params={
                "neutron_shield_thickness": 20.0,
                "neutron_shield_poloidal_start": 240.0,
                "neutron_shield_poloidal_end": 120.0,
            },
        )

    with pytest.raises(ValueError, match="at most 360 degrees"):
        paramak.arc_tokamak(
            **common,
            tank_params={
                "neutron_shield_thickness": 20.0,
                "neutron_shield_poloidal_start": 0.0,
                "neutron_shield_poloidal_end": 400.0,
            },
        )

    with pytest.raises(ValueError, match="cannot be combined"):
        paramak.arc_tokamak(
            **common,
            tank_params={
                "neutron_shield_thickness": 20.0,
                "neutron_shield_vertical_fraction": 0.8,
                "neutron_shield_poloidal_start": 120.0,
                "neutron_shield_poloidal_end": 240.0,
            },
        )

    with pytest.raises(TypeError, match="must be a bool or None"):
        paramak.arc_tokamak(
            **common,
            tank_params={
                "neutron_shield_thickness": 20.0,
                "neutron_shield_uniform": "yes",
            },
        )

    with pytest.warns(UserWarning, match="ignored when neutron_shield_uniform=True"):
        paramak.arc_tokamak(
            **common,
            tank_params={
                "neutron_shield_thickness": 20.0,
                "neutron_shield_uniform": True,
                "neutron_shield_taper": 2.5,
            },
        )


def test_arc_tokamak_outboard_corner_chamfer_stepped_and_unbulged(tmp_path):
    baseline = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 180.0,
            "shelf_height_fraction": 0.55,
        },
    )
    baseline_2d = baseline._tokamak_build["part_2d"]["blanket"][0]
    baseline_bb = baseline_2d.BoundingBox()
    baseline_z_mid = baseline_2d.intersect(
        paramak.assemblies.cross_section.rectangle_face(
            baseline_bb.xmax - 1.0, baseline_bb.xmax + 1.0, -baseline_bb.zmax, baseline_bb.zmax
        )
    ).BoundingBox().zmax

    tiny_chamfer = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 180.0,
            "shelf_height_fraction": 0.55,
            "outboard_corner_chamfer": 1.0,
        },
    )
    tiny_2d = tiny_chamfer._tokamak_build["part_2d"]["blanket"][0]
    assert tiny_2d.Area() < baseline_2d.Area()
    tiny_z_mid = tiny_2d.intersect(
        paramak.assemblies.cross_section.rectangle_face(
            baseline_bb.xmax - 0.5, baseline_bb.xmax + 0.5, -baseline_bb.zmax, baseline_bb.zmax
        )
    ).BoundingBox().zmax
    assert tiny_z_mid == pytest.approx(baseline_z_mid - 1.0, abs=0.5)

    stepped_reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 180.0,
            "bulge_height_fraction": 0.35,
            "shelf_height_fraction": 0.55,
            "outboard_corner_chamfer": 60.0,
        },
    )
    blanket_2d = stepped_reactor._tokamak_build["part_2d"]["blanket"][0]
    assert blanket_2d.isValid()
    bb = blanket_2d.BoundingBox()
    mid_bb = blanket_2d.intersect(
        paramak.assemblies.cross_section.rectangle_face(0.0, 900.0, -0.5, 0.5)
    ).BoundingBox()
    # Upper PF shelf recess remains intact above the chamfered bulge
    shelf_bb = blanket_2d.intersect(
        paramak.assemblies.cross_section.rectangle_face(0.0, 900.0, 0.70 * bb.zmax, 0.70 * bb.zmax + 1.0)
    ).BoundingBox()
    # Near the top of the chamfered bulge (just below bulge_z_top = 0.35 * zmax) it tapers inward
    chamfer_bb = blanket_2d.intersect(
        paramak.assemblies.cross_section.rectangle_face(0.0, 900.0, 0.30 * bb.zmax, 0.30 * bb.zmax + 1.0)
    ).BoundingBox()
    assert mid_bb.xmax == pytest.approx(bb.xmax, abs=1e-3)
    assert shelf_bb.xmax < bb.xmax - 150.0
    assert shelf_bb.xmax < chamfer_bb.xmax < mid_bb.xmax
    _assert_zero_imprint_overlaps(stepped_reactor)

    unbulged_reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 0.0,
            "outboard_corner_chamfer": (140.0, 60.0),
            "corner_radius": 10.0,
            "neutron_shield_thickness": 30.0,
            "neutron_shield_poloidal_start": -45.0,
            "neutron_shield_poloidal_end": 45.0,
        },
    )
    assert unbulged_reactor._tokamak_build["part_2d"]["neutron_shield"][0].isValid()
    _assert_zero_imprint_overlaps(unbulged_reactor)

    angled_stepped = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 180.0,
            "bulge_height_fraction": 0.35,
            "shelf_height_fraction": 0.55,
            "outboard_corner_chamfer": (60.0, 60.0),
        },
    )
    angled_2d = angled_stepped._tokamak_build["part_2d"]["blanket"][0]
    assert angled_2d.isValid()
    angled_z_mid = angled_2d.intersect(
        paramak.assemblies.cross_section.rectangle_face(
            bb.xmax - 1.0, bb.xmax + 1.0, -bb.zmax, bb.zmax
        )
    ).BoundingBox().zmax
    sym_z_mid = blanket_2d.intersect(
        paramak.assemblies.cross_section.rectangle_face(
            bb.xmax - 1.0, bb.xmax + 1.0, -bb.zmax, bb.zmax
        )
    ).BoundingBox().zmax
    # Steeper 60-degree angle drops further down the vertical outboard wall than 45 degrees
    assert angled_z_mid < sym_z_mid - 30.0
    _assert_zero_imprint_overlaps(angled_stepped)

    step_path = tmp_path / "arc_chamfered_outboard.step"
    unbulged_reactor.export(str(step_path))
    reimported = cq.importers.importStep(str(step_path))
    shells = reimported.shells().vals()
    assert shells and all(shell.Closed() for shell in shells)


def test_arc_tokamak_outboard_corner_chamfer_validation():
    common = dict(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
    )

    with pytest.raises(ValueError, match="outboard_corner_chamfer"):
        paramak.arc_tokamak(
            **common,
            tank_params={"outboard_corner_chamfer": -10.0},
        )

    with pytest.raises(ValueError, match="strictly between 0 and 90 degrees"):
        paramak.arc_tokamak(
            **common,
            tank_params={"outboard_corner_chamfer": (100.0, 90.0)},
        )

    with pytest.raises(ValueError, match="strictly between 0 and 90 degrees"):
        paramak.arc_tokamak(
            **common,
            tank_params={"outboard_corner_chamfer": (100.0, 0.0)},
        )

    with pytest.raises(ValueError, match=r"\(distance, angle_deg\) pair"):
        paramak.arc_tokamak(
            **common,
            tank_params={"outboard_corner_chamfer": (10.0, 20.0, 30.0)},
        )

    with pytest.warns(UserWarning, match="was clamped"):
        paramak.arc_tokamak(
            **common,
            tank_params={"bulge_depth": 50.0, "outboard_corner_chamfer": 80.0},
        )

    with pytest.raises(ValueError, match="vertical drop exceeds half the outboard bulge height"):
        paramak.arc_tokamak(
            **common,
            tank_params={"bulge_depth": 180.0, "outboard_corner_chamfer": (100.0, 80.0)},
        )

    with pytest.raises(ValueError, match="leaves no radial space"):
        paramak.arc_tokamak(
            **common,
            tank_params={"bulge_depth": 0.0, "outboard_corner_chamfer": 400.0},
        )

    with pytest.raises(ValueError, match="can not be combined with it"):
        paramak.arc_tokamak(
            **common,
            tank_params={
                "tank_points": [(250.0, -320.0), (780.0, -320.0), (780.0, 320.0), (250.0, 320.0)],
                "outboard_corner_chamfer": 50.0,
            },
        )


def test_arc_tokamak_neutron_shield_tapered_min_thickness(tmp_path):
    inboard_reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "neutron_shield_thickness": 55.0,
            "neutron_shield_taper": 5.0,
            "neutron_shield_min_thickness": 15.0,
            "neutron_shield_flibe_gap": 10.0,
        },
    )
    shield_2d = inboard_reactor._tokamak_build["part_2d"]["neutron_shield"][0]
    assert shield_2d.isValid()

    def _width_at_z(z_val: float) -> float:
        bb = shield_2d.intersect(
            paramak.assemblies.cross_section.rectangle_face(0.0, 600.0, z_val - 0.5, z_val + 0.5)
        ).BoundingBox()
        return bb.xmax - bb.xmin

    mid_width = _width_at_z(0.0)
    upper_width = _width_at_z(150.0)
    near_tip_width = _width_at_z(240.0)
    assert mid_width == pytest.approx(55.0, abs=1.0)
    # Taper drops toward the floor then stabilizes at >= 15 cm instead of going to 0
    assert near_tip_width >= 14.5
    assert upper_width >= 14.5
    assert mid_width > upper_width
    _assert_zero_imprint_overlaps(inboard_reactor)

    poloidal_reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "neutron_shield_thickness": 50.0,
            "neutron_shield_taper": 4.0,
            "neutron_shield_min_thickness": 12.0,
            "neutron_shield_poloidal_start": 120.0,
            "neutron_shield_poloidal_end": 240.0,
            "neutron_shield_flibe_gap": 10.0,
        },
    )
    pol_2d = poloidal_reactor._tokamak_build["part_2d"]["neutron_shield"][0]
    assert pol_2d.isValid()
    _assert_zero_imprint_overlaps(poloidal_reactor)

    step_path = tmp_path / "arc_min_thickness_shield.step"
    poloidal_reactor.export(str(step_path))
    reimported = cq.importers.importStep(str(step_path))
    shells = reimported.shells().vals()
    assert shells and all(shell.Closed() for shell in shells)


def test_arc_tokamak_neutron_shield_min_thickness_validation():
    common = dict(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
    )

    with pytest.raises(ValueError, match="neutron_shield_min_thickness"):
        paramak.arc_tokamak(
            **common,
            tank_params={"neutron_shield_thickness": 40.0, "neutron_shield_min_thickness": -5.0},
        )

    with pytest.raises(ValueError, match="cannot exceed"):
        paramak.arc_tokamak(
            **common,
            tank_params={"neutron_shield_thickness": 40.0, "neutron_shield_min_thickness": 50.0},
        )

    with pytest.raises(ValueError, match="must be a non-negative number"):
        paramak.arc_tokamak(
            **common,
            tank_params={"neutron_shield_thickness": 40.0, "neutron_shield_min_thickness": True},
        )

    with pytest.warns(UserWarning, match="ignored when neutron_shield_uniform=True"):
        paramak.arc_tokamak(
            **common,
            tank_params={
                "neutron_shield_thickness": 30.0,
                "neutron_shield_uniform": True,
                "neutron_shield_min_thickness": 10.0,
            },
        )

    with pytest.raises(ValueError, match="can not be combined with it"):
        paramak.arc_tokamak(
            **common,
            tank_params={
                "tank_points": [(250.0, -320.0), (780.0, -320.0), (780.0, 320.0), (250.0, 320.0)],
                "neutron_shield_thickness": 40.0,
                "neutron_shield_min_thickness": 10.0,
            },
        )


def test_arc_tokamak_inboard_corner_chamfer_and_shield(tmp_path):
    default_curved = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
        },
    )
    curved_edge_count = len(default_curved._tokamak_build["part_2d"]["blanket"][0].outerWire().Edges())

    chamfered_reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "inboard_corner_chamfer": 140.0,
        },
    )
    blanket_2d = chamfered_reactor._tokamak_build["part_2d"]["blanket"][0]
    assert blanket_2d.isValid()
    assert len(blanket_2d.outerWire().Edges()) < curved_edge_count
    bb = blanket_2d.BoundingBox()
    # Top edge setback removes upper-left corner so roof only starts past xmin + 140
    top_slice = blanket_2d.intersect(
        paramak.assemblies.cross_section.rectangle_face(0.0, 900.0, bb.zmax - 2.0, bb.zmax)
    ).BoundingBox()
    assert top_slice.xmin > bb.xmin + 130.0
    _assert_zero_imprint_overlaps(chamfered_reactor)

    combined_reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 180.0,
            "bulge_height_fraction": 0.35,
            "shelf_height_fraction": 0.55,
            "inboard_corner_chamfer": (140.0, 55.0),
            "outboard_corner_chamfer": (65.0, 50.0),
            "corner_radius": 8.0,
            "neutron_shield_thickness": 50.0,
            "neutron_shield_min_thickness": 12.0,
            "neutron_shield_taper": 4.0,
            "neutron_shield_flibe_gap": 10.0,
        },
    )
    assert combined_reactor._tokamak_build["part_2d"]["neutron_shield"][0].isValid()
    _assert_zero_imprint_overlaps(combined_reactor)

    step_path = tmp_path / "arc_inboard_chamfer.step"
    combined_reactor.export(str(step_path))
    reimported = cq.importers.importStep(str(step_path))
    shells = reimported.shells().vals()
    assert shells and all(shell.Closed() for shell in shells)


def test_arc_tokamak_inboard_corner_chamfer_validation():
    common = dict(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
    )

    with pytest.raises(ValueError, match="inboard_corner_chamfer"):
        paramak.arc_tokamak(
            **common,
            tank_params={"inboard_corner_chamfer": -10.0},
        )

    with pytest.raises(ValueError, match="strictly between 0 and 90 degrees"):
        paramak.arc_tokamak(
            **common,
            tank_params={"inboard_corner_chamfer": (100.0, 90.0)},
        )

    with pytest.raises(ValueError, match="strictly between 0 and 90 degrees"):
        paramak.arc_tokamak(
            **common,
            tank_params={"inboard_corner_chamfer": (100.0, 0.0)},
        )

    with pytest.raises(ValueError, match="vertical drop exceeds half the inboard tank height"):
        paramak.arc_tokamak(
            **common,
            tank_params={"inboard_corner_chamfer": (100.0, 80.0)},
        )

    with pytest.raises(ValueError, match="leaves no radial space"):
        paramak.arc_tokamak(
            **common,
            tank_params={"inboard_corner_chamfer": (500.0, 20.0)},
        )

    with pytest.raises(ValueError, match="can not be combined with it"):
        paramak.arc_tokamak(
            **common,
            tank_params={
                "tank_points": [(250.0, -320.0), (780.0, -320.0), (780.0, 320.0), (250.0, 320.0)],
                "inboard_corner_chamfer": 50.0,
            },
        )


def test_arc_tokamak_uniform_inboard_shield_lines_whole_inboard_chain():
    tank_params = {
        "inboard_thickness": 80.0,
        "outboard_thickness": 120.0,
        "top_thickness": 140.0,
        "neutron_shield_thickness": 30.0,
    }
    tapered = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params=tank_params,
    )
    uniform = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={**tank_params, "neutron_shield_uniform": True},
    )
    tapered_bb = tapered._tokamak_build["part_2d"]["neutron_shield"][0].BoundingBox()
    uniform_bb = uniform._tokamak_build["part_2d"]["neutron_shield"][0].BoundingBox()
    # the uniform shield follows the same inboard wall and D-shoulders as the tapered one
    assert uniform_bb.zmin == pytest.approx(tapered_bb.zmin, abs=1.0)
    assert uniform_bb.zmax == pytest.approx(tapered_bb.zmax, abs=1.0)

    clipped = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={**tank_params, "neutron_shield_uniform": True, "neutron_shield_vertical_fraction": 0.5},
    )
    # a single inboard part, nothing lining the outboard wall
    assert [name for name in clipped.names() if name.startswith("neutron_shield")] == ["neutron_shield"]
    clipped_bb = clipped._tokamak_build["part_2d"]["neutron_shield"][0].BoundingBox()
    assert clipped_bb.xmax < clipped._tokamak_build["major_radius"]
    assert clipped_bb.zmax == pytest.approx(200.0, abs=1.0)


def test_arc_tokamak_tapered_poloidal_shield_over_convex_corners_is_valid():
    reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "neutron_shield_thickness": 40.0,
            "neutron_shield_taper": 0.5,
            "neutron_shield_min_thickness": 5.0,
            "neutron_shield_poloidal_start": 30.0,
            "neutron_shield_poloidal_end": 150.0,
        },
    )
    for obj, *_ in reactor:
        assert obj.isValid()
    _assert_zero_imprint_overlaps(reactor)

    shield_2d = reactor._tokamak_build["part_2d"]["neutron_shield"][0]
    major_radius = reactor._tokamak_build["major_radius"]
    angles = [
        math.degrees(math.atan2(vertex.Center().z, vertex.Center().x - major_radius))
        for vertex in shield_2d.Vertices()
    ]
    # with a minimum thickness the shield reaches both poloidal bounds
    assert min(angles) == pytest.approx(30.0, abs=0.01)
    assert max(angles) == pytest.approx(150.0, abs=0.01)


def test_arc_tokamak_outboard_chamfer_checks_bottom_roof_space():
    vertical_build = _base_arc_vertical_build()
    vertical_build[-1] = (L.SOLID, 60)  # thicker top layers, so the bottom D-shoulder ends further out
    with pytest.raises(ValueError, match="leaves no radial space"):
        paramak.arc_tokamak(
            radial_build=_base_arc_radial_build(),
            vertical_build=vertical_build,
            triangularity=0.6,
            rotation_angle=90,
            tank_params={
                "inboard_thickness": 80.0,
                "outboard_thickness": 120.0,
                "top_thickness": 140.0,
                "bulge_depth": 0.0,
                "outboard_corner_chamfer": 265.0,
            },
        )


def test_arc_tokamak_min_thickness_shield_over_inboard_chamfer_is_valid():
    reactor = paramak.arc_tokamak(
        radial_build=_base_arc_radial_build(),
        vertical_build=_base_arc_vertical_build(),
        triangularity=0.6,
        rotation_angle=90,
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "inboard_corner_chamfer": (60.0, 30.0),
            "neutron_shield_thickness": 50.0,
            "neutron_shield_min_thickness": 30.0,
            "neutron_shield_taper": 0.0,
            "neutron_shield_flibe_gap": 10.0,
        },
    )
    for obj, *_ in reactor:
        assert obj.isValid()
    _assert_zero_imprint_overlaps(reactor)


def test_arc_tokamak_uniform_shield_on_tank_with_narrow_neck():
    # the 20 cm high neck closes up when the tank is inset by the shield thickness
    tank_points = [
        (250.0, -320.0),
        (760.0, -320.0),
        (760.0, -10.0),
        (800.0, -10.0),
        (800.0, -200.0),
        (950.0, -200.0),
        (950.0, 200.0),
        (800.0, 200.0),
        (800.0, 10.0),
        (760.0, 10.0),
        (760.0, 320.0),
        (250.0, 320.0),
    ]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        reactor = paramak.arc_tokamak(
            radial_build=_base_arc_radial_build(),
            vertical_build=_base_arc_vertical_build(),
            triangularity=0.6,
            rotation_angle=90,
            tank_params={
                "tank_points": tank_points,
                "neutron_shield_thickness": 15.0,
                "neutron_shield_poloidal_start": -60.0,
                "neutron_shield_poloidal_end": 60.0,
            },
        )
    shield_area = sum(face.Area() for face in reactor._tokamak_build["part_2d"]["neutron_shield"])
    # a 15 cm lining of the outboard sector, not the whole sector of the tank
    assert shield_area < 40000.0
    for obj, *_ in reactor:
        assert obj.isValid()
