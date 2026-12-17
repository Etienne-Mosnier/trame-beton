"""Trajet de la buse pendant une pause : sortir du dessin sans passer au-dessus du béton.

L'extrusion est continue : le programme ne peut pas arrêter la pompe, le béton coule pendant
toute la pause (sauf si quelqu'un coupe la pompe à la main). Donc :
1. au bout du calque, la buse continue un peu dans le prolongement de la ligne, à hauteur de
   cordon, jusqu'à être sortie du béton ; elle monte seulement là (pas de tas sur la pièce) ;
2. buse levée, elle va jusqu'à un point d'attente à côté du dessin en passant entre les lignes
   déjà imprimées (vu de dessus, comme dans un labyrinthe) et, si possible, en évitant aussi les
   lignes à imprimer ensuite : le béton qui tombe ne doit pas se retrouver sous elles ;
3. elle attend « Continuer ». Le béton qui coule fait un tas, loin de la pièce ; pendant une
   pause, la buse en fait une tour spiralée (un cercle qui monte d'une couche à chaque tour),
   jusqu'à ce que l'on appuie sur « Continuer » : le point d'attente est le centre de la tour,
   avec la place pour elle, à l'écart du béton imprimé, des lignes à venir et des autres tours ;
4. elle revient de la même façon en redescendant en pente (descente_en_pente) : du point
   d'attente (du haut de la tour, au-delà d'elle) jusqu'à l'entrée du calque suivant, où elle
   arrive à hauteur de cordon. Pas de descente à la verticale à côté du dessin : le béton qui coule
   y ferait un tas, au début du calque.

« Au-dessus du béton » : à moins de 'rayon' mm (vu de dessus) de l'axe d'un cordon.
Le chemin le plus simple est essayé d'abord (ligne droite) ; sinon on cherche un passage sur
une grille de 'pas' mm.
"""

import heapq
import math

import numpy as np
import shapely
from shapely.geometry import LineString, MultiLineString, Point, box
from shapely.ops import nearest_points, unary_union

MARGE_PAUSE = 5.0      # mm : pendant une pause, le béton qui tombe de la buse reste à 5 mm des cordons
MARGE_CADRE = 50.0     # mm : le point d'attente reste à cette distance du bord de la palette et de la portée
ECART_ATTENTE = 60.0   # mm : le point d'attente est à cette distance du dessin, en plus du rayon
                       # (le béton qui coule pendant la pause y fait un tas)
PLACE_MIN = 20.0       # mm : le point d'attente est dans une place d'au moins 2 cm de large, pas dans
                       # un recoin de quelques millimètres (tout juste à la limite de ces distances)
TOUR_RAYON = 50.0      # mm : rayon de la tour d'une pause (axe du cordon)
ECART_TOUR = 15.0      # mm : entre le cordon d'une tour et tout autre béton, 5 + 15 = 20 mm au moins
                       # (une tour de béton frais peut s'affaisser et s'élargir)
TOUR_HAUTEUR_MAX = 200.0   # mm : au-delà, la buse arrête la tour et attend au-dessus
TOUR_SEGMENTS = 24     # points par tour de la spirale (tous les 15°)


def tour_spiralee(centre, rayon, pas, tours, z0=0.0):
    """Points d'une tour spiralée : un cercle autour de 'centre', parcouru dans le sens direct à
    partir de son point le plus à droite, qui monte de 'pas' mm à chaque tour. 'tours' tours."""
    points = []
    for k in range(int(tours * TOUR_SEGMENTS) + 1):
        a = 2 * math.pi * k / TOUR_SEGMENTS
        points.append((centre[0] + rayon * math.cos(a), centre[1] + rayon * math.sin(a), z0 + pas * k / TOUR_SEGMENTS))
    return points


def tour_complete(centre, rayon, pas):
    """La tour la plus haute (TOUR_HAUTEUR_MAX), celle d'une pause qui dure : la buse la
    construit en spirale depuis la palette, en montant de 'pas' mm (hauteur de couche) par tour."""
    return tour_spiralee(centre, rayon, pas, TOUR_HAUTEUR_MAX / pas)


def obstacles(polylignes, rayon, cadre=None, tours=()):
    """Zone interdite à la buse : les cordons déjà imprimés, élargis de 'rayon' (vus de dessus),
    les tours des pauses (pleines : elles montent haut), et tout ce qui est hors du cadre (hors de
    la palette ou de la portée du robot). tours : [(centre, rayon de la tour), …]."""
    morceaux = [LineString([p[:2] for p in poly]) for poly in polylignes if len(poly) >= 2]
    zones = [MultiLineString(morceaux).buffer(rayon, quad_segs=4)] if morceaux else []
    zones += [Point(centre).buffer(r + rayon, quad_segs=8) for centre, r in tours]
    if cadre is not None:
        zones.append(box(*cadre.bounds).buffer(100).difference(cadre))
    if not zones:
        return None
    zone = unary_union(zones)
    shapely.prepare(zone)
    return zone


def libre(zone, a, b=None):
    """Le point a (ou le segment a -> b) ne passe pas au-dessus du béton."""
    if zone is None:
        return True
    return not zone.intersects(Point(a) if b is None else LineString([a, b]))


def degager(point, direction, zone, distance):
    """Premier point libre à 'distance' du point : d'abord droit devant (dans le prolongement de
    la ligne), puis en tournant de plus en plus, par petits pas (le prolongement est imprimé :
    moins il tourne, moins il se voit). None si tout est occupé."""
    angle = math.atan2(direction[1], direction[0])
    for ecart in (0, 10, -10, 20, -20, 30, -30, 45, -45, 60, -60, 90, -90, 120, -120, 150, -150, 180):
        a = angle + math.radians(ecart)
        q = (point[0] + distance * math.cos(a), point[1] + distance * math.sin(a))
        if libre(zone, q):
            return q
    return None


def chemin_libre(a, b, zone, cadre, pas):
    """Chemin de a à b (vus de dessus) qui ne passe jamais au-dessus du béton.

    cadre : (xmin, ymin, xmax, ymax), là où la buse peut aller.
    Renvoie la liste des points, ou None s'il n'y a aucun passage.
    """
    if libre(zone, a, b):
        return [a, b]
    xmin, ymin, xmax, ymax = cadre
    nx, ny = int((xmax - xmin) / pas) + 1, int((ymax - ymin) / pas) + 1
    X, Y = np.meshgrid(xmin + pas * np.arange(nx), ymin + pas * np.arange(ny), indexing="ij")
    bloque = shapely.contains_xy(zone, X.ravel(), Y.ravel()).reshape(nx, ny)

    def case_libre(p):
        """La case libre la plus proche du point p (on cherche autour, jusqu'à 3 cases)."""
        i0, j0 = round((p[0] - xmin) / pas), round((p[1] - ymin) / pas)
        meilleure = None
        for i in range(i0 - 3, i0 + 4):
            for j in range(j0 - 3, j0 + 4):
                if 0 <= i < nx and 0 <= j < ny and not bloque[i, j]:
                    d = math.hypot(i - i0, j - j0)
                    if meilleure is None or d < meilleure[0]:
                        meilleure = (d, (i, j))
        return meilleure[1] if meilleure else None

    depart, arrivee = case_libre(a), case_libre(b)
    if depart is None or arrivee is None:
        return None
    # recherche du plus court chemin sur la grille (8 voisins)
    voisins = [(1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
               (1, 1, math.sqrt(2)), (1, -1, math.sqrt(2)), (-1, 1, math.sqrt(2)), (-1, -1, math.sqrt(2))]
    estimation = lambda c: math.hypot(c[0] - arrivee[0], c[1] - arrivee[1])
    a_voir = [(estimation(depart), 0.0, depart)]
    cout = {depart: 0.0}
    venant_de = {}
    while a_voir:
        _, g, c = heapq.heappop(a_voir)
        if c == arrivee:
            break
        if g > cout.get(c, math.inf):
            continue
        for di, dj, l in voisins:
            v = (c[0] + di, c[1] + dj)
            if not (0 <= v[0] < nx and 0 <= v[1] < ny) or bloque[v]:
                continue
            if di and dj and (bloque[c[0] + di, c[1]] or bloque[c[0], c[1] + dj]):
                continue        # pas en diagonale entre deux cases occupées
            nouveau = g + l
            if nouveau < cout.get(v, math.inf):
                cout[v] = nouveau
                venant_de[v] = c
                heapq.heappush(a_voir, (nouveau + estimation(v), nouveau, v))
    if arrivee not in cout:
        return None
    cases = [arrivee]
    while cases[-1] != depart:
        cases.append(venant_de[cases[-1]])
    points = [a] + [(xmin + pas * i, ymin + pas * j) for i, j in reversed(cases)] + [b]
    return raccourcir(points, zone)


def raccourcir(points, zone, fenetre=80):
    """Retire les détours de la grille : depuis chaque point, on va directement au point le plus
    loin que l'on voit sans passer au-dessus du béton."""
    sortie, i = [points[0]], 0
    while i < len(points) - 1:
        j = min(len(points) - 1, i + fenetre)
        while j > i + 1 and not libre(zone, points[i], points[j]):
            j -= 1
        sortie.append(points[j])
        i = j
    return sortie


def point_d_attente(depuis, enveloppe, cadre, zone, rayon, tours=(), tour=0.0):
    """Point d'attente juste à côté du dessin : hors du dessin (élargi) et à l'écart des tours
    déjà construites, au plus près de 'depuis', et à MARGE_CADRE du bord du cadre (palette et
    portée du robot) : au bord de la portée, le bras tournerait brusquement en remontant (à la
    fin, la buse remonte encore au-dessus de ce point). tour : rayon de la tour à construire
    autour de lui (0 : pas de tour) : elle doit tenir dans le cadre, à ECART_TOUR du béton.
    S'il n'y a pas la place, on se rapproche du bord (5 mm) ; à défaut, n'importe quel point libre
    du cadre. Toujours dans une place d'au moins PLACE_MIN de large. None s'il n'y en a aucun."""
    deja = unary_union([enveloppe] + [Point(c).buffer(r, quad_segs=8) for c, r in tours])
    ecart = max(rayon + ECART_ATTENTE, tour + rayon + ECART_TOUR) if tour else rayon + ECART_ATTENTE
    hors_dessin = deja.buffer(ecart, quad_segs=8)
    empreinte = tour + rayon / 2 if tour else 0.0      # la tour et son cordon
    regions = [cadre.buffer(-max(MARGE_CADRE, empreinte + 20)).difference(hors_dessin),
               cadre.buffer(-max(5, empreinte + 5)).difference(hors_dessin)]
    regions.append(cadre.buffer(-5).difference(zone) if zone is not None else cadre.buffer(-5))
    for region in regions:
        region = region.buffer(-PLACE_MIN / 2).buffer(PLACE_MIN / 2)     # sans les recoins
        if not region.is_empty:
            q = nearest_points(region, Point(depuis))[0]
            return (q.x, q.y)
    return None


def direction(a, b):
    n = math.dist(a[:2], b[:2])
    return ((b[0] - a[0]) / n, (b[1] - a[1]) / n) if n > 0 else (1.0, 0.0)


def autour_du_beton(enveloppe, polylignes):
    """Le dessin vu de dessus (son enveloppe) et tout ce qui en dépasse : prolongements de sortie
    et d'entrée, ligne de réglage du débit et ses prolongements. Le point d'attente (et sa tour)
    reste loin de tout cela."""
    morceaux = [LineString([p[:2] for p in poly]) for poly in polylignes if len(poly) >= 2]
    if not morceaux:
        return enveloppe
    return unary_union([enveloppe, MultiLineString(morceaux).buffer(1.0, quad_segs=4)])


def debut_de_descente(points, i_attente, zone, degagement=0.0):
    """Où la buse peut commencer à redescendre vers le calque suivant, sur le trajet 'points' (vu
    de dessus : …, point d'attente, …, entrée du calque, début du calque) : après le point
    d'attente, à 'degagement' mm de lui au moins le long du trajet (au-delà de la tour), et après
    le dernier passage au-dessus du béton déjà imprimé (zone). Un point est ajouté au trajet là
    où la descente commence, s'il le faut. Renvoie (points, indice du début de la descente) ;
    l'indice de l'entrée (avant-dernier point) : pas de place pour une pente."""
    points = list(points)
    i, entree = i_attente, len(points) - 2
    reste = degagement
    while reste > 0 and i < entree:
        longueur = math.dist(points[i], points[i + 1])
        if longueur > reste:
            t = reste / longueur
            a, b = points[i], points[i + 1]
            points.insert(i + 1, (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
            entree += 1
        reste -= longueur
        i += 1
    for k in range(i + 1, entree + 1):
        if not libre(zone, points[k - 1], points[k]):
            i = k
    return points, i


def descente_en_pente(points, haut, bas):
    """Points (x, y, z) d'une descente en pente régulière le long des points (x, y) : de la
    hauteur 'haut' au premier point à la hauteur 'bas' au dernier (l'entrée du calque suivant).
    La buse ne s'arrête pas pour descendre : le béton qui coule tombe le long du trajet, pas en
    tas au même endroit."""
    longueurs = [0.0]
    for a, b in zip(points, points[1:]):
        longueurs.append(longueurs[-1] + math.dist(a[:2], b[:2]))
    total = longueurs[-1]
    if total <= 0:
        return [(points[-1][0], points[-1][1], bas)]
    return [(p[0], p[1], haut + (bas - haut) * l / total) for p, l in zip(points, longueurs)]


def apres_la_tour(points, haut):
    """La descente qui suit une tour : les points (x, y, z) du trajet, du point d'attente (à la
    hauteur du trajet levé) à l'entrée du calque suivant, relevés pour partir de 'haut' (au-dessus
    de la tour) : la même descente en pente, plus haute au départ. Comme le programme du robot
    (haut_tour), qui ne connaît la hauteur de la tour qu'à la fin de la pause."""
    levee, bas = points[0][2], points[-1][2]
    if levee - bas < 0.01:
        return list(points)
    return [(x, y, bas + (haut - bas) * (z - bas) / (levee - bas)) for x, y, z in points]


def trajet_de_pause(fin, avant_fin, debut, apres_debut, imprime, futur, enveloppe, cadre, rayon, pas=5.0,
                    tours=(), tour=0.0):
    """Trajet d'une pause, vu de dessus : [fin, sortie, …, attente, …, entrée, début].

    fin, avant_fin     : dernier et avant-dernier points imprimés (None : départ du dessin)
    debut, apres_debut : premier et deuxième points du calque suivant (None : fin du dessin)
    imprime, futur     : polylignes déjà imprimées, et celles à imprimer ensuite
    enveloppe          : forme du dessin entier (vu de dessus), pour placer le point d'attente
    cadre              : là où la buse peut aller (polygone : palette dans la portée du robot)
    tours              : tours déjà construites [(centre, rayon), …], que le trajet contourne
    tour               : rayon de la tour à construire pendant cette attente (0 : pas de tour)
    Renvoie {"points", "sortie", "entree", "attente", "libre", "evite_suite", "tour", "descente"} :
    entre 'fin' et 'sortie', et entre 'entree' et 'debut', la buse est à hauteur de cordon ; entre
    les deux, elle est levée. Au départ du dessin, le trajet commence au point d'attente ; à la fin,
    il s'y arrête. 'libre' est faux s'il a fallu passer au-dessus du béton déjà imprimé ;
    'evite_suite' est faux s'il a fallu passer au-dessus de lignes à imprimer ensuite (le béton qui
    coule y tombe). 'tour' est vrai si la tour tient autour du point d'attente (sinon : pas de
    tour, un tas). 'descente' : indice du point de 'points' d'où la buse redescend en pente
    jusqu'à l'entrée (debut_de_descente) ; None à la fin du dessin.
    """
    essai = None
    # le point d'attente reste loin de tout le béton, même de ce qui dépasse du dessin
    beton = autour_du_beton(enveloppe, list(imprime) + list(futur))
    for lignes in (list(imprime) + list(futur), list(imprime)):
        evite_suite = len(lignes) == len(imprime) + len(futur)
        zone = obstacles(lignes, rayon, cadre, tours)
        marge = rayon + 2.0
        ok = True
        points = []
        # on quitte le bout du cordon dans son prolongement, et l'on arrive au début du suivant
        # dans le sens où il part
        sortie = entree = None
        if fin is not None:
            sortie = degager(fin, direction(avant_fin, fin), zone, marge)
            ok = ok and sortie is not None
            sortie = sortie or tuple(fin[:2])
        if debut is not None:
            entree = degager(debut, direction(apres_debut, debut), zone, marge)
            ok = ok and entree is not None
            entree = entree or tuple(debut[:2])
        # les petits prolongements imprimés pour sortir et entrer : l'attente reste aussi à l'écart d'eux
        prolongements = [[tuple(fin[:2]), sortie]] if fin is not None else []
        prolongements += [[entree, tuple(debut[:2])]] if debut is not None else []
        autour = unary_union([beton] + [LineString(s).buffer(1.0) for s in prolongements])
        attente = point_d_attente(sortie or entree, autour, cadre, zone, rayon, tours, tour)
        ok = ok and attente is not None
        attente = attente or sortie or entree
        if fin is not None:
            aller = chemin_libre(sortie, attente, zone, cadre.bounds, pas)
            ok = ok and aller is not None
            points += [tuple(fin[:2])] + (aller or [sortie, attente])
        else:
            points.append(attente)
        i_attente = len(points) - 1
        if debut is not None:
            retour = chemin_libre(attente, entree, zone, cadre.bounds, pas)
            ok = ok and retour is not None
            points += (retour or [attente, entree])[1:] + [tuple(debut[:2])]
        essai = {"points": points, "sortie": sortie, "entree": entree, "attente": attente, "libre": ok,
                 "evite_suite": ok and evite_suite, "tour": False, "descente": None}
        if ok:
            break
    if tour and essai["attente"] is not None:
        # la tour (son cordon) tient dans le cadre, loin du béton imprimé, des lignes à venir et des tours
        tout = obstacles(list(imprime) + list(futur) + prolongements, rayon, cadre, tours)
        centre = Point(essai["attente"])
        essai["tour"] = cadre.contains(centre.buffer(tour + rayon / 2)) and \
            not tout.intersects(centre.buffer(tour + ECART_TOUR))
    if debut is not None:
        # la descente en pente vers le calque suivant : au-delà de la tour (la buse en part du
        # haut), et jamais au-dessus du béton déjà imprimé (s'il a fallu y passer : après)
        construites = list(tours) + ([(essai["attente"], tour)] if essai["tour"] else [])
        sortie_imprimee = [[tuple(fin[:2]), essai["sortie"]]] if fin is not None else []
        dessous = obstacles(list(imprime) + sortie_imprimee, rayon, None, construites)
        degagement = tour + rayon + ECART_TOUR if essai["tour"] else 0.0
        essai["points"], essai["descente"] = debut_de_descente(essai["points"], i_attente, dessous, degagement)
    return essai
