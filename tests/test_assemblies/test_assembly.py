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


def test_parts_from_uses_recorded_split_names():
    multi_solid = cq.Compound.makeCompound([
        cq.Workplane().transformed(offset=(5, 0, 0)).sphere(1).val(),
        cq.Workplane().transformed(offset=(0, 0, 5)).sphere(1).val(),
        cq.Workplane().transformed(offset=(2, 0, 0)).sphere(1).val(),
    ])
    assembly = Assembly()
    assembly._add_split_solids(multi_solid, "layer")
    assembly.add(cq.Workplane().box(1, 1, 1), name="single")

    assert assembly.parts_from("layer") == ["layer_1", "layer_2", "layer_3"]
    solids = {name.split("/")[-1]: obj for obj, name, _loc, _color in assembly}
    centers = [solids[name].Center() for name in assembly.parts_from("layer")]
    assert [center.z for center in centers] == pytest.approx([0, 0, 5])
    assert [center.x for center in centers] == pytest.approx([2, 5, 0])
    assert assembly.parts_from("single") == ["single"]
    assert assembly.parts_from("missing") == []


def test_parts_from_does_not_infer_a_split_from_a_user_name_suffix():
    assembly = Assembly()
    assembly.add(cq.Workplane().box(1, 1, 1), name="add_extra_cut_shape_1")

    assert assembly.parts_from("add_extra_cut_shape") == []
    assert assembly.parts_from("add_extra_cut_shape_1") == ["add_extra_cut_shape_1"]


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


def test_rename_does_not_treat_a_user_name_suffix_as_a_group():
    assembly = Assembly()
    assembly.add(cq.Workplane().box(1, 1, 1), name="blanket_1")

    with pytest.warns(UserWarning):
        result = assembly.rename("blanket", "breeder")

    assert result.names() == ["blanket_1"]


def test_rename_recorded_split_group():
    multi_solid = cq.Compound.makeCompound([
        cq.Workplane().sphere(1).val(),
        cq.Workplane().transformed(offset=(0, 0, 5)).sphere(1).val(),
    ])
    assembly = Assembly()
    assembly._add_split_solids(multi_solid, "layer")
    assembly.add(cq.Workplane().moveTo(10, 0).box(1, 1, 1), name="layer_3")

    renamed = assembly.rename("layer", "first wall")

    # layer_3 is a separate part, not a piece of the split layer
    assert renamed.names() == ["first wall_1", "first wall_2", "layer_3"]
    assert renamed.parts_from("first wall") == ["first wall_1", "first wall_2"]
    assert renamed.parts_from("layer") == []


def test_rename_onto_a_recorded_original_name_raises():
    multi_solid = cq.Compound.makeCompound([
        cq.Workplane().sphere(1).val(),
        cq.Workplane().transformed(offset=(0, 0, 5)).sphere(1).val(),
    ])
    assembly = Assembly()
    assembly._add_split_solids(multi_solid, "layer")
    assembly.add(cq.Workplane().moveTo(10, 0).box(1, 1, 1), name="other")

    with pytest.raises(ValueError, match="parts_from"):
        assembly.rename("other", "layer")


def test_split_pieces_are_numbered_around_the_axis_ignoring_noise():
    # pieces at the same height and radius, with tiny height differences in the
    # opposite order to their angle, like the noise in OCC's centre of mass
    angles = [0, 90, 180, 270]
    heights = [4e-6, 3e-6, 2e-6, -1e-6]
    pieces = [
        cq.Workplane()
        .transformed(offset=(10 * math.cos(math.radians(angle)), 10 * math.sin(math.radians(angle)), z))
        .sphere(1)
        .val()
        for angle, z in zip(angles, heights)
    ]
    assembly = Assembly()
    assembly._add_split_solids(cq.Compound.makeCompound(pieces[::-1]), "layer")

    solids = {name.split("/")[-1]: obj for obj, name, _loc, _color in assembly}
    centers = [solids[name].Center() for name in assembly.parts_from("layer")]
    assert [round(math.degrees(math.atan2(c.y, c.x))) % 360 for c in centers] == angles
