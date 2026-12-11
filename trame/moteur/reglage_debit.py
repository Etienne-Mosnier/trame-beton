"""Ligne de réglage du débit : 1 m de cordon en zigzag, imprimé juste après le départ, à côté du
dessin. Pendant qu'elle s'imprime, on règle le débit de la pompe (ou du boîtier de la maquette)
en regardant le cordon ; la buse s'arrête ensuite à côté (« Continuer ») avant d'aller au dessin.

Le zigzag suit le tour du dessin imprimé. Ses sommets sont, tour à tour, sur une ligne parallèle
au tour du dessin (à 5 cm de son cordon, 2 cm s'il n'y a pas la place) et vers l'extérieur, aussi
loin que la place le permet (95 mm au plus) ; il avance de 30 mm à chaque trait. Là où il n'y a
pas la place de zigzaguer, le cordon suit simplement le dessin. La seule contrainte : 1 m de
cordon. Il finit au plus près du début du dessin (la buse y va ensuite).
Ses pointes sont arrondies (rayon de 6 mm) : la buse y tourne sans ralentir, et le cordon garde
la même épaisseur partout, ce qui compte pour régler le débit.
"""

import math

import shapely
from shapely.geometry import LineString, Point
from shapely.ops import linemerge, nearest_points, substring

from trame.moteur.deplacements import MARGE_PAUSE, point_d_attente

LONGUEUR = 1000.0          # mm de cordon
BANDE_MAX = 95.0           # mm : les traits vont jusqu'à 95 mm vers l'extérieur (traits d'environ 10 cm)
BANDE_MIN = 10.0           # mm : en dessous, pas de zigzag à cet endroit (le cordon suit le dessin)
PAS_BANDE = 5.0            # mm : la largeur des traits est réduite de 5 en 5 mm pour tenir
AVANCE = 30.0              # mm : chaque trait avance de 30 mm le long du dessin
ECARTS = (50.0, 20.0)      # mm entre le cordon du zigzag et celui du dessin : 50, sinon 20
RAYON_POINTES = 6.0        # mm : à 72 mm/s, tourner sur 6 mm de rayon demande 0,9 m/s² (le robot : 1,2)
PAS_ARC = 15.0             # degrés entre deux points d'une pointe arrondie
PART_ARRONDI = 0.45        # un arrondi ne prend jamais plus de 45 % d'un trait voisin
FIN_EQUIVALENTE = 60.0     # mm : deux zigzags qui finissent à moins de 60 mm près aussi près du début du
                           # dessin se valent ; on garde celui dont les deux attentes (le départ, juste
                           # avant lui, et l'arrêt de réglage, juste après) sont le plus près de lui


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


def arrondir_pointes(points, rayon=RAYON_POINTES):
    """Chaque pointe remplacée par un arc de cercle de 'rayon' mm, tangent aux deux traits (plus
    petit si les traits sont courts : l'arc n'en prend jamais plus de PART_ARRONDI). Renvoie les
    nouveaux points."""
    sortie = [points[0]]
    for a, p, b in zip(points, points[1:], points[2:]):
        lu, lw = math.dist(a, p), math.dist(p, b)
        if lu < 1e-9 or lw < 1e-9:
            continue
        u = ((p[0] - a[0]) / lu, (p[1] - a[1]) / lu)
        w = ((b[0] - p[0]) / lw, (b[1] - p[1]) / lw)
        # angle dont tourne le trajet (positif : vers la gauche)
        virage = math.atan2(u[0] * w[1] - u[1] * w[0], u[0] * w[0] + u[1] * w[1])
        if abs(virage) < math.radians(1):
            sortie.append(p)
            continue
        recul = min(rayon * math.tan(abs(virage) / 2), PART_ARRONDI * min(lu, lw))
        r = recul / math.tan(abs(virage) / 2)
        debut = (p[0] - u[0] * recul, p[1] - u[1] * recul)
        sens = 1 if virage > 0 else -1
        centre = (debut[0] - sens * u[1] * r, debut[1] + sens * u[0] * r)
        depart = math.atan2(debut[1] - centre[1], debut[0] - centre[0])
        n = max(1, math.ceil(abs(math.degrees(virage)) / PAS_ARC))
        for k in range(n + 1):
            angle = depart + virage * k / n
            sortie.append((centre[0] + r * math.cos(angle), centre[1] + r * math.sin(angle)))
    sortie.append(points[-1])
    return sortie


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
        essais = []
        for guide in guides(enveloppe, zone, ecart, largeur, cible):
            essai = fenetre(arrondir_pointes(zigzag_le_long(guide, enveloppe, zone)), longueur, cible)
            if essai:
                essais.append(essai)
        if essais:
            plus_pres = min(d for d, _ in essais)
            bons = [points for d, points in essais if d <= plus_pres + FIN_EQUIVALENTE]
            return min(bons, key=lambda points: attentes_autour(points, enveloppe, cadre, largeur))
    return None


def attentes_autour(points, enveloppe, cadre, largeur):
    """Distance du début du zigzag au point où la buse attend au départ, plus celle de sa fin au
    point où elle attend après lui (arrêt de réglage), placés comme le fait le moteur (à côté du
    dessin et du zigzag) : plus elle est courte, plus ces attentes sont près du zigzag."""
    autour = enveloppe.union(LineString(points).buffer(1.0))
    total = 0.0
    for bout in (points[0], points[-1]):
        attente = point_d_attente(bout, autour, cadre, None, largeur + MARGE_PAUSE)
        if attente is None:
            return math.inf
        total += math.dist(attente, bout)
    return total
