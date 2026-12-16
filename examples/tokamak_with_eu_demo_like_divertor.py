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

# EU-DEMO-like island divertor: flush shoulders against the blanket, sharp polygonal
# corners (corner_radius=0), central dome, and deep pumping pockets.
my_reactor = my_reactor.add_divertor(
    poloidal_start=250,
    poloidal_extent=40,
    layer_thickness=[2, 5, 25],
    layer_names=["armor", "heatsink", "body"],
    adjust_layer=True,
    adjust_layer_with="outer",
    shape="island",
    shape_params={
        "dome_height": 16.0,
        "dome_width": 0.34,
        "throat_depth": 34.0,
        "inner_throat_width": 0.14,
        "outer_throat_width": 0.30,
        "inner_target_height": 0.0,
        "outer_target_height": 0.0,
        "corner_radius": 2.0,
    },
)

print("Parts:", my_reactor.names())
my_reactor.export("tokamak_with_eu_demo_like_divertor.step")
print("Saved as tokamak_with_eu_demo_like_divertor.step")
