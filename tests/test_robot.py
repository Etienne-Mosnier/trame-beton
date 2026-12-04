"""Calibration de la palette et programme URScript."""

import json
import math
import pathlib
import random

import pytest

from trame import app
from trame.robot import urscript
from trame.robot.calibration import matrice, pose_ur, repere_palette, vecteur_rotation, vers_robot

SIMU = ([-197.0, -437.0, 8.7], [-197.0, 763.0, 8.7], [-997.0, -437.0, 8.7])
DESSINS = pathlib.Path(__file__).resolve().parent.parent / "dessins"


def pose_trans(pose, point_mm):
    """Ce que fait pose_trans(palette, p[...]) sur le robot, pour une position (mm)."""
    colonnes = matrice(pose[3:])
    return [pose[i] * 1000 + sum(colonnes[j][i] * point_mm[j] for j in range(3)) for i in range(3)]


def test_calibration_simulation():
    r = repere_palette(*SIMU)
    assert r["x"] == pytest.approx([0, 1, 0])
    assert r["y"] == pytest.approx([-1, 0, 0])
    assert r["z"] == pytest.approx([0, 0, 1])
    assert vers_robot(r, (0, 0, 0)) == pytest.approx(SIMU[0])
    assert vers_robot(r, (1200, 0, 0)) == pytest.approx(SIMU[1])
    assert vers_robot(r, (0, 800, 0)) == pytest.approx(SIMU[2])


def test_calibration_palette_penchee():
    # palette qui penche de 1 mm sur le grand côté, relevé pas tout à fait d'équerre
    r = repere_palette([0, 0, 0], [1200, 0, 1], [5, 800, 0])
    assert r["z"][2] > 0.999
    assert 0.3 < r["defaut_angle"] < 0.4
    assert vers_robot(r, (1200, 0, 0)) == pytest.approx([1200, 0, 1], abs=1e-3)


def test_calibration_a_l_envers():
    with pytest.raises(ValueError, match="à l'envers"):
        repere_palette([0, 0, 0], [0, 800, 0], [1200, 0, 0])


@pytest.mark.parametrize("graine", range(20))
def test_rotation_aller_retour(graine):
    rnd = random.Random(graine)
    axe = [rnd.uniform(-1, 1) for _ in range(3)]
    n = math.sqrt(sum(a * a for a in axe))
    angle = math.pi if graine == 0 else rnd.uniform(0, math.pi)
    rv = [a / n * angle for a in axe]
    retour = matrice(vecteur_rotation(matrice(rv)))
    for c1, c2 in zip(matrice(rv), retour):
        assert c1 == pytest.approx(c2, abs=1e-9)


def test_pose_ur_comme_pose_trans():
    r = repere_palette([100, 200, 10], [1000, 800, 12], [-300, 800, 9])
    pose = pose_ur(r)
    for point in [(0, 0, 0), (1200, 0, 0), (300, 500, 25)]:
        assert pose_trans(pose, point) == pytest.approx(vers_robot(r, point), abs=1e-6)


def test_buse_verticale_vers_le_bas():
    repere = repere_palette(*SIMU)
    for angle in (0, 37, 90, 180):
        colonnes = matrice(urscript.orientation_buse(angle, repere))
        assert colonnes[2] == pytest.approx([0, 0, -1], abs=1e-9)    # axe z de la buse vers le bas


def test_buse_orientee_comme_le_ghx():
    # rotation_z = 0 : axe x de la buse le long de +X du robot, comme dans betonrobot.script
    repere = repere_palette(*SIMU)
    x_palette = matrice(urscript.orientation_buse(0, repere))[0]
    assert vers_robot(repere, x_palette) == pytest.approx(
        [SIMU[0][i] + [1, 0, 0][i] for i in range(3)], abs=1e-9)


def test_points_prepares():
    path = [(0, 0, 0), (0.01, 0, 0), (250, 0, 0), (250, 10, 5)]
    points = urscript.preparer_points(path, hauteur_buse=5, longueur_max=100)
    assert points[0] == (0, 0, 5)                      # remonté de la hauteur de buse
    assert len(points) == 1 + 3 + 1                    # doublon retiré, 250 mm coupés en 3
    assert points[-1] == (250, 10, 10)                 # le sommet de la bosse est gardé


def test_arrondis_sans_chevauchement():
    points = [(0, 0, 0), (2, 0, 0), (2, 2, 0), (100, 2, 0), (100, 50, 0)]
    r = urscript.rayons_arrondi(points, rayon=1.5)
    assert r[0] == 0 and r[-1] == 0
    assert r[1] == pytest.approx(0.9) and r[3] == 1.5


REGLAGES = {
    "outil": {"tcp": [174.4, 0, 28.86, 1.2092, 1.2092, 1.2092], "masse_kg": 0.1,
              "centre_gravite": [174.4, 0, 28.86], "rotation_z": 0},
    "impression": {"vitesse": 72, "rayon_raccord": 1.5, "acceleration": 500, "hauteur_buse": 5,
                   "hauteur_approche": 50, "vitesse_approche": 20, "longueur_max_segment": 100},
    "extrusion": {"active": True, "type": "digitale", "sortie": 3, "delai_depart": 0.5,
                  "delai_arret": 0.2, "valeur_analogique": 0},
}


def test_programme():
    path = [(100, 100, 0), (200, 100, 0), (210, 100, 5), (220, 100, 0), (300, 100, 0)]
    texte = urscript.generer(path, repere_palette(*SIMU), REGLAGES, ["Motif : essai é"])
    lignes = texte.splitlines()
    assert all(ord(c) < 128 for c in texte)
    assert "# Motif : essai e" in lignes
    assert "  set_tcp(p[0.17440, 0.0, 0.02886, 1.20920, 1.20920, 1.20920])" in lignes
    assert "    set_standard_digital_out(3, True)" in lignes
    assert sum(l.strip().startswith("movep(") for l in lignes) == 3
    assert "    movel(pt(210.00, 100.00, 10.00), a=A, v=V)" not in lignes   # bosse = movep
    # le parcours est dans un bloc (fonction), appelé après l'approche
    assert "    movep(pt(210.00, 100.00, 10.00), a=A, v=V, r=0.00150)" in lignes
    assert "  movej(pt(100.00, 100.00, 55.00), a=1.0, v=0.3)" in lignes     # approche
    assert lignes.index("  def bloc_1():") < lignes.index("  movej(pt(100.00, 100.00, 55.00), a=1.0, v=0.3)") \
        < lignes.index("  bloc_1()") < lignes.index("  extrusion_off()")
    # les valeurs lues dans les blocs sont déclarées pour tout le programme
    for nom in ("palette", "A", "V", "VA"):
        assert any(l.startswith("  global %s = " % nom) for l in lignes), nom
    assert lignes[-1] == "trame_beton()"
    # autant de « def » que de « end »
    assert sum(l.strip().startswith("def ") for l in lignes) == sum(l.strip() == "end" for l in lignes)
    assert "popup(" not in texte


def test_extrusion_sans_sortie():
    reglages = dict(REGLAGES, extrusion=dict(REGLAGES["extrusion"], sortie=-1))
    with pytest.raises(ValueError, match="sans numéro de sortie"):
        urscript.generer([(0, 0, 0), (10, 0, 0)], repere_palette(*SIMU), reglages)


def test_export_depuis_l_apercu():
    app.calculer("{}", (DESSINS / "vagues.svg").read_text(), "vagues.svg")
    r = json.loads(app.exporter("script"))
    assert r["nom"] == "trame_vagues.script"
    assert "SIMULATION" in r["texte"] and "popup(" in r["texte"]
    assert "PROVISOIRE : hauteur de la buse" in r["texte"]
    assert "Extrusion desactivee" in r["texte"]


def test_vitesse_du_robot_reglable():
    texte = (DESSINS / "vagues.svg").read_text()
    lent = json.loads(app.calculer(json.dumps({"vitesse": 36}), texte, "vagues.svg"))
    assert lent["vitesse"] == 36
    script = json.loads(app.exporter("script"))["texte"]
    assert "  global V = 0.0360  # vitesse d'impression (m/s)" in script.splitlines()
    rapide = json.loads(app.calculer(json.dumps({"vitesse": 72}), texte, "vagues.svg"))
    assert lent["duree"] == pytest.approx(2 * rapide["duree"], abs=1)
    # l'animation du robot suit la vitesse choisie ; en plus : un arrêt de 3 s après la ligne de
    # réglage du débit et à la fin, et les montées et descentes, à la vitesse d'approche
    bras = json.loads(app.robot())
    temps, points = bras["temps"], bras["points"]
    assert rapide["reglage_debit"]
    va = app.CONFIG["impression"]["vitesse_approche"]
    verticales = sum(math.dist(a, b) for a, b in zip(points[1:-2], points[2:-1]) if math.dist(a[:2], b[:2]) < 0.01)
    en_plus = 2 * app.ATTENTE_ANIMATION + verticales * (1 / va - 1 / 72)
    assert temps[-2] - temps[1] == pytest.approx(rapide["longueur"] / 72 + en_plus, rel=0.02)


def ordre_d_execution(texte):
    """Lignes de mouvement du programme dans l'ordre où le robot les exécute : l'approche, puis
    chaque bloc dans l'ordre de ses appels, puis le dégagement."""
    lignes = texte.splitlines()
    blocs, bloc = {}, None
    for l in lignes:
        if l.startswith("  def bloc_"):
            bloc = l.strip()[4:-1]
            blocs[bloc] = []
        elif l == "  end":
            bloc = None
        elif bloc:
            blocs[bloc].append(l.strip())
    ordre = []
    for l in lignes:
        if l.startswith("  bloc_") and l.strip() in blocs:
            ordre += blocs[l.strip()]
        elif l.startswith("  move"):
            ordre.append(l.strip())
    return [l for l in ordre if l.startswith("move")]


def test_programme_en_blocs_de_500_lignes():
    # 1 300 points : trois blocs, appelés dans l'ordre, sans rien perdre ni répéter
    path = [(10 + k, 100 + 20 * (k % 2), 0) for k in range(1300)]
    texte = urscript.generer(path, repere_palette(*SIMU), REGLAGES)
    lignes = texte.splitlines()
    definitions = [l for l in lignes if l.startswith("  def bloc_")]
    assert definitions == ["  def bloc_1():", "  def bloc_2():", "  def bloc_3():"]
    appels = [l for l in lignes if l.startswith("  bloc_")]
    assert appels == ["  bloc_1()", "  bloc_2()", "  bloc_3()"]
    debut = lignes.index("  def bloc_1():")
    tailles = []
    for k in range(3):
        i = lignes.index("  def bloc_%d():" % (k + 1))
        tailles.append(lignes.index("  end", i) - i - 1)
    assert max(tailles) <= urscript.LIGNES_PAR_BLOC and sum(tailles) == 1299
    assert debut > lignes.index("  end", lignes.index("  def pt(x, y, z):"))   # après pt()
    mouvements = ordre_d_execution(texte)
    assert mouvements[0].startswith("movej(pt(10.00, 100.00, 55.00)")
    attendus = ["pt(%.2f, %.2f, 5.00)" % (p[0], p[1]) for p in path]
    assert [m[m.index("pt("):m.index(")") + 1] for m in mouvements[1:-1]] == attendus
    # autant de « def » et de « thread » que de « end » (sans pause : pas de boucle)
    assert sum(l.strip().startswith(("def ", "thread ")) for l in lignes) == sum(l.strip() == "end" for l in lignes)


def test_pas_de_mouvement_inutile():
    # au départ et à la fin, la buse est déjà au point d'attente : aucun mouvement de longueur nulle
    # (le robot s'y arrêterait pour rien)
    texte = (DESSINS / "vagues.svg").read_text()
    json.loads(app.calculer("{}", texte, "vagues.svg"))
    mouvements = ordre_d_execution(json.loads(app.exporter("script"))["texte"])
    cibles = [m[m.index("pt("):m.index(")") + 1] for m in mouvements]
    assert all(a != b for a, b in zip(cibles, cibles[1:]))


def test_programme_avec_pauses():
    # parcours : ligne, sortie, montée, attente, retour, descente, ligne
    path = [(0, 0, 0), (100, 0, 0), (120, 0, 0), (120, 0, 50), (300, 0, 50), (120, 40, 50), (120, 40, 0),
            (0, 40, 0)]
    texte = urscript.generer(path, repere_palette(*SIMU), REGLAGES, pauses=[(4, "Pause 1 : Continuer")])
    lignes = [l.strip() for l in texte.splitlines()]
    i = lignes.index('popup("Pause 1 : Continuer", title="trame-beton : pause 1", blocking=True)')
    # le robot s'arrête exactement au point d'attente (movel, sans arrondi) avant le message
    assert lignes[i - 2].startswith("movel(pt(300.00, 0.00,")
    # montée et descente à la vitesse d'approche
    assert any(l.startswith("movep(pt(120.00, 0.00,") and "v=VA" in l for l in lignes)
    assert any(l.startswith("movep(pt(120.00, 40.00,") and "v=VA" in l for l in lignes[i:])
    assert "# 1 pause(s)" in texte
