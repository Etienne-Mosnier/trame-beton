"""Calibration de la palette et programme URScript."""

import json
import math
import pathlib
import random
import re

import numpy as np
import pytest

from trame import app
from trame.robot import cinematique, urscript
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


def test_arrondis_tous_egaux():
    # choix de l'enseignant (2026-12-11) : le même rayon partout, segments courts compris
    points = [(0, 0, 0), (2, 0, 0), (2, 2, 0), (100, 2, 0), (100, 50, 0)]
    r = urscript.rayons_arrondi(points, rayon=2.0)
    assert r[0] == 0 and r[-1] == 0
    assert r[1:-1] == [2.0, 2.0, 2.0]


def test_sans_points_alignes():
    # ligne de 250 mm coupée en 3 pour l'aperçu, un coin décalé de 0,005 mm (coordonnées arrondies
    # au centième), un vrai virage, une bosse, un demi-tour
    path = [(0, 0, 0), (250, 0, 0), (300, 0.005, 0), (300, 50, 0), (310, 50, 5), (320, 50, 0),
            (400, 50, 0), (350, 50, 0)]
    points = urscript.preparer_points(path, hauteur_buse=5, longueur_max=100)
    gardes = urscript.sans_points_alignes(points)
    assert gardes == [(0, 0, 5), (300, 0.005, 5), (300, 50, 5), (310, 50, 10), (320, 50, 5),
                      (400, 50, 5), (350, 50, 5)]
    # le chemin ne change pas : chaque point retiré est sur un segment gardé, à 0,05 mm près
    for q in points:
        assert min(urscript.distance_au_segment(q, a, b) for a, b in zip(gardes, gardes[1:])) < urscript.ECART_MIN
    assert urscript.sans_points_alignes([(0, 0, 0), (1, 0, 0)]) == [(0, 0, 0), (1, 0, 0)]


def virages_du_programme(texte):
    """Angle (degrés) dont tourne la buse à chaque point visé par le programme."""
    cibles = [[float(v) for v in m.groups()]
              for m in re.finditer(r"move[pl]\(pt\(([-0-9.]+), ([-0-9.]+), ([-0-9.]+)\)", texte)]
    angles = []
    for a, b, c in zip(cibles, cibles[1:], cibles[2:]):
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - b[i] for i in range(3)]
        cos = sum(x * y for x, y in zip(u, v)) / math.hypot(*u) / math.hypot(*v)
        angles.append(math.degrees(math.acos(max(-1.0, min(1.0, cos)))))
    return angles


def test_aucun_point_aligne_dans_le_programme():
    # sur le robot (UR10, CB3 3.15.8), « movep : rayon de raccord trop petit » (C171A10) juste après
    # un point où le chemin ne tournait pas (0,014°, coupure d'un segment trop long). Le programme
    # d'Établi, fluide sur un CB3, ne tournait jamais de moins de 0,5°.
    texte = urscript.generer([(0, 0, 0), (250, 0, 0), (250, 100, 0)], repere_palette(*SIMU), REGLAGES)
    assert [l.strip() for l in texte.splitlines() if l.strip().startswith("movep(")] == \
        ["movep(pt(250.00, 0.00, 5.00), a=A, v=V, r=0.00150)"]
    for nom in ("spirales.dxf", "vagues.svg"):
        app.calculer("{}", (DESSINS / nom).read_text(), nom)
        assert min(virages_du_programme(json.loads(app.exporter("script"))["texte"])) >= 0.5, nom


REGLAGES = {
    "outil": {"tcp": [174.4, 0, 28.86, 1.2092, 1.2092, 1.2092], "masse_kg": 0.1,
              "centre_gravite": [174.4, 0, 28.86], "rotation_z": 0},
    "impression": {"vitesse": 72, "rayon_raccord": 1.5, "acceleration": 500, "hauteur_buse": 5,
                   "hauteur_approche": 50, "vitesse_approche": 20, "vitesse_deplacement": 250,
                   "longueur_max_segment": 100},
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
    for nom in ("palette", "buse", "A", "V", "VA"):
        assert any(l.startswith("  global %s = " % nom) for l in lignes), nom
    # chaque point garde l'orientation de la buse (au lancement : celle donnée à la main)
    debut = lignes.index("  def pt(x, y, z):")
    assert lignes[debut + 1:debut + 4] == [
        "    q = pose_trans(palette, p[x / 1000.0, y / 1000.0, z / 1000.0, 0.0, 0.0, 0.0])",
        "    return p[q[0], q[1], q[2], buse[3], buse[4], buse[5]]",
        "  end"]
    assert lignes[-1] == "trame_beton()"
    # autant de « def » et de « if » que de « end »
    assert sum(l.strip().startswith(("def ", "if ")) for l in lignes) == sum(l.strip() == "end" for l in lignes)
    # deux messages seulement, des avertissements au lancement : zéro pris loin du coin prévu par
    # l'aperçu, buse penchée
    messages = [l for l in lignes if "popup(" in l]
    assert len(messages) == 2 and all("warning=True" in m for m in messages)
    assert "du coin (0, 0) prevu dans l'apercu" in messages[0] and "La buse penche" in messages[1]


def test_extrusion_sans_sortie():
    reglages = dict(REGLAGES, extrusion=dict(REGLAGES["extrusion"], sortie=-1))
    with pytest.raises(ValueError, match="sans numéro de sortie"):
        urscript.generer([(0, 0, 0), (10, 0, 0)], repere_palette(*SIMU), reglages)


def test_export_depuis_l_apercu():
    app.calculer("{}", (DESSINS / "vagues.svg").read_text(), "vagues.svg")
    r = json.loads(app.exporter("script"))
    assert r["nom"] == "trame_vagues_%s.script" % app.version_du_programme(r["texte"])
    assert "SIMULATION" in r["texte"] and "popup(" in r["texte"]
    assert "PROVISOIRE : hauteur de la buse" in r["texte"]
    assert "Extrusion desactivee" in r["texte"]


def test_programme_urp_comme_etabli():
    # programme PolyScope 3.x ouvert tel quel par la tablette (« Charger le programme »), construit
    # comme celui d'Établi : installation « default », tout le script dans un nœud Script
    import xml.etree.ElementTree as ET
    reglages = {"calques": ["A vagues", "B lignes"], "pauses": ["A vagues"]}     # avec une tour
    app.calculer(json.dumps(reglages), (DESSINS / "vagues.svg").read_text(), "vagues.svg")
    script = json.loads(app.exporter("script"))
    urp = json.loads(app.exporter("urp"))
    # nom versionné : 6 caractères tirés du programme, les mêmes pour le .urp, son nom interne et
    # le .script qu'il appelle
    version = app.version_du_programme(script["texte"])
    assert len(version) == 6 and urp["nom"] == "trame_vagues_%s.urp" % version
    racine = ET.fromstring(urp["texte"])
    assert racine.tag == "URProgram" and racine.get("name") == "trame_vagues_%s" % version
    # installation du robot (/programs/default.installation), un dossier au-dessus de la clé USB
    # (/programs/usbdisk) : vérifié sur le vrai robot ; « default » la cherchait sur la clé (refusé)
    assert racine.get("installation") == "default" and racine.get("installationRelativePath") == "../default"
    assert racine.get("createdIn") == racine.get("lastSavedIn") == app.CONFIG["robot"]["polyscope"] == "3.15.8"
    principal = racine.find("children/MainProgram")
    assert principal.get("runOnlyOnce") == "true"
    noeuds = principal.findall("children/*")
    assert [n.tag for n in noeuds] == ["Script"] and noeuds[0].get("type") == "File"
    # le script entier, caractères spéciaux compris (« < » et « > » des tests de la tour et du zéro)
    assert noeuds[0].find("cachedContents").text == script["texte"]
    assert "<" in script["texte"] and ">" in script["texte"]
    assert noeuds[0].find("file").text == script["nom"] == "trame_vagues_%s.script" % version


def test_nom_lisible_par_la_tablette():
    # accents et espaces retirés du nom des fichiers du robot (pas de ceux des dessins)
    texte = (DESSINS / "vagues.svg").read_text()
    app.calculer("{}", texte, "motif à côté.svg")
    script = json.loads(app.exporter("script"))
    version = app.version_du_programme(script["texte"])
    assert json.loads(app.exporter("urp"))["nom"] == "trame_motif_a_cote_%s.urp" % version
    assert script["nom"] == "trame_motif_a_cote_%s.script" % version
    assert json.loads(app.exporter("svg"))["nom"] == "trame_motif à côté.svg"


def test_chaque_version_du_programme_a_son_nom():
    # sur le robot, une ancienne version du même nom était rejouée : un programme différent a un
    # autre nom, le même programme garde le sien
    texte = (DESSINS / "vagues.svg").read_text()
    app.calculer("{}", texte, "vagues.svg")
    premier = json.loads(app.exporter("urp"))["nom"]
    assert json.loads(app.exporter("urp"))["nom"] == premier
    app.calculer(json.dumps({"vitesse": 36}), texte, "vagues.svg")
    second = json.loads(app.exporter("urp"))["nom"]
    assert second != premier and second.startswith("trame_vagues_") and second.endswith(".urp")


def test_vitesse_du_robot_reglable():
    texte = (DESSINS / "vagues.svg").read_text()
    lent = json.loads(app.calculer(json.dumps({"vitesse": 36}), texte, "vagues.svg"))
    assert lent["vitesse"] == 36
    script = json.loads(app.exporter("script"))["texte"]
    assert "  global V = 0.0360  # vitesse d'impression (m/s)" in script.splitlines()
    # les déplacements à vide (buse levée) gardent leur vitesse, plus rapide que l'impression
    vd = app.CONFIG["impression"]["vitesse_deplacement"]
    assert vd > 72
    assert "  global VD = %s  # vitesse des deplacements a vide, buse levee (m/s)" % urscript.nombre(vd / 1000, 4) \
        in script.splitlines()
    rapide = json.loads(app.calculer(json.dumps({"vitesse": 72}), texte, "vagues.svg"))
    r = app._dernier["resultat"]
    path, vide = r["path"], r["vide"]
    imprime = sum(math.dist(path[k - 1], path[k]) for k in range(1, len(path)) if not vide[k])
    a_vide = sum(math.dist(path[k - 1], path[k]) for k in range(1, len(path)) if vide[k])
    assert a_vide > 0 and rapide["longueur"] == pytest.approx(imprime + a_vide, abs=1)
    assert rapide["duree"] == pytest.approx(imprime / 72 + a_vide / vd, abs=1)
    assert lent["duree"] == pytest.approx(imprime / 36 + a_vide / vd, abs=1)
    # l'animation du robot suit les mêmes vitesses ; en plus : un arrêt de 3 s après la ligne de
    # réglage du débit et à la fin
    bras = json.loads(app.robot())
    temps = bras["temps"]
    assert rapide["reglage_debit"]
    assert temps[-2] - temps[1] == pytest.approx(imprime / 72 + a_vide / vd + 2 * app.ATTENTE_ANIMATION, rel=0.02)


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
    assert [m[m.index("pt("):m.index(")") + 1] for m in mouvements[1:-3]] == attendus
    # puis dégagement et retour au zéro
    assert [m[:m.index(")") + 1] for m in mouvements[-3:]] == [
        "movel(pt(1309.00, 120.00, 55.00)", "movej(pt(0.0, 0.0, 50.00)", "movel(pt(0.0, 0.0, 0.0)"]
    # autant de « def », « thread » et « if » (relevé de hauteur) que de « end » (sans pause : pas de boucle)
    assert sum(l.strip().startswith(("def ", "thread ", "if ")) for l in lignes) == \
        sum(l.strip() == "end" for l in lignes)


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
    # montée et descente (à la verticale) à la vitesse des déplacements à vide
    assert any(l.startswith("movep(pt(120.00, 0.00,") and "v=VD" in l for l in lignes)
    assert any(l.startswith("movep(pt(120.00, 40.00,") and "v=VD" in l for l in lignes[i:])
    assert "# 1 pause(s)" in texte


def test_deplacements_a_vide_plus_rapides():
    # ligne, sortie, montée, attente, descente en pente jusqu'à l'entrée, ligne : les mouvements
    # buse levée se font à la vitesse VD, ceux qui impriment à la vitesse V
    path = [(0, 0, 0), (100, 0, 0), (120, 5, 0), (120, 5, 50), (300, 0, 50), (200, 50, 20), (120, 40, 0),
            (0, 40, 0)]
    vides = [True, False, False, True, True, True, True, False]
    texte = urscript.generer(path, repere_palette(*SIMU), REGLAGES, pauses=[(4, "Pause 1 : Continuer")],
                             vides=vides)
    assert "  global VD = 0.2500  # vitesse des deplacements a vide, buse levee (m/s)" in texte.splitlines()
    mouvements = ordre_d_execution(texte)
    vitesses = {m[m.index("pt(") + 3:m.index(")")]: m[m.index("v=") + 2:].split(",")[0].rstrip(")")
                for m in mouvements[2:-3]}
    assert vitesses == {"100.00, 0.00, 5.00": "V", "120.00, 5.00, 5.00": "V",      # ligne et sortie
                        "120.00, 5.00, 55.00": "VD", "300.00, 0.00, 55.00": "VD",  # montée, attente
                        "200.00, 50.00, 25.00": "VD", "120.00, 40.00, 5.00": "VD",  # descente en pente
                        "0.00, 40.00, 5.00": "V"}                                  # ligne suivante


def test_bride_parallele_a_la_palette():
    # buse dans l'axe de la bride (config/cellule.toml) : la surface de la bride reste parallèle à
    # la palette à chaque point du programme, approche et dégagement compris
    outil = app.CONFIG["outil"]
    assert outil["tcp"][:2] == [0.0, 0.0] and outil["tcp"][2] > 0 and outil["tcp"][3:] == [0.0, 0.0, 0.0]
    texte = (DESSINS / "vagues.svg").read_text()
    json.loads(app.calculer("{}", texte, "vagues.svg"))
    script = json.loads(app.exporter("script"))["texte"]
    assert "  set_tcp(p[0.0, 0.0, %s, 0.0, 0.0, 0.0])" % urscript.nombre(outil["tcp"][2] / 1000) in script.splitlines()
    assert "# A MESURER : pointe de la buse (TCP) a x 0, y 0, z %g mm de la bride" % outil["tcp"][2] in script
    bras = json.loads(app.robot())
    normale = bras["repere"]["z"]                     # perpendiculaire à la palette, repère du robot
    for q in bras["angles"]:
        axe_bride = cinematique.directe(q)[:3, 2]     # perpendiculaire à la surface de la bride
        assert sum(a * b for a, b in zip(axe_bride, normale)) == pytest.approx(-1, abs=1e-6)


def test_zero_pris_a_la_buse():
    # comme G92 : avant de lancer, la pointe de la buse est amenée à la main sur le coin (0, 0) du
    # plateau ; ce point devient le zéro du dessin en x, y et z, les axes gardent le sens de la cellule
    path = [(100, 100, 50), (100, 100, 0), (300, 100, 0), (300, 100, 50)]
    texte = urscript.generer(path, repere_palette(*SIMU), REGLAGES)
    lignes = texte.splitlines()
    assert "# AVANT DE LANCER : amener la pointe de la buse sur le coin (0, 0) du plateau, au contact :" in lignes
    debut = lignes.index("  def prendre_le_zero():")
    fin = lignes.index("  end", debut)
    corps = [l.strip() for l in lignes[debut + 1:fin]]
    assert corps[0].startswith("sleep(")                              # après set_tcp
    assert corps[1] == "zero = get_actual_tcp_pose()"
    # loin du coin prévu par l'aperçu : un avertissement (Continuer ou arrêter), pas un arrêt
    test = next(l for l in corps if l.startswith("if "))
    assert test == "if point_dist(zero, palette) > %s:" % urscript.nombre(urscript.ECART_ZERO_MAX / 1000, 3)
    i = corps.index(test)
    assert "popup(" in corps[i + 1] and "warning=True" in corps[i + 1] and corps[i + 2] == "end"
    assert "halt" not in corps
    # origine du repère = pointe de la buse ; orientation du repère de la palette gardée
    assert "global palette = p[zero[0], zero[1], zero[2], palette[3], palette[4], palette[5]]" in corps
    # la buse garde l'orientation donnée à la main (le poignet ne tourne pas : sur le vrai robot,
    # l'orientation imposée la tournait vers le robot) ; avertissement si elle penche de plus de 3°
    i = corps.index("global buse = p[0.0, 0.0, 0.0, zero[3], zero[4], zero[5]]")
    assert corps[i + 1].startswith("axe = pose_trans(buse, p[0.0, 0.0, 1.0, 0.0, 0.0, 0.0])")
    assert corps[i + 2] == "if axe[2] > %s:" % urscript.nombre(-math.cos(math.radians(urscript.PENTE_BUSE_MAX)), 5)
    assert "La buse penche" in corps[i + 3] and "warning=True" in corps[i + 3] and corps[i + 4] == "end"
    assert urscript.PENTE_BUSE_MAX == 3.0
    # puis la buse monte à la verticale de la garde en Z, pas plus (au coin, le bras est presque
    # tendu), et va au-dessus du premier point
    garde = REGLAGES["impression"]["hauteur_approche"]
    assert corps[-1] == "movel(pose_add(zero, p[0.0, 0.0, %s, 0.0, 0.0, 0.0]), a=A, v=VA)" \
        % urscript.nombre(garde / 1000, 4)
    hauteur = path[0][2] + REGLAGES["impression"]["hauteur_buse"] + garde
    approche = "  movej(pt(100.00, 100.00, %.2f), a=1.0, v=0.3)" % hauteur
    assert lignes.index("  prendre_le_zero()") < lignes.index(approche) < lignes.index("  bloc_1()")
    # près du zéro (bras presque tendu, mains proches) la buse va lentement ; au-dessus de la
    # palette, elle descend au point de départ à la vitesse des déplacements à vide
    descente = lignes[lignes.index(approche) + 1]
    assert descente == "  movel(pt(100.00, 100.00, %.2f), a=A, v=VD)" % (hauteur - garde)
    # plus d'avertissement de simulation : c'est le zéro pris à la buse qui place le dessin
    assert "Calibration de SIMULATION" not in texte
    # le point du dessin (x, y, z) est bien compté depuis le zéro, dans le sens de la cellule
    repere = repere_palette(*SIMU)
    zero = [-950.0, 700.0, 300.0]                                     # n'importe où : le zéro choisi
    palette_au_zero = zero + list(urscript.pose_ur(repere)[3:])
    attendu = [zero[i] + 100 * repere["x"][i] + 200 * repere["y"][i] + 5 * repere["z"][i] for i in range(3)]
    assert pose_trans([v / 1000 for v in palette_au_zero[:3]] + palette_au_zero[3:], (100, 200, 5)) == \
        pytest.approx(attendu)


def test_retour_au_zero():
    # à la fin, après « couper la pompe » : dégagement, puis la buse revient au-dessus du coin (0, 0)
    # à la garde en Z et redescend au contact, comme au lancement
    path = [(100, 100, 50), (100, 100, 0), (300, 100, 0), (300, 100, 50)]
    lignes = urscript.generer(path, repere_palette(*SIMU), REGLAGES).splitlines()
    i = lignes.index("  extrusion_off()")
    # dégagement : un déplacement à vide (pompe coupée), à leur vitesse
    assert lignes[i + 1] == "  movel(pt(300.00, 100.00, 105.00), a=A, v=VD)"
    assert lignes[i + 2:i + 8] == [
        "  # retour au zero : au-dessus du coin (0, 0) a la garde en Z, puis la buse redescend au",
        "  # contact, comme au lancement : le programme suivant peut prendre le meme zero",
        '  textmsg("trame-beton : retour au zero")',
        "  movej(pt(0.0, 0.0, 50.00), a=1.0, v=0.3)",
        "  movel(pt(0.0, 0.0, 0.0), a=A, v=VA)",
        '  textmsg("trame-beton : fini")']
    # garde en Z de la cellule : 10 cm (demandé par l'enseignant le 2026-12-04, au lieu de 5) ; le
    # bras, presque tendu au coin (0, 0) relevé sur la tablette, y atteint encore cette hauteur
    garde = app.CONFIG["impression"]["hauteur_approche"]
    assert garde == 100
    repere, _ = app.calibration()
    outil = app.CONFIG["outil"]
    tcp = cinematique.matrice_pose([v / 1000 for v in outil["tcp"][:3]] + list(outil["tcp"][3:]))
    T = np.eye(4)
    T[:3, :3] = np.array(urscript.buse_dans_base(outil["rotation_z"])).T
    for z in (0, garde):
        T[:3, 3] = [v / 1000 for v in vers_robot(repere, (0, 0, z))]
        assert cinematique.inverse(T @ np.linalg.inv(tcp)), z


def test_sens_de_la_vraie_cellule():
    # test des axes sur le vrai robot (2026-12-04) : +X du robot va vers la droite de la personne
    # face au robot (x du dessin, le long du grand côté), +Y vers le robot (y du dessin) ; la
    # palette à plat
    json.loads(app.placement(""))
    repere, _ = app.calibration()
    assert repere["x"] == pytest.approx([1, 0, 0])
    assert repere["y"] == pytest.approx([0, 1, 0])
    assert repere["z"] == pytest.approx([0, 0, 1])
    # le robot est du côté y = 800 de la palette (hors de la palette)
    vers_palette = np.array([repere["x"], repere["y"], repere["z"]])
    x, y, _ = vers_palette @ -np.array(repere["origine"], dtype=float)
    assert 0 < x < 1200 and y > 800


def cote_de_l_epaule(q):
    """< 0 : l'épaule est à gauche du bras (vue de la buse vers la base), > 0 : à droite. Le
    signe ne change pas tant que le bras ne passe pas de l'autre côté de sa base."""
    from trame.robot import alertes
    T = alertes.reperes(q)
    poignet = (T[6] @ np.array([0, 0, -cinematique.D[5], 1.0]))[:2]
    axe = T[1][:3, 2][:2]                                 # axe de l'épaule (articulation 2)
    return poignet[0] * axe[1] - poignet[1] * axe[0]


def coude_au_dessus(q):
    """Hauteur du coude au-dessus de la ligne épaule -> poignet (m) : > 0 coude en haut, < 0 en
    bas. Ne dépend pas du modèle (UR10 ou UR10e)."""
    from trame.robot import alertes
    T = alertes.reperes(q)
    epaule, coude, poignet = T[1][:3, 3], T[2][:3, 3], T[3][:3, 3]
    u = np.dot(coude - epaule, poignet - epaule) / np.dot(poignet - epaule, poignet - epaule)
    return coude[2] - (epaule[2] + u * (poignet[2] - epaule[2]))


def test_epaule_a_gauche_comme_sur_la_photo():
    # le vrai robot a l'épaule à gauche de sa base, vue depuis le zéro (face au robot), coude en
    # haut ; l'aperçu plie le bras de la même façon, du zéro à la fin du parcours
    from trame.robot import alertes
    from trame.robot.cinematique import matrice_pose
    json.loads(app.placement(""))
    repere, _ = app.calibration()
    # la base pointe vers le coin (0, 0), devant à gauche (après le test des axes, 2026-12-04)
    assert app.CONFIG["robot"]["configuration_bras"][0] == pytest.approx(-120, abs=30)
    face = -np.array(vers_robot(repere, (0, 0, 0))[:2])       # du zéro vers la base du robot (mm)
    face = face / np.linalg.norm(face)
    gauche = np.array([-face[1], face[0]])
    # au lancement, buse sur le zéro : le boîtier de l'épaule est à gauche de la base (m)
    outil = app.CONFIG["outil"]
    tcp = matrice_pose([v / 1000 for v in outil["tcp"][:3]] + list(outil["tcp"][3:]))
    orientation = np.array(urscript.buse_dans_base(outil["rotation_z"])).T
    q_zero = app.bras_au_zero(repere, orientation, np.linalg.inv(tcp))
    T = alertes.reperes(q_zero)
    assert (T[1][:3, 3] + T[1][:3, 2] * cinematique.DECALAGES["bras"])[:2] @ gauche > 0.1
    assert cote_de_l_epaule(q_zero) < 0 and coude_au_dessus(q_zero) > 0.1
    for dessin in ("vagues.svg", "spirales.dxf"):
        json.loads(app.calculer("{}", (DESSINS / dessin).read_text(), dessin))
        bras = json.loads(app.robot())
        for q in bras["angles"]:
            assert cote_de_l_epaule(q) < 0                       # jamais de l'autre côté
            assert coude_au_dessus(q) > 0.1                      # coude en haut (plus de 10 cm)
