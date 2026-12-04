# Creates an assembly class that inherits from cadquery's assembly class
# and adds convenience methods for naming, provenance, and splitting solids.

import math
import warnings

import cadquery as cq


class Assembly(cq.Assembly):
    """Nested assembly of Workplane and Shape objects defining their relative positions."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._parts_by_origin = {}

    elongation = None
    triangularity = None
    major_radius = None
    minor_radius = None

    def _copy_metadata(self, target):
        """Copies tokamak geometry metadata to another Assembly instance."""
        target.elongation = self.elongation
        target.triangularity = self.triangularity
        target.major_radius = self.major_radius
        target.minor_radius = self.minor_radius

    def names(self):
        names = []
        for part in self:
            names.append(part[1].split('/')[-1])
        return names

    def rename(self, old: str, new: str):
        """Returns a new Assembly with the part(s) named ``old`` renamed to ``new``.

        Matches either a single part whose name equals ``old``, or the group of
        parts recorded as coming from ``old`` (see :meth:`parts_from`): the
        pieces of a part split by a cut or by :meth:`split_solids`, or the
        numbered extra shapes that share ``old`` as their name. In the group
        case each member ``old_1``, ``old_2`` ... is renamed to ``new_1``,
        ``new_2`` ... preserving the original numbering.

        Args:
            old: the existing part name (or split-solid base name) to replace.
            new: the replacement name (or base name for a split-solid group).

        Raises:
            ValueError: if a resulting name would collide with another part,
                because cadquery assembly names must be unique, or if ``new``
                is already the recorded original name of other parts.
        """
        leaf_names = self.names()

        if old in leaf_names:
            remap = {old: new}
        else:
            # a recorded group, members that were renamed on their own are left alone
            remap = {
                part: f'{new}{part[len(old):]}'
                for part in self._parts_by_origin.get(old, [])
                if part in leaf_names and part.startswith(f'{old}_')
            }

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
        if new != old and new in self._parts_by_origin:
            raise ValueError(
                f'Cannot rename to {new!r}, that name is already the original name of '
                f'{self._parts_by_origin[new]}, so parts_from({new!r}) would be ambiguous.'
            )

        new_assembly = Assembly()
        for obj, full_path, loc, color in self:
            leaf = full_path.split('/')[-1]
            new_assembly.add(obj, name=remap.get(leaf, leaf), color=color, loc=loc)

        for origin, parts in self._parts_by_origin.items():
            new_origin = new if origin == old else remap.get(origin, origin)
            new_assembly._parts_by_origin[new_origin] = [remap.get(part, part) for part in parts]

        self._copy_metadata(new_assembly)
        return new_assembly

    def parts_from(self, name):
        """All part names that came from the original part `name`, including
        numbered parts (`name_1`, `name_2`, ...) created when a cut split it
        into several solids, or the numbered extra shapes that share `name`."""
        if name in self._parts_by_origin:
            return list(self._parts_by_origin[name])
        return [name] if name in self.names() else []

    def split_solids(self):
        """
        Explodes any part containing multiple solids into individually named parts.

        Naming convention:
          - Single-solid parts: name unchanged
          - Multi-solid parts: <original_name>_1, <original_name>_2, ... <original_name>_N

        Example:
          'add_extra_cut_shape_1' with 16 solids becomes:
          'add_extra_cut_shape_1_1' through 'add_extra_cut_shape_1_16'
        """
        new_assembly = Assembly()

        for part in self:
            obj, full_path, loc, color = part
            leaf_name = full_path.split('/')[-1]
            new_assembly._add_split_solids(obj, leaf_name, color, loc)

        for origin, parts in self._parts_by_origin.items():
            new_assembly._parts_by_origin[origin] = [
                new_part
                for part in parts
                for new_part in new_assembly.parts_from(part)
            ]
        self._copy_metadata(new_assembly)
        return new_assembly

    def _add_split_solids(self, obj, name, color=None, loc=None):
        """Adds an object directly if it has at most one solid, or adds each
        solid with a numbered name if the object contains multiple solids.

        The solids are numbered from the lowest centre of mass upwards, then
        outwards from the z axis, then anticlockwise around it from the x axis."""
        if isinstance(obj, cq.Workplane):
            solids = obj.solids().vals()
            plane = obj.plane
        elif isinstance(obj, cq.Shape):
            solids = obj.Solids()
            plane = None
        else:
            self._check_names_are_free([name])
            self.add(obj, name=name, color=color, loc=loc)
            return

        if len(solids) <= 1:
            self._check_names_are_free([name])
            self.add(obj, name=name, color=color, loc=loc)
            self._parts_by_origin[name] = [name]
            return

        def sort_key(solid):
            # rounded to 1e-3 so pieces that should tie, like toroidal sectors at the
            # same height, are not ordered by noise in the centre of mass (around 1e-6)
            center = solid.Center()
            bounds = solid.BoundingBox()
            # rounded before wrapping so a piece centred on the x axis is 0, never 359.999
            angle = round(math.degrees(math.atan2(center.y, center.x)), 3) % 360
            return (
                round(center.z, 3),
                round(math.hypot(center.x, center.y), 3),
                angle,
                *(
                    round(value, 3)
                    for value in (bounds.xmin, bounds.ymin, bounds.zmin, bounds.xmax, bounds.ymax, bounds.zmax)
                ),
            )

        solids = sorted(solids, key=sort_key)
        split_names = [f"{name}_{idx}" for idx in range(1, len(solids) + 1)]
        self._check_names_are_free(split_names, split_from=name)

        for idx, solid in enumerate(solids, start=1):
            split_name = f"{name}_{idx}"
            split_obj = cq.Workplane(plane).add(solid) if plane is not None else solid
            self.add(split_obj, name=split_name, color=color, loc=loc)
        self._parts_by_origin[name] = split_names

    def _record_origin(self, origin, part):
        """Records that the part named ``part`` came from ``origin``, for
        parts_from() and rename()."""
        self._parts_by_origin.setdefault(origin, []).append(part)

    def _check_names_are_free(self, names, split_from=None):
        """Raises a ValueError if any of ``names`` is already a part name,
        saying which split made the clashing name when there is one."""
        clashes = sorted(set(names) & set(self.names()))
        if not clashes:
            return
        split_origins = [
            origin for origin, parts in self._parts_by_origin.items() if origin not in parts and clashes[0] in parts
        ]
        if split_from is not None:
            reason = (
                f"Splitting {split_from!r} into {len(names)} solids makes the names {names[0]} to {names[-1]}, "
                f"which clash with the existing part(s) {', '.join(clashes)}."
            )
        elif split_origins:
            origin = split_origins[0]
            reason = (
                f"{clashes[0]!r} is already the name of a piece of {origin!r}, which was split into "
                f"{', '.join(self._parts_by_origin[origin])}."
            )
        else:
            reason = f"The following names are already in the assembly: {', '.join(clashes)}."
        raise ValueError(f"Unique names are required for Assembly. {reason} Please rename one of them.")
