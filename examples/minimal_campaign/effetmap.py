# Minimal declarative WGRD strategic campaign script (compiles to Python 2.5 effetmap.xyz)
import effetmap_base

IR_0 = VariableCamp(
    Nom="Pact_Red",
    NiveauIA=NiveauIA.Player,
)
IR_1 = VariableCamp(
    Nom="NATO_Blue",
    NiveauIA=NiveauIA.Scripted,
)

def launch(launcher):
    import leveldesign.launcher
    return leveldesign.launcher.launch(launcher, [IR_0, IR_1])
