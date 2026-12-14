# Creates an assembly class that inherits from cadquery's assembly class
# and adds a few convenience methods names(), rename(), parts_from() and split_solids()

import math
import warnings

import cadquery as cq


class Assembly(cq.Assembly):
    """Nested assembly of Workplane and Shape objects defining their relative positions."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # the numbered parts (origin_1, origin_2 ...) made from each original name
        self._parts_by_origin = {}

    def _copy(self):
        # cadquery copies an assembly when it is added to another one
        copy = super()._copy()
        copy._parts_by_origin = {origin: list(parts) for origin, parts in self._parts_by_origin.items()}
        return copy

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
        ``new_2`` ... preserving the original numbering. A part that is
        renamed on its own is no longer part of its group.

        Args:
            old: the existing part name (or split-solid base name) to replace.
            new: the replacement name (or base name for a split-solid group).

        Raises:
            ValueError: if a resulting name would collide with another part,
                because cadquery assembly names must be unique, or if the rename
                would make a name both a part and the original name of a group
                of parts.
        """
        leaf_names = self.names()
        groups = self._groups()
        group_rename = old not in leaf_names

        if group_rename:
            remap = {part: f'{new}{part[len(old):]}' for part in groups.get(old, [])}
        else:
            remap = {old: new}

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

        new_groups = {}
        renamed_origins = set()
        for origin, parts in groups.items():
            if group_rename and f'{origin}_'.startswith(f'{old}_') and all(part in remap for part in parts):
                # the group being renamed, or the pieces of one of its members
                origin = f'{new}{origin[len(old):]}'
                parts = [remap[part] for part in parts]
                renamed_origins.add(origin)
            else:
                # a part renamed on its own leaves its group
                parts = [part for part in parts if part not in remap]
            if not parts:
                continue
            if origin in new_groups:
                raise ValueError(
                    f'Cannot rename {old!r} to {new!r}, {origin!r} is already the original name of '
                    f'{new_groups[origin]}, so parts_from({origin!r}) would be ambiguous.'
                )
            new_groups[origin] = parts
        # only the names this rename makes are checked, so a name that is
        # already both a part and an original name does not block renaming
        # unrelated parts
        new_names = {remap.get(leaf, leaf) for leaf in leaf_names}
        clashes = sorted((renamed_origins | set(targets)) & new_names & new_groups.keys())
        if clashes:
            origin = clashes[0]
            raise ValueError(
                f'Cannot rename {old!r} to {new!r}, {origin!r} would be both a part and the original '
                f'name of {new_groups[origin]}, so parts_from({origin!r}) would be ambiguous.'
            )

        new_assembly = Assembly()
        for obj, full_path, loc, color in self:
            leaf = full_path.split('/')[-1]
            new_assembly.add(obj, name=remap.get(leaf, leaf), color=color, loc=loc)
        new_assembly._parts_by_origin = new_groups

        self._copy_metadata(new_assembly)
        return new_assembly

    def parts_from(self, name):
        """Returns the names of the parts that came from the original part
        ``name``.

        These are the numbered parts (``name_1``, ``name_2`` ...) made when a
        cut or :meth:`split_solids` split the part into several solids, or the
        numbered extra shapes that share ``name``. In a reactor the segments
        and sectors of a layer are the parts from the layer name, and the
        segments or sectors with a repeated name (``layer_3_module_1``,
        ``layer_3_module_2`` ...) are the parts from the name before the
        number (``layer_3_module``). A part that was not split
        gives its own name, and a name that is not in the assembly gives an
        empty list. Parts that have been removed or renamed on their own are
        not included.
        """
        groups = self._groups()
        if name in groups:
            return groups[name]
        return [name] if name in self.names() else []

    def _groups(self):
        """The parts recorded for each original name in this assembly and the
        assemblies nested in it, without the parts that have been removed."""
        names = set(self.names())
        groups = {}
        for _name, assembly in self.traverse():
            for origin, parts in getattr(assembly, '_parts_by_origin', {}).items():
                parts = [part for part in parts if part in names]
                if parts:
                    groups.setdefault(origin, []).extend(parts)
        return groups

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

        for part in self:
            obj, full_path, loc, color = part
            leaf_name = full_path.split('/')[-1]
            new_assembly._add_split_solids(obj, leaf_name, color, loc)

        # a part of an existing group that has now been split is replaced by its pieces
        pieces = dict(new_assembly._parts_by_origin)
        for origin, parts in self._groups().items():
            new_assembly._parts_by_origin[origin] = [piece for part in parts for piece in pieces.get(part, [part])]
        self._copy_metadata(new_assembly)
        return new_assembly

    def _add_split_solids(self, obj, name, color=None, loc=None, number_by_position=False):
        """Adds an object directly if it has at most one solid, or adds each
        solid with a numbered name if the object contains multiple solids.
        Returns the names of the parts added.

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
            return [name]

        if number_by_position:
            solids = _ordered_by_position(solids)
        split_names = [f"{name}_{idx}" for idx in range(1, len(solids) + 1)]
        self._check_names_are_free(split_names, split_from=name)

        for split_name, solid in zip(split_names, solids):
            split_obj = cq.Workplane(plane).add(solid) if plane is not None else solid
            self.add(split_obj, name=split_name, color=color, loc=loc)
        self._parts_by_origin[name] = split_names
        return split_names

    def _record_origin(self, origin, part):
        """Records that the part named ``part`` is one of the numbered parts
        (``origin_1``, ``origin_2`` ...) of ``origin``, for parts_from() and
        rename()."""
        if origin in self.objects:
            raise ValueError(
                f"Unique names are required for Assembly. {part!r} is numbered from the name {origin!r}, "
                f"which is already the name of a part. Please rename one of them."
            )
        self._parts_by_origin.setdefault(origin, []).append(part)

    def _check_names_are_free(self, names, split_from=None):
        """Raises a ValueError if any of ``names`` is already the name of a
        part or the original name of a group of parts, saying which split
        made the clashing name when there is one. A part that is split
        becomes an original name, so ``split_from`` is checked as well."""
        groups = self._parts_by_origin
        wanted = set(names) if split_from is None else {split_from, *names}
        clashes = sorted(wanted & (self.objects.keys() | groups.keys()))
        if not clashes:
            return
        clash = clashes[0]
        origin = next((origin for origin, parts in groups.items() if clash in parts), None)
        if clash in groups:
            existing = f"{clash!r} is already the original name of the parts {', '.join(groups[clash])}"
        elif origin is not None:
            existing = (
                f"{clash!r} is already one of the numbered parts of {origin!r} ({', '.join(groups[origin])}), "
                "which are made when a part is split or when extra shapes share a name"
            )
        else:
            existing = f"{clash!r} is already the name of a part"
        if split_from is not None:
            reason = (
                f"Splitting {split_from!r} into {len(names)} solids makes the names {names[0]} to {names[-1]} "
                f"and {split_from!r} their original name, but {existing}."
            )
        else:
            reason = f"{existing}."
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
