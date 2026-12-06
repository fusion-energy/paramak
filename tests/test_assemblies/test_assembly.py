import math

import cadquery as cq
import pytest

from paramak.assemblies.assembly import Assembly


def _box_and_sphere_assembly():
    assembly = Assembly()
    assembly.add(cq.Workplane().box(1, 1, 1), name="box1", color=cq.Color(0.5, 0.5, 0.5))
    assembly.add(cq.Workplane().moveTo(2, 2).sphere(1), name="sphere")
    return assembly


def test_names():
    assert _box_and_sphere_assembly().names() == ['box1', 'sphere']


def test_remove_uses_cadquery_remove():
    # paramak relies on cadquery's Assembly.remove rather than overriding it
    assert Assembly.remove is cq.Assembly.remove


def test_remove_is_in_place_and_returns_self():
    assembly = _box_and_sphere_assembly()

    result = assembly.remove('sphere')

    assert result is assembly
    assert isinstance(result, Assembly)
    assert assembly.names() == ['box1']
    assert 'sphere' not in assembly.objects
    assert len(assembly.toCompound().Solids()) == 1


def test_remove_each_part():
    assembly = _box_and_sphere_assembly()
    assert assembly.remove('box1').names() == ['sphere']

    assembly = _box_and_sphere_assembly()
    assert assembly.remove('sphere').remove('box1').names() == []


def test_remove_missing_name_raises():
    assembly = _box_and_sphere_assembly()

    with pytest.raises(ValueError, match='bosdfsdf'):
        assembly.remove('bosdfsdf')

    assert assembly.names() == ['box1', 'sphere']


def test_remove_nested_part_and_subassembly():
    sub = Assembly(name="magnets")
    sub.add(cq.Workplane().box(1, 1, 1), name="coil_1")
    sub.add(cq.Workplane().moveTo(5, 0).box(1, 1, 1), name="coil_2")

    assembly = _box_and_sphere_assembly()
    assembly.add(sub)

    assembly.remove('magnets/coil_1')
    assert assembly.names() == ['box1', 'sphere', 'coil_2']

    assembly.remove('magnets')
    assert assembly.names() == ['box1', 'sphere']
    assert not any(key.startswith('magnets') for key in assembly.objects)


def test_split_solids():
    # A compound with 2 solids (two spheres at different positions)
    multi_solid = cq.Compound.makeCompound([
        cq.Workplane().moveTo(0, 0).sphere(1).val(),
        cq.Workplane().moveTo(10, 0).sphere(1).val(),
    ])
    single_solid = cq.Workplane().box(1, 1, 1)

    assembly = Assembly()
    assembly.add(multi_solid, name="multi")
    assembly.add(single_solid, name="single")

    split = assembly.split_solids()

    # single-solid part keeps its name unchanged
    # multi-solid part becomes multi_1 and multi_2
    assert split.names() == ['multi_1', 'multi_2', 'single']


def centers_by_name(assembly):
    return {name.split("/")[-1]: obj.Center() for obj, name, _loc, _color in assembly}


def test_split_solids_numbers_the_solids_in_the_order_they_appear():
    "split_solids() keeps the order of the solids, so existing names do not move to another solid"
    multi_solid = cq.Compound.makeCompound([
        cq.Workplane().transformed(offset=(5, 0, 0)).sphere(1).val(),
        cq.Workplane().transformed(offset=(0, 0, 5)).sphere(1).val(),
        cq.Workplane().transformed(offset=(2, 0, 0)).sphere(1).val(),
    ])
    assembly = Assembly()
    assembly.add(multi_solid, name="layer")

    centers = centers_by_name(assembly.split_solids())

    assert list(centers) == ["layer_1", "layer_2", "layer_3"]
    assert [center.x for center in centers.values()] == pytest.approx([5, 0, 2])
    assert [center.z for center in centers.values()] == pytest.approx([0, 5, 0])


def test_split_pieces_can_be_numbered_by_position():
    multi_solid = cq.Compound.makeCompound([
        cq.Workplane().transformed(offset=(5, 0, 0)).sphere(1).val(),
        cq.Workplane().transformed(offset=(0, 0, 5)).sphere(1).val(),
        cq.Workplane().transformed(offset=(2, 0, 0)).sphere(1).val(),
    ])
    assembly = Assembly()
    assembly._add_split_solids(multi_solid, "layer", number_by_position=True)
    assembly.add(cq.Workplane().box(1, 1, 1), name="single")

    centers = centers_by_name(assembly)

    assert list(centers) == ["layer_1", "layer_2", "layer_3", "single"]
    assert [centers[f"layer_{i}"].z for i in (1, 2, 3)] == pytest.approx([0, 0, 5])
    assert [centers[f"layer_{i}"].x for i in (1, 2, 3)] == pytest.approx([2, 5, 0])


def test_split_name_collision_raises_paramak_error_before_adding_parts():
    multi_solid = cq.Compound.makeCompound([
        cq.Workplane().sphere(1).val(),
        cq.Workplane().transformed(offset=(0, 0, 5)).sphere(1).val(),
    ])
    assembly = Assembly()
    assembly.add(cq.Workplane().box(1, 1, 1), name="a_1")

    with pytest.raises(ValueError, match="Unique names are required for Assembly.*a_1"):
        assembly._add_split_solids(multi_solid, "a")

    assert assembly.names() == ["a_1"]


def test_rename_single_and_chain():
    assembly = Assembly()
    assembly.add(cq.Workplane().box(1, 1, 1), name="layer_1")
    assembly.add(cq.Workplane().moveTo(5, 0).box(1, 1, 1), name="layer_2")

    renamed = assembly.rename("layer_1", "first wall").rename("layer_2", "blanket")

    assert renamed.names() == ["first wall", "blanket"]
    # the original assembly is left unchanged
    assert assembly.names() == ["layer_1", "layer_2"]


def test_rename_missing_name_warns_and_is_unchanged():
    assembly = Assembly()
    assembly.add(cq.Workplane().box(1, 1, 1), name="layer_1")

    with pytest.warns(UserWarning):
        result = assembly.rename("does_not_exist", "foo")

    assert result.names() == ["layer_1"]


def test_rename_to_existing_name_raises():
    assembly = Assembly()
    assembly.add(cq.Workplane().box(1, 1, 1), name="layer_1")
    assembly.add(cq.Workplane().moveTo(5, 0).box(1, 1, 1), name="layer_2")

    with pytest.raises(ValueError):
        assembly.rename("layer_1", "layer_2")


def test_rename_split_solid_group():
    multi_solid = cq.Compound.makeCompound([
        cq.Workplane().moveTo(0, 0).sphere(1).val(),
        cq.Workplane().moveTo(10, 0).sphere(1).val(),
    ])
    assembly = Assembly()
    assembly.add(multi_solid, name="coil")

    split = assembly.split_solids()
    assert split.names() == ["coil_1", "coil_2"]

    renamed = split.rename("coil", "tf coil")
    assert renamed.names() == ["tf coil_1", "tf coil_2"]


# pieces at the same height and radius, with tiny height differences in the
# opposite order to their angle, like the noise in OCC's centre of mass. The
# second set of heights sits either side of 0.0005, where rounding to three
# decimal places would put the pieces in different groups. The noise grows
# with the size of the model, so the last set is a model 1000 times larger
@pytest.mark.parametrize(
    "heights, scale",
    [
        ([4e-6, 3e-6, 2e-6, -1e-6], 1),
        ([0.0005004, 0.0005002, 0.0004998, 0.0004996], 1),
        ([4e-3, 3e-3, 2e-3, -1e-3], 1000),
    ],
)
def test_split_pieces_are_numbered_around_the_axis_ignoring_noise(heights, scale):
    angles = [0, 90, 180, 270]
    pieces = [
        cq.Workplane()
        .transformed(
            offset=(10 * scale * math.cos(math.radians(angle)), 10 * scale * math.sin(math.radians(angle)), z)
        )
        .sphere(scale)
        .val()
        for angle, z in zip(angles, heights)
    ]
    assembly = Assembly()
    assembly._add_split_solids(cq.Compound.makeCompound(pieces[::-1]), "layer", number_by_position=True)

    centers = centers_by_name(assembly)
    assert list(centers) == ["layer_1", "layer_2", "layer_3", "layer_4"]
    assert [round(math.degrees(math.atan2(c.y, c.x))) % 360 for c in centers.values()] == angles


def test_split_pieces_centred_on_the_axis_are_numbered_outwards():
    "rings around the z axis all have their centre of mass on it, so their angle is only noise"
    radii = [20, 300, 120, 60]
    rings = [cq.Workplane("XY").circle(radius).circle(radius - 5).extrude(10).val() for radius in radii]
    assembly = Assembly()
    assembly._add_split_solids(cq.Compound.makeCompound(rings), "layer", number_by_position=True)

    outer_radii = [obj.BoundingBox().xmax for obj, _name, _loc, _color in assembly]
    assert outer_radii == pytest.approx(sorted(radii))


def test_rename_group_includes_the_pieces_of_a_split_member():
    "a cut can split one of a group of numbered parts, and its pieces are renamed with the group"
    assembly = Assembly()
    for index, name in enumerate(["layer_3_module_1", "layer_3_module_2_1", "layer_3_module_2_2", "layer_3_module_3"]):
        assembly.add(cq.Workplane().moveTo(10 * index, 0).box(1, 1, 1), name=name)

    renamed = assembly.rename("layer_3_module", "fw")

    assert renamed.names() == ["fw_1", "fw_2_1", "fw_2_2", "fw_3"]
