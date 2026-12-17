"""Un dessin en calques -> le parcours de la buse, avec ses bosses et ses pauses.

Le dessin est imprimé tel qu'il est tracé. L'extrusion est continue : le béton coule tout le
temps, le programme ne peut pas arrêter la pompe. Le moteur :
1. enchaîne les calques dans l'ordre d'impression (enchainer). Entre deux calques :
   - « relié » : une liaison droite, imprimée, de la fin d'un calque au début du suivant ;
   - « pause » : la buse sort du dessin sans passer au-dessus du béton, attend « Continuer »
     à côté du dessin, puis revient (voir deplacements.py).
   Départ et sens sont choisis tout seuls (une boucle fermée peut commencer n'importe où) :
   liaisons courtes qui évitent de passer sur une ligne déjà imprimée et, au départ, autour
   d'une pause et à la fin, des bouts faciles à atteindre de l'extérieur. Passer buse levée
   au-dessus du béton déjà imprimé (il coule encore) compte double d'une liaison imprimée par-dessus ;
   au départ, passer au-dessus d'une ligne à venir compte moitié (le filet tombé sur la palette est
   recouvert ensuite) ;
2. répète le tout pour les couches 2, 3… (la trame réimprimée par-dessus elle-même) ;
3. trace le trajet de chaque pause, et du départ et de la fin (tracer_pauses) : un petit
   prolongement imprimé pour sortir du cordon, un trajet buse levée, un petit prolongement pour
   entrer dans le calque suivant. Juste après le départ, si on la demande, la ligne de réglage du
   débit (1 m en zigzag le long du dessin, reglage_debit.py), suivie d'un arrêt comme une pause ;
4. pose chaque point imprimé sur le béton déjà imprimé dessous (poser) : à chaque croisement, le
   passage le plus récent monte au-dessus des plus anciens, sur toute la largeur du cordon
   franchi, y compris dans un même calque (une boucle passe par-dessus son propre début).
   Les montées ont la pente des bosses : une hauteur de couche (amp) sur une largeur de cordon (d).
   Des cordons trop serrés pour redescendre entre eux sont franchis d'un seul plateau. Le trajet
   buse levée ne compte pas comme béton posé.

Utilisation :
    r = calculer_trace([courbes_du_calque_1, courbes_du_calque_2, …], largeur_cordon=10, amp=5,
                       pauses=[True, False])       # une pause après le calque 1
    r["path"]   -> tout le parcours de la buse, d'un seul tenant
    r["pauses"] -> les points d'attente, et leur place dans r["path"]
"""

import math

import numpy as np
import shapely
from shapely.geometry import LineString, MultiLineString, Point, box
from shapely.ops import nearest_points, substring

from trame.moteur.deplacements import MARGE_PAUSE, descente_en_pente, trajet_de_pause
from trame.moteur.reglage_debit import placer_zigzag

TOL = 0.5      # mm : deux bouts plus proches que ça se touchent (courbe fermée, pas de liaison)
PAS = 1.0      # mm : pas du calcul des hauteurs le long du chemin
PENALITE = 200.0         # mm : passer sur une ligne déjà imprimée « coûte » 200 mm de liaison en plus
PENALITE_LEVEE = 400.0   # mm : buse levée au-dessus d'une ligne imprimée (le béton qui coule tombe dessus)
PENALITE_DEPART = 100.0  # mm : au départ, buse levée au-dessus d'une ligne à venir (un filet de béton
                         # tombe sur la palette nue, puis le cordon le recouvre)
LARGEUR_RECHERCHE = 16   # nombre de débuts de chemin gardés pendant la recherche du meilleur départ


# --- 1. enchaîner les courbes -----------------------------------------------------------


def est_fermee(points):
    return len(points) >= 4 and math.dist(points[0], points[-1]) < TOL


def longueur(points):
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def entrer_dans_boucle(points, depuis, ecart):
    """Courbe fermée parcourue à partir de son point le plus proche de 'depuis' (ou de son
    début), arrêtée 'ecart' mm avant de revenir à son départ : la buse ne repasse pas dessus."""
    ligne = LineString(points)
    tour_complet = ligne.length
    L = ligne.project(Point(depuis)) if depuis is not None else 0.0
    if 1e-6 < L < tour_complet - 1e-6:
        tour = list(substring(ligne, L, tour_complet).coords) + list(substring(ligne, 0, L).coords)[1:]
    else:
        tour = list(ligne.coords)
    # une petite boucle garde au moins la moitié de son tour
    fin = max(tour_complet - ecart, tour_complet / 2)
    return [tuple(p[:2]) for p in substring(LineString(tour), 0, fin).coords]


def enchainer_calque(courbes, depuis, ecart, premiere=None):
    """Les courbes d'un calque, une à une, en allant chaque fois à la plus proche.

    depuis   : point où se trouve la buse (fin du calque précédent), ou None (départ libre)
    premiere : (numéro, à l'envers) de la courbe par laquelle commencer, ou None
    Renvoie ([("liaison" ou "ligne", points), …], point d'arrivée).
    """
    restantes = list(range(len(courbes)))
    morceaux, position = [], depuis
    while restantes:
        if premiere is not None and not morceaux:
            k, inverse = premiere
        else:
            meilleur = None
            for k in restantes:
                c = courbes[k]
                if est_fermee(c):
                    options = [(LineString(c).distance(Point(position)) if position is not None else 0.0, False)]
                else:
                    options = [(math.dist(position, c[0]) if position is not None else 0.0, False),
                               (math.dist(position, c[-1]) if position is not None else 0.0, True)]
                for distance, inverse in options:
                    if meilleur is None or distance < meilleur[0]:
                        meilleur = (distance, k, inverse)
            _, k, inverse = meilleur
        restantes.remove(k)
        c = courbes[k]
        if est_fermee(c):
            points = entrer_dans_boucle(c, position, ecart)
        else:
            points = [tuple(p[:2]) for p in (reversed(c) if inverse else c)]
        if position is not None:
            if math.dist(position, points[0]) > TOL:
                morceaux.append(("liaison", [position, points[0]]))
            else:
                points[0] = position    # bouts qui se touchent : on part exactement d'où l'on est
        morceaux.append(("ligne", points))
        position = points[-1]
    return morceaux, position


def departs_possibles(courbes, nb_max):
    """Courbes (et sens) par lesquelles un calque peut commencer : les bouts les plus éloignés
    du centre du calque d'abord (un bon départ est souvent au bord du dessin)."""
    bouts = [p for c in courbes for p in (c[0], c[-1])]
    cx = sum(p[0] for p in bouts) / len(bouts)
    cy = sum(p[1] for p in bouts) / len(bouts)
    options = []
    for k, c in enumerate(courbes):
        options.append((math.dist(c[0], (cx, cy)), (k, False)))
        if not est_fermee(c):
            options.append((math.dist(c[-1], (cx, cy)), (k, True)))
    options.sort(reverse=True)
    return [o for _, o in options[:nb_max]]


def facons(courbes, depuis, ecart, centre, nb_departs):
    """Façons d'imprimer un calque à partir du point 'depuis' (None : départ libre, au début du
    dessin ou après une pause). Renvoie [(morceaux, arrivée), …]."""
    if len(courbes) == 1 and not est_fermee(courbes[0]):
        return [enchainer_calque(courbes, depuis, ecart, (0, inverse)) for inverse in (False, True)]
    if len(courbes) == 1:
        if depuis is None:
            # courbe fermée, départ libre : elle peut commencer n'importe où. On essaie son point le
            # plus à l'extérieur du dessin, et des points répartis tout le long.
            boucle = LineString(courbes[0])
            loin = max(courbes[0], key=lambda p: math.dist(p, centre))
            departs = [loin] + [boucle.interpolate(boucle.length * k / nb_departs).coords[0]
                                for k in range(nb_departs)]
            sorties = []
            for depart in departs:
                suite, arrivee = enchainer_calque(courbes, depart, ecart)
                sorties.append(([m for m in suite if m[0] == "ligne"], arrivee))
            return sorties
        return [enchainer_calque(courbes, depuis, ecart)]
    if depuis is None:
        return [enchainer_calque(courbes, None, ecart, d) for d in departs_possibles(courbes, nb_departs)]
    return [enchainer_calque(courbes, depuis, ecart)]


def croisements(points, imprime):
    """Nombre de fois où la polyligne passe sur une ligne déjà imprimée (sans compter ses deux
    bouts, qui touchent les lignes qu'elle relie)."""
    if not imprime or len(points) < 2:
        return 0
    x = LineString(points).intersection(MultiLineString(imprime))
    bouts = [Point(points[0]), Point(points[-1])]
    n = 0
    for g in getattr(x, "geoms", [x]):
        if g.is_empty:
            continue
        if g.geom_type != "Point" or min(g.distance(b) for b in bouts) > 1.0:
            n += 1
    return n


def cout_acces(point, lignes, enveloppe, penalite=PENALITE_LEVEE):
    """Difficulté d'atteindre un point depuis l'extérieur du dessin, buse levée (départ, pause,
    fin) : la distance jusqu'au tour du dessin, plus une pénalité par ligne à survoler."""
    q = nearest_points(enveloppe.exterior, Point(point))[0]
    segment = [tuple(point[:2]), (q.x, q.y)]
    return math.dist(*segment) + penalite * croisements(segment, lignes)


def cout_de_fin(arrivee, morceaux, imprime, enveloppe, couches, pause_entre_couches):
    """Ce que coûte la fin du dernier calque : en sortir buse levée sans survoler le béton et,
    s'il y a plusieurs couches, rejoindre le début de la couche suivante."""
    debut = morceaux[0]["points"][0]
    if couches > 1 and pause_entre_couches:
        # sortir de la fin de cette couche, puis rejoindre son début, sans survoler le béton
        return cout_acces(arrivee, imprime, enveloppe) + cout_acces(debut, imprime, enveloppe)
    cout = cout_acces(arrivee, imprime, enveloppe)
    if couches > 1:
        # liaison imprimée vers le début de la couche suivante
        cout += math.dist(arrivee, debut) + PENALITE * croisements([arrivee, debut], imprime)
    return cout


def enveloppe_du_dessin(calques):
    """Forme du dessin entier vue de dessus (son enveloppe convexe)."""
    lignes = [LineString(c) for courbes in calques for c in courbes if len(c) >= 2]
    return MultiLineString(lignes).convex_hull.buffer(1.0)


def enchainer(calques, ecart, pauses=None, pause_entre_couches=False, couches=1):
    """calques : dans l'ordre d'impression, chacun une liste de courbes [(x, y), …].
    ecart    : distance laissée à la fin d'une courbe fermée (une largeur de cordon).
    pauses   : pauses[i] vrai -> pause après le calque i (sinon : relié).
    pause_entre_couches : la couche suivante reprend après une pause.
    couches  : nombre de couches (la fin de l'une rejoint le début de la suivante).

    Renvoie la suite des morceaux, dans l'ordre d'impression :
        {"calque": numéro, "nature": "ligne", "liaison" ou "pause", "points": [(x, y), …]}
    (une pause a pour points [fin du calque, début du suivant]).
    On garde, calque après calque, les meilleurs débuts de chemin : liaisons les plus courtes,
    sans passer sur une ligne déjà imprimée ; départ, bouts autour des pauses et fin faciles à
    atteindre de l'extérieur (le béton coule déjà au départ, et encore à la fin).
    """
    calques = [[c for c in courbes if len(c) >= 2] for courbes in calques]
    pauses = list(pauses or []) + [False] * len(calques)
    nb_courbes = sum(len(c) for c in calques)
    if not nb_courbes:
        return []
    enveloppe = enveloppe_du_dessin(calques)
    centre = enveloppe.centroid.coords[0]
    grand = nb_courbes > 60
    nb_departs, largeur = (2, 2) if grand else (24, LARGEUR_RECHERCHE)
    tout_le_dessin = [LineString(c) for courbes in calques for c in courbes]
    dernier = max(i for i, courbes in enumerate(calques) if courbes)

    etats = [(0.0, [], None, [])]      # coût, morceaux, position de la buse, lignes imprimées
    precedent = None
    for i, courbes in enumerate(calques):
        if not courbes:
            continue
        pause = precedent is not None and pauses[precedent]
        nouveaux = []
        for cout, morceaux, position, imprime in etats:
            for suite, arrivee in facons(courbes, None if pause else position, ecart, centre, nb_departs):
                c, m, imp = cout, list(morceaux), list(imprime)
                if precedent is None:
                    # départ : la buse arrive de l'extérieur, le béton coule déjà ; il tombe sur la
                    # palette, là où des cordons seront imprimés si l'on passe au-dessus du dessin
                    c += cout_acces(suite[0][1][0], tout_le_dessin, enveloppe, PENALITE_DEPART)
                if pause:
                    debut = suite[0][1][0]
                    c += cout_acces(position, imp, enveloppe) + cout_acces(debut, imp, enveloppe)
                    m.append({"calque": precedent, "nature": "pause", "points": [position, debut]})
                for nature, pts in suite:
                    if nature == "liaison":
                        c += longueur(pts) + PENALITE * croisements(pts, imp)
                    m.append({"calque": i, "nature": nature, "points": pts})
                    imp.append(LineString(pts))
                if i == dernier:
                    c += cout_de_fin(arrivee, m, imp, enveloppe, couches, pause_entre_couches)
                nouveaux.append((c, m, arrivee, imp))
        nouveaux.sort(key=lambda e: e[0])
        # tous les départs possibles du premier calque sont gardés : le meilleur dépend aussi de
        # la liaison vers le calque suivant
        etats = nouveaux if precedent is None else nouveaux[:largeur]
        precedent = i
    return etats[0][1]


def repeter(morceaux, couches, pause_entre_couches=False):
    """Couches 2, 3… : la même suite de morceaux, reprise depuis le début. Entre deux couches,
    une liaison droite, ou une pause."""
    sortie = [dict(m, couche=1) for m in morceaux]
    for couche in range(2, couches + 1):
        fin, debut = sortie[-1]["points"][-1], morceaux[0]["points"][0]
        if pause_entre_couches:
            sortie.append({"calque": sortie[-1]["calque"], "nature": "pause", "points": [fin, debut],
                           "couche": couche - 1})
        elif math.dist(fin, debut) > TOL:
            sortie.append({"calque": morceaux[0]["calque"], "nature": "liaison", "points": [fin, debut],
                           "couche": couche})
        sortie += [dict(m, couche=couche) for m in morceaux]
    return sortie


# --- 2. poser le chemin sur le béton déjà imprimé ---------------------------------------


def reechantillonner(points, pas):
    """Points tous les 'pas' mm au plus. Renvoie (points, sommets) : sommets[k] dit si le point
    k est un sommet du dessin (gardé à la fin) ou un point ajouté pour le calcul."""
    sortie, sommets = [tuple(points[0][:2])], [True]
    for a, b in zip(points, points[1:]):
        n = max(1, math.ceil(math.dist(a[:2], b[:2]) / pas))
        for k in range(1, n + 1):
            sortie.append((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n))
            sommets.append(k == n)
    return sortie, sommets


def rampes(H, s, pente):
    """Hauteur de la buse : au moins H partout, et des montées et descentes de pente 'pente'
    autour (z = le plus haut des « H moins la pente fois la distance »)."""
    avant = np.maximum.accumulate(H + pente * s) - pente * s
    apres = np.maximum.accumulate((H - pente * s)[::-1])[::-1] + pente * s
    return np.maximum(avant, apres)


def combler(H, s, pente, plat):
    """Entre deux endroits surélevés, si la buse ne peut pas rester au sol sur au moins 'plat' mm
    (redescendre, rester à plat, remonter), elle reste en haut, à la hauteur de la plus basse des
    deux bosses : des cordons serrés se franchissent d'un seul plateau."""
    hauts = np.flatnonzero(H > 0)
    if len(hauts) < 2:
        return H
    z = rampes(H, s, pente)
    # groupes d'endroits surélevés qui se suivent, et leur hauteur la plus grande
    coupures = np.flatnonzero(np.diff(hauts) > 1)
    groupes = np.split(hauts, coupures + 1)
    H = H.copy()
    for gauche, droite in zip(groupes, groupes[1:]):
        i, j = gauche[-1], droite[0]
        au_sol = np.flatnonzero(z[i + 1:j] <= 1e-9)
        longueur_au_sol = s[i + 1 + au_sol[-1]] - s[i + 1 + au_sol[0]] if len(au_sol) else -1.0
        if longueur_au_sol < plat:
            H[i + 1:j] = np.maximum(H[i + 1:j], min(H[gauche].max(), H[droite].max()))
    return H


def poser(morceaux, amp, d, rayon=None, exclusion=None):
    """Hauteur de chaque point imprimé : le dessus du béton déjà imprimé dessous, montées en
    pente douce.

    Un point est « au-dessus » d'un passage plus ancien s'il en est à moins de 'rayon' (vu de
    dessus : la demi-largeur du cordon, il est alors sur ce cordon) et s'il est plus loin que
    'exclusion' le long du chemin (ce qui vient juste avant n'est pas dessous : c'est le cordon
    que l'on est en train de poser).
    Les pauses coupent le chemin : rien n'est imprimé entre deux tronçons.
    Renvoie la liste des morceaux avec leurs points en 3D (x, y, z) ; les pauses sont gardées telles quelles.
    """
    rayon = d / 2 if rayon is None else rayon
    exclusion = 3 * d if exclusion is None else exclusion
    P, sommets, bornes, coupes = [], [], [], []
    nouvelle = True
    for morceau in morceaux:
        if morceau["nature"] == "pause":
            bornes.append(None)
            nouvelle = True
            continue
        pts, som = reechantillonner(morceau["points"], PAS)
        if P and not nouvelle and math.dist(P[-1], pts[0]) < 1e-6:
            debut = len(P) - 1          # le morceau part du dernier point du précédent
            pts, som = pts[1:], som[1:]
        else:
            if P:
                coupes.append(len(P))   # rien d'imprimé entre le point d'avant et celui-ci
            debut = len(P)
        nouvelle = False
        P += pts
        sommets += som
        bornes.append((debut, len(P) - 1))
    P = np.array(P, dtype=float)
    longueurs = np.hypot(*np.diff(P, axis=0).T)
    coupe = np.zeros(len(longueurs), dtype=bool)
    if coupes:
        coupe[np.array(coupes) - 1] = True
    longueurs[coupe] = 1e6             # deux tronçons sont « très loin » l'un de l'autre
    s = np.concatenate([[0.0], np.cumsum(longueurs)])

    # paires (point, segment imprimé plus ancien juste dessous)
    valides = np.flatnonzero(~coupe)
    arbre = shapely.STRtree(shapely.linestrings(np.stack([P[valides], P[valides + 1]], axis=1)))
    i_pt, i_rel = arbre.query(shapely.points(P), predicate="dwithin", distance=rayon)
    i_seg = valides[i_rel]
    garde = s[i_seg + 1] < s[i_pt] - exclusion
    i_pt, i_seg = i_pt[garde], i_seg[garde]
    a, b = P[i_seg], P[i_seg + 1]
    ab = b - a
    long2 = (ab ** 2).sum(axis=1)
    t = np.clip(np.where(long2 > 0, ((P[i_pt] - a) * ab).sum(axis=1) / np.where(long2 > 0, long2, 1), 0), 0, 1)

    # z = dessus du béton dessous, puis montées et descentes en pente douce ; on recommence
    # tant que ça change (un passage peut reposer sur une montée calculée juste avant)
    pente = amp / d if d > 0 else 1e9
    z = np.zeros(len(P))
    for _ in range(50):
        H = np.zeros(len(P))
        if len(i_pt):
            np.maximum.at(H, i_pt, z[i_seg] + (z[i_seg + 1] - z[i_seg]) * t + amp)
        nouveau = rampes(combler(H, s, pente, d), s, pente)
        fini = np.allclose(nouveau, z, atol=1e-6)
        z = nouveau
        if fini:
            break

    # on ne garde que les sommets du dessin et les points où la pente change
    garder = np.array(sommets)
    garder[0] = garder[-1] = True
    if len(P) > 2:
        pentes = np.diff(z) / np.maximum(np.diff(s), 1e-9)
        garder[1:-1] |= np.abs(np.diff(pentes)) > 1e-7
    sortie = []
    for morceau, borne in zip(morceaux, bornes):
        if borne is None:
            sortie.append(dict(morceau))
            continue
        debut, fin = borne
        indices = [k for k in range(debut, fin + 1) if garder[k] or k in (debut, fin)]
        points = [(round(float(P[k, 0]), 3), round(float(P[k, 1]), 3), round(float(z[k]), 3)) for k in indices]
        sortie.append(dict(morceau, points=points))
    return sortie


# --- tout en un ---------------------------------------------------------------------------


def tracer_pauses(morceaux, enveloppe, cadre, rayon, zigzag=None, tour_pause=0.0):
    """Remplace chaque pause par le trajet de la buse, vu de dessus (deplacements.py), et ajoute
    un départ et une fin à côté du dessin (le béton coule déjà au départ, et encore à la fin).
    zigzag : ligne de réglage du débit (reglage_debit.py), imprimée juste après le départ et
    suivie d'un arrêt (rôle « reglage ») avant le dessin ; None : pas de ligne de réglage.
    tour_pause : rayon de la tour spiralée que la buse construit pendant chaque pause avec le
    béton qui coule (0 : pas de tour) ; les trajets suivants contournent les tours.
    Chaque trajet devient :
      - un prolongement imprimé, à hauteur de cordon, pour sortir du cordon (sauf au départ) :
        ajouté au bout de la ligne qui se termine ;
      - le trajet buse levée, qui ne pose pas de béton : {"nature": "pause", "role": "depart",
        "reglage", "pause" ou "fin", "route": [(x, y), …], "attente", "libre", "evite_suite",
        "tour": (centre, rayon) de la tour de la pause, ou None, "descente": indice du point de
        la route d'où la buse redescend en pente jusqu'à l'entrée (None à la fin)} ;
      - un prolongement imprimé pour entrer dans le calque suivant (sauf à la fin) : ajouté au
        début de sa première ligne.
    Les trajets sont calculés dans l'ordre : chacun évite aussi les prolongements déjà imprimés.
    (De nouvelles listes de points : les couches partagent celles de la première.)"""
    if zigzag:
        premier = morceaux[0]
        debut = {"calque": premier["calque"], "couche": premier["couche"]}
        morceaux = [dict(debut, nature="reglage", points=list(zigzag)),
                    dict(debut, nature="pause", role="reglage", points=[zigzag[-1], premier["points"][0]])] + \
            list(morceaux)

    tours = []      # tours déjà construites : [(centre, rayon), …]

    def trajet(fin, debut, imprime, futur, role, m):
        t = trajet_de_pause(fin[-1] if fin else None, fin[-2] if fin else None,
                            debut[0] if debut else None, debut[1] if debut else None,
                            imprime, futur, enveloppe, cadre, rayon,
                            tours=list(tours), tour=tour_pause if role == "pause" else 0.0)
        points = t["points"]
        i_sortie = 1 if t["sortie"] is not None else 0
        i_entree = len(points) - 2 if t["entree"] is not None else len(points) - 1
        tour = (tuple(t["attente"]), tour_pause) if t["tour"] else None
        if tour:
            tours.append(tour)
        pause = {"calque": m["calque"], "couche": m["couche"], "nature": "pause", "role": role,
                 "route": points[i_sortie:i_entree + 1], "attente": t["attente"], "libre": t["libre"],
                 "evite_suite": t["evite_suite"], "tour": tour, "points": [],
                 "descente": None if t["descente"] is None else t["descente"] - i_sortie}
        sortie = tuple(points[1]) if t["sortie"] is not None else None
        entree = tuple(points[-2]) if t["entree"] is not None else None
        return pause, sortie, entree

    lignes = [m for m in morceaux if m["nature"] != "pause"]
    # départ : la buse arrive au premier point depuis le point d'attente
    pause, _, entree = trajet(None, lignes[0]["points"], [], [m["points"] for m in lignes], "depart", lignes[0])
    sortie_finale = [pause]
    a_prefixer = entree
    for k, m in enumerate(morceaux):
        if m["nature"] != "pause":
            if a_prefixer is not None:
                m = dict(m, points=[a_prefixer] + list(m["points"]))
                a_prefixer = None
            sortie_finale.append(m)
            continue
        imprime = [x["points"] for x in sortie_finale if x["nature"] != "pause"]
        futur = [x["points"] for x in morceaux[k + 1:] if x["nature"] != "pause"]
        pause, sortie, entree = trajet(sortie_finale[-1]["points"], morceaux[k + 1]["points"], imprime, futur,
                                       m.get("role", "pause"), m)
        sortie_finale[-1] = dict(sortie_finale[-1], points=list(sortie_finale[-1]["points"]) + [sortie])
        sortie_finale.append(pause)
        a_prefixer = entree
    # fin : la buse sort du dernier point vers le point d'attente
    dernier = sortie_finale[-1]
    imprime = [x["points"] for x in sortie_finale if x["nature"] != "pause"]
    pause, sortie, _ = trajet(dernier["points"], None, imprime, [], "fin", dernier)
    sortie_finale[-1] = dict(dernier, points=list(dernier["points"]) + [sortie])
    sortie_finale.append(pause)
    return sortie_finale


def calculer_trace(calques, largeur_cordon=10.0, amp=5.0, d=None, couches=1, pauses=None,
                   levee=50.0, cadre=None, reglage_debit=0.0, marge=20.0, tour_pause=0.0):
    """Des calques à plat (dans l'ordre d'impression) au parcours 3D de la buse.

    pauses : pauses[i] vrai -> pause après le calque i ; après le dernier : entre deux couches.
    levee  : hauteur de la buse au-dessus de tout le béton imprimé, pendant une pause (mm).
    cadre  : là où la buse peut aller pendant une pause : polygone (palette dans la portée du
             robot) ou (xmin, ymin, xmax, ymax) ; par défaut, le dessin et 150 mm autour.
    reglage_debit : longueur (mm) de la ligne de réglage du débit, un zigzag imprimé juste après
             le départ, dans une zone libre du cadre (0 : pas de ligne de réglage) ;
    marge  : son cordon reste à cette distance du bord du cadre (mm).
    tour_pause : rayon (mm) de la tour spiralée construite pendant chaque pause avec le béton qui
             coule (0 : pas de tour, le béton fait un tas au point d'attente).

    Renvoie un dictionnaire proche de celui de chemin.calculer_chemin :
        path         : tout le parcours de la buse (x, y, z), d'un seul tenant
        vide         : vide[k] vrai si la buse arrive au point path[k] buse levée (trajet à vide :
                       montée, trajet levé, descente en pente jusqu'à l'entrée d'un calque)
        pauses       : {"point": point d'attente, "indice": sa place dans path, "calque", "couche",
                        "libre", "tour": None ou {"centre", "rayon", "pas"} (la tour spiralée
                        construite là pendant la pause, "pas" : montée par tour)} pour chaque pause
        depart, fin  : {"point", "indice", "libre", "evite_suite", "trajet"} : le parcours commence
                       et finit à côté du dessin (le béton coule déjà au départ, et encore à la fin)
        reglage_debit : None (pas demandée, ou pas de place), ou la ligne de réglage du débit :
                       {"ligne": ses points 3D, prolongements compris, "longueur": longueur du
                        zigzag (mm), et l'arrêt qui la suit : "point", "indice", "libre",
                        "evite_suite", "trajet"}
        deplacements : partie levée du parcours de chaque pause (3D)
        waves        : pour chaque calque, ses morceaux 3D (lignes et liaisons), toutes couches
        lignes       : pour chaque calque, ses lignes 3D seulement
        liaisons     : liaisons droites ajoutées, 3D, avec "dans_calque" (calque en plusieurs morceaux)
                       et "survols" (nombre de cordons déjà imprimés qu'elles franchissent)
        jumps        : [] ; controle, info
    """
    d = largeur_cordon if d is None else d
    couches = min(max(int(couches), 1), 5)
    pauses = list(pauses or []) + [False] * len(calques)
    dernier = max((i for i, c in enumerate(calques) if c), default=0)
    pause_entre_couches = couches > 1 and pauses[dernier]
    morceaux = enchainer(calques, largeur_cordon, pauses, pause_entre_couches, couches)
    if not morceaux:
        return {"path": None, "vide": [], "pauses": [], "deplacements": [], "waves": [[] for _ in calques],
                "lignes": [[] for _ in calques], "liaisons": [], "jumps": [], "hits": [],
                "controle": {"sauts": 0, "liaisons": 0, "liaisons_dans_calque": 0, "pauses": 0,
                             "pauses_bloquees": 0},
                "reglage_debit": None, "info": "rien à imprimer"}

    enveloppe = enveloppe_du_dessin(calques)
    if cadre is None:
        xmin, ymin, xmax, ymax = enveloppe.bounds
        cadre = (xmin - 150, ymin - 150, xmax + 150, ymax + 150)
    if isinstance(cadre, (tuple, list)):
        cadre = box(*cadre)
    # le béton qui tombe pendant une pause ne doit pas toucher les cordons : un cordon d'écart, + 5 mm
    rayon = largeur_cordon + MARGE_PAUSE
    # ligne de réglage du débit : au plus près du début du dessin ; les points d'attente restent
    # aussi à l'écart d'elle
    zigzag = None
    if reglage_debit > 0:
        zigzag = placer_zigzag(morceaux[0]["points"][0], enveloppe, cadre, largeur_cordon, marge, reglage_debit)
    autour = enveloppe if zigzag is None else enveloppe.union(LineString(zigzag).buffer(1.0))
    morceaux = tracer_pauses(repeter(morceaux, couches, pause_entre_couches), autour, cadre, rayon, zigzag,
                             tour_pause)
    # seul le béton imprimé à hauteur de cordon est posé : le trajet buse levée ne compte pas
    morceaux = poser(morceaux, amp, d, rayon=largeur_cordon / 2)

    path, vide, infos_pauses, deplacements, bouts = [], [], [], [], {}
    waves, lignes, liaisons = [[] for _ in calques], [[] for _ in calques], []
    plus_haut = 0.0
    trajet_en_cours = None      # trajet levé que l'on dessine : il finit au point suivant
    deja_imprime = []           # lignes et liaisons déjà imprimées, vues de dessus
    for k, m in enumerate(morceaux):
        if m["nature"] == "pause":
            # buse levée au-dessus de tout le béton imprimé
            hauteur = plus_haut + levee
            leve = [(x, y, hauteur) for x, y in m["route"]]
            d = m.get("descente")
            if d is not None and d < len(leve) - 1:
                # puis elle redescend en pente jusqu'à l'entrée du calque suivant, où elle arrive à
                # hauteur de cordon (sinon : à la verticale, au-dessus de l'entrée)
                entree = morceaux[k + 1]["points"][0]
                leve = leve[:d] + descente_en_pente(m["route"][d:-1] + [entree[:2]], hauteur, entree[2])
            attente = min(range(len(leve)), key=lambda i: math.dist(leve[i][:2], m["attente"]))
            trajet = ([path[-1]] if path else []) + leve
            info = {"point": leve[attente], "indice": len(path) + attente, "libre": m["libre"],
                    "evite_suite": m["evite_suite"], "trajet": trajet}
            if m["role"] == "pause":
                deplacements.append(trajet)
                tour = {"centre": m["tour"][0], "rayon": m["tour"][1], "pas": amp} if m.get("tour") else None
                infos_pauses.append(dict(info, calque=m["calque"], couche=m["couche"], tour=tour))
            else:
                bouts[m["role"]] = info
            path += leve
            vide += [True] * len(leve)
            trajet_en_cours = trajet
            continue
        pts = m["points"]
        apres_un_trajet = trajet_en_cours is not None
        if apres_un_trajet:
            if math.dist(trajet_en_cours[-1], pts[0]) > 1e-6:
                trajet_en_cours.append(pts[0])     # la buse redescend au début du morceau suivant
            trajet_en_cours = None
        plus_haut = max(plus_haut, max(p[2] for p in pts))
        if m["nature"] == "reglage":
            ligne_reglage = pts                # ni un calque du dessin, ni une liaison
        elif m["nature"] == "ligne":
            waves[m["calque"]].append(pts)
            lignes[m["calque"]].append(pts)
        else:
            waves[m["calque"]].append(pts)
            avant = morceaux[k - 1] if k > 0 else None
            dans_calque = bool(avant and avant["nature"] == "ligne" and avant["calque"] == m["calque"]
                               and avant["couche"] == m["couche"])
            # une liaison droite qui passe par-dessus des cordons déjà imprimés se voit (bosses)
            survols = croisements([p[:2] for p in pts], deja_imprime)
            liaisons.append({"points": pts, "calque": m["calque"], "dans_calque": dans_calque,
                             "survols": survols})
        deja_imprime.append(LineString([p[:2] for p in pts]))
        if path and math.dist(path[-1], pts[0]) < 1e-6:
            path += pts[1:]
            vide += [False] * (len(pts) - 1)
        else:
            path += pts
            vide += [apres_un_trajet] + [False] * (len(pts) - 1)     # descente à la verticale

    reglage = None
    if zigzag:
        reglage = dict(bouts["reglage"], ligne=ligne_reglage, longueur=round(LineString(zigzag).length, 1))
    n_dans = sum(1 for l in liaisons if l["dans_calque"])
    n_bloquees = sum(1 for p in infos_pauses if not p["libre"])
    info = ["calques : %d, couches : %d" % (len(calques), couches),
            "courbes par calque : %s" % [len(c) for c in calques],
            "liaisons ajoutées : %d (dont %d dans un calque en plusieurs morceaux)" % (len(liaisons), n_dans),
            "pauses : %d (dont %d sans passage libre)" % (len(infos_pauses), n_bloquees)
            + (", tours : %d" % sum(1 for p in infos_pauses if p["tour"]) if tour_pause > 0 else ""),
            "hauteur max du béton : %.1f mm" % plus_haut,
            "parcours : 1 polyligne, %d points" % len(path)]
    if reglage_debit > 0:
        info.append("ligne de réglage du débit : %s" % ("%d traits en zigzag, %g mm" % (len(zigzag) - 1, reglage["longueur"])
                                                         if zigzag else "pas de place"))
    return {
        "path": path,
        "vide": vide,
        "pauses": infos_pauses,
        "deplacements": deplacements,
        "depart": bouts["depart"],
        "reglage_debit": reglage,
        "fin": bouts["fin"],
        "waves": waves,
        "lignes": lignes,
        "liaisons": liaisons,
        "jumps": [],
        "hits": [],
        "controle": {"sauts": 0, "liaisons": len(liaisons), "liaisons_dans_calque": n_dans,
                     "pauses": len(infos_pauses), "pauses_bloquees": n_bloquees},
        "info": "\n".join(info),
    }
