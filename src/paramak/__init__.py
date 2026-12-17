from importlib.metadata import version

from .assemblies.arc_tokamak import arc_tokamak, arc_tokamak_from_plasma
from .assemblies.paper_reactors import (
    arc_from_2026_paper,
    eu_demo_from_2015_paper,
    iter_from_2020_paper,
    sparc_from_2020_paper,
)
from .assemblies.spherical_tokamak import (
    spherical_poloidal_arc_length,
    spherical_tokamak,
    spherical_tokamak_from_plasma,
)
from .assemblies.tokamak import poloidal_arc_length, tokamak, tokamak_from_plasma
from .assemblies.toroidal import toroidal_arc_length
from .utils import LayerType
from .workplanes.blanket_constant_thickness_arc_h import (
    blanket_constant_thickness_arc_h,
)
from .workplanes.blanket_from_plasma import blanket_from_plasma
from .workplanes.center_column_shield_cylinder import center_column_shield_cylinder
from .workplanes.constant_thickness_dome import constant_thickness_dome
from .workplanes.cutting_wedge import cutting_wedge
from .workplanes.dished_vacuum_vessel import dished_vacuum_vessel
from .workplanes.plasma_simplified import plasma_simplified
from .workplanes.poloidal_field_coil import poloidal_field_coil
from .workplanes.poloidal_field_coil_case import poloidal_field_coil_case
from .workplanes.revolved_shape import revolved_shape
from .workplanes.toroidal_field_coil_princeton_d import toroidal_field_coil_princeton_d
from .workplanes.toroidal_field_coil_rectangle import toroidal_field_coil_rectangle
from .workplanes.u_shaped_dome import u_shaped_dome

__version__ = version("paramak")


__all__ = [
    "LayerType",
    "arc_from_2026_paper",
    "arc_tokamak",
    "arc_tokamak_from_plasma",
    "__version__",
    "blanket_constant_thickness_arc_h",
    "blanket_from_plasma",
    "center_column_shield_cylinder",
    "constant_thickness_dome",
    "cutting_wedge",
    "dished_vacuum_vessel",
    "eu_demo_from_2015_paper",
    "iter_from_2020_paper",
    "plasma_simplified",
    "poloidal_arc_length",
    "poloidal_field_coil",
    "poloidal_field_coil_case",
    "revolved_shape",
    "sparc_from_2020_paper",
    "spherical_poloidal_arc_length",
    "spherical_tokamak",
    "spherical_tokamak_from_plasma",
    "tokamak",
    "tokamak_from_plasma",
    "toroidal_arc_length",
    "toroidal_field_coil_princeton_d",
    "toroidal_field_coil_rectangle",
    "u_shaped_dome",
]
