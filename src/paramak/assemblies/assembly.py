# Creates an assembly class that inherits from cadquery's assembly class
# and adds a few convenience methods names(), rename() and split_solids()

from __future__ import annotations

import math
import re
import warnings
from typing import Sequence

import cadquery as cq

from .divertor import add_divertor_to_assembly


class Assembly(cq.Assembly):
    """Nested assembly of Workplane and Shape objects defining their relative positions."""

    elongation = None
    triangularity = None
    major_radius = None
    minor_radius = None
    _tokamak_build = None

    def _copy_metadata(self, target):
        """Copies tokamak geometry metadata to another Assembly instance."""
        target.elongation = self.elongation
        target.triangularity = self.triangularity
        target.major_radius = self.major_radius
        target.minor_radius = self.minor_radius
        if self._tokamak_build is not None:
            copied = dict(self._tokamak_build)
            for key in ("center_column_names", "protected_names", "divertor_names"):
                copied[key] = set(copied.get(key, set()))
            copied["part_pair_indices"] = dict(copied.get("part_pair_indices", {}))
            copied["part_2d"] = {k: list(v) for k, v in copied.get("part_2d", {}).items()}
            copied["vacuum_2d"] = list(copied.get("vacuum_2d", []))
            copied["plasma_2d"] = copied.get("plasma_2d")
            copied["extra_cut_shapes"] = list(copied.get("extra_cut_shapes", []))
            target._tokamak_build = copied

    def _remap_tokamak_build(self, name_groups):
        """Updates tracked part names in _tokamak_build after rename() or split_solids()."""
        if self._tokamak_build is None:
            return
        build = self._tokamak_build
        for key in ("center_column_names", "protected_names", "divertor_names"):
            updated = set()
            for name in build.get(key, set()):
                updated.update(name_groups.get(name, [name]))
            build[key] = updated

        updated_indices = {}
        for name, pair_index in build.get("part_pair_indices", {}).items():
            for mapped_name in name_groups.get(name, [name]):
                updated_indices[mapped_name] = pair_index
        build["part_pair_indices"] = updated_indices

        updated_2d = {}
        for name, faces in build.get("part_2d", {}).items():
            mapped = name_groups.get(name, [name])
            if len(mapped) == 1:
                updated_2d[mapped[0]] = faces
        build["part_2d"] = updated_2d

    def names(self):
        names = []
        for part in self:
            names.append(part[1].split('/')[-1])
        return names

    def rename(self, old: str, new: str):
        """Returns a new Assembly with the part(s) named ``old`` renamed to ``new``.

        Matches either a single part whose name equals ``old``, or a group of
        numbered parts that share ``old`` as a base name (``old_1``, ``old_2``
        ...), such as the pieces of a part split by a cut or by
        :meth:`split_solids`. In the group case each member is renamed to
        ``new_1``, ``new_2`` ... preserving the original numbering. A member
        that has itself been split (``old_2_1``, ``old_2_2``) is renamed with
        the rest of the group.

        Args:
            old: the existing part name (or split-solid base name) to replace.
            new: the replacement name (or base name for a split-solid group).

        Raises:
            ValueError: if a resulting name would collide with another part,
                because cadquery assembly names must be unique.
        """
        leaf_names = self.names()

        if old in leaf_names:
            remap = {old: new}
        else:
            # fall back to a group of numbered parts sharing ``old`` as base name,
            # including the numbered pieces of a member that a cut has split
            numbers = re.compile(rf'{re.escape(old)}((?:_\d+)+)')
            remap = {}
            for leaf in leaf_names:
                match = numbers.fullmatch(leaf)
                if match:
                    remap[leaf] = f'{new}{match.group(1)}'

        if not remap:
            warnings.warn(f'Part with name {old} not found')
            return self

        # assembly names must stay unique
        unchanged = [name for name in leaf_names if name not in remap]
        targets = list(remap.values())
        for target in targets:
            if target in unchanged or targets.count(target) > 1:
                raise ValueError(
                    f'Cannot rename to {target!r}, that name already exists in the '
                    'assembly and assembly names must be unique.'
                )

        new_assembly = Assembly()
        for obj, full_path, loc, color in self:
            leaf = full_path.split('/')[-1]
            new_assembly.add(obj, name=remap.get(leaf, leaf), color=color, loc=loc)

        self._copy_metadata(new_assembly)
        new_assembly._remap_tokamak_build({old_name: [new_name] for old_name, new_name in remap.items()})
        return new_assembly

    def split_solids(self):
        """
        Explodes any part containing multiple solids into individually named parts.

        Naming convention:
          - Single-solid parts: name unchanged
          - Multi-solid parts: <original_name>_1, <original_name>_2, ... <original_name>_N,
            in the order the solids appear in the part

        Example:
          'add_extra_cut_shape_1' with 16 solids becomes:
          'add_extra_cut_shape_1_1' through 'add_extra_cut_shape_1_16'
        """
        new_assembly = Assembly()
        name_groups = {}

        for part in self:
            obj, full_path, loc, color = part
            leaf_name = full_path.split('/')[-1]
            before_names = set(new_assembly.objects)
            new_assembly._add_split_solids(obj, leaf_name, color, loc)
            name_groups[leaf_name] = list(set(new_assembly.objects) - before_names)

        self._copy_metadata(new_assembly)
        new_assembly._remap_tokamak_build(name_groups)
        return new_assembly

    def add_divertor(
        self,
        poloidal_start: float,
        poloidal_extent: float,
        layer_thickness: Sequence[float],
        layer_names: Sequence[str] | None = None,
        rotate_clockwise: bool = False,
        adjust_layer: bool = False,
        adjust_layer_with: str = "outer",
        toroidal_start: float | None = None,
        toroidal_extent: float | None = None,
        toroidal_full_extent: bool = True,
        colors: dict | None = None,
        shape: str = "conformal",
        shape_params: dict | None = None,
    ) -> Assembly:
        """Returns a new Assembly with a parametric multi-layer divertor replacing
        the overlapping blanket volume.

        Args:
            poloidal_start: starting poloidal angle in degrees (measured
                counter-clockwise from the outboard midplane).
            poloidal_extent: angular extent in degrees from ``poloidal_start``.
            layer_thickness: thicknesses of the divertor layers ordered from
                the plasma-facing surface outwards along the plasma normal.
            layer_names: optional names for each divertor layer (same length as
                ``layer_thickness``). Defaults to ``divertor_layer_1``, ...
                Colliding names across repeated calls are auto-suffixed with a warning.
            rotate_clockwise: if False (default), extends counter-clockwise from
                ``poloidal_start``; if True, extends clockwise.
            adjust_layer: if True, adjusts the outermost divertor layer's outer
                surface to snap to a blanket layer boundary. Defaults to False.
            adjust_layer_with: ``"outer"`` (default) or ``"inner"`` surface of
                the blanket layer (or adjacent solid layers across a gap) when
                ``adjust_layer=True``.
            toroidal_start: toroidal starting angle in degrees relative to
                ``rotation_start_angle``. Required when ``toroidal_full_extent=False``.
            toroidal_extent: toroidal angular extent in degrees. Required when
                ``toroidal_full_extent=False``.
            toroidal_full_extent: if True (default), spans the full reactor
                ``rotation_angle`` and ignores ``toroidal_start`` / ``toroidal_extent``.
            colors: optional color mapping keyed by divertor layer name.
            shape: divertor cross-section profile shape, ``"conformal"`` (default),
                ``"island"`` (W-shaped cassette with targets, pumping throats,
                and central dome), or ``"v-shaped"`` (conformal liner following a
                deep V-shaped pocket into the blanket).
            shape_params: optional dictionary of geometry parameters.
                For ``shape="island"``: ``dome_height``, ``dome_width``,
                ``throat_depth``, ``throat_width``, ``inner_throat_width``,
                ``outer_throat_width``, ``inner_target_height``,
                ``outer_target_height``, and ``corner_radius``.
                For ``shape="v-shaped"``: ``slot_depth``, ``tilt_angle``,
                ``apex_position``, ``apex_width``, ``inner_shoulder_width``,
                ``outer_shoulder_width``, ``inner_lip_height``,
                ``outer_lip_height``, and ``corner_radius``.
        """
        return add_divertor_to_assembly(
            self,
            poloidal_start=poloidal_start,
            poloidal_extent=poloidal_extent,
            layer_thickness=layer_thickness,
            layer_names=layer_names,
            rotate_clockwise=rotate_clockwise,
            adjust_layer=adjust_layer,
            adjust_layer_with=adjust_layer_with,
            toroidal_start=toroidal_start,
            toroidal_extent=toroidal_extent,
            toroidal_full_extent=toroidal_full_extent,
            colors=colors,
            shape=shape,
            shape_params=shape_params,
        )

    def _add_split_solids(self, obj, name, color=None, loc=None, number_by_position=False):
        """Adds an object directly if it has at most one solid, or adds each
        solid with a numbered name if the object contains multiple solids.

        The solids are numbered in the order they appear in the object, or
        with number_by_position from the lowest centre of mass upwards, then
        outwards from the z axis, then anticlockwise around it from the x
        axis. A cut gives its pieces in no particular order, so the reactors
        number them by position to keep the names the same from run to run."""
        if isinstance(obj, cq.Workplane):
            solids = obj.solids().vals()
            plane = obj.plane
        elif isinstance(obj, cq.Shape):
            solids = obj.Solids()
            plane = None
        else:
            solids = []

        if len(solids) <= 1:
            self._check_names_are_free([name])
            self.add(obj, name=name, color=color, loc=loc)
            return

        if number_by_position:
            solids = _ordered_by_position(solids)
        split_names = [f"{name}_{idx}" for idx in range(1, len(solids) + 1)]
        self._check_names_are_free(split_names, split_from=name)

        for split_name, solid in zip(split_names, solids):
            split_obj = cq.Workplane(plane).add(solid) if plane is not None else solid
            self.add(split_obj, name=split_name, color=color, loc=loc)

    def _check_names_are_free(self, names, split_from=None):
        """Raises a ValueError if any of ``names`` is already a part name,
        saying which split made the clashing name when there is one."""
        clashes = sorted(set(names) & self.objects.keys())
        if not clashes:
            return
        if split_from is not None:
            reason = (
                f"Splitting {split_from!r} into {len(names)} solids makes the names {names[0]} to {names[-1]}, "
                f"which clash with the existing part(s) {', '.join(clashes)}."
            )
        else:
            reason = f"The following names are already in the assembly: {', '.join(clashes)}."
        raise ValueError(f"Unique names are required for Assembly. {reason} Please rename one of them.")


def _ordered_by_position(solids):
    """Returns the solids ordered from the lowest centre of mass upwards, then
    outwards from the z axis, then anticlockwise around it from the x axis.

    Values within a tolerance of each other count as equal, so pieces that
    should tie, like toroidal sectors at the same height, are not ordered by
    noise in the centre of mass. The noise grows with the size of the model,
    so the tolerance is a fraction of the largest dimension of the solids."""
    boxes = [solid.BoundingBox() for solid in solids]
    size = max(
        max(box.xmax for box in boxes) - min(box.xmin for box in boxes),
        max(box.ymax for box in boxes) - min(box.ymin for box in boxes),
        max(box.zmax for box in boxes) - min(box.zmin for box in boxes),
    )
    tolerance = 1e-5 * size
    angle_tolerance = 1e-2  # degrees

    def position(solid, box):
        center = solid.Center()
        radius = math.hypot(center.x, center.y)
        angle = math.degrees(math.atan2(center.y, center.x)) % 360
        if radius < tolerance or 360 - angle < angle_tolerance:
            # a piece centred on the z axis has no angle, and a piece centred
            # on the x axis is at 0, never just below 360
            angle = 0.0
        # the outer edges come first, so rings centred on the z axis are ordered outwards
        return (center.z, radius, angle, box.xmax, box.ymax, box.zmax, box.xmin, box.ymin, box.zmin)

    columns = list(zip(*(position(solid, box) for solid, box in zip(solids, boxes))))
    tolerances = [tolerance, tolerance, angle_tolerance] + [tolerance] * 6
    keys = list(zip(*(_ranks_within_tolerance(column, tol) for column, tol in zip(columns, tolerances))))
    return [solids[index] for index in sorted(range(len(solids)), key=keys.__getitem__)]


def _ranks_within_tolerance(values, tolerance):
    """The rank of each value once sorted, where a value within the tolerance
    of the one before it shares its rank."""
    order = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0] * len(values)
    for previous, current in zip(order, order[1:]):
        ranks[current] = ranks[previous] + (values[current] - values[previous] > tolerance)
    return ranks
