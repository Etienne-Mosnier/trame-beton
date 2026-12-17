"""Point d'entrée appelé par la page web : dessin en calques + réglages -> résultat JSON.

La page appelle :
    lire_calques(fichiers)            -> les calques du dessin importé (un ou plusieurs SVG / DXF)
    reglages_moteur()                 -> réglages du béton (curseurs)
    calculer(reglages, fichiers)      -> tout ce qu'il faut pour dessiner l'aperçu
fichiers : texte JSON [{"nom": "a_vagues.dxf", "texte": "…"}, …] ; pour un seul fichier, on peut
aussi donner (texte, nom).
Toutes les fonctions renvoient un texte JSON. En cas d'erreur, elles renvoient
{"erreur": "message en français"} au lieu de planter.
"""

import hashlib
import json
import math
import pathlib
import re
import sys
import tomllib
import traceback
import unicodedata

from shapely.geometry import LineString

from trame.controles import controler, longueur_texte, quantites
from trame.dessin import lire_dessins, nom_court, placer_dessin
from trame.export.dxf import exporter_dxf
from trame.export import gcode
from trame.export.svg import exporter_svg
import numpy as np

from trame.robot import alertes, cinematique, urscript
from trame.robot.calibration import repere_palette, vers_robot
from trame.moteur import reglage_debit
from trame.moteur.deplacements import TOUR_HAUTEUR_MAX, TOUR_RAYON, apres_la_tour, tour_complete
from trame.moteur.enchainement import calculer_trace
from trame.parametres import Parametre, valeurs

RACINE = pathlib.Path(__file__).resolve().parent.parent


def lire_config():
    with open(RACINE / "config" / "cellule.toml", "rb") as f:
        return tomllib.load(f)


CONFIG = lire_config()
# modèle du bras (UR10 de génération CB3, ou UR10e) : longueurs des segments pour le calcul
cinematique.choisir_modele(CONFIG["robot"]["modele"])

# Valeurs du béton pas encore mesurées (0 dans config/cellule.toml) : valeurs provisoires,
# signalées dans l'aperçu. hauteur_couche = amp du .ghx.
PROVISOIRE = {"largeur_cordon": 10.0, "hauteur_couche": 5.0, "rayon_courbure_min": 20.0}
BETON = {nom: CONFIG["impression"][nom] or defaut for nom, defaut in PROVISOIRE.items()}
PROVISOIRES = [nom for nom in PROVISOIRE if not CONFIG["impression"][nom]]
HAUTEUR_COUCHE = BETON["hauteur_couche"]

# Réglages du béton proposés dans l'aperçu. Les réglages du moteur en sont déduits
# (voir reglages_du_moteur) : il n'y a que le cordon à décider.
MOTEUR = {
    "largeur_cordon": Parametre(BETON["largeur_cordon"], mini=4.0, maxi=40.0, unite="mm", pas=0.5,
                                aide="Largeur du cordon, mesurée pendant les essais. La longueur des montées aux "
                                     "croisements en découle."),
    "hauteur_couche": Parametre(HAUTEUR_COUCHE, mini=1.0, maxi=20.0, unite="mm", pas=0.5,
                                aide="Épaisseur d'une couche, mesurée pendant les essais : c'est la hauteur d'une bosse."),
    "couches": Parametre(1, mini=1, maxi=5, unite="",
                         aide="Nombre de couches : toute la trame est réimprimée par-dessus elle-même"),
}


def reglages_du_moteur(beton):
    """Réglages du moteur déduits du cordon :
    - hauteur d'une bosse (amp) = hauteur de couche : on monte d'un cordon par cordon croisé ;
    - longueur de la montée (d) = largeur du cordon : la montée commence une largeur de cordon
      avant le croisement, pour franchir le cordon du dessous."""
    largeur, hauteur = beton["largeur_cordon"], beton["hauteur_couche"]
    return {"amp": hauteur, "d": largeur, "couches": beton["couches"]}






def reglages_moteur():
    return json.dumps({k: p.vers_dict() for k, p in MOTEUR.items()})


_dernier = {}   # dernier calcul, pour les exports





def arrondir(points, chiffres=2):
    return [[round(v, chiffres) for v in p] for p in points]


def arret_json(arret):
    """Un arrêt à côté du dessin (départ, réglage du débit, fin), pour l'aperçu."""
    return {"point": [round(v, 1) for v in arret["point"]], "libre": arret["libre"],
            "trajet": arrondir(arret["trajet"])}


# --- dessin importé, en calques -------------------------------------------------------

MAX_CALQUES = 5          # 2 à 5 niveaux de cordon (cahier des charges)
_dessins = {}            # derniers fichiers lus (gardés en mémoire : on ne les relit pas à chaque calcul)


def fichiers_de(texte, nom=None):
    """[(texte, nom), …] : un seul fichier (texte, nom), ou nom absent et texte = JSON
    [{"nom", "texte"}, …] (plusieurs fichiers, comme les envoie la page web)."""
    if nom is not None:
        return [(texte, nom)]
    fichiers = [(f["texte"], f["nom"]) for f in json.loads(texte)]
    if not fichiers:
        raise ValueError("Aucun fichier : importer un ou plusieurs fichiers .svg ou .dxf.")
    return fichiers


def dessin_lu(fichiers):
    cle = tuple((nom, len(texte), hash(texte)) for texte, nom in fichiers)
    if cle not in _dessins:
        _dessins.clear()
        _dessins[cle] = lire_dessins(fichiers)
    return _dessins[cle]


def en_erreur(e):
    """Erreur prévue (fichier illisible…) : le message suffit ; sinon le détail technique."""
    if isinstance(e, ValueError):
        return json.dumps({"erreur": str(e), "details": traceback.format_exc()})
    return json.dumps({"erreur": "%s : %s" % (type(e).__name__, e), "details": traceback.format_exc()})


def lire_calques(texte, nom=None):
    """Les calques du ou des fichiers, dans l'ordre alphabétique : nom, fichier, couleur dans le
    fichier, imprimé au départ ou non, nombre de lignes, longueur (mm)."""
    try:
        dessin = dessin_lu(fichiers_de(texte, nom))
        return json.dumps({
            "message": dessin["message"],
            "fichiers": dessin["fichiers"],
            "calques": [{"nom": c["nom"], "fichier": c["fichier"], "couleur": c["couleur"], "imprime": c["imprime"],
                         "lignes": len(c["courbes"]),
                         "longueur": round(sum(LineString(p).length for p in c["courbes"]))}
                        for c in dessin["calques"]],
        })
    except Exception as e:
        return en_erreur(e)


def calculer(reglages_json, texte, nom=None):
    """Calcul complet pour l'aperçu, à partir des fichiers importés (voir fichiers_de).

    reglages_json : {"calques": [noms des calques à imprimer, dans l'ordre d'impression],
                     "presents": [noms des calques du dessin, imprimés ou non (sans ceux retirés)],
                     "pauses": [noms des calques après lesquels on fait une pause],
                     "moteur": {nom: valeur}, "echelle": 1 = taille réelle (absent : nouveau dessin),
                     "vitesse": mm/s}
    Sans "calques" : les calques imprimés au départ, dans l'ordre alphabétique.
    Une pause après le dernier calque imprimé : entre deux couches.
    """
    try:
        reglages = json.loads(reglages_json or "{}")
        plateau = (CONFIG["palette"]["longueur"], CONFIG["palette"]["largeur"])
        vitesse = min(max(float(reglages.get("vitesse") or CONFIG["impression"]["vitesse"]), 1.0), 250.0)
        beton = valeurs(MOTEUR, reglages.get("moteur"))
        moteur = reglages_du_moteur(beton)
        dessin = dessin_lu(fichiers_de(texte, nom))

        par_nom = {c["nom"]: c for c in dessin["calques"]}
        noms = reglages.get("calques")
        if noms is None:
            noms = [c["nom"] for c in dessin["calques"] if c["imprime"]]
        noms = [n for n in noms if n in par_nom]
        if not noms:
            raise ValueError("Aucun calque à imprimer : rallumer au moins un calque (œil) dans la liste.")
        if len(noms) > MAX_CALQUES:
            raise ValueError("%d calques à imprimer : %d au plus. Éteindre les autres (œil) dans la liste."
                             % (len(noms), MAX_CALQUES))

        # le dessin centré sur la palette, le bord du cordon à la marge de la palette
        largeur = beton["largeur_cordon"]
        marge = CONFIG["palette"]["marge"] + largeur / 2
        # taille et position : celles du dessin entier (calques éteints compris, sauf les calques
        # techniques et ceux retirés du dessin), pour qu'éteindre un calque ne bouge pas les autres
        presents = set(reglages.get("presents") or par_nom)
        entier = [c for nom, c in par_nom.items() if nom in presents and (c["imprime"] or nom in noms)]
        place = placer_dessin([par_nom[n]["courbes"] for n in noms], marge, plateau, reglages.get("echelle"),
                              reference=[courbe for c in entier for courbe in c["courbes"]])
        apres = set(reglages.get("pauses") or [])
        r = calculer_trace(place["courbes"], largeur, moteur["amp"], moteur["d"], moteur["couches"],
                           pauses=[n in apres for n in noms], levee=CONFIG["impression"]["hauteur_approche"],
                           cadre=zone_de_travail(), reglage_debit=reglage_debit.LONGUEUR,
                           marge=CONFIG["palette"]["marge"], tour_pause=TOUR_RAYON)

        lignes = [[LineString(c) for c in courbes] for courbes in place["courbes"]]
        controles = controler(r, lignes, noms, {
            "largeur_cordon": largeur,
            "rayon_courbure_min": BETON["rayon_courbure_min"],
            "palette": plateau,
            "reglage_debit": reglage_debit.LONGUEUR,
            "tour_pause": TOUR_HAUTEUR_MAX,
        })
        q = quantites(r, largeur, moteur["amp"], vitesse, max(vitesse, CONFIG["impression"]["vitesse_deplacement"]))
        # fichiers exportés : trame_<nom du dessin>.dxf (plusieurs fichiers : leurs noms à la suite)
        nom_export = re.sub(r"[^\w\-+ ]+", "_", "+".join(nom_court(n) for n in dessin["fichiers"]))[:60]
        _dernier.clear()
        _dernier.update(resultat=r, titre="Dessin : %s" % ", ".join(dessin["fichiers"]), nom_export=nom_export,
                        noms=noms, largeur=largeur,
                        amp=moteur["amp"], palette=plateau, vitesse=vitesse)
        return json.dumps({
            "vitesse": vitesse,
            "palette": list(plateau),
            "calques": noms,
            "message_dessin": "%s %s." % (place["message"], dessin["message"].capitalize()),
            "echelle": round(place["echelle"], 4),
            "echelle_max": round(place["echelle_max"], 4),
            "dimensions": place["dimensions"],
            "waves": [[arrondir(v) for v in serie] for serie in r["waves"]],
            "path": arrondir(r["path"] or []),
            # après une tour, la buse repart du haut de la tour (la plus haute : la pause dure)
            "deplacements": [arrondir(trajet_apres_tour(dep, p["point"], CONFIG["impression"]["hauteur_approche"])
                                      if p["tour"] else dep) for dep, p in zip(r["deplacements"], r["pauses"])],
            # chaque pause : son point d'attente et sa tour (la plus haute, celle d'une pause qui dure)
            "pauses": [{"point": [round(v, 1) for v in p["point"]], "calque": noms[p["calque"]],
                        "couche": p["couche"], "libre": p["libre"],
                        "tour": dict(centre=arrondir([p["tour"]["centre"]])[0], rayon=p["tour"]["rayon"],
                                     helice=arrondir(tour_complete(p["tour"]["centre"], p["tour"]["rayon"],
                                                                   p["tour"]["pas"])))
                        if p["tour"] else None} for p in r["pauses"]],
            # extrusion continue : départ et fin à côté du dessin ; juste après le départ, la ligne
            # de réglage du débit et son arrêt
            **{bout: arret_json(r[bout]) for bout in ("depart", "fin") if r.get(bout)},
            **({"reglage_debit": dict(arret_json(r["reglage_debit"]), ligne=arrondir(r["reglage_debit"]["ligne"]),
                                      longueur=r["reglage_debit"]["longueur"])} if r.get("reglage_debit") else {}),
            "jumps": [],
            "controle": r["controle"],
            "controles": [dict(c, points=arrondir(c["points"]), segments=[arrondir(s) for s in c["segments"]])
                          for c in controles],
            "info": r["info"],
            **q,
            "beton": dict(BETON, largeur_cordon=largeur, hauteur_couche=beton["hauteur_couche"]),
            "provisoires": PROVISOIRES,
            "amp": moteur["amp"],
        })
    except Exception as e:
        return en_erreur(e)




_placement = {}   # placement de la palette choisi dans le mode enseignant (remplace la simulation)


def points_placement(x, y, z, rotation):
    """Les 3 points de calibration d'une palette posée à plat : coin (x, y, z) dans le repère du
    robot (mm), grand côté tourné de 'rotation' degrés par rapport à l'axe X du robot."""
    lx, ly = CONFIG["palette"]["longueur"], CONFIG["palette"]["largeur"]
    c, s = math.cos(math.radians(rotation)), math.sin(math.radians(rotation))
    return {"origine": [x, y, z], "grand_cote": [x + lx * c, y + lx * s, z],
            "petit_cote": [x - ly * s, y + ly * c, z]}


def calibration():
    """Repère de la palette : la calibration relevée si elle est complète, sinon le placement
    du mode enseignant, sinon la calibration de simulation. Renvoie (repere, simulation)."""
    c = CONFIG["calibration"]
    simulation = not (c["origine"] and c["grand_cote"] and c["petit_cote"])
    if simulation:
        c = _placement or CONFIG["calibration_simulation"]
    return repere_palette(c["origine"], c["grand_cote"], c["petit_cote"]), simulation


PORTEE_MAX = 1300.0   # mm, portée annoncée de l'UR10 (comme l'UR10e)
PIED = 200.0          # mm autour de l'axe du robot : la buse y toucherait le pied du robot


def lisser(geometrie, tours=3):
    """Arrondit les bords d'un polygone (coupe les coins, méthode de Chaikin)."""
    from shapely.geometry import Polygon

    def anneau(points):
        points = list(points)[:-1]
        for _ in range(tours):
            nouveaux = []
            for a, b in zip(points, points[1:] + points[:1]):
                nouveaux += [(0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]),
                             (0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1])]
            points = nouveaux
        return points

    polygones = [Polygon(anneau(p.exterior.coords), [anneau(t.coords) for t in p.interiors])
                 for p in getattr(geometrie, "geoms", [geometrie]) if not p.is_empty]
    from shapely.ops import unary_union
    return unary_union([p.buffer(0) for p in polygones])


def formes(geometrie):
    """Polygone(s) shapely -> [[contour extérieur, trou, trou…], …] en listes de points (mm)."""
    polygones = getattr(geometrie, "geoms", [geometrie])
    return [[[[round(x, 1), round(y, 1)] for x, y in anneau.coords]
             for anneau in [p.exterior, *p.interiors]]
            for p in polygones if not p.is_empty and p.area > 0]


def cercle_ajuste(points):
    """Cercle (cx, cy, rayon) le plus proche d'une suite de points (moindres carrés)."""
    P = np.array([p[:2] for p in points], dtype=float)
    A = np.column_stack([P[:, 0], P[:, 1], np.ones(len(P))])
    b = -(P[:, 0] ** 2 + P[:, 1] ** 2)
    D, E, F = np.linalg.lstsq(A, b, rcond=None)[0]
    cx, cy = -D / 2, -E / 2
    return cx, cy, math.sqrt(cx * cx + cy * cy - F)


_anneaux = {}   # anneau de portée déjà calculé, pour chaque calibration et hauteur de buse


def anneau_de_portee(repere):
    """Zone où le robot amène la buse verticale au niveau de la palette (hauteurs d'impression et
    d'approche) : un anneau (cx, cy, rayon extérieur, rayon intérieur), repère du ROBOT, en mm.
    Le calcul (cinématique sur une grille) n'est fait qu'une fois par calibration."""
    from shapely.geometry import box
    from shapely.ops import unary_union

    imp = reglages_impression()
    cle = tuple(round(float(v), 3) for k in ("origine", "x", "y", "z") for v in repere[k]) + \
        (imp["hauteur_buse"], imp["hauteur_approche"])
    if cle in _anneaux:
        return _anneaux[cle]
    outil = CONFIG["outil"]
    tcp = cinematique.matrice_pose([v / 1000 for v in outil["tcp"][:3]] + list(outil["tcp"][3:]))
    z_plan = repere["origine"][2]            # hauteur du dessus de la palette (repère robot)
    pas = 50.0
    r = PORTEE_MAX + 100
    cases = alertes.zone_atteignable(
        lambda p: (p[0], p[1], z_plan + p[2]),
        (-r, r, -r, r),
        [imp["hauteur_buse"], imp["hauteur_buse"] + imp["hauteur_approche"]],
        np.array(urscript.buse_dans_base(outil.get("rotation_z", 0.0))).T,
        np.linalg.inv(tcp), pas=pas)
    # cases atteignables réunies en une forme, bords en escalier lissés, pied du robot retiré
    zone = unary_union([box(x - pas / 2, y - pas / 2, x + pas / 2, y + pas / 2)
                        for x, y, ok in cases if ok])
    zone = zone.buffer(pas).buffer(-2 * pas).buffer(pas)
    # La buse garde la même orientation : la zone est un vrai cercle (centré sur l'axe du robot
    # quand la buse est dans l'axe de la bride, décalé quand elle est sur le côté). On ajuste ce
    # cercle sur le bord extérieur, un autre sur le bord intérieur, et on garde un anneau prudent.
    principale = max(getattr(zone, "geoms", [zone]), key=lambda g: g.area)
    cx, cy, rayon_ext = cercle_ajuste(principale.exterior.coords)
    rayon_ext -= pas / 2
    trous = [c for t in principale.interiors for c in t.coords]
    rayon_int = PIED
    if trous:
        ix, iy, ri = cercle_ajuste(trous)
        # le trou intérieur, ramené au même centre, sans le rogner
        rayon_int = max(PIED, max(math.dist((cx, cy), c) for c in trous) + pas / 2)
    # un seul cercle intérieur, de même centre, qui englobe aussi le pied du robot
    rayon_int = max(rayon_int, math.hypot(cx, cy) + PIED)
    # buse dans l'axe : le poignet est au-dessus d'elle ; il reste loin de l'axe de la base
    # (singularité d'épaule : la base y tournerait brusquement), comme le veut l'alerte « Épaule dégagée »
    rayon_int = max(rayon_int, 1000 * (cinematique.D[3] + alertes.MARGE_EPAULE))
    _anneaux[cle] = (cx, cy, rayon_ext, rayon_int)
    return _anneaux[cle]


def zone_de_travail():
    """Partie de la palette où la buse peut aller (portée du robot), dans le repère de la
    PALETTE : les pauses y placent leur point d'attente et leurs trajets à vide."""
    from shapely.geometry import Point, box

    repere, _ = calibration()
    cx, cy, rayon_ext, rayon_int = anneau_de_portee(repere)
    axes = np.array([repere["x"], repere["y"], repere["z"]])          # lignes = axes de la palette
    c = axes @ (np.array([cx, cy, repere["origine"][2]]) - np.array(repere["origine"], dtype=float))
    centre = Point(c[0], c[1])
    anneau = centre.buffer(rayon_ext, quad_segs=64).difference(centre.buffer(rayon_int, quad_segs=64))
    return box(0, 0, CONFIG["palette"]["longueur"], CONFIG["palette"]["largeur"]).intersection(anneau)


def portee(repere):
    """Limites et orientation du robot, dans le repère du ROBOT (mm), au niveau de la palette :
    zone où il amène la buse verticale (hauteurs d'impression et d'approche), partie de la
    palette hors de portée, cercle de portée maximale, directions du nord."""
    from shapely.geometry import Point, Polygon

    z_plan = repere["origine"][2]            # hauteur du dessus de la palette (repère robot)
    cx, cy, rayon_ext, rayon_int = anneau_de_portee(repere)
    centre = Point(cx, cy)
    zone = centre.buffer(rayon_ext, quad_segs=64).difference(centre.buffer(rayon_int, quad_segs=64))

    # la palette dans le repère du robot, et sa partie hors de portée
    lx, ly = CONFIG["palette"]["longueur"], CONFIG["palette"]["largeur"]
    coins = [vers_robot(repere, (x, y, 0))[:2] for x, y in ((0, 0), (lx, 0), (lx, ly), (0, ly))]
    palette = Polygon(coins)
    hors = palette.difference(zone)

    nord = math.radians(CONFIG["robot"].get("nord", 90.0))
    return {
        "zone": formes(zone),
        "centre": [round(cx, 1), round(cy, 1)],
        "rayon_ext": round(rayon_ext),
        "rayon_int": round(rayon_int),
        "hors_palette": formes(hors),
        "atteignable": round(100 * (1 - hors.area / palette.area)),
        "z": round(z_plan, 1),
        "portee_max": PORTEE_MAX,
        "nord": [round(math.cos(nord), 6), round(math.sin(nord), 6)],
    }


def portee_robot():
    """Limites et orientation du robot pour la calibration en cours (texte JSON)."""
    return json.dumps(portee(calibration()[0]))


def placement(reglages_json):
    """Mode enseignant : place la palette (x, y, z en mm, rotation en degrés, repère du robot),
    ou revient à la calibration de simulation si reglages_json est vide.
    Renvoie la zone atteignable et les 3 points à recopier dans config/cellule.toml."""
    reglages = json.loads(reglages_json or "{}")
    _placement.clear()
    if reglages:
        _placement.update(points_placement(reglages["x"], reglages["y"], reglages["z"], reglages["rotation"]))
    repere, simulation = calibration()
    p = portee(repere)
    c = _placement or CONFIG["calibration_simulation"]
    return json.dumps({
        "portee": p,
        "repere": {k: [round(float(v), 6) for v in repere[k]] for k in ("origine", "x", "y", "z")},
        "atteignable": p["atteignable"],
        "calibration": {k: [round(v, 1) for v in c[k]] for k in ("origine", "grand_cote", "petit_cote")},
        "simulation": simulation,
    })


def reglages_impression():
    """Réglages d'impression, avec la hauteur de buse provisoire si elle n'est pas fixée."""
    imp = dict(CONFIG["impression"])
    imp["vitesse"] = _dernier.get("vitesse", imp["vitesse"])     # vitesse choisie dans l'aperçu
    # les déplacements à vide ne vont jamais moins vite que l'impression
    imp["vitesse_deplacement"] = max(imp["vitesse_deplacement"], imp["vitesse"])
    if not imp["hauteur_buse"]:
        # la hauteur de couche choisie dans l'aperçu (dernier calcul), sinon celle de la config
        imp["hauteur_buse"] = _dernier.get("amp", BETON["hauteur_couche"])
    return imp


ATTENTE_ANIMATION = 3.0   # s : l'animation du robot marque chaque pause par un arrêt de 3 s
DUREE_TOUR_ANIMATION = 6.0   # s : dans l'animation, la tour d'une pause se construit en 6 s ; sur le
                             # robot, elle monte à la vitesse d'impression tant que la pause dure


def messages_de_pause(d):
    """(place dans le parcours, message sur la tablette) : départ, ligne de réglage du débit,
    chaque pause, fin."""
    noms = d.get("noms") or []
    r = d["resultat"]
    sortie = []
    reglage = r.get("reglage_debit")
    if r.get("depart"):
        sortie.append((r["depart"]["indice"], "Depart : la buse est a cote du dessin. Demarrer la pompe ; quand "
                                              "le beton coule regulierement, appuyer sur Continuer."
                       + (" La buse imprime d'abord la ligne de reglage du debit (%s en zigzag)."
                          % longueur_texte(reglage["longueur"]) if reglage else "")))
    if reglage:
        sortie.append((reglage["indice"], "Ligne de reglage du debit finie : le cordon doit faire %g mm de large. "
                                          "Regler le debit de la pompe si besoin, puis appuyer sur Continuer "
                                          "pour imprimer le dessin."
                       % d.get("largeur", BETON["largeur_cordon"])))
    for numero, p in enumerate(d["resultat"].get("pauses", []), 1):
        calque = noms[p["calque"]] if p["calque"] < len(noms) else str(p["calque"] + 1)
        if p.get("tour"):
            sortie.append((p["indice"], "Pause %d, apres le calque '%s' (couche %d). Le beton continue de couler : "
                                        "la buse construit une tour a cote du dessin (%g cm au plus, puis elle "
                                        "attend au-dessus : couper la pompe a la main si besoin). Appuyer sur "
                                        "Continuer pour reprendre."
                           % (numero, calque, p["couche"], TOUR_HAUTEUR_MAX / 10)))
        else:
            sortie.append((p["indice"], "Pause %d, apres le calque '%s' (couche %d). Le beton continue de couler : "
                                        "couper la pompe a la main si besoin. Appuyer sur Continuer pour reprendre."
                           % (numero, calque, p["couche"])))
    if r.get("fin"):
        sortie.append((r["fin"]["indice"], "Fin de l'impression : la buse est a cote du dessin. Couper la pompe, "
                                           "puis appuyer sur Continuer : la buse revient ensuite sur le zero "
                                           "(coin (0, 0) du plateau), au contact."))
    return sortie


def tours_de_pause(d):
    """Tours des pauses pour le programme du robot : {place dans le parcours: {"centre", "rayon",
    "pas", "hauteur_max"}}."""
    return {p["indice"]: dict(p["tour"], hauteur_max=TOUR_HAUTEUR_MAX)
            for p in d["resultat"].get("pauses", []) if p.get("tour")}


def trajet_apres_tour(trajet, attente, levee):
    """Trajet buse levée d'une pause avec tour, pour l'aperçu : la buse monte au-dessus de la
    tour (la plus haute : la pause dure) au point d'attente, puis repart de là et redescend en
    pente jusqu'à l'entrée du calque suivant."""
    i = min(range(len(trajet)), key=lambda k: math.dist(trajet[k][:2], attente[:2]))
    haut = max(trajet[i][2], TOUR_HAUTEUR_MAX + levee)
    return list(trajet[:i + 1]) + apres_la_tour(trajet[i:], haut)


def chemin_avec_tours(path, tours, levee, vides):
    """Le parcours avec la tour de chaque pause, la plus haute (la pause dure) : comme le robot,
    la buse va au bord de la tour, descend sur la palette, monte en spirale, remonte de 'levee'
    au-dessus, va au-dessus du centre, puis repart de là et redescend en pente jusqu'à l'entrée
    du calque suivant (vides[k] : la buse arrive au point path[k] buse levée).
    Renvoie (chemin, vides du chemin, helices, leves, attentes) : les points de la spirale, ceux
    des trajets buse levée ajoutés ou relevés, et le point où la buse attend « Continuer »
    (au-dessus de chaque tour)."""
    chemin, vides_chemin, helices, leves, attentes = list(path), list(vides), [], [], []
    for indice in sorted(tours, reverse=True):      # de la fin au début : les indices restent bons
        t = tours[indice]
        za = path[indice][2]
        helice = tour_complete(t["centre"], t["rayon"], t["pas"])
        haut = max(za, helice[-1][2] + levee)
        bord = (helice[0][0], helice[0][1], za)
        dessus = [(helice[-1][0], helice[-1][1], haut), (t["centre"][0], t["centre"][1], haut)]
        # la descente qui suit part du haut de la tour, jusqu'à l'entrée du calque suivant
        fin = indice
        while fin + 1 < len(path) and vides[fin + 1]:
            fin += 1
        descente = apres_la_tour(path[indice:fin + 1], haut)[1:]
        chemin[indice + 1:fin + 1] = descente
        leves += descente[:-1]          # l'entrée du calque : le cordon y commence
        chemin[indice + 1:indice + 1] = [bord] + helice + dessus
        vides_chemin[indice + 1:indice + 1] = [True, True] + [False] * (len(helice) - 1) + [True, True]
        helices.append(helice)
        leves += [bord] + dessus
        attentes.append(dessus[-1])
    return chemin, vides_chemin, helices, leves, attentes


def programme_robot(d):
    """Texte URScript du dernier calcul."""
    repere, simulation = calibration()
    imp = reglages_impression()
    entete = [d["titre"]]
    if not CONFIG["impression"]["hauteur_buse"]:
        entete.append("PROVISOIRE : hauteur de la buse = hauteur de couche (%g mm)" % imp["hauteur_buse"])
    choisis = {"largeur_cordon": d.get("largeur", BETON["largeur_cordon"]), "hauteur_couche": d["amp"]}
    for nom in PROVISOIRES:
        entete.append("PROVISOIRE : %s = %g mm" % (nom, choisis.get(nom, BETON[nom])))
    entete.append("A MESURER : masse de la buse (%g kg declares)" % CONFIG["outil"]["masse_kg"])
    entete.append("A MESURER : pointe de la buse (TCP) a x %g, y %g, z %g mm de la bride"
                  % tuple(CONFIG["outil"]["tcp"][:3]))
    if simulation:
        entete.append("SIMULATION : sens des axes et coin (0, 0) prevu d'apres la disposition de l'apercu "
                      "(config/cellule.toml) ; le zero est pris a la buse au lancement")
    if repere["defaut_angle"] > 2:
        entete.append("ATTENTION : les cotes releves font %.1f degres d'ecart avec l'equerre"
                      % repere["defaut_angle"])
    if not CONFIG["extrusion"]["active"]:
        entete.append("Extrusion desactivee : la buse suit le chemin sans pomper")
    reglages = {"outil": CONFIG["outil"], "impression": imp, "extrusion": CONFIG["extrusion"]}
    return urscript.generer(d["resultat"]["path"] or [], repere, reglages, entete,
                            pauses=messages_de_pause(d), tours=tours_de_pause(d), vides=d["resultat"]["vide"])


def arrets_maquette(d):
    """Arrêts de la maquette (clic sur l'écran du WASP) : départ, ligne de réglage du débit,
    chaque pause, fin."""
    noms = d.get("noms") or []
    r = d["resultat"]
    arrets = []
    if r.get("depart"):
        arrets.append((r["depart"]["indice"], "Lancer extrusion",
                       "Depart : lancer l'extrusion sur le boitier ; quand l'argile coule, cliquer"))
    if r.get("reglage_debit"):
        arrets.append((r["reglage_debit"]["indice"], "Reglage : cliquer",
                       "Ligne de reglage du debit finie : regler le debit du boitier si besoin, puis cliquer"))
    for numero, p in enumerate(r.get("pauses", []), 1):
        calque = noms[p["calque"]] if p["calque"] < len(noms) else str(p["calque"] + 1)
        arrets.append((p["indice"], "Pause %d : cliquer" % numero,
                       "Pause %d apres le calque %s (couche %d) : l'extrusion continue ; cliquer pour reprendre"
                       % (numero, calque, p["couche"])))
    if r.get("fin"):
        arrets.append((r["fin"]["indice"], "Couper extrusion", "Fin : couper l'extrusion sur le boitier, puis cliquer"))
    return arrets


def maquette(largeur_essai):
    """Rapport et taille de la maquette pour un cordon d'essai donné (texte JSON)."""
    if not _dernier:
        return json.dumps({"erreur": "Lancer d'abord un calcul."})
    try:
        largeur_essai = float(largeur_essai)
        k = gcode.echelle(_dernier["largeur"], largeur_essai)
    except (ValueError, TypeError):
        return json.dumps({"erreur": "Largeur d'essai incorrecte."})
    m = CONFIG["wasp"]
    path = _dernier["resultat"]["path"] or [(0, 0, 0)]
    points, k, hb = gcode.reduire(path, m, _dernier["largeur"], _dernier["amp"], largeur_essai, _dernier["palette"])
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    tient = max(math.hypot(x, y) for x, y in zip(xs, ys)) <= gcode.rayon_utile(m) \
        and max(p[2] for p in points) + m["hauteur_approche"] <= m["hauteur"]
    longueur = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    return json.dumps({"rapport": round(1 / k, 2), "taille": [round(max(xs) - min(xs)), round(max(ys) - min(ys))],
                       "hauteur_couche": round(_dernier["amp"] * k, 2), "tient": tient,
                       "essai_max": round(gcode.essai_maximal(path, m, _dernier["largeur"], _dernier["palette"]), 2),
                       "plateau": m["diametre_plateau"],
                       "vitesse": m["vitesse"], "duree": round(longueur / m["vitesse"])})


def nom_pour_le_robot(nom):
    """Nom de fichier lisible par la tablette du robot : lettres sans accents, chiffres, _ et -."""
    nom = unicodedata.normalize("NFKD", nom).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9_-]+", "_", nom).strip("_") or "dessin"


def version_du_programme(texte):
    """Version d'un programme du robot : 6 caractères tirés de son contenu, ajoutés à son nom. Elle
    change dès que le programme change : la tablette ne peut pas reprendre une ancienne version
    qui porterait le même nom (sur le robot, le .urp et le .script qu'il appelle restaient
    « test_axes » d'une version à l'autre et l'ancienne était rejouée)."""
    return hashlib.sha1(texte.encode("utf-8")).hexdigest()[:6]


def exporter(format_fichier, options_json="{}"):
    """Fichier du dernier calcul : DXF, SVG, programme du robot (urp : à ouvrir sur la tablette ;
    script : URScript seul) ou G-code. Renvoie {"nom": ..., "texte": ...} ou {"erreur": ...}."""
    if not _dernier:
        return json.dumps({"erreur": "Rien à exporter : lancer d'abord un calcul."})
    d = _dernier
    options = json.loads(options_json or "{}")
    if format_fichier in ("script", "urp"):
        nom = "trame_" + nom_pour_le_robot(d["nom_export"])
        version = CONFIG["robot"]["polyscope"]
        if format_fichier == "urp" and not version.startswith("3."):
            return json.dumps({"erreur": "Le fichier .urp n'est préparé que pour le logiciel 3.x (robots "
                                         "CB3) ; utiliser le programme URScript (.script)."})
        try:
            texte = programme_robot(d)
        except ValueError as e:
            return json.dumps({"erreur": str(e)})
        nom += "_" + version_du_programme(texte)
        if format_fichier == "urp":
            texte = urscript.programme_urp(nom, texte, version)
        return json.dumps({"nom": "%s.%s" % (nom, format_fichier), "texte": texte})
    if format_fichier == "gcode":
        entete = [d["titre"]]
        essai = float(options.get("largeur_essai", CONFIG["wasp"]["largeur_cordon_essai"]))
        try:
            texte = gcode.generer(d["resultat"]["path"] or [], CONFIG["wasp"], d["largeur"], d["amp"],
                                  essai, d["palette"], entete, arrets_maquette(d), d["resultat"]["vide"])
        except ValueError as e:
            return json.dumps({"erreur": str(e)})
    elif format_fichier == "dxf":
        texte = exporter_dxf(d["resultat"], d["palette"], d.get("noms"))
    elif format_fichier == "svg":
        texte = exporter_svg(d["resultat"], d["palette"], d["amp"], d.get("noms"))
    else:
        return json.dumps({"erreur": "Format inconnu : %s" % format_fichier})
    return json.dumps({"nom": "trame_%s.%s" % (d["nom_export"], format_fichier), "texte": texte})


def bras_au_zero(repere, orientation, tcp_inverse):
    """Angles du bras quand la pointe de la buse est sur le zéro du dessin, au lancement : la
    solution la plus proche de la position habituelle du bras (config, [robot] configuration_bras).
    Le vrai robot garde la position où on l'a amené à la main, et ses mouvements suivants restent
    dans cette façon de plier le bras (épaule du même côté, coude en haut)."""
    reference = [math.radians(a) for a in CONFIG["robot"]["configuration_bras"]]
    T = np.eye(4)
    T[:3, :3] = orientation
    T[:3, 3] = [v / 1000 for v in vers_robot(repere, (0.0, 0.0, 0.0))]
    solutions = cinematique.inverse(T @ tcp_inverse)
    if not solutions:
        return reference

    def ecart_de_forme(solution):
        # forme du bras : les 5 premières articulations ; le dernier poignet ne fait que tourner
        # la buse sur elle-même (une buse tournée autrement ne doit pas faire changer de forme)
        return max(abs(math.atan2(math.sin(solution[i] - reference[i]), math.cos(solution[i] - reference[i])))
                   for i in range(5))

    return cinematique.plus_proche([min(solutions, key=ecart_de_forme)], reference)


def modele_robot():
    """Modèle du bras (config/cellule.toml) : l'aperçu charge ses maillages."""
    return json.dumps({"modele": CONFIG["robot"]["modele"]})


def robot():
    """Mouvement du bras pour le dernier calcul : angles des articulations à chaque point du
    programme (approche et dégagement compris), temps, et position du robot vue de la palette."""
    if not _dernier:
        return json.dumps({"erreur": "Lancer d'abord un calcul."})
    d = _dernier
    repere, simulation = calibration()
    imp = reglages_impression()
    outil = CONFIG["outil"]
    hb, h = imp["hauteur_buse"], imp["hauteur_approche"]
    # les tours des pauses, à leur plus grande hauteur
    chemin, vides, helices, leves_tours, attentes_tours = chemin_avec_tours(
        d["resultat"]["path"] or [], tours_de_pause(d), h, d["resultat"]["vide"])
    points = urscript.preparer_points(chemin, hb, imp["longueur_max_segment"])
    if len(points) < 2:
        return json.dumps({"erreur": "Rien à imprimer."})
    premier, dernier = points[0], points[-1]
    tous = [(premier[0], premier[1], premier[2] + h)] + points + [(dernier[0], dernier[1], dernier[2] + h)]

    # pose de la bride pour chaque point : buse verticale, dans le repère du robot (m)
    R = np.array(urscript.buse_dans_base(outil.get("rotation_z", 0.0))).T
    tcp = cinematique.matrice_pose([v / 1000 for v in outil["tcp"][:3]] + list(outil["tcp"][3:]))
    tcp_inverse = np.linalg.inv(tcp)
    poses = []
    for p in tous:
        T = np.eye(4)
        T[:3, :3] = R
        T[:3, 3] = [v / 1000 for v in vers_robot(repere, p)]
        poses.append(T @ tcp_inverse)
    angles, hors_portee = cinematique.trajectoire(poses, bras_au_zero(repere, R, tcp_inverse))

    # alertes : repère du robot (mm) -> repère palette
    Rp = np.array([repere["x"], repere["y"], repere["z"]])      # lignes = axes de la palette
    vers_palette = np.eye(4)
    vers_palette[:3, :3] = Rp
    vers_palette[:3, 3] = -Rp @ np.array(repere["origine"])
    liste_alertes = alertes.analyser(angles, hors_portee, tous, tcp, vers_palette,
                                     (CONFIG["palette"]["longueur"], CONFIG["palette"]["largeur"]))

    # série de chaque point (pour déposer le cordon avec la bonne couleur) ; ligne de réglage
    # du débit : série -2 ; tours des pauses : série -3
    serie_de = {}
    reglage = d["resultat"].get("reglage_debit")
    for p in (reglage["ligne"] if reglage else []):
        serie_de.setdefault((round(p[0], 2), round(p[1], 2)), -2)
    for p in (p for helice in helices for p in helice):
        serie_de.setdefault((round(p[0], 2), round(p[1], 2)), -3)
    for i, serie in enumerate(d["resultat"]["waves"]):
        for poly in serie:
            for p in poly:
                serie_de.setdefault((round(p[0], 2), round(p[1], 2)), i)
    # déplacements à vide des pauses : série -1 (aucun cordon déposé)
    leves = [dep[1:-1] for dep in d["resultat"].get("deplacements", [])]
    if reglage:
        leves.append(reglage["trajet"][1:-1])
    if d["resultat"].get("depart"):
        leves.append(d["resultat"]["depart"]["trajet"][:-1])   # levée dès le point d'attente
    if d["resultat"].get("fin"):
        leves.append(d["resultat"]["fin"]["trajet"][1:])       # levée jusqu'au point d'attente
    leves.append(leves_tours)                                   # autour et au-dessus des tours
    a_vide = {(round(q[0], 2), round(q[1], 2), round(q[2] + hb, 2)) for leve in leves for q in leve}
    series, courant = [], 0
    for k, p in enumerate(tous):
        # une longue descente buse levée (au-dessus d'une tour) est coupée en plusieurs points :
        # ils restent à vide jusqu'au point où la buse se pose
        descend = k + 1 < len(tous) and math.dist(p[:2], tous[k + 1][:2]) < 0.01 and p[2] > tous[k + 1][2] + 0.01
        if (round(p[0], 2), round(p[1], 2), round(p[2], 2)) in a_vide or (courant == -1 and descend):
            courant = -1
        else:
            courant = serie_de.get((round(p[0], 2), round(p[1], 2)), courant)
        series.append(courant)

    # temps de passage (s) : déplacements à vide (approche, dégagement, buse levée, y compris
    # l'arrivée en pente à l'entrée d'un calque) à leur vitesse, le reste à la vitesse d'impression ;
    # l'animation s'arrête un moment à chaque point d'attente (au-dessus de la tour, s'il y en a une)
    bouts = [d["resultat"][b] for b in ("depart", "reglage_debit", "fin") if d["resultat"].get(b)]
    sans_tour = [p["point"] for p in d["resultat"].get("pauses", []) if not p.get("tour")]
    attentes = {(round(p[0], 2), round(p[1], 2), round(p[2] + hb, 2))
                for p in sans_tour + [b["point"] for b in bouts] + attentes_tours}
    arrivees_a_vide = {(round(p[0], 2), round(p[1], 2), round(p[2] + hb, 2)) for p, v in zip(chemin, vides) if v}
    # la tour d'une pause (série -3) : accélérée, elle se construit en DUREE_TOUR_ANIMATION
    longueur_tour = sum(math.dist(a, b) for a, b in zip(helices[0], helices[0][1:])) if helices else 0.0
    temps = [0.0]
    for k in range(1, len(tous)):
        if k in (1, len(tous) - 1) or series[k] == -1 or tuple(round(c, 2) for c in tous[k]) in arrivees_a_vide:
            v = imp["vitesse_deplacement"]
        elif series[k] == -3:
            v = longueur_tour / DUREE_TOUR_ANIMATION
        else:
            v = imp["vitesse"]
        arret = ATTENTE_ANIMATION if tuple(round(c, 2) for c in tous[k]) in attentes else 0.0
        temps.append(temps[-1] + math.dist(tous[k - 1], tous[k]) / v + arret)

    # virages où la buse doit ralentir (le cordon y serait plus épais)
    liste_alertes.append(alertes.ralentissements(tous, [s != -1 for s in series], imp["vitesse"],
                                                 imp["acceleration"], imp["rayon_raccord"],
                                                 d.get("largeur", BETON["largeur_cordon"])))

    # position du robot vue depuis la palette (inverse du repère de la palette)
    base = vers_palette[:3, 3]
    return json.dumps({
        "base": {"position": [round(v, 2) for v in base], "rotation": np.round(Rp, 6).tolist()},
        # repère de la palette dans celui du robot (mm) : l'aperçu y place la palette
        "repere": {k: [round(float(v), 6) for v in repere[k]] for k in ("origine", "x", "y", "z")},
        "tcp": outil["tcp"],
        "points": [[round(p[0], 2), round(p[1], 2), round(p[2] - hb, 2)] for p in tous],
        "series": series,
        "angles": [[round(v, 5) for v in q] for q in angles],
        "temps": [round(t, 3) for t in temps],
        "hors_portee": hors_portee,
        "alertes": [dict(a, points=[[round(v, 1) for v in p] for p in a["points"]]) for a in liste_alertes],
        "simulation": simulation,
    })


def verifier():
    """Vérification de l'étape 2 : versions trouvées et un petit calcul shapely."""
    import ezdxf
    import shapely
    import svgelements
    from shapely.geometry import LineString

    # deux lignes qui se croisent au point (50, 50)
    a = LineString([(0, 0), (100, 100)])
    b = LineString([(0, 100), (100, 0)])
    croisement = a.intersection(b)

    return json.dumps({
        "ok": True,
        "python": sys.version.split()[0],
        "shapely": shapely.__version__,
        "ezdxf": ezdxf.__version__,
        "svgelements": svgelements.SVGELEMENTS_VERSION,
        "croisement": [croisement.x, croisement.y],
    })
