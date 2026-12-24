import paramak

# ARC-type reactor with a tapered inboard neutron shield that decreases from
# 60 cm at the midplane and stops thinning once it reaches a 15 cm minimum floor.
my_reactor = paramak.arc_tokamak_from_plasma(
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
        "neutron_shield_min_thickness": 15.0,
        "neutron_shield_flibe_gap": 10.0,
        "neutron_shield_taper": 4.0,
        "neutron_shield_vertical_fraction": 1.0,
        "corner_radius": 0.0,
    },
    tank_layers=[
        (paramak.LayerType.SOLID, 2, "tank_wall"),
        (paramak.LayerType.SOLID, 8, "outer_shield"),
    ],
)

print("Parts:", my_reactor.names())
my_reactor.export("arc_tokamak_min_neutron_shield.step")
print("Saved as arc_tokamak_min_neutron_shield.step")
