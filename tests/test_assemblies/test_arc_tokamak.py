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
