import pytest
from cadquery.occ_impl.assembly import imprint

import paramak
from paramak.assemblies.assembly import Assembly

L = paramak.LayerType


def _user_tokamak(rotation_angle=180, rotation_start_angle=0.0):
    return paramak.tokamak(
        radial_build=[
            (L.GAP, 10),
            (L.SOLID, 30),
            (L.SOLID, 50),
            (L.SOLID, 10),
            (L.SOLID, 120),
            (L.SOLID, 20),
            (L.GAP, 60),
            (L.PLASMA, 300),
            (L.GAP, 60),
            (L.SOLID, 20),
            (L.SOLID, 120),
            (L.SOLID, 10),
        ],
        vertical_build=[
            (L.SOLID, 15),
            (L.SOLID, 80),
            (L.SOLID, 10),
            (L.GAP, 50),
            (L.PLASMA, 700),
            (L.GAP, 60),
            (L.SOLID, 10),
            (L.SOLID, 40),
            (L.SOLID, 15),
        ],
        triangularity=0.55,
        rotation_angle=rotation_angle,
        rotation_start_angle=rotation_start_angle,
    )


def _named_blanket_tokamak(rotation_angle=180):
    return paramak.tokamak(
        radial_build=[
            (L.GAP, 10),
            (L.SOLID, 30, "vv_cc"),
            (L.SOLID, 10, "vv"),
            (L.SOLID, 20, "breeder"),
            (L.SOLID, 5, "fw"),
            (L.SOLID, 2, "armor"),
            (L.GAP, 60),
            (L.PLASMA, 300),
            (L.GAP, 60),
            (L.SOLID, 2),
            (L.SOLID, 5),
            (L.SOLID, 20),
            (L.SOLID, 10),
        ],
        vertical_build=[
            (L.SOLID, 10),
            (L.SOLID, 20),
            (L.SOLID, 5),
            (L.SOLID, 2),
            (L.GAP, 60),
            (L.PLASMA, 600),
            (L.GAP, 60),
            (L.SOLID, 2),
            (L.SOLID, 5),
            (L.SOLID, 20),
            (L.SOLID, 10),
        ],
        triangularity=0.55,
        rotation_angle=rotation_angle,
    )


def _volumes(assembly):
    return {name.split("/")[-1]: obj.moved(loc).Volume() for obj, name, loc, _color in assembly}


def _non_plasma_vacuum_volume(assembly, exclude=()):
    return sum(
        vol
        for name, vol in _volumes(assembly).items()
        if name not in {"plasma", "vacuum", *exclude}
    )


def test_add_divertor_basic_and_volume_conservation():
    base = _user_tokamak(rotation_angle=180)
    base_vols = _volumes(base)

    with_divertor = base.add_divertor(
        poloidal_start=255,
        poloidal_extent=30,
        layer_thickness=[5, 10],
        layer_names=["div_armor", "div_heatsink"],
    )

    # original assembly is unchanged
    assert "div_armor" not in base.names()
    assert "div_armor" in with_divertor.names()
    assert "div_heatsink" in with_divertor.names()

    div_vols = _volumes(with_divertor)
    # centre column, plasma, and vacuum are untouched
    for unchanged in ("layer_1", "layer_2", "plasma", "vacuum"):
        assert div_vols[unchanged] == pytest.approx(base_vols[unchanged], rel=1e-6)

    # divertor replaces blanket volume with zero overlap
    assert _non_plasma_vacuum_volume(with_divertor) == pytest.approx(
        _non_plasma_vacuum_volume(base), rel=1e-4
    )
    for obj, *_ in with_divertor:
        assert obj.isValid()


def test_rotate_clockwise_and_zero_wraparound():
    base = _user_tokamak(rotation_angle=90)

    ccw = base.add_divertor(
        poloidal_start=255,
        poloidal_extent=30,
        layer_thickness=[5, 10],
        layer_names=["armor", "heatsink"],
        rotate_clockwise=False,
    )
    cw = base.add_divertor(
        poloidal_start=285,
        poloidal_extent=30,
        layer_thickness=[5, 10],
        layer_names=["armor", "heatsink"],
        rotate_clockwise=True,
    )
    assert _volumes(ccw)["armor"] == pytest.approx(_volumes(cw)["armor"], rel=1e-6)
    assert _volumes(ccw)["heatsink"] == pytest.approx(_volumes(cw)["heatsink"], rel=1e-6)

    wrap_ccw = base.add_divertor(
        poloidal_start=350,
        poloidal_extent=20,
        layer_thickness=[5],
        layer_names=["armor"],
        rotate_clockwise=False,
    )
    wrap_cw = base.add_divertor(
        poloidal_start=10,
        poloidal_extent=20,
        layer_thickness=[5],
        layer_names=["armor"],
        rotate_clockwise=True,
    )
    assert _volumes(wrap_ccw)["armor"] == pytest.approx(_volumes(wrap_cw)["armor"], rel=1e-6)


def test_double_divertor_splits_blanket_and_auto_suffixes_names():
    base = _named_blanket_tokamak(rotation_angle=90)

    first = base.add_divertor(
        poloidal_start=255,
        poloidal_extent=30,
        layer_thickness=[5, 10],
        layer_names=["armor_div", "heatsink"],
        adjust_layer=True,
        adjust_layer_with="outer",
    )
    # second call with the same layer_names auto-suffixes and warns
    with pytest.warns(UserWarning, match="armor_div"):
        second = first.add_divertor(
            poloidal_start=75,
            poloidal_extent=30,
            layer_thickness=[5, 10],
            layer_names=["armor_div", "heatsink"],
            adjust_layer=True,
            adjust_layer_with="outer",
        )

    names = second.names()
    # armor, fw, and breeder were cut all the way through at top and bottom -> split into _1 and _2
    for blanket_layer in ("armor", "fw", "breeder"):
        assert f"{blanket_layer}_1" in names
        assert f"{blanket_layer}_2" in names
        assert blanket_layer not in names
    # vv was outside the adjusted divertor so it remains intact
    assert "vv" in names
    assert "vv_cc" in names

    # repeated divertor names became _1 and _2
    assert "armor_div_1" in names and "armor_div_2" in names
    assert "heatsink_1" in names and "heatsink_2" in names

    # third call produces _3
    with pytest.warns(UserWarning):
        third = second.add_divertor(
            poloidal_start=170,
            poloidal_extent=20,
            layer_thickness=[5, 10],
            layer_names=["armor_div", "heatsink"],
        )
    assert "armor_div_3" in third.names()
    assert "heatsink_3" in third.names()


def test_adjust_layer_outer_and_inner():
    base = _named_blanket_tokamak(rotation_angle=90)
    base_vols = _volumes(base)

    # armor=2, fw=5, breeder=20, vv=10. Divertor [5, 10] ends at 15 (inside breeder [7..27]).
    outer_adj = base.add_divertor(
        poloidal_start=255,
        poloidal_extent=30,
        layer_thickness=[5, 10],
        layer_names=["div_armor", "div_heatsink"],
        adjust_layer=True,
        adjust_layer_with="outer",
    )
    outer_vols = _volumes(outer_adj)
    # outer extends heatsink to breeder outer surface (27), so vv is untouched
    assert outer_vols["vv"] == pytest.approx(base_vols["vv"], rel=1e-6)
    assert outer_vols["div_heatsink"] > _volumes(
        base.add_divertor(255, 30, [5, 10], ["div_armor", "div_heatsink"], adjust_layer=False)
    )["div_heatsink"]

    inner_adj = base.add_divertor(
        poloidal_start=255,
        poloidal_extent=30,
        layer_thickness=[5, 10],
        layer_names=["div_armor", "div_heatsink"],
        adjust_layer=True,
        adjust_layer_with="inner",
    )
    inner_vols = _volumes(inner_adj)
    # inner shrinks heatsink to breeder inner surface (7), so breeder and vv are untouched
    assert inner_vols["breeder"] == pytest.approx(base_vols["breeder"], rel=1e-6)
    assert inner_vols["vv"] == pytest.approx(base_vols["vv"], rel=1e-6)
    assert _non_plasma_vacuum_volume(outer_adj) == pytest.approx(_non_plasma_vacuum_volume(base), rel=1e-4)
    assert _non_plasma_vacuum_volume(inner_adj) == pytest.approx(_non_plasma_vacuum_volume(base), rel=1e-4)


def test_adjust_layer_with_internal_gap():
    reactor = paramak.tokamak(
        radial_build=[
            (L.GAP, 10),
            (L.SOLID, 20),
            (L.GAP, 10),
            (L.SOLID, 5),
            (L.GAP, 60),
            (L.PLASMA, 300),
            (L.GAP, 60),
            (L.SOLID, 5, "fw"),
            (L.GAP, 10),
            (L.SOLID, 20, "blanket"),
        ],
        vertical_build=[
            (L.SOLID, 20),
            (L.GAP, 10),
            (L.SOLID, 5),
            (L.GAP, 60),
            (L.PLASMA, 600),
            (L.GAP, 60),
            (L.SOLID, 5),
            (L.GAP, 10),
            (L.SOLID, 20),
        ],
        rotation_angle=90,
    )
    base_vols = _volumes(reactor)

    # Divertor [2, 8] ends at depth 10, which is inside the 10 cm GAP [5..15].
    snap_inner = reactor.add_divertor(
        poloidal_start=260,
        poloidal_extent=20,
        layer_thickness=[2, 8],
        layer_names=["d1", "d2"],
        adjust_layer=True,
        adjust_layer_with="inner",
    )
    # "inner" snaps to outer surface of fw (depth 5), leaving blanket untouched
    assert _volumes(snap_inner)["blanket"] == pytest.approx(base_vols["blanket"], rel=1e-6)

    snap_outer = reactor.add_divertor(
        poloidal_start=260,
        poloidal_extent=20,
        layer_thickness=[2, 8],
        layer_names=["d1", "d2"],
        adjust_layer=True,
        adjust_layer_with="outer",
    )
    # "outer" snaps to inner surface of blanket (depth 15), leaving blanket untouched and d2 thicker
    assert _volumes(snap_outer)["blanket"] == pytest.approx(base_vols["blanket"], rel=1e-6)
    assert _volumes(snap_outer)["d2"] > _volumes(snap_inner)["d2"]


def test_adjust_layer_exceeding_blanket_warns_and_snaps():
    base = _named_blanket_tokamak(rotation_angle=90)
    with pytest.warns(UserWarning, match="exceeds the blanket thickness"):
        res = base.add_divertor(
            poloidal_start=255,
            poloidal_extent=30,
            layer_thickness=[5, 100],
            layer_names=["d1", "d2"],
            adjust_layer=True,
            adjust_layer_with="outer",
        )
    assert _non_plasma_vacuum_volume(res) == pytest.approx(_non_plasma_vacuum_volume(base), rel=1e-4)


def test_adjust_layer_inner_non_positive_raises():
    base = _named_blanket_tokamak(rotation_angle=90)
    # armor=2, fw=5 (total 7), breeder=[7..27]. First divertor layer=8 already past breeder inner (7).
    with pytest.raises(ValueError, match="zero or negative thickness"):
        base.add_divertor(
            poloidal_start=255,
            poloidal_extent=30,
            layer_thickness=[8, 10],
            layer_names=["d1", "d2"],
            adjust_layer=True,
            adjust_layer_with="inner",
        )


def test_toroidal_extent_controls():
    base = _user_tokamak(rotation_angle=180, rotation_start_angle=15)

    with pytest.warns(UserWarning, match="ignored"):
        full = base.add_divertor(
            poloidal_start=255,
            poloidal_extent=30,
            layer_thickness=[5, 10],
            layer_names=["d1", "d2"],
            toroidal_start=10,
            toroidal_extent=60,
            toroidal_full_extent=True,
        )

    partial = base.add_divertor(
        poloidal_start=255,
        poloidal_extent=30,
        layer_thickness=[5, 10],
        layer_names=["d1", "d2"],
        toroidal_start=30,
        toroidal_extent=60,
        toroidal_full_extent=False,
    )

    assert _volumes(partial)["d1"] == pytest.approx(_volumes(full)["d1"] * (60 / 180), rel=1e-4)
    assert _non_plasma_vacuum_volume(partial) == pytest.approx(_non_plasma_vacuum_volume(base), rel=1e-4)

    # check toroidal start/end angle placement (15 + 30 = 45 to 15 + 90 = 105 deg)
    d1_obj = next(obj.moved(loc) for obj, name, loc, _ in partial if name.endswith("d1"))
    bbox = d1_obj.BoundingBox()
    # at 45..105 deg, xmin < 0 (passes 90 deg) and xmax > 0 (starts at 45 deg)
    assert bbox.xmin < 0 < bbox.xmax
    assert bbox.ymin > 0


def test_centre_column_is_never_cut():
    base = _user_tokamak(rotation_angle=90)
    base_vols = _volumes(base)

    # Inboard divertor extending deeper than the inboard blanket thickness (150 cm)
    res = base.add_divertor(
        poloidal_start=170,
        poloidal_extent=20,
        layer_thickness=[50, 140],
        layer_names=["d1", "d2"],
        adjust_layer=False,
    )
    res_vols = _volumes(res)
    assert res_vols["layer_1"] == pytest.approx(base_vols["layer_1"], rel=1e-6)
    assert res_vols["layer_2"] == pytest.approx(base_vols["layer_2"], rel=1e-6)

    shape, origins = imprint(res)
    overlaps = [orig for orig in origins.values() if len(orig) > 1]
    assert overlaps == []


@pytest.mark.parametrize("toroidal_full_extent", [True, False])
def test_divertor_imprints_without_overlaps(toroidal_full_extent):
    from collections import defaultdict

    base = _named_blanket_tokamak(rotation_angle=90)
    kwargs = {} if toroidal_full_extent else {"toroidal_start": 15, "toroidal_extent": 45}
    reactor = base.add_divertor(
        poloidal_start=255,
        poloidal_extent=30,
        layer_thickness=[5, 10],
        layer_names=["div_armor", "div_heatsink"],
        adjust_layer=True,
        adjust_layer_with="outer",
        toroidal_full_extent=toroidal_full_extent,
        **kwargs,
    )

    solid_count = sum(len(obj.moved(loc).Solids()) for obj, _, loc, _ in reactor)
    shape, origins = imprint(reactor)
    assert len(shape.Solids()) == solid_count
    assert [orig for orig in origins.values() if len(orig) > 1] == []

    parts_on_face = defaultdict(set)
    for solid, solid_origins in origins.items():
        for face in solid.Faces():
            parts_on_face[face].update(origin.split("/")[-1] for origin in solid_origins)
    shared = {tuple(sorted(parts)) for parts in parts_on_face.values() if len(parts) == 2}
    assert ("div_armor", "vacuum") in shared
    assert ("div_armor", "div_heatsink") in shared
    assert ("div_heatsink", "vv") in shared


def test_add_divertor_after_rename_and_with_tokamak_from_plasma_and_colors():
    reactor = paramak.tokamak_from_plasma(
        radial_build=[
            (L.GAP, 10),
            (L.SOLID, 30),
            (L.SOLID, 20),
            (L.SOLID, 10),
            (L.GAP, 60),
            (L.PLASMA, 300),
            (L.GAP, 60),
            (L.SOLID, 10),
            (L.SOLID, 20),
        ],
        rotation_angle=90,
        colors={"layer_2": (0.1, 0.2, 0.3)},
    ).rename("layer_1", "central_col")

    res = reactor.add_divertor(
        poloidal_start=255,
        poloidal_extent=30,
        layer_thickness=[5, 10],
        layer_names=["armor", "heatsink"],
        colors={"armor": (0.9, 0.1, 0.1)},
    )
    assert "central_col" in res.names()
    assert "armor" in res.names()
    assert "heatsink" in res.names()
    armor_color = next(color for _, name, _, color in res if name.endswith("armor"))
    assert armor_color.toTuple()[:3] == pytest.approx((0.9, 0.1, 0.1))


def test_divertor_validation_and_unsupported_reactor():
    st = paramak.spherical_tokamak_from_plasma(
        radial_build=[
            (L.GAP, 10),
            (L.SOLID, 50),
            (L.GAP, 50),
            (L.PLASMA, 300),
            (L.GAP, 60),
            (L.SOLID, 20),
        ],
        rotation_angle=90,
    )
    with pytest.raises(NotImplementedError):
        st.add_divertor(255, 30, [5], ["d1"])

    with pytest.raises(NotImplementedError):
        Assembly().add_divertor(255, 30, [5], ["d1"])

    base = _user_tokamak(rotation_angle=90)
    with pytest.raises(ValueError, match="adjust_layer_with"):
        base.add_divertor(255, 30, [5], ["d1"], adjust_layer_with="middle")

    with pytest.raises(ValueError, match="same length"):
        base.add_divertor(255, 30, [5, 10], ["d1"])

    with pytest.raises(ValueError, match="toroidal_start and toroidal_extent"):
        base.add_divertor(255, 30, [5], ["d1"], toroidal_full_extent=False)

    with pytest.raises(ValueError, match="exceeds"):
        base.add_divertor(
            255, 30, [5], ["d1"], toroidal_full_extent=False, toroidal_start=60, toroidal_extent=40
        )


def _total_non_plasma_volume(assembly):
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    total = 0.0
    for obj, name, loc, _color in assembly:
        if name.split("/")[-1] == "plasma":
            continue
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(obj.moved(loc).wrapped, props, 1e-6)
        total += props.Mass()
    return total


@pytest.mark.parametrize("adjust_layer", [False, True])
def test_island_divertor_multi_layer_and_volume_conservation(adjust_layer):
    base = _named_blanket_tokamak(rotation_angle=90)
    base_vols = _volumes(base)

    res = base.add_divertor(
        poloidal_start=250,
        poloidal_extent=40,
        layer_thickness=[2, 5, 15],
        layer_names=["div_armor", "div_heatsink", "div_body"],
        adjust_layer=adjust_layer,
        adjust_layer_with="outer",
        shape="island",
    )

    assert "div_armor" in res.names()
    assert "div_heatsink" in res.names()
    assert "div_body" in res.names()
    res_vols = _volumes(res)
    assert res_vols["plasma"] == pytest.approx(base_vols["plasma"], rel=1e-6)
    assert res_vols["vv_cc"] == pytest.approx(base_vols["vv_cc"], rel=1e-6)
    # Island divertor redistributes space between blanket, divertor, and vacuum with zero overlap
    assert _total_non_plasma_volume(res) == pytest.approx(_total_non_plasma_volume(base), rel=1e-4)
    for obj, *_ in res:
        assert obj.isValid()


@pytest.mark.parametrize("corner_radius", [0.0, 4.0])
def test_island_divertor_corners_and_raised_targets(corner_radius):
    base = _named_blanket_tokamak(rotation_angle=90)
    res = base.add_divertor(
        poloidal_start=250,
        poloidal_extent=40,
        layer_thickness=[2, 4, 15],
        layer_names=["div_armor", "div_heatsink", "div_body"],
        adjust_layer=True,
        shape="island",
        shape_params={
            "dome_height": 18.0,
            "dome_width": 0.30,
            "throat_depth": 10.0,
            "throat_width": 0.18,
            "inner_target_height": 6.0,
            "outer_target_height": 5.0,
            "corner_radius": corner_radius,
        },
    )
    assert _total_non_plasma_volume(res) == pytest.approx(_total_non_plasma_volume(base), rel=1e-4)
    for obj, *_ in res:
        assert obj.isValid()


def test_island_divertor_single_layer_and_double_null():
    base = _named_blanket_tokamak(rotation_angle=90)
    res = (
        base.add_divertor(
            poloidal_start=250,
            poloidal_extent=40,
            layer_thickness=[25],
            layer_names=["lower_div"],
            adjust_layer=True,
            shape="island",
        )
        .add_divertor(
            poloidal_start=70,
            poloidal_extent=40,
            layer_thickness=[2, 5, 15],
            layer_names=["upper_armor", "upper_heatsink", "upper_body"],
            adjust_layer=True,
            shape="island",
        )
    )
    assert "lower_div" in res.names()
    assert "upper_armor" in res.names()
    assert "upper_heatsink" in res.names()
    assert "upper_body" in res.names()
    assert _total_non_plasma_volume(res) == pytest.approx(_total_non_plasma_volume(base), rel=1e-4)


@pytest.mark.parametrize("toroidal_full_extent", [True, False])
def test_island_divertor_imprints_without_overlaps(toroidal_full_extent):
    from collections import defaultdict

    base = _named_blanket_tokamak(rotation_angle=90)
    kwargs = {} if toroidal_full_extent else {"toroidal_start": 15, "toroidal_extent": 45}
    reactor = base.add_divertor(
        poloidal_start=250,
        poloidal_extent=40,
        layer_thickness=[2, 5, 15],
        layer_names=["div_armor", "div_heatsink", "div_body"],
        adjust_layer=True,
        adjust_layer_with="outer",
        toroidal_full_extent=toroidal_full_extent,
        shape="island",
        **kwargs,
    )

    solid_count = sum(len(obj.moved(loc).Solids()) for obj, _, loc, _ in reactor)
    shape, origins = imprint(reactor)
    assert len(shape.Solids()) == solid_count
    assert [orig for orig in origins.values() if len(orig) > 1] == []

    parts_on_face = defaultdict(set)
    for solid, solid_origins in origins.items():
        for face in solid.Faces():
            parts_on_face[face].update(origin.split("/")[-1] for origin in solid_origins)
    shared = {tuple(sorted(parts)) for parts in parts_on_face.values() if len(parts) == 2}
    assert ("div_armor", "vacuum") in shared
    assert ("div_armor", "div_heatsink") in shared
    assert ("div_body", "div_heatsink") in shared
    assert ("div_body", "vv") in shared


def test_island_shape_validation():
    base = _named_blanket_tokamak(rotation_angle=90)
    with pytest.raises(ValueError, match="shape must be"):
        base.add_divertor(250, 40, [2, 5, 15], ["a", "h", "b"], shape="invalid")

    with pytest.raises(ValueError, match="only supported when shape is 'island' or 'v-shaped'"):
        base.add_divertor(250, 40, [2, 5, 15], ["a", "h", "b"], shape="conformal", shape_params={"dome_height": 10})

    with pytest.raises(ValueError, match="Unknown shape_params"):
        base.add_divertor(250, 40, [2, 5, 15], ["a", "h", "b"], shape="island", shape_params={"bad_key": 10})

    with pytest.raises(ValueError, match="clear of the plasma"):
        base.add_divertor(250, 40, [2, 5, 15], ["a", "h", "b"], shape="island", shape_params={"dome_height": 60.0})

    with pytest.raises(ValueError, match="total divertor depth"):
        base.add_divertor(
            250, 40, [2, 5, 15], ["a", "h", "b"], adjust_layer=False, shape="island", shape_params={"throat_depth": 18.0}
        )

    with pytest.raises(ValueError, match="less than 0.98"):
        base.add_divertor(
            250, 40, [2, 5, 15], ["a", "h", "b"], shape="island", shape_params={"dome_width": 0.6, "throat_width": 0.25}
        )

    with pytest.raises(ValueError, match="less than 0.98"):
        base.add_divertor(
            250,
            40,
            [2, 5, 15],
            ["a", "h", "b"],
            shape="island",
            shape_params={"dome_width": 0.5, "inner_throat_width": 0.3, "outer_throat_width": 0.2},
        )


def test_island_asymmetric_throat_widths():
    base = _named_blanket_tokamak(rotation_angle=90)
    res = base.add_divertor(
        poloidal_start=250,
        poloidal_extent=40,
        layer_thickness=[2, 5, 15],
        layer_names=["div_armor", "div_heatsink", "div_body"],
        adjust_layer=True,
        shape="island",
        shape_params={
            "dome_height": 16.0,
            "dome_width": 0.30,
            "throat_depth": 12.0,
            "inner_throat_width": 0.14,
            "outer_throat_width": 0.28,
            "corner_radius": 2.0,
        },
    )
    assert _total_non_plasma_volume(res) == pytest.approx(_total_non_plasma_volume(base), rel=1e-4)
    for obj, *_ in res:
        assert obj.isValid()


@pytest.mark.parametrize("adjust_layer", [False, True])
def test_v_shaped_divertor_multi_layer_and_volume_conservation(adjust_layer):
    base = _named_blanket_tokamak(rotation_angle=90)
    base_vols = _volumes(base)

    res = base.add_divertor(
        poloidal_start=250,
        poloidal_extent=40,
        layer_thickness=[2, 5],
        layer_names=["div_armor", "div_heatsink"],
        adjust_layer=adjust_layer,
        adjust_layer_with="outer",
        shape="v-shaped",
        shape_params={"slot_depth": 18.0},
    )

    assert "div_armor" in res.names()
    assert "div_heatsink" in res.names()
    res_vols = _volumes(res)
    assert res_vols["plasma"] == pytest.approx(base_vols["plasma"], rel=1e-6)
    assert res_vols["vv_cc"] == pytest.approx(base_vols["vv_cc"], rel=1e-6)
    assert _total_non_plasma_volume(res) == pytest.approx(_total_non_plasma_volume(base), rel=1e-4)
    for obj, *_ in res:
        assert obj.isValid()


@pytest.mark.parametrize("corner_radius", [0.0, 3.0])
def test_v_shaped_divertor_asymmetric_lips_and_corners(corner_radius):
    base = _named_blanket_tokamak(rotation_angle=90)
    res = base.add_divertor(
        poloidal_start=250,
        poloidal_extent=40,
        layer_thickness=[2, 4],
        layer_names=["div_armor", "div_heatsink"],
        shape="v-shaped",
        shape_params={
            "slot_depth": 22.0,
            "apex_position": 0.72,
            "apex_width": 0.10,
            "inner_shoulder_width": 0.14,
            "outer_shoulder_width": 0.16,
            "inner_lip_height": 5.0,
            "outer_lip_height": 4.0,
            "corner_radius": corner_radius,
        },
    )
    assert _total_non_plasma_volume(res) == pytest.approx(_total_non_plasma_volume(base), rel=1e-4)
    for obj, *_ in res:
        assert obj.isValid()


def test_v_shaped_divertor_double_null():
    base = _named_blanket_tokamak(rotation_angle=90)
    res = (
        base.add_divertor(
            poloidal_start=250,
            poloidal_extent=40,
            layer_thickness=[2, 5],
            layer_names=["lower_armor", "lower_heatsink"],
            shape="v-shaped",
            shape_params={"slot_depth": 20.0},
        )
        .add_divertor(
            poloidal_start=70,
            poloidal_extent=40,
            layer_thickness=[2, 5],
            layer_names=["upper_armor", "upper_heatsink"],
            shape="v-shaped",
            shape_params={"slot_depth": 20.0},
        )
    )
    assert "lower_armor" in res.names()
    assert "lower_heatsink" in res.names()
    assert "upper_armor" in res.names()
    assert "upper_heatsink" in res.names()
    assert _total_non_plasma_volume(res) == pytest.approx(_total_non_plasma_volume(base), rel=1e-4)


def test_v_shaped_divertor_tilted_long_leg():
    base = _named_blanket_tokamak(rotation_angle=90)
    res = base.add_divertor(
        poloidal_start=252,
        poloidal_extent=58,
        layer_thickness=[2, 5],
        layer_names=["div_armor", "div_heatsink"],
        shape="v-shaped",
        shape_params={
            "slot_depth": 32.0,
            "tilt_angle": 48.0,
            "apex_width": 0.10,
            "inner_shoulder_width": 0.14,
            "outer_shoulder_width": 0.58,
            "inner_lip_height": 4.0,
            "outer_lip_height": 4.0,
            "corner_radius": 2.0,
        },
    )
    solid_count = sum(len(obj.moved(loc).Solids()) for obj, _, loc, _ in res)
    shape, origins = imprint(res)
    assert len(shape.Solids()) == solid_count
    assert [orig for orig in origins.values() if len(orig) > 1] == []
    assert _total_non_plasma_volume(res) == pytest.approx(_total_non_plasma_volume(base), rel=1e-4)


@pytest.mark.parametrize("toroidal_full_extent", [True, False])
def test_v_shaped_divertor_imprints_without_overlaps(toroidal_full_extent):
    from collections import defaultdict

    base = _named_blanket_tokamak(rotation_angle=90)
    kwargs = {} if toroidal_full_extent else {"toroidal_start": 15, "toroidal_extent": 45}
    reactor = base.add_divertor(
        poloidal_start=250,
        poloidal_extent=40,
        layer_thickness=[2, 5],
        layer_names=["div_armor", "div_heatsink"],
        toroidal_full_extent=toroidal_full_extent,
        shape="v-shaped",
        shape_params={"slot_depth": 18.0},
        **kwargs,
    )

    solid_count = sum(len(obj.moved(loc).Solids()) for obj, _, loc, _ in reactor)
    shape, origins = imprint(reactor)
    assert len(shape.Solids()) == solid_count
    assert [orig for orig in origins.values() if len(orig) > 1] == []

    parts_on_face = defaultdict(set)
    for solid, solid_origins in origins.items():
        for face in solid.Faces():
            parts_on_face[face].update(origin.split("/")[-1] for origin in solid_origins)
    shared = {tuple(sorted(parts)) for parts in parts_on_face.values() if len(parts) == 2}
    assert ("div_armor", "vacuum") in shared
    assert ("div_armor", "div_heatsink") in shared
    assert ("breeder", "div_heatsink") in shared


def test_v_shaped_shape_validation():
    base = _named_blanket_tokamak(rotation_angle=90)
    with pytest.raises(ValueError, match="shape must be"):
        base.add_divertor(250, 40, [2, 5], ["a", "h"], shape="v_shaped")

    with pytest.raises(ValueError, match="Unknown shape_params"):
        base.add_divertor(250, 40, [2, 5], ["a", "h"], shape="v-shaped", shape_params={"dome_height": 10})

    with pytest.raises(ValueError, match="apex_position"):
        base.add_divertor(250, 40, [2, 5], ["a", "h"], shape="v-shaped", shape_params={"apex_position": 1.2})

    with pytest.raises(ValueError, match="tilt_angle"):
        base.add_divertor(250, 40, [2, 5], ["a", "h"], shape="v-shaped", shape_params={"tilt_angle": 85.0})

    with pytest.raises(ValueError, match="less than 0.96"):
        base.add_divertor(
            250,
            40,
            [2, 5],
            ["a", "h"],
            shape="v-shaped",
            shape_params={"inner_shoulder_width": 0.5, "outer_shoulder_width": 0.5},
        )

    with pytest.raises(ValueError, match="at least 0.04"):
        base.add_divertor(
            250,
            40,
            [2, 5],
            ["a", "h"],
            shape="v-shaped",
            shape_params={"inner_shoulder_width": 0.01, "inner_lip_height": 3.0},
        )

    with pytest.raises(ValueError, match="clear of the plasma"):
        base.add_divertor(250, 40, [2, 5], ["a", "h"], shape="v-shaped", shape_params={"inner_lip_height": 60.0})

    with pytest.raises(ValueError, match="zero or negative"):
        base.add_divertor(
            250,
            40,
            [30, 30],
            ["a", "h"],
            adjust_layer=True,
            adjust_layer_with="inner",
            shape="v-shaped",
        )
