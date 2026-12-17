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

# Lower and upper 3-layer divertors: armor, heatsink, body
# Cutting both top and bottom splits the penetrated blanket layers into numbered pieces.
my_reactor = my_reactor.add_divertor(
    poloidal_start=250,
    poloidal_extent=40,
    layer_thickness=[2, 5, 25],
    layer_names=["armor", "heatsink", "body"],
    adjust_layer=True,
    adjust_layer_with="outer",
)

my_reactor = my_reactor.add_divertor(
    poloidal_start=70,
    poloidal_extent=40,
    layer_thickness=[2, 5, 25],
    layer_names=["armor", "heatsink", "body"],
    adjust_layer=True,
    adjust_layer_with="outer",
)

print("Parts:", my_reactor.names())
my_reactor.export("tokamak_with_lower_and_upper_divertor.step")
print("Saved as tokamak_with_lower_and_upper_divertor.step")
