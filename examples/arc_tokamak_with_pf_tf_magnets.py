import paramak

rotation_angle = 180

# Princeton-D toroidal field coils enclosing the central column and stepped FLiBe tank
tf_coils = paramak.toroidal_field_coil_princeton_d(
    r1=155,
    r2=800,
    thickness=80,
    distance=32,
    rotation_angle=rotation_angle,
    azimuthal_placement_angles=[0, 20, 40, 60, 80, 100, 120, 140, 160, 180],
)

extra_cut_shapes = [tf_coils]

# Poloidal field coil pairs: upper/lower crown coils above/below the central column
# and three outboard coil pairs nested along the stepped tank shelves.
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

my_reactor = paramak.arc_tokamak(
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

print("Parts:", my_reactor.names())
my_reactor.export("arc_tokamak_with_pf_tf_magnets.step")
print("Saved as arc_tokamak_with_pf_tf_magnets.step")
