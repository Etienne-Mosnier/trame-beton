# Règles pour les agents (Claude Code)

Ce fichier est lu par tous les agents qui travaillent sur ce dépôt. `CLAUDE.md` renvoie ici :
**les règles ne s'écrivent qu'ici.**

## Le projet

Application web (aperçu dans le navigateur, Python via Pyodide) qui prépare l'impression de
**trames en béton** par un bras UR10 (génération CB3, logiciel URSoftware 3.15.8), sur un support posé sur une palette EPAL (1200 × 800 mm).
Après l'impression, une action manuelle sur le support met la trame en mouvement ; chaque groupe
d'étudiants choisit son support et son action.

Les étudiants **dessinent leur trame dans leur logiciel** (Rhino, AutoCAD, Illustrator, Inkscape)
et l'**importent en DXF ou SVG** dans l'aperçu. Ils ne codent pas et ne passent pas par GitHub.
L'enseignant est designer, pas développeur : explications courtes, pas à pas, avec les gestes
des logiciels qu'il connaît.

## Comment l'application fonctionne

```
dessin DXF / SVG ──> CALQUES (trame/dessin.py) : un calque = une ligne d'un seul trait
   └─> ORDRE et PAUSES choisis dans l'aperçu (liste des calques, « relié » ou « pause »)
         └─> MOTEUR (trame/moteur/enchainement.py, deplacements.py) : un seul parcours de buse,
             bosses aux croisements, départ, pauses et fin à côté du dessin
             + LIGNE DE RÉGLAGE DU DÉBIT (trame/moteur/reglage_debit.py) : 1 m en zigzag après le départ
               └─> CONTRÔLES (trame/controles.py) ──> APERÇU (web/)
               └─> EXPORTS : DXF/SVG (trame/export/), programme du robot (trame/robot/urscript.py :
                   .urp à ouvrir sur la tablette, installation « default », et .script seul),
                   G-code de la maquette WASP 2040 (trame/export/gcode.py)
```

## Règles physiques (à respecter dans tout changement)

- **Le dessin est imprimé tel qu'il est tracé** : pas de découpe, pas de contour, pas de spirale
  automatique. Chaque calque est une ligne d'un seul trait ; un calque en plusieurs morceaux est
  relié au plus court, avec un avertissement. 5 calques imprimés au plus.
- **Plusieurs fichiers** : un dessin peut arriver en plusieurs fichiers (souvent un calque par
  fichier). Chaque import s'ajoute au dessin en cours ; × retire un calque (et le fichier, quand il
  n'en a plus). Les fichiers sont superposés tels quels (même page dans le logiciel ; en SVG, y est
  compté depuis le bas de la page, comme en DXF) ; un fichier d'un seul calque prend le nom du fichier.
- **Ordre d'impression** = ordre de la liste dans l'aperçu (alphabétique au départ, glisser pour
  le changer). Départ et sens de chaque calque sont choisis par le moteur (une boucle fermée peut
  commencer n'importe où). Il cherche, dans cet ordre de gravité : ne pas passer buse levée
  au-dessus du béton imprimé (il coule encore, à la fin et pendant les pauses), des liaisons courtes
  qui ne passent pas par-dessus le béton, un départ atteint sans passer au-dessus des lignes à venir.
  Quand il ne peut pas éviter l'un d'eux, le bilan le signale (liaison ou trajet en rouge).
- **Taille et position sur la palette** : la position est celle du dessin entier, calques éteints
  compris (sauf les calques techniques et ceux retirés avec ×) : éteindre un calque ne bouge pas
  les autres. **L'échelle ne change jamais toute seule** : « Taille » est l'échelle par rapport à
  la taille réelle (100 %), gardée quand on ajoute, retire ou éteint un calque ; si le dessin ne
  tient plus, le message et le contrôle « Sur la palette » le disent. Seul un nouveau dessin trop
  grand est réduit au départ pour tenir. Il n'est tourné de 90° que s'il y gagne au moins 2 %.
- **Bosses** : à chaque croisement, le passage le plus récent monte au-dessus des plus anciens,
  sur toute la largeur du cordon franchi, y compris quand une ligne se recroise elle-même. Pente :
  une hauteur de couche sur une largeur de cordon. Des cordons trop serrés pour que la buse
  redescende au sol (sur au moins une largeur de cordon) se franchissent d'un seul plateau.
- **Extrusion continue** (robot et WASP) : le programme ne coupe jamais la pompe. Le parcours
  commence et finit **à côté du dessin**, buse levée, avec un arrêt (« démarrer la pompe »,
  « couper la pompe »). Une **pause** sort la buse du dessin **sans jamais passer au-dessus du
  béton** (écart d'un cordon + 5 mm), attend « Continuer », puis revient. La buse sort d'une ligne
  et y entre par un petit prolongement imprimé (dessiné avec la ligne) ; le trajet buse levée ne
  compte pas comme béton posé (pas de bosse au-dessus). Elle revient **en redescendant en pente**
  le long du passage libre, jamais à la verticale à côté du dessin (le béton y ferait un tas au
  début du calque), et arrive à hauteur de couche à l'entrée du calque suivant ; elle ne descend
  qu'une fois passé le béton déjà imprimé. Même chose au départ et après la ligne de réglage du
  débit (`debut_de_descente`, `descente_en_pente` dans `trame/moteur/deplacements.py`).
- **Déplacements à vide** (buse levée : montées, trajets des pauses, descentes en pente) :
  `vitesse_deplacement` (robot 250 mm/s depuis le 2026-12-17, demande de l'enseignant ; WASP
  `[wasp]`), jamais moins vite que l'impression. Le moteur marque ces mouvements (`vide` dans le
  résultat de `calculer_trace`) ; durée et volume en tiennent compte.
- **Tour des pauses** : pendant une pause, le béton coule toujours ; la buse en fait une tour
  spiralée (rayon 5 cm, une hauteur de couche par tour) autour du point d'attente, à 2 cm au
  moins de tout autre béton, tant que l'on n'a pas appuyé sur « Continuer » (20 cm au plus, puis
  elle attend au-dessus). Elle repart du haut de la tour et ne redescend en pente qu'au-delà d'elle
  et de son espace libre (8 cm de son centre) ; les trajets suivants la contournent. Le point
  d'attente et sa tour restent loin de tout le béton, prolongements et ligne de réglage du débit
  compris. Sans place pour la tour, le béton fait un tas et le bilan le signale. Robot
  seulement (fil URScript qui attend « Continuer » : à valider dans URSim) ; pas de tour sur la
  maquette WASP (`M0` arrête tout). Valeurs dans `trame/moteur/deplacements.py` (`TOUR_…`).
- **Ligne de réglage du débit** : juste après le départ, la buse imprime un zigzag qui suit le tour
  du dessin, à 5 cm de son cordon (2 cm à défaut), et finit au plus près de son début ; on y règle
  le débit de la pompe. **Seule contrainte : 1 m de cordon.** Les traits partent vers l'extérieur
  aussi loin que la place le permet (95 mm au plus) ; sans place, le cordon longe simplement le
  dessin. Ses pointes sont arrondies (6 mm de rayon) pour que la buse y garde sa vitesse. Puis un
  arrêt (« Continuer »), comme une pause, avant d'aller au dessin. Aucune place autour du dessin :
  elle n'est pas imprimée et le bilan le signale. Elle passe aussi dans la maquette WASP (même
  parcours, mêmes arrêts).
- Le **robot** ne va que dans sa zone de portée (`zone_de_travail` dans `trame/app.py`).
- **Outil** : buse dans l'axe de la bride, la surface de la bride reste parallèle à la palette
  (`[outil]` dans `config/cellule.toml` ; longueur bride → pointe provisoire, à mesurer). Sur le
  robot, la buse garde l'orientation donnée à la main au zéro (le poignet ne tourne pas ; message
  si elle penche de plus de 3°) ; `rotation_z` ne sert qu'à l'aperçu.
- **Zéro pris à la buse au lancement** (robot, comme G92) : avant de lancer, la pointe de la buse
  est amenée à la main sur le coin (0, 0) du plateau, au contact ; ce point devient le zéro du
  dessin en x, y et z, les axes gardent le sens de la cellule. À plus de 20 cm du coin prévu par
  l'aperçu, un message prévient (pas d'arrêt). Puis la buse remonte à la verticale de la garde en
  Z, pas plus (au coin, le bras est presque tendu : 15 cm au plus), avant l'approche
  (`prise_du_zero` dans `trame/robot/urscript.py`). À la fin, après « couper la pompe », la buse
  revient au-dessus du coin à la garde en Z et redescend au contact sur le zéro, prête pour le
  programme suivant.
- **Garde en Z** (`hauteur_approche`, 10 cm depuis le 2026-12-04) : hauteur des trajets buse
  levée au-dessus du béton (départ, pauses, fin, au-dessus des tours), jusqu'à la descente en pente.
- **Sens de la cellule** (test des axes sur le vrai robot, 2026-12-04) : +X du robot = x du dessin
  (vers la droite de la personne face au robot, le long du grand côté), +Y du robot = y du dessin
  (vers le robot) ; le robot est du côté y = 800, le zéro devant à gauche
  (`[calibration_simulation]` : sens des axes et coin prévu, pour l'aperçu ; position du robot
  par rapport à la palette encore à mesurer). Le bras a l'épaule à
  gauche de sa base vue depuis le zéro, coude en haut (`[robot] configuration_bras`) : l'aperçu
  plie le bras ainsi, comme le vrai robot qui garde la position où on l'amène à la main. La vue 3D
  regarde depuis la place de la personne qui opère, face au robot.
- **Mouvement du robot** : reprend la recette du programme d'Établi (UR5e, fluide et fidèle à la
  courbe) : `movep` raccordés, rayon de 2 mm partout (`rayon_raccord`, choix de l'enseignant du
  2026-12-11, segments courts compris : les arrondis s'y chevauchent, à valider dans URSim), sans point
  aligné (le CB3 refusait le raccord qui suit : « rayon de raccord trop petit »), accélération
  1,2 m/s², programme rangé en blocs de 500 lignes (`bloc_1`, `bloc_2`…), valeurs lues dans les
  blocs déclarées `global`. La pompe débite toujours pareil : là où le robot doit ralentir dans un
  virage, le cordon est plus épais ; le bilan du robot le signale (« Vitesse constante dans les
  virages ») quand cela ajoute plus d'un quart de largeur de cordon de béton.
- **Maquette WASP 2040** : delta, Marlin, plateau rond de 200 mm, extrusion par un boîtier
  externe (aucun axe E dans le G-code), arrêts `M0`. Voir `docs/MAQUETTE.md`.

Les valeurs du béton (cordon, couche, rayon de courbure) sont dans `config/cellule.toml` ; celles
qui valent 0 sont provisoires et signalées dans l'aperçu. Les contrôles signalent les problèmes :
**un avertissement n'est pas un bug à masquer**, il se discute dans le groupe.

## Ce que tu as le droit de modifier

| Dossier | Règle |
|---|---|
| `trame/`, `web/`, `tests/`, `dessins/`, `gabarits/`, `docs/` | à la demande de l'enseignant |
| `config/cellule.toml` | **seulement sur demande explicite** (réglages physiques du robot et du WASP) |
| `tests/` | ne jamais supprimer ni affaiblir un test pour le faire passer |
| `reference/` | ne pas modifier : programme Grasshopper et script d'origine, pour mémoire |

## Écrire du code ici

- Noms de variables, fonctions et commentaires **en français** ; fonctions courtes, boucles
  simples, pas de classes ni d'astuces. Unités : **millimètres** et **degrés**.
- Python : seulement `math`, `numpy`, `shapely`, `ezdxf`, `svgelements` et la bibliothèque
  standard (tout doit tourner dans Pyodide).
- Textes affichés aux étudiants (aperçu, messages, contrôles) : tournures impersonnelles
  (« Glisser le fichier… », « Choisir « relié »… »), jamais de tutoiement ; pas de distinction
  designers / ingénieurs.
- Robot : tout programme URScript se valide dans URSim avant le vrai robot (`docs/URSIM.md`).
  Le `.urp` (PolyScope 3.x) reprend la forme du programme d'Établi : un seul nœud Script qui
  contient tout le script ; noms de fichiers du robot sans accents ni espaces, suivis d'une
  version tirée du contenu (`version_du_programme` dans `trame/app.py` : sur le robot, une
  ancienne version du même nom était rejouée). Installation :
  celle du robot, `../default` (le `.urp` est lu à la racine de la clé, montée dans
  `/programs/usbdisk`), vérifié sur le robot ; `default` la cherche sur la clé et la tablette
  refuse le programme. Ne jamais écrire de fichier d'installation (il contient la sécurité du
  robot).

## Vérifier avant de livrer

```sh
pytest                                         # tous les tests
python -m trame.bilan dessins/vagues.svg       # bilan des contrôles d'un dessin
python3 web/construire.py && node tests/pyodide/verifier.mjs   # tout marche dans Pyodide
python3 web/construire.py && python3 -m http.server 8000      # aperçu : http://localhost:8000/web/
```

Vérifier aussi le rendu de l'aperçu (capture d'écran) quand l'interface change.
