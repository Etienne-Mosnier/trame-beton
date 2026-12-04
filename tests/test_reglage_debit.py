"""Ligne de réglage du débit : 1 m de cordon en zigzag, imprimé juste après le départ, qui suit le
tour du dessin et finit au plus près de son début ; la buse s'arrête ensuite. Ses pointes sont
arrondies (RAYON_POINTES) pour que la buse y garde sa vitesse."""

import io
import json
import math
import pathlib
import xml.etree.ElementTree as ET

import ezdxf
import pytest
from shapely.geometry import LineString, Point, box

from trame import app
from trame.moteur.enchainement import calculer_trace, enveloppe_du_dessin
from trame.moteur.reglage_debit import AVANCE, BANDE_MAX, ECARTS, RAYON_POINTES, arrondir_pointes, placer_zigzag

DESSINS = pathlib.Path(__file__).resolve().parent.parent / "dessins"
PALETTE = box(0, 0, 1200, 800)
CARRE = [[(450, 250), (750, 250), (750, 550), (450, 550), (450, 260)]]


# une pointe complète (traits de BANDE_MAX, AVANCE de chaque côté) arrondie : le cordon passe à
# cette distance du sommet, vers l'intérieur de la pointe
ECART_POINTE = RAYON_POINTES / math.sin(math.atan(AVANCE / BANDE_MAX)) - RAYON_POINTES


def distances_au_dessin(points, enveloppe):
    return [enveloppe.distance(Point(p)) for p in points]


def au_plus_pres(points, enveloppe, garder=lambda p: True):
    """Les points du zigzag les plus proches du dessin, pointe par pointe (minimums locaux)."""
    d = distances_au_dessin(points, enveloppe)
    return [(points[k], d[k]) for k in range(1, len(d) - 1)
            if d[k] <= d[k - 1] and d[k] <= d[k + 1] and garder(points[k])]


def rayon_de_courbure(a, b, c):
    """Rayon du cercle qui passe par trois points (infini s'ils sont alignés)."""
    aire = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])) / 2
    return math.inf if aire < 1e-9 else math.dist(a, b) * math.dist(b, c) * math.dist(c, a) / (4 * aire)


def test_un_metre_le_long_du_dessin():
    enveloppe = enveloppe_du_dessin([CARRE])
    debut = (450, 250)
    points = placer_zigzag(debut, enveloppe, PALETTE, 10, 20)
    ligne = LineString(points)
    assert ligne.length == pytest.approx(1000)                  # la seule contrainte : 1 m de cordon
    assert PALETTE.buffer(-20).contains(ligne.buffer(5))       # sur la palette, à 20 mm du bord
    # une pointe sur deux longe le dessin, à 50 mm de son cordon ; les autres vont vers l'extérieur ;
    # les pointes sont arrondies : le cordon y passe à ECART_POINTE du sommet
    d = distances_au_dessin(points, enveloppe)
    pres = ECARTS[0] + 10
    assert all(pres - 1 <= x <= pres + BANDE_MAX - ECART_POINTE + 1 for x in d)
    cotes = au_plus_pres(points, enveloppe, lambda p: 450 <= p[0] <= 750 or 250 <= p[1] <= 550)
    assert sum(1 for _, x in cotes if x == pytest.approx(pres + ECART_POINTE, abs=1)) >= 4
    assert sum(1 for x in d if x > pres + BANDE_MAX - ECART_POINTE - 1) >= 4   # il zigzague (traits de 10 cm environ)
    # nulle part la buse ne tourne plus serré que RAYON_POINTES (elle garde sa vitesse)
    assert min(rayon_de_courbure(a, b, c) for a, b, c in zip(points, points[1:], points[2:])) >= RAYON_POINTES - 0.01
    # traits d'environ 10 cm (un peu plus dans les coins du dessin, où ils s'ouvrent en éventail)
    assert max(math.dist(a, b) for a, b in zip(points, points[1:])) <= 110
    # il finit au plus près du début du dessin (la buse y va ensuite), et commence plus loin
    assert math.dist(points[-1], debut) < 100
    assert math.dist(points[0], debut) > math.dist(points[-1], debut)


def test_il_suit_la_forme_du_dessin():
    # autour d'un dessin rond, le zigzag tourne avec lui
    rond = [[(600 + 150 * math.cos(k * math.pi / 50), 400 + 150 * math.sin(k * math.pi / 50)) for k in range(101)]]
    enveloppe = enveloppe_du_dessin([rond])
    points = placer_zigzag((750, 400), enveloppe, PALETTE, 10, 20)
    assert LineString(points).length == pytest.approx(1000)
    pres = [p for p, _ in au_plus_pres(points, enveloppe)]
    assert len(pres) >= 4
    rayons = [math.dist(p, (600, 400)) for p in pres]
    assert max(rayons) - min(rayons) < 2                        # le long d'un cercle autour du dessin
    angles = [math.degrees(math.atan2(p[1] - 400, p[0] - 600)) for p in pres]
    assert max(angles) - min(angles) > 60                       # et pas en ligne droite


def test_moins_de_place_traits_plus_courts():
    # 150 mm entre le dessin et le bord de la palette : les traits se raccourcissent pour tenir
    grand = [[(150, 150), (1050, 150), (1050, 650), (150, 650), (150, 160)]]
    enveloppe = enveloppe_du_dessin([grand])
    points = placer_zigzag((150, 150), enveloppe, PALETTE, 10, 20)
    ligne = LineString(points)
    assert ligne.length == pytest.approx(1000)
    assert PALETTE.buffer(-20).contains(ligne.buffer(5))
    pres = ECARTS[0] + 10
    # il longe le dessin à 50 mm de son cordon (pointes arrondies : un peu plus loin, et d'autant
    # moins que les traits sont courts)
    assert min(distances_au_dessin(points, enveloppe)) >= pres - 1
    interieur = au_plus_pres(points, enveloppe, lambda p: 150 <= p[0] <= 1050 or 150 <= p[1] <= 650)
    assert len(interieur) >= 4 and all(pres <= x < pres + ECART_POINTE for _, x in interieur)
    # le long des côtés (hors des coins, où la diagonale laisse plus de place), les traits
    # s'arrêtent à 25 mm du bord de la palette (marge + demi-cordon) au lieu d'aller à 95 mm
    cotes = [p for p in points if 150 <= p[0] <= 1050 or 150 <= p[1] <= 650]
    d = distances_au_dessin(cotes, enveloppe)
    assert max(d) <= 150 - 1 - 25 + 0.5 and max(d) > pres + 30


def test_pointes_arrondies():
    # un zigzag de traits de 100 mm : chaque pointe devient un arc de RAYON_POINTES, tangent aux traits
    zigzag = [(0, 0), (30, 95), (60, 0), (90, 95), (120, 0)]
    points = arrondir_pointes(zigzag)
    assert points[0] == (0, 0) and points[-1] == (120, 0)       # les deux bouts ne bougent pas
    rayons = [rayon_de_courbure(a, b, c) for a, b, c in zip(points, points[1:], points[2:])]
    assert min(rayons) == pytest.approx(RAYON_POINTES)
    # chaque pointe est coupée de ECART_POINTE, vers l'intérieur
    assert max(p[1] for p in points) == pytest.approx(95 - ECART_POINTE, abs=0.01)
    assert min(p[1] for p in points[1:-1]) == pytest.approx(ECART_POINTE, abs=0.01)
    # pas plus de 15° d'un point au suivant dans les arcs
    for a, b, c in zip(points, points[1:], points[2:]):
        u, w = (b[0] - a[0], b[1] - a[1]), (c[0] - b[0], c[1] - b[1])
        cos = (u[0] * w[0] + u[1] * w[1]) / (math.hypot(*u) * math.hypot(*w))
        assert math.degrees(math.acos(max(-1.0, min(1.0, cos)))) <= 15 + 1e-6
    # traits courts : l'arc ne prend jamais plus de 45 % d'un trait
    court = arrondir_pointes([(0, 0), (3, 10), (6, 0)])
    assert all(math.dist(p, (3, 10)) <= 0.45 * math.dist((0, 0), (3, 10)) + 1e-9 for p in court[1:-1])
    assert LineString(court).length < LineString([(0, 0), (3, 10), (6, 0)]).length


def test_pas_de_place():
    plein = [[(30, 30), (1170, 30), (1170, 770), (30, 770), (30, 40)]]
    assert placer_zigzag((30, 30), enveloppe_du_dessin([plein]), PALETTE, 10, 20) is None
    r = calculer_trace([plein], largeur_cordon=10, amp=5, cadre=(0, 0, 1200, 800), reglage_debit=1000)
    assert r["reglage_debit"] is None and "pas de place" in r["info"]


def test_imprimee_juste_apres_le_depart():
    A = [[(400, 300), (800, 300)]]
    B = [[(600, 200), (600, 500)]]
    sans = calculer_trace([A, B], largeur_cordon=10, amp=5, cadre=(0, 0, 1200, 800))
    r = calculer_trace([A, B], largeur_cordon=10, amp=5, cadre=(0, 0, 1200, 800), reglage_debit=1000)
    reglage = r["reglage_debit"]
    ligne = reglage["ligne"]
    assert reglage["longueur"] == pytest.approx(1000)
    # 1 m de zigzag, et les petits prolongements pour y entrer et en sortir
    assert 1000 <= LineString([p[:2] for p in ligne]).length < 1000 + 2 * (10 + 5 + 2) + 1
    assert max(p[2] for p in ligne) == 0                          # à plat : rien dessous
    # dans le parcours : départ (attente), zigzag, arrêt, puis le dessin
    path = r["path"]
    assert path[0] == r["depart"]["point"]
    i_ligne = path.index(ligne[0])
    i_dessin = path.index(r["lignes"][0][0][0])
    assert r["depart"]["indice"] < i_ligne < reglage["indice"] < i_dessin
    assert path[reglage["indice"]] == reglage["point"] and reglage["point"][2] == 50
    assert reglage["libre"] and reglage["evite_suite"] and r["depart"]["libre"] and r["fin"]["libre"]
    # le béton qui coule au départ et pendant l'arrêt tombe à l'écart du zigzag
    zz = LineString([p[:2] for p in ligne])
    for attente in (r["depart"]["point"], reglage["point"]):
        assert Point(attente[:2]).distance(zz) > 10 + 5
    # le dessin lui-même ne change pas
    assert r["waves"] == sans["waves"] and r["pauses"] == sans["pauses"] == []
    assert sans["reglage_debit"] is None


def test_dans_l_apercu_le_programme_et_les_exports():
    texte = (DESSINS / "vagues.svg").read_text()
    r = json.loads(app.calculer("{}", texte, "vagues.svg"))
    assert r["reglage_debit"]["longueur"] == 1000 and r["reglage_debit"]["libre"]
    controle = next(c for c in r["controles"] if c["titre"].startswith("Ligne de réglage du débit"))
    assert controle["titre"] == "Ligne de réglage du débit (1 m en zigzag)" and controle["statut"] == "ok"
    # robot : un arrêt « Continuer » après la ligne de réglage, au bon endroit
    messages = app.messages_de_pause(app._dernier)
    assert [m for _, m in messages][1].startswith("Ligne de reglage du debit finie : le cordon doit faire 10 mm")
    assert messages[1][0] == app._dernier["resultat"]["reglage_debit"]["indice"]
    assert "ligne de reglage du debit (1 m en zigzag)" in messages[0][1]
    script = json.loads(app.exporter("script"))["texte"]
    assert 'title="trame-beton : pause 2"' in script and "Ligne de reglage du debit finie" in script
    # maquette : un clic sur l'écran du WASP au même endroit
    gcode = json.loads(app.exporter("gcode", json.dumps({"largeur_essai": 1.5})))["texte"]
    arrets = [l for l in gcode.splitlines() if l.startswith("M0 ")]
    assert arrets == ["M0 Lancer extrusion", "M0 Reglage : cliquer", "M0 Couper extrusion"]
    # animation du robot : le zigzag est déposé (série -2), le trajet levé non (série -1)
    bras = json.loads(app.robot())
    assert -2 in bras["series"] and -1 in bras["series"]
    # exports : la ligne de réglage dans son propre calque, éteint quand on réimporte le fichier
    doc = ezdxf.read(io.StringIO(json.loads(app.exporter("dxf"))["texte"]))
    assert len(doc.modelspace().query('POLYLINE[layer=="REGLAGE DU DEBIT"]')) == 1
    svg = ET.fromstring(json.loads(app.exporter("svg"))["texte"])
    assert svg.find("{http://www.w3.org/2000/svg}g[@id='reglage_debit']") is not None
    from trame.dessin import lire_dessin
    for format_fichier in ("dxf", "svg"):
        d = lire_dessin(json.loads(app.exporter(format_fichier))["texte"], "export." + format_fichier)
        calque = next(c for c in d["calques"] if c["nom"].lower().startswith("reglage du debit"))
        assert not calque["imprime"], format_fichier


def test_pas_de_place_signale_dans_le_bilan():
    texte = (DESSINS / "spirales.dxf").read_text()
    r = json.loads(app.calculer("{}", texte, "spirales.dxf"))
    assert r["reglage_debit"]["libre"]                          # en taille réelle, il a la place
    # à la plus grande taille qui tient, le dessin touche presque les bords : plus de place
    r = json.loads(app.calculer(json.dumps({"echelle": r["echelle_max"]}), texte, "spirales.dxf"))
    assert "reglage_debit" not in r
    controle = next(c for c in r["controles"] if c["titre"].startswith("Ligne de réglage du débit"))
    assert controle["statut"] == "alerte" and "réduire la taille du dessin" in controle["message"]
