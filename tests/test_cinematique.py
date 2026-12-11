"""Cinématique du bras (UR10 et UR10e), vérifiée sur le programme d'origine (8 838 poses, calculées
avec l'UR10e) et sur la position zéro de l'UR10."""

import csv
import json
import math
import pathlib
import re

import numpy as np
import pytest

from trame import app
from trame.robot.calibration import vers_robot
from trame.robot import cinematique
from trame.robot.cinematique import directe, inverse, matrice_pose, plus_proche, trajectoire

RACINE = pathlib.Path(__file__).resolve().parent.parent
TCP = matrice_pose([0.1744, 0, 0.02886, 1.2092, 1.2092, 1.2092])     # buse du programme d'origine


def tcp_configure():
    """Buse de config/cellule.toml (celle de l'aperçu et des programmes générés)."""
    tcp = app.CONFIG["outil"]["tcp"]
    return matrice_pose([v / 1000 for v in tcp[:3]] + list(tcp[3:]))


@pytest.fixture(scope="module")
def script():
    texte = (RACINE / "reference" / "betonrobot.script").read_text()
    angles = [list(map(float, m.group(1).split(","))) for m in re.finditer(r"movej\(\[([^\]]+)\]", texte)]
    lignes = list(csv.reader(open(RACINE / "reference" / "chemin_script_xyz.csv")))[1:]
    return angles, [tuple(map(float, r)) for r in lignes]


@pytest.fixture
def ur10e():
    """Longueurs de l'UR10e le temps d'un test, puis celles du modèle de config/cellule.toml."""
    cinematique.choisir_modele("UR10e")
    yield
    cinematique.choisir_modele(app.CONFIG["robot"]["modele"])


def test_modele_de_la_config():
    # le robot de l'atelier : un UR10 (génération CB3, logiciel 3.15)
    assert app.CONFIG["robot"]["modele"] == "UR10"
    assert cinematique.D[0] == pytest.approx(0.1273)


def test_ur10_a_zero():
    # tous les angles à 0 : bride à x -1184,3 / y -256,1 / z 11,6 mm (position zéro de l'UR10)
    cinematique.choisir_modele("UR10")
    try:
        assert directe([0.0] * 6)[:3, 3] * 1000 == pytest.approx([-1184.3, -256.141, 11.6], abs=0.01)
    finally:
        cinematique.choisir_modele(app.CONFIG["robot"]["modele"])


def test_modele_inconnu():
    with pytest.raises(ValueError):
        cinematique.choisir_modele("UR5")


def test_directe_retrouve_le_csv(script, ur10e):
    angles, positions = script
    assert len(angles) == len(positions) == 8838
    for q, p in zip(angles, positions):
        buse = (directe(q) @ TCP)[:3, 3] * 1000
        assert np.linalg.norm(buse - np.array(p)) < 0.01      # mm


def test_inverse_retrouve_les_angles_du_script(script):
    angles, _ = script
    for q in angles:
        solutions = inverse(directe(q))
        assert len(solutions) == 8
        ecart = min(max(abs(math.atan2(math.sin(s[i] - q[i]), math.cos(s[i] - q[i]))) for i in range(6))
                    for s in solutions)
        assert ecart < 1e-9


def test_trajectoire_continue(script):
    angles, _ = script
    suivis, hors = trajectoire([directe(q) for q in angles], angles[0])
    assert hors == []
    assert max(max(abs(a[i] - q[i]) for i in range(6)) for a, q in zip(suivis, angles)) < 1e-9


def test_toutes_les_solutions_sont_justes():
    T = directe([0.3, -1.2, 1.5, -1.9, -1.4, 0.7])
    for s in inverse(T):
        assert np.abs(directe(s) - T).max() < 1e-9


def test_hors_de_portee():
    T = np.eye(4)
    T[:3, 3] = [2.0, 0.0, 0.2]          # 2 m : le bras atteint 1,3 m
    assert inverse(T) == []
    assert plus_proche([], [0] * 6) is None


def test_continuite_des_tours():
    # un angle de 179° suivi de -179° : on passe à 181° plutôt que de faire un tour
    q = plus_proche([[math.radians(-179), 0, 0, 0, 0, 0]], [math.radians(179), 0, 0, 0, 0, 0])
    assert math.degrees(q[0]) == pytest.approx(181)


def test_robot_de_l_apercu():
    app.calculer("{}", (RACINE / "dessins" / "spirales.dxf").read_text(), "spirales.dxf")
    r = json.loads(app.robot())
    assert r["hors_portee"] == []
    assert len(r["angles"]) == len(r["points"]) == len(r["temps"]) == len(r["series"])
    assert r["simulation"] is True
    imprimees = [s for s in r["series"] if s >= 0]                # -1 : buse levée, à côté du dessin
    assert imprimees[0] == 0 and imprimees[-1] == 2              # A au début, C à la fin
    assert r["series"][1] == -1 and r["series"][-2] == -1        # départ et fin à côté du dessin
    # la buse est bien au point voulu (hauteur de buse comprise)
    repere, _ = app.calibration()
    hb = app.reglages_impression()["hauteur_buse"]
    for k in (1, len(r["points"]) // 2, len(r["points"]) - 2):
        p = r["points"][k]
        voulu = vers_robot(repere, (p[0], p[1], p[2] + hb))
        buse = (directe(r["angles"][k]) @ tcp_configure())[:3, 3] * 1000
        assert buse == pytest.approx(voulu, abs=0.05)
