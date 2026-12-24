ARC Tokamak
===========

- The :func:`~paramak.arc_tokamak` and :func:`~paramak.arc_tokamak_from_plasma` functions create parametric ARC-style tokamaks with thin conformal inner vessel layers surrounding a bulk liquid immersion blanket (such as FLiBe) inside a stepped D-shaped tank, an optional tapered inboard neutron shield, and multi-layer outer tank shells.

ARC Tokamak
-----------

- Uses both ``radial_build`` and ``vertical_build`` to define any centre-column cylinders and the conformal inner vessel layers around the plasma.
- The bulk region between the outer conformal layer and the stepped tank perimeter is filled with ``blanket_name`` (and optionally a midplane-peaked, shoulder-tapered inboard neutron shield via ``neutron_shield_thickness``), wrapped by ``tank_layers``.

.. cadquery::
    :select: result
    :width: 100%
    :height: 600px

    import paramak

    result = paramak.arc_tokamak(
        radial_build=[
            (paramak.LayerType.GAP, 85),
            (paramak.LayerType.SOLID, 60, "central_column"),
            (paramak.LayerType.SOLID, 80, "tf coil"),
            (paramak.LayerType.GAP, 100),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.PLASMA, 240),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.SOLID, 2, "first_wall"),
            (paramak.LayerType.SOLID, 2, "inner_vessel"),
            (paramak.LayerType.SOLID, 3, "flibe_channel"),
            (paramak.LayerType.SOLID, 3, "outer_vessel"),
        ],
        vertical_build=[
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.GAP, 30),
            (paramak.LayerType.PLASMA, 440),
            (paramak.LayerType.GAP, 30),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 3),
        ],
        triangularity=0.6,
        rotation_angle=180,
        blanket_name="flibe_blanket",
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 180.0,
            "bulge_height_fraction": 0.30,
            "shelf_height_fraction": 0.58,
            "top_slope_fraction": 0.05,
            "neutron_shield_thickness": 60.0,
            "neutron_shield_flibe_gap": 10.0,
            "neutron_shield_taper": 3.0,
            "neutron_shield_vertical_fraction": 1.0,
            "corner_radius": 0.0,
        },
        tank_layers=[
            (paramak.LayerType.SOLID, 2, "tank_wall"),
            (paramak.LayerType.SOLID, 8, "outer_shield"),
        ],
    )


ARC Tokamak from plasma
-----------------------

- :func:`~paramak.arc_tokamak_from_plasma` derives ``vertical_build`` automatically from ``radial_build`` and ``elongation``, keeping the conformal inner vessel thickness uniform around the plasma.

.. cadquery::
    :select: result
    :width: 100%
    :height: 600px

    import paramak

    result = paramak.arc_tokamak_from_plasma(
        radial_build=[
            (paramak.LayerType.GAP, 85),
            (paramak.LayerType.SOLID, 60, "central_column"),
            (paramak.LayerType.SOLID, 80, "tf coil"),
            (paramak.LayerType.GAP, 100),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.PLASMA, 240),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.SOLID, 2, "first_wall"),
            (paramak.LayerType.SOLID, 2, "inner_vessel"),
            (paramak.LayerType.SOLID, 3, "flibe_channel"),
            (paramak.LayerType.SOLID, 3, "outer_vessel"),
        ],
        elongation=1.85,
        triangularity=0.6,
        rotation_angle=180,
        blanket_name="flibe_blanket",
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 180.0,
            "bulge_height_fraction": 0.30,
            "shelf_height_fraction": 0.58,
            "top_slope_fraction": 0.05,
            "neutron_shield_thickness": 60.0,
            "neutron_shield_flibe_gap": 10.0,
            "neutron_shield_taper": 3.0,
            "neutron_shield_vertical_fraction": 1.0,
            "corner_radius": 0.0,
        },
        tank_layers=[
            (paramak.LayerType.SOLID, 2, "tank_wall"),
            (paramak.LayerType.SOLID, 8, "outer_shield"),
        ],
    )


ARC Tokamak from plasma with PF and TF coils
--------------------------------------------

- Discrete Princeton-D toroidal field coils (:func:`~paramak.toroidal_field_coil_princeton_d`) and cased poloidal field coils (:func:`~paramak.poloidal_field_coil`, :func:`~paramak.poloidal_field_coil_case`) can be passed via ``extra_cut_shapes``.
- Leaving enough inboard gap between the central column (``R = 145`` cm) and the outer conformal vessel (``R = 330`` cm) lets the TF inner legs and tank layers sit cleanly without overlapping.

.. cadquery::
    :select: result
    :width: 100%
    :height: 600px

    import paramak

    rotation_angle = 180

    tf_coils = paramak.toroidal_field_coil_princeton_d(
        r1=155,
        r2=800,
        thickness=80,
        distance=32,
        rotation_angle=rotation_angle,
        azimuthal_placement_angles=[0, 20, 40, 60, 80, 100, 120, 140, 160, 180],
    )

    extra_cut_shapes = [tf_coils]

    pf_coil_specs = [
        (6, 46, 50, (115, 450)),
        (6, 46, 50, (115, -450)),
        (6, 50, 56, (140, 525)),
        (6, 50, 56, (140, -525)),
        (6, 42, 42, (610, 310)),
        (6, 42, 42, (610, -310)),
        (6, 42, 42, (610, 240)),
        (6, 42, 42, (610, -240)),
        (5, 34, 34, (680, 172)),
        (5, 34, 34, (680, -172)),
    ]

    for case_thickness, height, width, center_point in pf_coil_specs:
        extra_cut_shapes.append(
            paramak.poloidal_field_coil(
                height=height,
                width=width,
                center_point=center_point,
                rotation_angle=rotation_angle,
            )
        )
        extra_cut_shapes.append(
            paramak.poloidal_field_coil_case(
                coil_height=height,
                coil_width=width,
                casing_thickness=case_thickness,
                center_point=center_point,
                rotation_angle=rotation_angle,
            )
        )

    result = paramak.arc_tokamak_from_plasma(
        radial_build=[
            (paramak.LayerType.GAP, 70),
            (paramak.LayerType.SOLID, 75, "central_column"),
            (paramak.LayerType.GAP, 185),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.PLASMA, 240),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.SOLID, 2, "first_wall"),
            (paramak.LayerType.SOLID, 2, "inner_vessel"),
            (paramak.LayerType.SOLID, 3, "flibe_channel"),
            (paramak.LayerType.SOLID, 3, "outer_vessel"),
        ],
        elongation=1.85,
        triangularity=0.6,
        rotation_angle=rotation_angle,
        blanket_name="flibe_blanket",
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 180.0,
            "bulge_height_fraction": 0.30,
            "shelf_height_fraction": 0.58,
            "top_slope_fraction": 0.05,
            "neutron_shield_thickness": 60.0,
            "neutron_shield_flibe_gap": 10.0,
            "neutron_shield_taper": 3.0,
            "neutron_shield_vertical_fraction": 1.0,
            "corner_radius": 0.0,
        },
        tank_layers=[
            (paramak.LayerType.SOLID, 2, "tank_wall"),
            (paramak.LayerType.SOLID, 8, "outer_shield"),
        ],
        extra_cut_shapes=extra_cut_shapes,
    )


ARC Tokamak with uniform poloidal neutron shield
------------------------------------------------

- Setting ``neutron_shield_uniform=True`` together with ``neutron_shield_poloidal_start`` and ``neutron_shield_poloidal_end`` builds a constant-thickness neutron shield lining the inner tank wall across any chosen poloidal sector (here ``110`` to ``250`` degrees around the inboard wall and D-shoulders).

.. cadquery::
    :select: result
    :width: 100%
    :height: 600px

    import paramak

    result = paramak.arc_tokamak_from_plasma(
        radial_build=[
            (paramak.LayerType.GAP, 85),
            (paramak.LayerType.SOLID, 60, "central_column"),
            (paramak.LayerType.SOLID, 80, "tf coil"),
            (paramak.LayerType.GAP, 100),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.PLASMA, 240),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.SOLID, 2, "first_wall"),
            (paramak.LayerType.SOLID, 2, "inner_vessel"),
            (paramak.LayerType.SOLID, 3, "flibe_channel"),
            (paramak.LayerType.SOLID, 3, "outer_vessel"),
        ],
        elongation=1.85,
        triangularity=0.6,
        rotation_angle=180,
        blanket_name="flibe_blanket",
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 180.0,
            "bulge_height_fraction": 0.30,
            "shelf_height_fraction": 0.58,
            "top_slope_fraction": 0.05,
            "corner_radius": 12.0,
            "neutron_shield_thickness": 35.0,
            "neutron_shield_flibe_gap": 10.0,
            "neutron_shield_uniform": True,
            "neutron_shield_poloidal_start": 110.0,
            "neutron_shield_poloidal_end": 250.0,
        },
        tank_layers=[
            (paramak.LayerType.SOLID, 2, "tank_wall"),
            (paramak.LayerType.SOLID, 8, "outer_shield"),
        ],
    )


ARC Tokamak with chamfered outboard tank corners
------------------------------------------------

- Setting ``outboard_corner_chamfer`` clips the two outer corners of the protruding midplane bulge with diagonal chamfers while keeping the upper/lower PF coil shelves intact (or clips the upper/lower outboard tank corners directly when ``bulge_depth=0``). Passing a scalar sets a default ``45°`` clip, while passing ``(distance, angle_deg)`` sets both the horizontal setback distance and the chamfer slope angle measured from the horizontal ledge.

.. cadquery::
    :select: result
    :width: 100%
    :height: 600px

    import paramak

    result = paramak.arc_tokamak_from_plasma(
        radial_build=[
            (paramak.LayerType.GAP, 85),
            (paramak.LayerType.SOLID, 60, "central_column"),
            (paramak.LayerType.SOLID, 80, "tf coil"),
            (paramak.LayerType.GAP, 100),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.PLASMA, 240),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.SOLID, 2, "first_wall"),
            (paramak.LayerType.SOLID, 2, "inner_vessel"),
            (paramak.LayerType.SOLID, 3, "flibe_channel"),
            (paramak.LayerType.SOLID, 3, "outer_vessel"),
        ],
        elongation=1.85,
        triangularity=0.6,
        rotation_angle=180,
        blanket_name="flibe_blanket",
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 180.0,
            "bulge_height_fraction": 0.54,
            "shelf_height_fraction": 0.55,
            "outboard_corner_chamfer": (85.0, 45.0),
            "corner_radius": 8.0,
            "neutron_shield_thickness": 40.0,
            "neutron_shield_flibe_gap": 10.0,
            "neutron_shield_uniform": True,
            "neutron_shield_poloidal_start": -35.0,
            "neutron_shield_poloidal_end": 35.0,
        },
        tank_layers=[
            (paramak.LayerType.SOLID, 2, "tank_wall"),
            (paramak.LayerType.SOLID, 8, "outer_shield"),
        ],
    )


ARC Tokamak with inboard and outboard tank chamfers
-------------------------------------------------

- Combining ``inboard_corner_chamfer`` and ``outboard_corner_chamfer`` replaces the curved inboard D-shoulders and rectangular outboard bulge corners with straight diagonal chamfers on both sides while keeping upper/lower PF coil shelves intact. Here the tapered inboard neutron shield also uses ``neutron_shield_min_thickness`` so it keeps at least ``12`` cm thickness all the way to the chamfered ends.

.. cadquery::
    :select: result
    :width: 100%
    :height: 600px

    import paramak

    result = paramak.arc_tokamak_from_plasma(
        radial_build=[
            (paramak.LayerType.GAP, 85),
            (paramak.LayerType.SOLID, 60, "central_column"),
            (paramak.LayerType.SOLID, 80, "tf coil"),
            (paramak.LayerType.GAP, 100),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 3),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.SOLID, 2),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.PLASMA, 240),
            (paramak.LayerType.GAP, 10),
            (paramak.LayerType.SOLID, 2, "first_wall"),
            (paramak.LayerType.SOLID, 2, "inner_vessel"),
            (paramak.LayerType.SOLID, 3, "flibe_channel"),
            (paramak.LayerType.SOLID, 3, "outer_vessel"),
        ],
        elongation=1.85,
        triangularity=0.6,
        rotation_angle=180,
        blanket_name="flibe_blanket",
        tank_params={
            "inboard_thickness": 80.0,
            "outboard_thickness": 120.0,
            "top_thickness": 140.0,
            "bulge_depth": 180.0,
            "bulge_height_fraction": 0.54,
            "shelf_height_fraction": 0.55,
            "inboard_corner_chamfer": (140.0, 55.0),
            "outboard_corner_chamfer": (85.0, 50.0),
            "corner_radius": 8.0,
            "neutron_shield_thickness": 50.0,
            "neutron_shield_min_thickness": 12.0,
            "neutron_shield_taper": 4.0,
            "neutron_shield_flibe_gap": 10.0,
        },
        tank_layers=[
            (paramak.LayerType.SOLID, 2, "tank_wall"),
            (paramak.LayerType.SOLID, 8, "outer_shield"),
        ],
    )


Tank parameters (``tank_params``)
--------------------------------

All keys inside ``tank_params`` are optional:

- ``inboard_thickness`` (cm): inward distance from the inboard conformal vessel to the tank inner wall. Note that ``inboard_thickness + sum(tank_layers)`` must be smaller than any gap separating the conformal vessel from inboard centre-column cylinders. When left out, the default is reduced to fit that gap.
- ``outboard_thickness`` (cm): outward distance from the outboard conformal vessel midplane to the protruding midplane bulge.
- ``top_thickness``, ``bottom_thickness`` (cm): vertical tank extent above and below the outer conformal layer (``bottom_thickness`` defaults to ``top_thickness``).
- ``inboard_flat_fraction`` (0.0–0.80): fraction of the tank half-height that stays vertical on the inboard side before curving into the D-shoulders (default ``0.30``).
- ``bulge_depth`` (cm >= 0): radial recess from the outboard midplane bulge back to the upper/lower PF shelf walls.
- ``bulge_height_fraction`` (0.05–0.80): half-height fraction spanned by the flat outboard midplane bulge (default ``0.24``).
- ``shelf_height_fraction`` (``bulge_height_fraction``–0.90): half-height fraction where the sloped transition meets the recessed upper/lower PF shelf wall (default ``0.38``).
- ``top_slope_fraction`` (0.0–1.0): downward slope drop at the outer upper/lower shelf corners relative to the D-shoulder vertical span (default ``0.02``).
- ``inboard_corner_chamfer`` (cm >= 0 or ``(distance, angle_deg)``): optional diagonal chamfer (default ``0.0``) clipping the upper and lower inboard tank corners with straight diagonal edges instead of curved D-shoulders. A scalar defaults ``angle_deg`` to ``45.0°``; a tuple ``(distance, angle_deg)`` with ``0 < angle_deg < 90`` sets the slope angle measured from the horizontal top/bottom roof (vertical drop ``distance * tan(angle_deg)``).
- ``outboard_corner_chamfer`` (cm >= 0 or ``(distance, angle_deg)``): optional diagonal chamfer (default ``0.0``) clipping the two protruding outboard corners of the midplane bulge (at ``bulge_height_fraction``) while keeping upper/lower PF coil shelves intact (or clipping the upper/lower outboard tank corners when ``bulge_depth=0``). A scalar defaults ``angle_deg`` to ``45.0°``; a tuple ``(distance, angle_deg)`` with ``0 < angle_deg < 90`` sets the slope angle measured from the horizontal bulge top (vertical drop ``distance * tan(angle_deg)``).
- ``corner_radius`` (cm >= 0): optional fillet radius applied to tank vertices and propagated through outer ``tank_layers`` (default ``0.0``).
- ``neutron_shield_thickness`` (cm >= 0): thickness of the neutron shield (default ``0.0``, disabled). By default on the inboard stepped D-tank, thickness peaks at the midplane and tapers smoothly toward zero (or ``neutron_shield_min_thickness``) at the upper and lower edges while keeping a FLiBe clearance around ``outer_vessel``. Set ``neutron_shield_uniform=True`` or supply ``neutron_shield_poloidal_start`` / ``neutron_shield_poloidal_end`` for a uniform-thickness wall-lining or poloidally bounded shield.
- ``neutron_shield_min_thickness`` (cm >= 0): optional minimum thickness floor (default ``0.0``) for tapered neutron shields (``0 <= val <= neutron_shield_thickness``). Once the tapered profile reaches this thickness, it stays constant to the shield ends. Not allowed when ``neutron_shield_uniform=True``.
- ``neutron_shield_name`` (str): assembly part name for the neutron shield (default ``"neutron_shield"``).
- ``neutron_shield_flibe_gap`` (cm >= 0 or ``None``): explicit FLiBe clearance preserved between the outer conformal vessel and the neutron shield (defaults to ``None``, adaptive ``2–15`` cm gap).
- ``neutron_shield_taper`` (float >= 0): axial or angular falloff exponent controlling how rapidly a tapered neutron shield thins away from its peak (default ``3.0``). Not allowed when ``neutron_shield_uniform=True``.
- ``neutron_shield_vertical_fraction`` (0.0 < val <= 1.0): fraction of the upper/lower inboard tank half-height spanned by the inboard neutron shield (default ``1.0``). Cannot be combined with ``neutron_shield_poloidal_start`` / ``neutron_shield_poloidal_end``.
- ``neutron_shield_uniform`` (bool or ``None``): if ``True``, builds a constant-thickness neutron shield band inset from the inner tank wall. Defaults to ``True`` when ``neutron_shield_poloidal_start`` / ``neutron_shield_poloidal_end`` are given without ``neutron_shield_taper`` or ``neutron_shield_min_thickness``, and ``False`` otherwise.
- ``neutron_shield_poloidal_start``, ``neutron_shield_poloidal_end`` (float or ``None``): optional poloidal angular range in degrees measured anti-clockwise from the outboard midplane (around ``(major_radius, 0)``, with ``0 < end - start <= 360``). Must be provided together; constrains the neutron shield to any sector around the tank (for example ``(120, 240)`` inboard or ``(-45, 45)`` outboard).
- ``tank_points``: optional sequence of ``(R, Z)`` tuples defining a custom closed inner tank perimeter instead of the default stepped D-tank. The stepped D-tank keys above plus ``neutron_shield_vertical_fraction`` (and ``neutron_shield_taper`` unless tapered poloidal bounds are requested) can not be combined with it.
