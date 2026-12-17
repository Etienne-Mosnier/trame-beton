"""Génération du programme URScript (UR10 CB3, PolyScope 3.15 ; fonctions aussi présentes en 5.x).

Principes (CDC §9) :
- poses cartésiennes dans le repère de la palette : pose_trans(palette, p[...]), buse verticale ;
  le contrôleur calcule lui-même les angles des articulations ;
- mouvements linéaires raccordés (movep) à vitesse constante ; on ne redécoupe PAS le chemin
  à pas constant (les sommets des bosses sont gardés) ; aucun point aligné : le contrôleur du CB3
  refusait le raccord qui suit un point où le chemin ne tourne pas (sans_points_alignes) ;
- structure reprise du programme d'Établi (UR5e : 85 000 movep, fluide et fidèle à la courbe) :
  les mouvements sont rangés dans des blocs (fonctions bloc_1, bloc_2…) de 500 lignes au plus,
  appelés l'un après l'autre ; les valeurs utilisées dans les blocs (palette, A, V, VA, VD,
  haut_tour) sont déclarées « global » pour y être lisibles ;
- déplacements à vide (buse levée : montée, trajet, descente en pente vers le calque suivant) à
  la vitesse VD, plus rapide que l'impression : le béton qui coule pendant ces trajets n'est pas
  un cordon, moins il y en a, mieux c'est ;
- approche au-dessus du premier point, descente, extrusion, impression, arrêt, dégagement, puis
  retour au zéro (au contact du coin (0, 0), comme au lancement) ;
- pauses : le robot s'arrête au point d'attente (à côté du dessin) et attend que quelqu'un
  appuie sur « Continuer » sur la tablette. L'extrusion est continue : le programme ne coupe pas
  la pompe, le béton coule pendant la pause (le message le rappelle).
- tour d'une pause : pendant que le message attend « Continuer » (dans un fil à part,
  attendre_continuer), la buse construit avec le béton qui coule une tour spiralée à côté du
  dessin, jusqu'à ce que l'on appuie (ou jusqu'à sa hauteur maximale : elle attend alors
  au-dessus). Elle repart du haut de la tour et redescend en pente jusqu'à l'entrée du calque
  suivant, où elle arrive à hauteur de cordon (haut_tour, connue à la fin de la pause seulement).

Le texte généré est en ASCII (sans accents) par prudence pour le contrôleur.
VALIDER DANS URSIM AVANT TOUT PASSAGE SUR LE ROBOT.
"""

import math
import unicodedata

from trame.moteur.deplacements import TOUR_SEGMENTS
from trame.robot.calibration import pose_ur, vecteur_rotation

# Écart en dessous duquel deux points consécutifs n'en font qu'un (mm).
ECART_MIN = 0.05
# Lignes au plus par bloc du programme (comme le programme d'Établi, fluide sur un UR5e).
LIGNES_PAR_BLOC = 500
# Au lancement, un zéro pris à plus de 20 cm du coin (0, 0) prévu par l'aperçu fait afficher un
# avertissement : la portée du robot n'a été vérifiée que pour la position prévue (mm).
ECART_ZERO_MAX = 200.0
# Au lancement, la buse garde l'orientation donnée à la main ; si elle penche de plus de cet angle
# (degrés), un avertissement : la surface de la bride doit être parallèle au plateau.
PENTE_BUSE_MAX = 3.0


def ascii(texte):
    """Retire les accents : « répété » -> « repete »."""
    return unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode("ascii")


def nombre(v, chiffres=5):
    """Nombre URScript, toujours avec un point décimal (jamais une division entière)."""
    texte = "%.*f" % (chiffres, v)
    return "0.0" if texte.lstrip("-").strip("0.") == "" else texte


def pose(valeurs):
    return "p[%s]" % ", ".join(nombre(v) for v in valeurs)


def preparer_points(path, hauteur_buse, longueur_max):
    """Points du chemin en mm, remontés de hauteur_buse, sans doublons, segments trop longs coupés."""
    points = []
    for p in path:
        q = (p[0], p[1], (p[2] if len(p) > 2 else 0.0) + hauteur_buse)
        if points and math.dist(points[-1], q) < ECART_MIN:
            continue
        if points and longueur_max > 0:
            d = math.dist(points[-1], q)
            n = math.ceil(d / longueur_max)
            a = points[-1]
            for k in range(1, n):
                points.append(tuple(a[m] + (q[m] - a[m]) * k / n for m in range(3)))
        points.append(q)
    return points


def distance_au_segment(q, a, b):
    """Distance (mm) du point q au segment [a, b]."""
    ab = [b[m] - a[m] for m in range(3)]
    longueur2 = sum(c * c for c in ab)
    if longueur2 == 0:
        return math.dist(q, a)
    t = sum((q[m] - a[m]) * ab[m] for m in range(3)) / longueur2
    t = max(0.0, min(1.0, t))
    return math.dist(q, [a[m] + t * ab[m] for m in range(3)])


def sans_points_alignes(points, ecart=ECART_MIN):
    """Retire les points où le chemin ne tourne pas (à moins de ecart mm de la ligne droite qui les
    saute) : les points ajoutés dans les segments trop longs, ou ceux d'une ligne droite du dessin.
    Le chemin reste le même. Sur le robot (UR10, CB3), le raccord qui suivait un tel point était
    refusé (« movep : rayon de raccord trop petit », C171A10) ; le programme d'Établi, fluide, n'en
    avait aucun. Le premier et le dernier point sont gardés."""
    if len(points) < 3:
        return list(points)
    gardes = [points[0]]
    for k in range(1, len(points) - 1):
        if distance_au_segment(points[k], gardes[-1], points[k + 1]) >= ecart:
            gardes.append(points[k])
    gardes.append(points[-1])
    return gardes


def rayons_arrondi(points, rayon):
    """Rayon de raccord de chaque point (mm) : le même partout (choix de l'enseignant,
    2026-12-11), 0 au premier et au dernier. Il n'est plus réduit sur les segments courts : là où
    un segment est plus court que deux rayons, les deux arrondis se chevauchent (à valider dans
    URSim)."""
    rayons = [0.0] * len(points)
    for k in range(1, len(points) - 1):
        rayons[k] = rayon
    return rayons


def buse_dans_base(rotation_z):
    """Colonnes de la matrice d'orientation de la buse dans le repère du robot : verticale,
    pointe en bas, tournée de rotation_z degrés autour de la verticale (0 = comme le .ghx)."""
    t = math.radians(rotation_z)
    c, s = math.cos(t), math.sin(t)
    # Rz(t) · Rx(180°)
    return [[c, s, 0.0], [s, -c, 0.0], [0.0, 0.0, -1.0]]


def orientation_buse(rotation_z, repere):
    """Vecteur rotation de la buse exprimé dans le repère de la palette (pour pose_trans) :
    la même orientation par rapport au robot, où que soit la palette."""
    colonnes = buse_dans_base(rotation_z)
    axes = [repere["x"], repere["y"], repere["z"]]
    # chaque colonne exprimée dans le repère palette : produit scalaire avec les axes de la palette
    dans_palette = [[sum(axe[i] * col[i] for i in range(3)) for axe in axes] for col in colonnes]
    return vecteur_rotation(dans_palette)


def fonctions_extrusion(extrusion):
    """Fonctions extrusion_on() / extrusion_off() selon config/cellule.toml."""
    if not extrusion["active"]:
        return [
            "  def extrusion_on():",
            "    # extrusion desactivee (config/cellule.toml : extrusion.active = false)",
            '    textmsg("extrusion_on (desactivee)")',
            "  end",
            "  def extrusion_off():",
            '    textmsg("extrusion_off (desactivee)")',
            "  end",
        ]
    sortie = int(extrusion["sortie"])
    if sortie < 0:
        raise ValueError("Extrusion activée mais sans numéro de sortie (config/cellule.toml).")
    if extrusion["type"] == "digitale":
        marche, arret = ("set_standard_digital_out(%d, True)" % sortie,
                         "set_standard_digital_out(%d, False)" % sortie)
    elif extrusion["type"] == "analogique":
        marche = "set_standard_analog_out(%d, %s)" % (sortie, nombre(extrusion["valeur_analogique"], 3))
        arret = "set_standard_analog_out(%d, 0.0)" % sortie
    else:
        raise ValueError("Type d'extrusion inconnu : « %s » (digitale ou analogique)." % extrusion["type"])
    return [
        "  def extrusion_on():",
        "    " + marche,
        "    sleep(%s)" % nombre(extrusion["delai_depart"], 2),
        "  end",
        "  def extrusion_off():",
        "    " + arret,
        "    sleep(%s)" % nombre(extrusion["delai_arret"], 2),
        "  end",
    ]


def texte(message):
    """Texte entre guillemets pour le programme : sans accents ni guillemets doubles."""
    return '"%s"' % ascii(message).replace('"', "'")


def fil_continuer():
    """Le fil qui attend « Continuer » pendant que la buse construit une tour : le message
    bloque ce fil seulement, le robot continue de bouger ; on y répond en appuyant."""
    return ["  global continuer = False",
            '  global question = ""',
            '  global titre = ""',
            "  thread attendre_continuer():",
            "    popup(question, title=titre, blocking=True)",
            "    global continuer = True",
            "  end"]


def lignes_de_tour(numero, message, tour, attente, hauteur_buse, levee):
    """Pause avec tour : le message s'affiche (fil attendre_continuer) ; pendant ce temps, la buse
    va au bord de la tour, descend sur la palette et monte en spirale ('pas' mm par tour) tant
    que l'on n'a pas appuyé sur « Continuer », jusqu'à tour["hauteur_max"] au plus. Elle remonte
    ensuite de 'levee' au-dessus de la tour (haut_tour, jamais plus bas que le point d'attente) et
    attend au-dessus de son centre.
    tour : {"centre": (x, y), "rayon", "pas", "hauteur_max"} en mm ; attente : point d'attente
    (buse comprise). Renvoie les lignes URScript."""
    cx, cy = tour["centre"]
    r, za = tour["rayon"], attente[2]
    bord = "%.2f + %s * cos(angle_tour), %.2f + %s * sin(angle_tour)" % (cx, nombre(r, 2), cy, nombre(r, 2))
    return [
        "  # pause %d : tour spiralee avec le beton qui coule, pendant que le message attend Continuer" % numero,
        '  textmsg("trame-beton : pause %d, tour")' % numero,
        "  global question = %s" % texte(message),
        '  global titre = "trame-beton : pause %d"' % numero,
        "  global continuer = False",
        "  fil = run attendre_continuer()",
        "  movel(pt(%.2f, %.2f, %.2f), a=A, v=VD)" % (cx + r, cy, za),
        "  movel(pt(%.2f, %.2f, %.2f), a=A, v=VD)" % (cx + r, cy, hauteur_buse),
        "  angle_tour = 0.0",
        "  z_tour = %s" % nombre(hauteur_buse, 2),
        "  while (not continuer) and (z_tour < %s):" % nombre(hauteur_buse + tour["hauteur_max"], 2),
        "    angle_tour = angle_tour + %s" % nombre(2 * math.pi / TOUR_SEGMENTS, 6),
        "    z_tour = z_tour + %s" % nombre(tour["pas"] / TOUR_SEGMENTS, 5),
        "    movep(pt(%s, z_tour), a=A, v=V, r=0.002)" % bord,
        "  end",
        "  global haut_tour = z_tour + %s" % nombre(levee, 2),
        "  if haut_tour < %s:" % nombre(za, 2),
        "    global haut_tour = %s" % nombre(za, 2),
        "  end",
        "  movel(pt(%s, haut_tour), a=A, v=VD)" % bord,
        "  movel(pt(%.2f, %.2f, haut_tour), a=A, v=VD)" % (cx, cy),
        "  while not continuer:",
        "    sync()",
        "  end",
        "  join fil",
        '  textmsg("trame-beton : reprise")',
    ]


def programme_urp(nom, script, version):
    """Programme PolyScope 3.x (fichier .urp) qui contient tout le script, construit comme celui
    d'Établi : le robot l'ouvre avec « Charger le programme ». Un seul nœud Script, en mode
    fichier, dont le contenu est gardé dans le programme (cachedContents) ; le nom du fichier
    .script est noté à côté. nom : nom du programme, sans extension ; version : logiciel du robot
    (« 3.15.8 »).
    Installation : celle du robot, « ../default », comptée depuis le dossier du .urp : le .urp est
    lu à la racine de la clé USB, que le CB3 monte dans /programs/usbdisk, et l'installation du
    robot est /programs/default.installation, un dossier plus haut. Vérifié sur le vrai robot
    (2026-12-04) : un .urp en « ../default » se charge depuis la clé ; en « default », la tablette
    cherche l'installation sur la clé et refuse le programme (« fichier d'installation
    introuvable ») en gardant le programme déjà chargé. Dans URSim : mettre le .urp dans un
    sous-dossier de programs."""
    contenu = script.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return "\n".join([
        '<URProgram name="%s" installation="default" installationRelativePath="../default" '
        'createdIn="%s" lastSavedIn="%s">' % (nom, version, version),
        "  <children>",
        '    <MainProgram runOnlyOnce="true" InitVariablesNode="false">',
        "      <children>",
        '        <Script type="File">',
        "          <cachedContents>%s</cachedContents>" % contenu,
        "          <file>%s.script</file>" % nom,
        "        </Script>",
        "      </children>",
        "    </MainProgram>",
        "  </children>",
        "</URProgram>",
        "",
    ])


def prise_du_zero(montee):
    """Fonction prendre_le_zero(), comme G92 en G-code : avant de lancer, la pointe de la buse a
    été amenée à la main (au pendant) sur le coin (0, 0) du plateau, au contact. Ce point devient
    le zéro du dessin en x, y et z ; les axes gardent le sens de la cellule (repère de la palette).
    La buse garde l'orientation donnée à la main pendant tout le programme (le poignet ne tourne
    pas : test des axes sur le vrai robot, 2026-12-04) ; si elle penche de plus de PENTE_BUSE_MAX,
    un message prévient. Si ce zéro est à plus de ECART_ZERO_MAX du coin prévu par l'aperçu, un
    message prévient (Continuer ou arrêter le programme). Puis la buse remonte à la verticale de
    'montee' mm : la garde en Z, pas plus ; au coin (0, 0), le bras est presque tendu et la buse ne
    peut y monter que de 15 cm environ (UR10 de la cellule, relevé du 2026-12-04)."""
    message = ("Le zero (pointe de la buse) est a plus de %g cm du coin (0, 0) prevu dans l'apercu : la "
               "portee du robot n'a pas ete verifiee ici. Continuer seulement si la buse est bien sur le "
               "coin (0, 0) du plateau." % (ECART_ZERO_MAX / 10))
    penchee = ("La buse penche de plus de %g degres : elle imprimerait ainsi tout le dessin. Arreter et "
               "remettre la surface de la bride parallele au plateau, ou Continuer." % PENTE_BUSE_MAX)
    return [
        "  # zero du dessin (comme G92) : la pointe de la buse, amenee a la main sur le coin (0, 0)",
        "  def prendre_le_zero():",
        "    sleep(0.2)  # le TCP de la buse est pris en compte",
        "    zero = get_actual_tcp_pose()",
        '    textmsg("trame-beton : zero du dessin (repere du robot, m) ", zero)',
        "    if point_dist(zero, palette) > %s:" % nombre(ECART_ZERO_MAX / 1000, 3),
        '      popup(%s, title="trame-beton : zero du dessin", warning=True, blocking=True)' % texte(message),
        "    end",
        "    # origine a la pointe de la buse ; les axes gardent le sens de la cellule",
        "    global palette = p[zero[0], zero[1], zero[2], palette[3], palette[4], palette[5]]",
        "    # la buse garde l'orientation donnee a la main (le poignet ne tourne pas)",
        "    global buse = p[0.0, 0.0, 0.0, zero[3], zero[4], zero[5]]",
        "    axe = pose_trans(buse, p[0.0, 0.0, 1.0, 0.0, 0.0, 0.0])  # axe de la buse (vers le bas : -1)",
        "    if axe[2] > %s:" % nombre(-math.cos(math.radians(PENTE_BUSE_MAX)), 5),
        '      popup(%s, title="trame-beton : buse penchee", warning=True, blocking=True)' % texte(penchee),
        "    end",
        "    # la buse remonte a la verticale avant d'aller au depart",
        "    movel(pose_add(zero, p[0.0, 0.0, %s, 0.0, 0.0, 0.0]), a=A, v=VA)" % nombre(montee / 1000, 4),
        "  end",
    ]


def en_blocs(instructions, taille=LIGNES_PAR_BLOC):
    """Range les instructions (chacune : une liste de lignes) en blocs d'au plus 'taille' lignes,
    dans l'ordre ; une instruction n'est jamais coupée (une pause et sa tour restent ensemble)."""
    blocs, courant = [], []
    for instruction in instructions:
        if courant and len(courant) + len(instruction) > taille:
            blocs.append(courant)
            courant = []
        courant = courant + instruction
    if courant:
        blocs.append(courant)
    return blocs


def au_centieme(p):
    """Point (x, y, z) arrondi au 1/100 mm : pour reconnaître un point du parcours."""
    return (round(p[0], 2), round(p[1], 2), round(p[2], 2))


def vitesses_du_morceau(morceau, a_vide):
    """Vitesse de chaque mouvement du morceau (vers morceau[1], morceau[2]…) : VD si la buse
    arrive au point buse levée (déplacement à vide), V si elle imprime. a_vide : points (au
    1/100 mm) où la buse arrive buse levée ; None : les montées et descentes à la verticale."""
    vitesses = []
    for avant, p in zip(morceau, morceau[1:]):
        if a_vide is None:
            vide = math.dist(avant[:2], p[:2]) < 0.01
        else:
            vide = au_centieme(p) in a_vide
        vitesses.append("VD" if vide else "V")
    return vitesses


def hauteur_apres_tour(z, levee, bas):
    """Hauteur d'un point de la descente qui suit une tour, dans le programme : la même pente
    que dans l'aperçu, mais partie de haut_tour (au-dessus de la tour, connue à la fin de la
    pause seulement) au lieu de 'levee' (la hauteur du trajet levé) ; 'bas' : l'entrée du calque
    suivant (comme deplacements.apres_la_tour)."""
    if levee - bas < 0.01 or z <= bas + 0.005:
        return "%.2f" % z
    part = (z - bas) / (levee - bas)
    if part >= 0.9999:
        return "haut_tour"
    return "%.2f + (haut_tour - %.2f) * %s" % (bas, bas, nombre(part, 4))


def generer(path, repere, reglages, entete=(), pauses=(), tours=None, vides=None):
    """Texte du programme URScript.

    path     : parcours de la buse, points (x, y, z) en mm dans le repère de la palette
    repere   : repère de la palette (calibration.repere_palette) : sens des axes, et coin (0, 0)
               prévu ; le zéro est pris à la pointe de la buse au lancement (prise_du_zero)
    reglages : {"outil": …, "impression": …, "extrusion": …} de config/cellule.toml
               (impression.hauteur_buse déjà remplacée si elle était provisoire)
    entete   : lignes de commentaire à mettre en tête (dessin, valeurs provisoires…)
    pauses   : [(indice dans path, message), …] : le robot s'arrête au point path[indice] et
               attend « Continuer » avec ce message
    tours    : {indice dans path: {"centre", "rayon", "pas", "hauteur_max"}} : à ces pauses, la buse
               construit une tour pendant que le message attend (lignes_de_tour) ; elle repart du
               haut de la tour (haut_tour) et redescend en pente jusqu'au calque suivant
    vides    : vides[k] vrai si la buse arrive au point path[k] buse levée (enchainement : "vide") :
               ce mouvement se fait à la vitesse des déplacements à vide (VD). Sans cette liste :
               les montées et descentes à la verticale seulement.
    """
    tours = tours or {}
    if tours and vides is None:
        # sans elle, le trajet qui suit une tour ne serait pas relevé au-dessus d'elle
        raise ValueError("Programme avec tours : il faut aussi la liste des déplacements à vide (vides).")
    outil, imp, extrusion = reglages["outil"], reglages["impression"], reglages["extrusion"]
    # le parcours coupé aux points d'attente : un morceau entre deux pauses
    coupes = sorted(i for i, _ in pauses)
    bornes = [0] + coupes + [len(path) - 1]
    # sans point aligné : les segments trop longs ne sont coupés que pour l'aperçu (voir app.robot)
    morceaux = [sans_points_alignes(preparer_points(path[a:b + 1], imp["hauteur_buse"],
                                                    imp["longueur_max_segment"]))
                for a, b in zip(bornes, bornes[1:])]
    messages = [m for _, m in sorted(pauses)]
    # hauteur du trajet levé au point d'attente de chaque pause (buse comprise)
    attentes = [(path[i][2] if len(path[i]) > 2 else 0.0) + imp["hauteur_buse"] for i in coupes]
    points = [p for m in morceaux for p in m]
    if len(points) < 2:
        raise ValueError("Le chemin est vide : rien à imprimer.")
    # orientation prévue de la buse, dans le repère du robot (remplacée au lancement par celle
    # donnée à la main, voir prise_du_zero)
    rx, ry, rz = vecteur_rotation(buse_dans_base(outil.get("rotation_z", 0.0)))
    tcp = [v / 1000 for v in outil["tcp"][:3]] + list(outil["tcp"][3:])
    cog = [v / 1000 for v in outil["centre_gravite"]]
    a = imp["acceleration"] / 1000
    v = imp["vitesse"] / 1000
    v_app = imp["vitesse_approche"] / 1000
    v_vide = imp["vitesse_deplacement"] / 1000
    h = imp["hauteur_approche"]
    longueur = sum(math.dist(p, q) for p, q in zip(points, points[1:]))

    lignes = ["# Programme genere par trame-beton : NE PAS MODIFIER A LA MAIN",
              "# VALIDER DANS URSIM AVANT TOUT PASSAGE SUR LE ROBOT",
              "# AVANT DE LANCER : amener la pointe de la buse sur le coin (0, 0) du plateau, au contact :",
              "# ce point devient le zero du dessin en x, y et z (comme G92)"]
    lignes += ["# " + ascii(t) for t in entete]
    lignes += ["# %d points, %.1f m de cordon, environ %d min a %g mm/s"
               % (len(points), longueur / 1000, round(longueur / imp["vitesse"] / 60), imp["vitesse"])]
    if pauses:
        lignes.append("# %d pause(s) : le robot attend Continuer a cote du dessin ; le beton continue de couler"
                      % len(pauses))
    if any(i in tours for i in coupes):
        lignes.append("# %d pause(s) avec une tour : pendant que le message attend Continuer, la buse construit "
                      "une tour spiralee avec le beton qui coule (fil attendre_continuer) : A VERIFIER DANS URSIM"
                      % sum(1 for i in coupes if i in tours))
    lignes += [
               "def trame_beton():",
               "  set_tcp(%s)" % pose(tcp),
               "  set_payload(%s, [%s])" % (nombre(outil["masse_kg"], 3), ", ".join(nombre(c) for c in cog)),
               "  # valeurs lues dans tout le programme, blocs compris (global)",
               "  # repere de la palette : origine au coin (0, 0), x le long du grand cote (coin prevu par",
               "  # l'apercu ; remplace au lancement par le zero pris a la buse)",
               "  global palette = %s" % pose(pose_ur(repere)),
               "  global A = %s  # acceleration (m/s2)" % nombre(a, 4),
               "  global V = %s  # vitesse d'impression (m/s)" % nombre(v, 4),
               "  global VA = %s  # vitesse pres du zero : montee apres le zero, retour au contact (m/s)"
               % nombre(v_app, 4),
               "  global VD = %s  # vitesse des deplacements a vide, buse levee (m/s)" % nombre(v_vide, 4),
               "  # orientation de la buse dans le repere du robot (au lancement : celle donnee a la main)",
               "  global buse = p[0.0, 0.0, 0.0, %s, %s, %s]" % (nombre(rx), nombre(ry), nombre(rz)),
               "  # point de la palette en mm -> pose du robot, buse dans son orientation",
               "  def pt(x, y, z):",
               "    q = pose_trans(palette, p[x / 1000.0, y / 1000.0, z / 1000.0, 0.0, 0.0, 0.0])",
               "    return p[q[0], q[1], q[2], buse[3], buse[4], buse[5]]",
               "  end"]
    lignes += fonctions_extrusion(extrusion)
    if any(i in tours for i in coupes):
        lignes += fil_continuer()
        lignes.append("  global haut_tour = 0.0  # hauteur de la buse au-dessus de la derniere tour (mm)")

    def p_txt(p, dz=0.0, z=None):
        return "pt(%.2f, %.2f, %s)" % (p[0], p[1], z or "%.2f" % (p[2] + dz))

    # points où la buse arrive buse levée (en mm, buse comprise, comme les points du programme)
    a_vide = None
    if vides is not None:
        a_vide = {au_centieme((q[0], q[1], (q[2] if len(q) > 2 else 0.0) + imp["hauteur_buse"]))
                  for q, v in zip(path, vides) if v}

    # le parcours, instruction par instruction (un mouvement, ou une pause avec sa tour)
    instructions = []
    apres_tour = False      # le morceau commence au-dessus d'une tour
    for numero, morceau in enumerate(morceaux):
        rayons = rayons_arrondi(morceau, imp["rayon_raccord"])
        vitesses = vitesses_du_morceau(morceau, a_vide)
        # après une tour : la descente jusqu'à l'entrée du calque suivant (le premier point imprimé
        # après elle) part du haut de la tour
        descente = 0
        if apres_tour:
            while descente < len(vitesses) and vitesses[descente] == "VD":
                descente += 1
        bas = morceau[descente][2]
        for k, (p, r) in enumerate(zip(morceau[1:-1], rayons[1:-1])):
            z = hauteur_apres_tour(p[2], attentes[numero - 1], bas) if k < descente else None
            instructions.append(["  movep(%s, a=A, v=%s, r=%s)" % (p_txt(p, z=z), vitesses[k], nombre(r / 1000, 5))])
        # un morceau d'un seul point (départ, fin) : la buse y est déjà, pas de mouvement
        if len(morceau) > 1:
            instructions.append(["  movel(%s, a=A, v=%s)" % (p_txt(morceau[-1]), vitesses[-1])])
        apres_tour = numero < len(messages) and coupes[numero] in tours
        if apres_tour:
            instructions.append(lignes_de_tour(numero + 1, messages[numero], tours[coupes[numero]], morceau[-1],
                                               imp["hauteur_buse"], h))
        elif numero < len(messages):
            instructions.append(['  textmsg("trame-beton : pause %d")' % (numero + 1),
                                 '  popup(%s, title="trame-beton : pause %d", blocking=True)'
                                 % (texte(messages[numero]), numero + 1),
                                 '  textmsg("trame-beton : reprise")'])
    blocs = en_blocs(instructions)
    lignes.append("  # le parcours en %d bloc(s) de %d lignes au plus, appeles l'un apres l'autre"
                  % (len(blocs), LIGNES_PAR_BLOC))
    for k, bloc in enumerate(blocs, 1):
        lignes += ["  def bloc_%d():" % k] + ["  " + l for l in bloc] + ["  end"]

    premier, dernier = points[0], points[-1]
    lignes += prise_du_zero(h)
    lignes += ["  prendre_le_zero()",
               '  textmsg("trame-beton : approche")',
               "  movej(%s, a=1.0, v=0.3)" % p_txt(premier, h),
               "  movel(%s, a=A, v=VD)" % p_txt(premier),     # à vide, au-dessus de la palette
               "  extrusion_on()",
               '  textmsg("trame-beton : impression")']
    lignes += ["  bloc_%d()" % k for k in range(1, len(blocs) + 1)]
    lignes += ["  extrusion_off()",
               "  movel(%s, a=A, v=VD)" % p_txt(dernier, h),
               "  # retour au zero : au-dessus du coin (0, 0) a la garde en Z, puis la buse redescend au",
               "  # contact, comme au lancement : le programme suivant peut prendre le meme zero",
               '  textmsg("trame-beton : retour au zero")',
               "  movej(pt(0.0, 0.0, %s), a=1.0, v=0.3)" % nombre(h, 2),
               "  movel(pt(0.0, 0.0, 0.0), a=A, v=VA)",
               '  textmsg("trame-beton : fini")',
               "end",
               "trame_beton()",
               ""]
    return "\n".join(lignes)
