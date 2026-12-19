import paramak

# ARC-type reactor using a scalar outboard_corner_chamfer (symmetric 45-degree
# diagonal clip of 85 cm on both outer corners of the midplane bulge).
my_reactor = paramak.arc_tokamak(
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
        "bulge_height_fraction": 0.54,
        "shelf_height_fraction": 0.55,
        "outboard_corner_chamfer": 85.0,
        "corner_radius": 8.0,
    },
    tank_layers=[
        (paramak.LayerType.SOLID, 2, "tank_wall"),
        (paramak.LayerType.SOLID, 8, "outer_shield"),
    ],
)

print("Parts:", my_reactor.names())
my_reactor.export("arc_tokamak_chamfered_outboard.step")
print("Saved as arc_tokamak_chamfered_outboard.step")
