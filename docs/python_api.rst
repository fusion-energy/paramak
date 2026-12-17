Python API reference
====================


.. currentmodule:: paramak

Assemblies
----------

.. autofunction:: tokamak
.. autofunction:: tokamak_from_plasma
.. autofunction:: spherical_tokamak
.. autofunction:: spherical_tokamak_from_plasma
.. autoclass:: paramak.assemblies.assembly.Assembly
   :members: add_divertor, names, rename, split_solids

Reactors from papers
--------------------

.. autofunction:: arc_from_2026_paper
.. autofunction:: sparc_from_2020_paper
.. autofunction:: iter_from_2020_paper
.. autofunction:: eu_demo_from_2015_paper

Utilities
---------

.. autofunction:: poloidal_arc_length
.. autofunction:: spherical_poloidal_arc_length
.. autofunction:: toroidal_arc_length

Workplanes
----------

.. autofunction:: blanket_from_plasma
.. autofunction:: center_column_shield_cylinder
.. autofunction:: constant_thickness_dome
.. autofunction:: cutting_wedge
.. autofunction:: dished_vacuum_vessel
.. autofunction:: plasma_simplified
.. autofunction:: poloidal_field_coil_case
.. autofunction:: poloidal_field_coil
.. autofunction:: revolved_shape
.. autofunction:: toroidal_field_coil_rectangle
.. autofunction:: u_shaped_dome