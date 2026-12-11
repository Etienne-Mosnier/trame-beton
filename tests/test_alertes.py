"""Alertes robot et placement de la palette."""

import json
import math
import pathlib

import numpy as np
import pytest

from trame import app
from trame.robot import alertes
from trame.robot.calibration import repere_palette, vers_robot
from trame.robot.cinematique import DEPART, matrice_pose

RACINE = pathlib.Path(__file__).resolve().parent.parent
TCP = matrice_pose([0.1744, 0, 0.02886, 1.2092, 1.2092, 1.2092])
SIMU = ([-197.0, -437.0, 8.7], [-197.0, 763.0, 8.7], [-997.0, -437.0, 8.7])


def vers_palette(repere):
    Rp = np.array([repere["x"], repere["y"], repere["z"]])
    M = np.eye(4)
    M[:3, :3] = Rp
    M[:3, 3] = -Rp @ np.array(repere["origine"])
    return M


def statuts(liste):
    return {a["titre"]: a["statut"] for a in liste}


def test_pose_du_script_sans_collision():
    M = vers_palette(repere_palette(*SIMU))
    assert alertes.collisions(DEPART, TCP, M, (1200, 800)) == set()


def test_bras_dans_la_palette():
    # palette remontée de 30 cm : le bras et la buse passent dedans
    M = vers_palette(repere_palette(*[[p[0], p[1], p[2] + 300] for p in SIMU]))
    touches = alertes.collisions(DEPART, TCP, M, (1200, 800))
    assert "buse / palette" in touches


def test_singularites():
    M = vers_palette(repere_palette(*SIMU))
    q_poignet = list(DEPART)
    q_poignet[4] = 0.01                        # poignet aligné
    q_coude = list(DEPART)
    q_coude[2] = 0.02                          # coude tendu
    liste = alertes.analyser([DEPART, q_poignet, q_coude], [], [(0, 0, 0)] * 3, TCP, M, (1200, 800))
    s = statuts(liste)
    assert s["Poignet jamais aligné"] == "alerte"
    assert s["Coude jamais tendu"] == "alerte"
    poignet = next(a for a in liste if a["titre"] == "Poignet jamais aligné")
    assert poignet["indices"] == [1]


def test_saut_et_limites():
    M = vers_palette(repere_palette(*SIMU))
    q_saut = list(DEPART)
    q_saut[0] += math.radians(45)
    q_limite = list(DEPART)
    q_limite[2] = math.radians(175)            # coude à 5° de sa limite (180°)
    s = statuts(alertes.analyser([DEPART, q_saut, q_limite], [], [(0, 0, 0)] * 3, TCP, M, (1200, 800)))
    assert s["Mouvement régulier du bras"] == "alerte"
    assert s["Articulations loin de leurs limites"] == "alerte"


def test_hors_portee_est_une_erreur():
    M = vers_palette(repere_palette(*SIMU))
    liste = alertes.analyser([DEPART, DEPART], [1], [(0, 0, 0), (5, 5, 0)], TCP, M, (1200, 800))
    a = next(a for a in liste if a["titre"] == "Tout est à portée du robot")
    assert a["statut"] == "erreur" and a["points"] == [(5, 5)]


def test_points_de_placement():
    c = app.points_placement(-197, -437, 8.7, 90)
    for cle, attendu in zip(("origine", "grand_cote", "petit_cote"), SIMU):
        assert c[cle] == pytest.approx(attendu)


def test_placement_et_zone_atteignable():
    app.calculer("{}", (RACINE / "dessins" / "spirales.dxf").read_text(), "spirales.dxf")
    proche = json.loads(app.placement(""))
    assert proche["atteignable"] > 90
    loin = json.loads(app.placement(json.dumps({"x": -2500, "y": -437, "z": 8.7, "rotation": 90})))
    assert loin["atteignable"] == 0
    assert loin["calibration"]["origine"] == [-2500, -437, 8.7]
    # le placement choisi sert au robot et au programme, puis on revient à la simulation
    r = json.loads(app.robot())
    assert len(r["hors_portee"]) == len(r["points"])
    assert "-2.50000" in json.loads(app.exporter("script"))["texte"]
    json.loads(app.placement(""))
    assert json.loads(app.robot())["hors_portee"] == []


def test_robot_renvoie_les_alertes():
    app.calculer("{}", (RACINE / "dessins" / "spirales.dxf").read_text(), "spirales.dxf")
    r = json.loads(app.robot())
    s = statuts(r["alertes"])
    assert s["Tout est à portée du robot"] == "ok"
    assert s["Pas de collision"] == "ok"
    # buse dans l'axe, bride parallèle à la palette : le poignet ne s'aligne jamais
    assert s["Poignet jamais aligné"] == "ok"
    assert all(a["statut"] == "ok" for a in r["alertes"])


def test_portee_et_orientation_du_robot():
    from shapely.geometry import Point, Polygon

    json.loads(app.placement(""))
    p = json.loads(app.portee_robot())
    assert p["nord"] == pytest.approx([0, 1], abs=1e-6)      # nord par défaut : +Y du robot
    # niveau de la palette (coin relevé sur la tablette, config/cellule.toml)
    assert p["z"] == app.CONFIG["calibration_simulation"]["origine"][2] == 10.4
    # zone atteignable : un anneau autour du robot (repère du robot), sans le pied
    exterieur, *trous = p["zone"][0]
    assert len(trous) == 1                                    # un anneau : un seul trou
    zone = Polygon(exterieur, trous)
    assert zone.contains(Point(700, 0))
    assert not zone.contains(Point(0, 0))
    assert not zone.contains(Point(1400, 0))
    # buse dans l'axe de la bride : un vrai cercle, centré sur l'axe du robot ; au milieu, le
    # poignet reste loin de l'axe de la base (singularité d'épaule, alerte « Épaule dégagée »)
    from trame.robot.alertes import MARGE_EPAULE
    from trame.robot.cinematique import D
    assert 1200 < p["rayon_ext"] < 1300
    assert 1000 * (D[3] + MARGE_EPAULE) <= p["rayon_int"] + 0.5 and p["rayon_int"] < 250
    assert math.hypot(*p["centre"]) < 5
    # chaque point de l'anneau est vraiment atteignable (le cercle est prudent)
    imp = app.reglages_impression()
    outil = app.CONFIG["outil"]
    tcp_inv = np.linalg.inv(matrice_pose([v / 1000 for v in outil["tcp"][:3]] + list(outil["tcp"][3:])))
    R = np.array(app.urscript.buse_dans_base(outil["rotation_z"])).T
    from trame.robot.cinematique import inverse
    cx, cy = p["centre"]
    for k in range(24):
        a = 2 * math.pi * k / 24
        for r in (p["rayon_int"] + 5, p["rayon_ext"] - 5):
            T = np.eye(4)
            T[:3, :3] = R
            T[:3, 3] = [(cx + r * math.cos(a)) / 1000, (cy + r * math.sin(a)) / 1000,
                        (p["z"] + imp["hauteur_buse"]) / 1000]
            if math.hypot(T[0, 3], T[1, 3]) * 1000 > 205:        # hors du pied du robot
                assert inverse(T @ tcp_inv), (k, r)
    # robot placé comme relevé sur la tablette (2026-12-04) : toute la palette est atteignable sauf
    # le coin devant à droite (1,34 m du pied) ; le coin zéro est juste à la limite (1,27 m) : avec
    # la garde en Z de 10 cm, la zone (prudente) en laisse une pointe de 3 cm au plus (le zéro et
    # la garde au-dessus restent atteignables : test_retour_au_zero dans test_robot.py)
    assert p["atteignable"] == 99
    repere, _ = app.calibration()
    vers_palette = np.array([repere["x"][:2], repere["y"][:2]])
    for X, Y in (q for poly in p["hors_palette"] for anneau in poly for q in anneau):
        x, y = vers_palette @ (np.array([X, Y]) - np.array(repere["origine"][:2]))
        assert (x > 1000 and y < 100) or (x < 30 and y < 30), (x, y)


def test_attente_loin_du_bord_de_la_portee():
    # cordon de 25 mm : le dessin rétrécit un peu ; le point d'attente de fin restait au bord de la
    # portée, et le bras tournait brusquement en remontant. Il reste maintenant à 50 mm du bord.
    from shapely.geometry import Point
    texte = (RACINE / "dessins" / "vagues.svg").read_text()
    r = json.loads(app.calculer(json.dumps({"moteur": {"largeur_cordon": 25}}), texte, "vagues.svg"))
    zone = app.zone_de_travail()
    for bout in (r["depart"], r["fin"]):
        point = Point(bout["point"][:2])
        assert zone.contains(point) and zone.boundary.distance(point) >= 49
    assert all(a["statut"] == "ok" for a in json.loads(app.robot())["alertes"])


# --- vitesse dans les virages ------------------------------------------------------------------


def test_vitesse_possible_dans_un_virage():
    # virage à angle droit, raccord de 1,5 mm : la buse tourne sur un arc de 1,5 mm de rayon ;
    # à 1 200 mm/s², elle y passe à racine(1200 × 1,5) mm/s au plus
    v = alertes.vitesse_possible((0, 0, 0), (100, 0, 0), (100, 100, 0), 1.5, 1200)
    assert v == pytest.approx(math.sqrt(1200 * 1.5))
    assert alertes.vitesse_possible((0, 0, 0), (100, 0, 0), (200, 0, 0), 1.5, 1200) == math.inf
    # béton déposé en plus : (v - vv)² / a mm de cordon
    assert alertes.surplus(72, 42, 1200) == pytest.approx(30 ** 2 / 1200)
    assert alertes.surplus(72, 80, 1200) == 0


def test_virage_serre_signale():
    # une épingle au milieu d'une ligne droite : le robot doit presque s'arrêter
    points = [(0, 0, 0), (100, 0, 0), (200, 0, 0), (100, 5, 0), (0, 5, 0)]
    a = alertes.ralentissements(points, [True] * 5, 72, 1200, 1.5, 10)
    assert a["statut"] == "alerte" and a["indices"] == [2]
    # demi-tour de 177° : arc de 1,5 / tan(88,6°) mm de rayon
    angle = math.pi - math.atan2(5, 100)
    attendu = round(math.sqrt(1200 * 1.5 / math.tan(angle / 2)))
    assert a["points"] == [(200, 0)] and "jusqu'à %d mm/s au lieu de 72" % attendu in a["message"]
    # plus lentement, le même virage ajoute moins de béton : plus d'alerte
    assert alertes.ralentissements(points, [True] * 5, 12, 1200, 1.5, 10)["statut"] == "ok"


def test_courbes_douces_trajets_leves_et_montees_ignores():
    # un cercle de 100 mm de rayon, un point tous les 5° : la buse garde sa vitesse
    cercle = [(100 * math.cos(math.radians(a)), 100 * math.sin(math.radians(a)), 0) for a in range(0, 360, 5)]
    assert alertes.ralentissements(cercle, [True] * len(cercle), 72, 1200, 1.5, 10)["statut"] == "ok"
    # la même épingle, buse levée : pas de béton, pas d'alerte
    points = [(0, 0, 50), (100, 0, 50), (200, 0, 50), (100, 5, 50), (0, 5, 50)]
    assert alertes.ralentissements(points, [False] * 5, 72, 1200, 1.5, 10)["statut"] == "ok"
    # montée et descente d'une pause (verticales) : le robot y va exprès plus lentement
    points = [(0, 0, 0), (100, 0, 0), (100, 0, 50), (100, 100, 50), (100, 100, 0), (0, 100, 0)]
    assert alertes.ralentissements(points, [True] * 6, 72, 1200, 1.5, 10)["statut"] == "ok"


def test_vitesse_dans_les_virages_dans_l_apercu():
    texte = (RACINE / "dessins" / "spirales.dxf").read_text()
    for vitesse, statut in ((72, "ok"), (150, "alerte")):
        app.calculer(json.dumps({"vitesse": vitesse}), texte, "spirales.dxf")
        bras = json.loads(app.robot())
        a = next(a for a in bras["alertes"] if a["titre"] == "Vitesse constante dans les virages")
        assert a["statut"] == statut, vitesse
