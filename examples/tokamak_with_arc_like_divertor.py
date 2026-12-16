import paramak

# 5-layer tokamak: armor, first wall, breeder, bss, vacuum shield
my_reactor = paramak.tokamak(
    radial_build=[
        (paramak.LayerType.GAP, 10),
        (paramak.LayerType.SOLID, 30, "central column"),
        (paramak.LayerType.SOLID, 15),
        (paramak.LayerType.SOLID, 20),
        (paramak.LayerType.SOLID, 40),
        (paramak.LayerType.SOLID, 5),
        (paramak.LayerType.SOLID, 2),
        (paramak.LayerType.GAP, 60),
        (paramak.LayerType.PLASMA, 300),
        (paramak.LayerType.GAP, 60),
        (paramak.LayerType.SOLID, 2, "armor"),
        (paramak.LayerType.SOLID, 5, "first wall"),
        (paramak.LayerType.SOLID, 50, "breeder"),
        (paramak.LayerType.SOLID, 20, "bss"),
        (paramak.LayerType.SOLID, 15, "vacuum shield"),
    ],
    vertical_build=[
        (paramak.LayerType.SOLID, 15),
        (paramak.LayerType.SOLID, 20),
        (paramak.LayerType.SOLID, 40),
        (paramak.LayerType.SOLID, 5),
        (paramak.LayerType.SOLID, 2),
        (paramak.LayerType.GAP, 60),
        (paramak.LayerType.PLASMA, 600),
        (paramak.LayerType.GAP, 60),
        (paramak.LayerType.SOLID, 2),
        (paramak.LayerType.SOLID, 5),
        (paramak.LayerType.SOLID, 40),
        (paramak.LayerType.SOLID, 20),
        (paramak.LayerType.SOLID, 15),
    ],
    triangularity=0.55,
    rotation_angle=180,
)

# Lower ARC-like V-shaped divertor: narrow X-point mouth with inward baffles
# and a deep long leg tilted outboard (positive tilt_angle).
my_reactor = my_reactor.add_divertor(
    poloidal_start=252,
    poloidal_extent=58,
    layer_thickness=[2, 5],
    layer_names=["lower armor", "lower heatsink"],
    shape="v-shaped",
    shape_params={
        "slot_depth": 52.0,
        "tilt_angle": 50.0,
        "apex_width": 0.10,
        "inner_shoulder_width": 0.14,
        "outer_shoulder_width": 0.60,
        "inner_lip_height": 4.5,
        "outer_lip_height": 4.5,
        "corner_radius": 2.0,
    },
)

# Mirror-symmetric upper ARC-like V-shaped divertor (50 deg is outboard, 108 deg is inboard)
my_reactor = my_reactor.add_divertor(
    poloidal_start=50,
    poloidal_extent=58,
    layer_thickness=[2, 5],
    layer_names=["upper armor", "upper heatsink"],
    shape="v-shaped",
    shape_params={
        "slot_depth": 52.0,
        "tilt_angle": -50.0,
        "apex_width": 0.10,
        "inner_shoulder_width": 0.60,
        "outer_shoulder_width": 0.14,
        "inner_lip_height": 4.5,
        "outer_lip_height": 4.5,
        "corner_radius": 2.0,
    },
)

print("Parts:", my_reactor.names())
my_reactor.export("tokamak_with_arc_like_divertor.step")
print("Saved as tokamak_with_arc_like_divertor.step")
