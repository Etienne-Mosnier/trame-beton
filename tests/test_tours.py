"""Tour des pauses : pendant une pause, le béton coule toujours ; la buse en fait une tour
spiralée à côté du dessin, tant que l'on n'a pas appuyé sur « Continuer » (robot seulement)."""

import io
import json
import math
import pathlib
import xml.etree.ElementTree as ET

import ezdxf
import pytest
from shapely.geometry import LineString, Point, box

from trame import app
from trame.controles import tours_des_pauses
from trame.moteur.deplacements import ECART_TOUR, TOUR_HAUTEUR_MAX, TOUR_RAYON, tour_complete
from trame.moteur.enchainement import MARGE_PAUSE, calculer_trace
from trame.robot import urscript
from trame.robot.calibration import repere_palette

DESSINS = pathlib.Path(__file__).resolve().parent.parent / "dessins"
CADRE = (0, 0, 1200, 800)
LARGEUR = 10
AMP = 5.0
SIMU = ([-197.0, -437.0, 8.7], [-197.0, 763.0, 8.7], [-997.0, -437.0, 8.7])
REGLAGES = {
    "outil": {"tcp": [174.4, 0, 28.86, 1.2092, 1.2092, 1.2092], "masse_kg": 0.1,
              "centre_gravite": [174.4, 0, 28.86], "rotation_z": 0},
    "impression": {"vitesse": 72, "rayon_raccord": 1.5, "acceleration": 500, "hauteur_buse": 5,
                   "hauteur_approche": 50, "vitesse_approche": 20, "vitesse_deplacement": 250,
                   "longueur_max_segment": 100},
    "extrusion": {"active": True, "type": "digitale", "sortie": 3, "delai_depart": 0.5,
                  "delai_arret": 0.2, "valeur_analogique": 0},
}


def cordons_imprimes(r):
    """Axes de tous les cordons imprimés (lignes avec leurs prolongements, liaisons), vus de dessus."""
    polys = [poly for calque in r["lignes"] for poly in calque] + [l["points"] for l in r["liaisons"]]
    return [LineString([p[:2] for p in poly]) for poly in polys]


def ecart_au_beton(centre, r):
    """Écart (mm) entre le bord du cordon de la tour et le bord du cordon imprimé le plus proche."""
    return min(l.distance(Point(centre)) for l in cordons_imprimes(r)) - TOUR_RAYON - LARGEUR


def test_la_spirale_monte_d_une_couche_par_tour():
    points = tour_complete((100, 200), 50, 5)
    assert points[0] == pytest.approx((150, 200, 0))
    assert points[-1][2] == pytest.approx(TOUR_HAUTEUR_MAX)
    assert all(math.dist(p[:2], (100, 200)) == pytest.approx(50) for p in points)
    # un tour plus loin, même endroit, une hauteur de couche plus haut
    k = next(i for i in range(1, len(points)) if math.dist(points[i][:2], points[0][:2]) < 1e-6)
    assert points[k][2] == pytest.approx(5)
    # la hauteur monte régulièrement, sans à-coup
    assert all(b[2] > a[2] for a, b in zip(points, points[1:]))


def test_une_tour_a_cote_du_dessin_pendant_la_pause():
    A = [[(400, 400), (800, 400)]]
    B = [[(600, 300), (600, 500)]]
    sans = calculer_trace([A, B], largeur_cordon=LARGEUR, amp=AMP, pauses=[True, False], cadre=CADRE)
    r = calculer_trace([A, B], largeur_cordon=LARGEUR, amp=AMP, pauses=[True, False], cadre=CADRE,
                       tour_pause=TOUR_RAYON)
    assert sans["pauses"][0]["tour"] is None
    pause = r["pauses"][0]
    tour = pause["tour"]
    assert tour["rayon"] == TOUR_RAYON and tour["pas"] == AMP
    # autour du point d'attente, où la buse s'arrête
    assert tour["centre"] == pytest.approx(pause["point"][:2])
    # à 2 cm au moins de tout le béton (même s'il s'affaisse un peu), prolongements compris
    assert ecart_au_beton(tour["centre"], r) >= ECART_TOUR + MARGE_PAUSE - 0.5
    # sur la palette, cordon compris
    assert box(*CADRE).contains(Point(tour["centre"]).buffer(TOUR_RAYON + LARGEUR / 2))
    assert pause["libre"] and "tours : 1" in r["info"]


def test_tour_loin_de_la_ligne_de_reglage_du_debit():
    # petit dessin : la tour de la pause se place près de la ligne de réglage du débit ; elle
    # reste à 2 cm de tout le béton, prolongements de cette ligne compris (avant, ils n'étaient
    # pas comptés : la tour était refusée et ne se voyait plus dans l'aperçu)
    A = [[(550, 380), (650, 380)]]
    B = [[(550, 420), (650, 420)]]
    r = calculer_trace([A, B], largeur_cordon=LARGEUR, amp=AMP, pauses=[True, False], cadre=CADRE,
                       reglage_debit=1000, marge=20, tour_pause=TOUR_RAYON)
    pause = r["pauses"][0]
    assert pause["tour"] is not None and pause["libre"] and r["reglage_debit"]
    reglage = LineString([p[:2] for p in r["reglage_debit"]["ligne"]])
    ecart = reglage.distance(Point(pause["tour"]["centre"])) - TOUR_RAYON - LARGEUR
    assert ecart >= ECART_TOUR + MARGE_PAUSE - 0.5
    assert ecart_au_beton(pause["tour"]["centre"], r) >= ECART_TOUR + MARGE_PAUSE - 0.5


def test_apres_la_tour_la_buse_redescend_en_pente():
    A = [[(400, 400), (800, 400)]]
    B = [[(600, 300), (600, 500)]]
    levee = 100
    r = calculer_trace([A, B], largeur_cordon=LARGEUR, amp=AMP, pauses=[True, False], cadre=CADRE, levee=levee,
                       tour_pause=TOUR_RAYON)
    pause = r["pauses"][0]
    assert pause["tour"] and pause["libre"]
    trajet = r["deplacements"][0]
    descente = trajet[trajet.index(pause["point"]):]
    # au-dessus de la tour et de l'espace autour d'elle, la buse reste en haut ; au-delà, elle
    # redescend en pente régulière, sans s'arrêter, jusqu'à l'entrée du calque suivant
    degagement = TOUR_RAYON + LARGEUR + MARGE_PAUSE + ECART_TOUR
    centre = pause["tour"]["centre"]
    assert all(p[2] == pytest.approx(levee) for p in descente if math.dist(p[:2], centre) < degagement - 0.01)
    assert all(b[2] <= a[2] + 1e-9 for a, b in zip(descente, descente[1:]))
    entree = descente[-1]
    assert entree == r["lignes"][1][0][0] and entree[2] == 0          # au début du calque B, au sol
    assert math.dist(descente[-2][:2], entree[:2]) > 1                    # pas à la verticale
    # la pente est régulière : la hauteur baisse comme la distance qui reste à parcourir
    debut = next(i for i, p in enumerate(descente) if p[2] < levee - 1e-6) - 1
    reste = [0.0]
    for a, b in zip(descente[::-1], descente[-2::-1]):
        reste.append(reste[-1] + math.dist(a[:2], b[:2]))
    reste = reste[::-1]
    for p, d in zip(descente[debut:], reste[debut:]):
        assert p[2] == pytest.approx(levee * d / reste[debut])


def test_les_trajets_suivants_contournent_les_tours():
    A = [[(300, 400), (900, 400)]]
    B = [[(300, 500), (900, 500)]]
    C = [[(300, 300), (900, 300)]]
    r = calculer_trace([A, B, C], largeur_cordon=LARGEUR, amp=AMP, pauses=[True, True, False], cadre=CADRE,
                       tour_pause=TOUR_RAYON)
    t1, t2 = (p["tour"] for p in r["pauses"])
    assert t1 and t2
    # deux tours à 2 cm l'une de l'autre au moins
    assert math.dist(t1["centre"], t2["centre"]) - 2 * TOUR_RAYON - LARGEUR >= ECART_TOUR + MARGE_PAUSE - 0.5
    for t in (t1, t2):
        assert ecart_au_beton(t["centre"], r) >= ECART_TOUR + MARGE_PAUSE - 0.5
    # la buse levée ne passe jamais au-dessus d'une tour déjà construite : ni pendant la pause
    # suivante, ni pour aller à la fin
    tour_1 = Point(t1["centre"]).buffer(TOUR_RAYON + LARGEUR / 2)
    for trajet in (r["deplacements"][1], r["fin"]["trajet"]):
        assert not LineString([p[:2] for p in trajet]).intersects(tour_1)
    assert all(p["libre"] for p in r["pauses"]) and r["fin"]["libre"]


def test_pas_de_place_pour_la_tour():
    # le dessin occupe toute la palette : la pause a un point d'attente, mais pas la place d'une tour
    A = [[(20, 150), (380, 150)]]
    B = [[(200, 20), (200, 280)]]
    r = calculer_trace([A, B], largeur_cordon=LARGEUR, amp=AMP, pauses=[True, False], cadre=(0, 0, 400, 300),
                       tour_pause=TOUR_RAYON)
    pause = r["pauses"][0]
    assert pause["tour"] is None and "tours : 0" in r["info"]
    # le bilan le signale, à l'endroit de la pause
    controle = tours_des_pauses(r, ["A", "B"], TOUR_HAUTEUR_MAX)
    assert controle["statut"] == "alerte" and controle["titre"] == "Tours des pauses : 0 sur 1"
    assert "après « A » (couche 1)" in controle["message"] and "tas" in controle["message"]
    assert controle["points"] == [list(pause["point"])]


def lignes_du_programme(tours):
    # ligne, sortie, montée, attente (300, 0), au-delà de la tour, descente en pente jusqu'à
    # l'entrée (120, 40), ligne
    path = [(0, 0, 0), (100, 0, 0), (120, 0, 0), (120, 0, 50), (300, 0, 50), (210, 20, 50), (170, 35, 25),
            (120, 40, 0), (0, 40, 0)]
    vides = [True, False, False, True, True, True, True, True, False]
    texte = urscript.generer(path, repere_palette(*SIMU), REGLAGES, pauses=[(4, "Pause 1 : Continuer")], tours=tours,
                             vides=vides)
    return [l.strip() for l in texte.splitlines()], texte


def test_programme_du_robot_avec_une_tour():
    tour = {"centre": (300, 0), "rayon": 50, "pas": 5, "hauteur_max": 200}
    lignes, texte = lignes_du_programme({4: tour})
    # le message attend « Continuer » dans un fil à part : le robot continue de bouger
    i_fil = lignes.index("thread attendre_continuer():")
    assert lignes[i_fil + 1:i_fil + 4] == ["popup(question, title=titre, blocking=True)",
                                           "global continuer = True", "end"]
    assert 'popup("Pause 1 : Continuer", title="trame-beton : pause 1", blocking=True)' not in lignes
    i = lignes.index('global question = "Pause 1 : Continuer"')
    # la buse s'arrête au point d'attente, lance le message, va au bord de la tour et descend
    # (déplacements à vide : à leur vitesse)
    assert lignes[i - 3].startswith("movel(pt(300.00, 0.00, 55.00), a=A, v=VD)")
    assert lignes[i + 2:i + 6] == ["global continuer = False", "fil = run attendre_continuer()",
                                   "movel(pt(350.00, 0.00, 55.00), a=A, v=VD)",
                                   "movel(pt(350.00, 0.00, 5.00), a=A, v=VD)"]
    # puis monte en spirale (une hauteur de couche par tour, à la vitesse d'impression) jusqu'à
    # « Continuer », 20 cm au plus
    i_boucle = lignes.index("while (not continuer) and (z_tour < 205.00):")
    assert lignes[i_boucle + 1] == "angle_tour = angle_tour + 0.261799"     # 15° par point
    assert lignes[i_boucle + 2] == "z_tour = z_tour + 0.20833"              # 5 mm par tour de 24 points
    assert lignes[i_boucle + 3] == \
        "movep(pt(300.00 + 50.00 * cos(angle_tour), 0.00 + 50.00 * sin(angle_tour), z_tour), a=A, v=V, r=0.002)"
    # elle remonte au-dessus de la tour, attend « Continuer » au-dessus de son centre
    assert lignes[i_boucle + 5] == "global haut_tour = z_tour + 50.00"   # lue dans les blocs suivants
    assert lignes[i_boucle + 9] == "movel(pt(300.00 + 50.00 * cos(angle_tour), 0.00 + 50.00 * sin(angle_tour), " \
                                   "haut_tour), a=A, v=VD)"
    i_attente = lignes.index("while not continuer:")
    assert lignes[i_attente - 1] == "movel(pt(300.00, 0.00, haut_tour), a=A, v=VD)"
    assert lignes[i_attente + 1:i_attente + 4] == ["sync()", "end", "join fil"]
    # puis repart du haut de la tour : au-delà d'elle, la buse redescend en pente jusqu'à
    # l'entrée du calque suivant (à mi-chemin : à mi-hauteur entre le haut de la tour et l'entrée)
    suite = lignes[i_attente + 5:]
    assert suite[0] == "movep(pt(210.00, 20.00, haut_tour), a=A, v=VD, r=0.00150)"
    assert suite[1] == "movep(pt(170.00, 35.00, 5.00 + (haut_tour - 5.00) * 0.5000), a=A, v=VD, r=0.00150)"
    assert suite[2] == "movep(pt(120.00, 40.00, 5.00), a=A, v=VD, r=0.00150)"
    # puis imprime le calque suivant, à la vitesse d'impression
    assert suite[3] == "movel(pt(0.00, 40.00, 5.00), a=A, v=V)"
    assert "haut_tour" not in " ".join(suite[2:])
    assert "A VERIFIER DANS URSIM" in texte


def test_un_programme_avec_tours_a_besoin_des_deplacements_a_vide():
    # sans eux, la buse ne saurait pas quels points relever au-dessus de la tour
    tour = {"centre": (300, 0), "rayon": 50, "pas": 5, "hauteur_max": 200}
    path = [(0, 0, 0), (100, 0, 0), (120, 0, 50), (300, 0, 50), (120, 40, 50), (120, 40, 0)]
    with pytest.raises(ValueError, match="déplacements à vide"):
        urscript.generer(path, repere_palette(*SIMU), REGLAGES, pauses=[(3, "Pause 1")], tours={3: tour})


def test_programme_du_robot_sans_tour():
    lignes, texte = lignes_du_programme({})
    assert "thread attendre_continuer():" not in lignes and "haut_tour" not in texte
    assert 'popup("Pause 1 : Continuer", title="trame-beton : pause 1", blocking=True)' in lignes


def test_dans_l_apercu_le_programme_l_animation_et_les_exports():
    texte = (DESSINS / "vagues.svg").read_text()
    reglages = {"calques": ["A vagues", "B lignes"], "pauses": ["A vagues"]}
    r = json.loads(app.calculer(json.dumps(reglages), texte, "vagues.svg"))
    tour = r["pauses"][0]["tour"]
    assert tour["rayon"] == TOUR_RAYON
    assert tour["helice"][0][2] == 0 and tour["helice"][-1][2] == TOUR_HAUTEUR_MAX
    controle = next(c for c in r["controles"] if c["titre"].startswith("Tours des pauses"))
    assert controle["titre"] == "Tours des pauses : 1 sur 1" and controle["statut"] == "ok"
    # robot : le message de la pause parle de la tour ; le programme la construit
    messages = dict(app.messages_de_pause(app._dernier))
    indice = app._dernier["resultat"]["pauses"][0]["indice"]
    assert "la buse construit une tour a cote du dessin (20 cm au plus" in messages[indice]
    script = json.loads(app.exporter("script"))["texte"]
    assert script.count("fil = run attendre_continuer()") == 1
    # animation : la tour la plus haute (série -3), la buse attend au-dessus, à la garde en Z
    bras = json.loads(app.robot())
    points, series, temps = bras["points"], bras["series"], bras["temps"]
    spirale = [p for p, s in zip(points, series) if s == -3]
    assert spirale and all(math.dist(p[:2], tour["centre"]) == pytest.approx(TOUR_RAYON, abs=0.02) for p in spirale)
    assert max(p[2] for p in spirale) == pytest.approx(TOUR_HAUTEUR_MAX)
    # elle se construit en quelques secondes dans l'animation (sur le robot : le temps de la pause)
    construction = sum(temps[k] - temps[k - 1] for k in range(1, len(series)) if series[k] == series[k - 1] == -3)
    assert construction == pytest.approx(app.DUREE_TOUR_ANIMATION, rel=0.01)
    garde = app.CONFIG["impression"]["hauteur_approche"]
    dessus = [tour["centre"][0], tour["centre"][1], TOUR_HAUTEUR_MAX + garde]
    k = points.index(dessus)
    assert series[k] == -1 and temps[k] - temps[k - 1] >= app.ATTENTE_ANIMATION
    # elle repart à cette hauteur (pas de cordon déposé), puis redescend en pente, sans arrêt,
    # jusqu'à l'entrée du calque suivant, où le cordon reprend
    assert points[k + 1][2] == TOUR_HAUTEUR_MAX + garde and series[k + 1] == -1
    fin = next(i for i in range(k, len(series)) if series[i] != -1)
    assert fin > k + 2 and all(b[2] <= a[2] + 1e-6 for a, b in zip(points[k:fin], points[k + 1:fin + 1]))
    assert points[fin][2] < 1 and math.dist(points[fin - 1][:2], points[fin][:2]) > 1
    # l'aperçu montre le même trajet : il part du haut de la tour
    assert max(p[2] for p in r["deplacements"][0]) == pytest.approx(TOUR_HAUTEUR_MAX + garde, abs=0.1)
    # maquette WASP : pas de tour (M0 arrête tout), un arrêt à la pause comme avant
    gcode = json.loads(app.exporter("gcode", json.dumps({"largeur_essai": 1.5})))["texte"]
    assert "M0 Pause 1 : cliquer" in gcode
    # exports : la tour dans son propre calque, éteint quand on réimporte le fichier
    doc = ezdxf.read(io.StringIO(json.loads(app.exporter("dxf"))["texte"]))
    spirales = doc.modelspace().query('POLYLINE[layer=="TOURS DES PAUSES"]')
    assert len(spirales) == 1
    assert max(v.dxf.location.z for v in spirales[0].vertices) == pytest.approx(TOUR_HAUTEUR_MAX)
    svg = ET.fromstring(json.loads(app.exporter("svg"))["texte"])
    assert svg.find("{http://www.w3.org/2000/svg}g[@id='tours']") is not None
    from trame.dessin import lire_dessin
    for format_fichier in ("dxf", "svg"):
        d = lire_dessin(json.loads(app.exporter(format_fichier))["texte"], "export." + format_fichier)
        calque = next(c for c in d["calques"] if c["nom"].lower().startswith("tours des pauses"))
        assert not calque["imprime"], format_fichier
