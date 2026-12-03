"""Ligne de réglage du débit : 1 m de cordon en zigzag, imprimé juste après le départ, à côté du
dessin. Pendant qu'elle s'imprime, on règle le débit de la pompe (ou du boîtier de la maquette)
en regardant le cordon ; la buse s'arrête ensuite à côté (« Continuer ») avant d'aller au dessin.

Le zigzag suit le tour du dessin imprimé. Ses sommets sont, tour à tour, sur une ligne parallèle
au tour du dessin (à 5 cm de son cordon, 2 cm s'il n'y a pas la place) et vers l'extérieur, aussi
loin que la place le permet (95 mm au plus) ; il avance de 30 mm à chaque trait. Là où il n'y a
pas la place de zigzaguer, le cordon suit simplement le dessin. La seule contrainte : 1 m de
cordon. Il finit au plus près du début du dessin (la buse y va ensuite).
"""

import math

import shapely
from shapely.geometry import LineString, Point
from shapely.ops import linemerge, nearest_points, substring

LONGUEUR = 1000.0          # mm de cordon
BANDE_MAX = 95.0           # mm : les traits vont jusqu'à 95 mm vers l'extérieur (traits d'environ 10 cm)
BANDE_MIN = 10.0           # mm : en dessous, pas de zigzag à cet endroit (le cordon suit le dessin)
PAS_BANDE = 5.0            # mm : la largeur des traits est réduite de 5 en 5 mm pour tenir
AVANCE = 30.0              # mm : chaque trait avance de 30 mm le long du dessin
ECARTS = (50.0, 20.0)      # mm entre le cordon du zigzag et celui du dessin : 50, sinon 20


def normale(enveloppe, p):
    """Direction vers l'extérieur du dessin, au point p (à côté de lui)."""
    q = nearest_points(enveloppe, Point(p))[0]
    d = math.dist(p, (q.x, q.y))
    return ((p[0] - q.x) / d, (p[1] - q.y) / d) if d > 0 else (0.0, 0.0)


def place_dehors(zone, p, n):
    """Combien de mm on peut aller depuis p dans la direction n sans sortir de la zone
    (BANDE_MAX au plus)."""
    trait = LineString([p, (p[0] + n[0] * BANDE_MAX, p[1] + n[1] * BANDE_MAX)])
    dedans = trait.intersection(zone)
    for g in getattr(dedans, "geoms", [dedans]):
        if g.geom_type == "LineString" and not g.is_empty and g.distance(Point(p)) < 1e-6:
            return g.length
    return 0.0


def zigzag_le_long(guide, enveloppe, zone):
    """Zigzag le long du guide (ligne parallèle au tour du dessin) : un sommet sur le guide tous
    les 2 × AVANCE mm et, entre deux, un sommet vers l'extérieur, aussi loin que la place le
    permet (les deux traits restent dans la zone). Renvoie ses points."""
    sur_guide = [guide.interpolate(k * AVANCE).coords[0] for k in range(int(guide.length // AVANCE) + 1)]
    points = [sur_guide[0]]
    for k in range(1, len(sur_guide) - 1, 2):
        p = sur_guide[k]
        n = normale(enveloppe, p)
        bande = math.floor(min(BANDE_MAX, place_dehors(zone, p, n)) / PAS_BANDE) * PAS_BANDE
        dehors = p                      # pas la place : le cordon suit le guide
        while bande >= BANDE_MIN:
            essai = (p[0] + n[0] * bande, p[1] + n[1] * bande)
            if zone.contains(LineString([points[-1], essai, sur_guide[k + 1]])):
                dehors = essai
                break
            bande -= PAS_BANDE
        points += [dehors, sur_guide[k + 1]]
    return points


def guides(enveloppe, zone, ecart, largeur, cible):
    """Lignes parallèles au tour du dessin, à 'ecart' mm de son cordon et dans la zone, chacune
    dans les deux sens. Un tour complet commence à l'opposé de la cible."""
    tour = enveloppe.buffer(ecart + largeur).exterior
    dedans = tour.intersection(zone)
    morceaux = [g for g in getattr(dedans, "geoms", [dedans]) if g.geom_type == "LineString" and not g.is_empty]
    if not morceaux:
        return []
    fusion = linemerge(morceaux)
    sortie = []
    for guide in getattr(fusion, "geoms", [fusion]):
        if guide.is_closed:
            longueur = guide.length
            debut = (guide.project(Point(cible)) + longueur / 2) % longueur
            guide = LineString(list(substring(guide, debut, longueur).coords)
                               + list(substring(guide, 0, debut).coords)[1:])
        sortie += [guide, LineString(guide.coords[::-1])]
    return sortie


def fenetre(points, longueur, cible):
    """Le morceau du zigzag de 'longueur' mm qui part d'un sommet et finit au plus près de la
    cible : (distance de sa fin à la cible, ses points), ou None si le zigzag est trop court."""
    cumul = [0.0]
    for a, b in zip(points, points[1:]):
        cumul.append(cumul[-1] + math.dist(a, b))
    if cumul[-1] < longueur - 1e-6:
        return None
    ligne = LineString(points)
    meilleur = None
    for debut in cumul:
        if debut + longueur > cumul[-1] + 1e-6:
            break
        d = ligne.interpolate(debut + longueur).distance(Point(cible))
        if meilleur is None or d < meilleur[0]:
            meilleur = (d, debut)
    d, debut = meilleur
    return d, list(substring(ligne, debut, min(debut + longueur, ligne.length)).coords)


def placer_zigzag(cible, enveloppe, cadre, largeur, marge, longueur=LONGUEUR):
    """Le zigzag le long du tour du dessin, au plus près de 'cible' (le début du dessin).

    enveloppe : forme du dessin vue de dessus (axes des cordons) ; cadre : là où la buse peut aller
    largeur   : largeur du cordon ; marge : distance du cordon au bord du cadre (mm)
    Renvoie ses points [(x, y), …] ('longueur' mm en tout), ou None s'il n'y a de place nulle part.
    """
    # là où l'axe du zigzag peut aller : son cordon reste à 'marge' du bord du cadre
    zone = cadre.buffer(-(marge + largeur / 2))
    if zone.is_empty:
        return None
    shapely.prepare(zone)
    for ecart in ECARTS:
        meilleur = None
        for guide in guides(enveloppe, zone, ecart, largeur, cible):
            essai = fenetre(zigzag_le_long(guide, enveloppe, zone), longueur, cible)
            if essai and (meilleur is None or essai[0] < meilleur[0]):
                meilleur = essai
        if meilleur:
            return meilleur[1]
    return None
