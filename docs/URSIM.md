# Tester le programme du robot dans URSim

**Obligatoire avant tout passage sur le vrai robot.** URSim est le simulateur officiel
d'Universal Robots : c'est le même logiciel (PolyScope) que sur le pendant du robot.

Le robot de l'atelier est un **UR10 de génération CB3** : sa tablette affiche *URSoftware
3.15.8.106339*. Le simulateur doit être celui des CB3, en version 3.15.8 (pas celui des
e-Series, en 5.x).

## 1. Récupérer le programme

Dans l'aperçu, section **Exports**, cliquer sur **Programme du robot (.urp)**.
Un fichier `trame_<dessin>_<version>.urp` est téléchargé : un programme PolyScope prêt à ouvrir,
avec l'installation du robot (comme le programme d'Établi). La version (6 caractères, par exemple
`trame_vagues_3f9a1c.urp`) change dès que le programme change : la tablette ne peut pas reprendre
une ancienne version du même nom. Retirer les anciennes versions de la clé. Le bouton **URScript (.script)** donne
le même programme seul, pour un nœud *Script*.

Le dessin est placé par un **zéro pris à la buse** au lancement, comme G92 en G-code : la
pointe de la buse, amenée à la main sur le coin « zéro » du plateau, devient le zéro du dessin
en x, y et z. Le sens des axes est celui de la cellule : +X du robot = x du dessin (vers la
droite, face au robot), +Y du robot = y du dessin (vers le robot). La buse garde l'orientation
donnée à la main.

## 2. Installer URSim

- Télécharger **URSim CB-Series 3.15.8** sur le site d'Universal Robots (rubrique *Download*,
  *Software*, *Offline Simulator*, *CB-Series*), la même version que sur la tablette du robot.
- URSim fonctionne sur un PC (machine virtuelle Linux fournie par Universal Robots).
  Sur un Mac récent (puce Apple), c'est lent ou impossible : un PC de l'école est plus simple.
  Autre possibilité, avec Docker : l'image `universalrobots/ursim_cb3:3.15.8`.

## 3. Charger le programme

1. Copier le fichier `.urp` sur une clé USB, **à la racine** (pas dans un dossier : il utilise
   l'installation du robot, rangée un dossier au-dessus de la clé). Dans URSim, le mettre dans un
   sous-dossier du dossier `programs` (par exemple `programs/trame/`). La clé doit être au format **FAT32**, 32 Go au plus : sur Mac, *Utilitaire de disque*
   → **Effacer** → format **MS-DOS (FAT)**, schéma **Master Boot Record**. Si la tablette ne voit
   pas la clé, essayer le port USB de l'armoire de commande.
2. Dans PolyScope : **Charger le programme**, ouvrir la clé, choisir le fichier `.urp`.
   Vérifier en haut de l'écran que c'est bien ce programme qui est chargé : si la tablette
   refuse un fichier, elle garde le programme d'avant.
3. Variante avec le `.script` : **Programmer le robot** → **Programme vide** → onglet
   **Structure** → **Avancé** → **Script** ; dans l'onglet **Commande**, choisir **Fichier**,
   puis ouvrir le fichier `.script`.
4. **Avant de lancer : amener la pointe de la buse sur le coin « zéro » du plateau**, au
   contact (onglet **Déplacer** ; une feuille de papier glissée dessous doit juste se coincer).
   Ce coin est marqué « zéro » sur la vue de l'aperçu : du côté opposé au robot, à gauche quand
   on lui fait face. Rien d'autre à régler sur le pendant. Si la buse est à plus de 20 cm du coin
   prévu par l'aperçu, un message prévient (la portée du robot n'a pas été vérifiée là) :
   « Continuer » seulement si la buse est bien sur le coin. Dans URSim : amener la bride au-dessus
   du coin relevé sur le vrai robot, X = −524 mm, Y = −1158 mm, à Z = 185 mm (la pointe est
   174 mm plus bas), bride parallèle au plateau ; ou mettre les angles relevés : Base −107°,
   Épaule −162°, Coude −21°, Poignet 1 −88°, Poignet 2 89°, Poignet 3 −18°.
5. Lancer le programme (bouton lecture), d'abord à vitesse réduite (curseur de vitesse en bas).
   La buse remonte d'abord à la verticale, puis va au départ.

## 4. Ce qu'il faut vérifier

- Le programme démarre sans erreur de syntaxe.
- **Zéro** : le journal (onglet *Journal*) affiche le zéro pris à la buse. Le dessin commence
  bien à partir de ce point. Essayer aussi de lancer avec la buse loin du coin : le message
  « Le zero (pointe de la buse) est a plus de 20 cm… » doit s'afficher.
- **Sens des axes** : le dessin part vers la droite (x, +X du robot) et vers le robot (y, +Y du
  robot) ; le zéro est devant, à gauche. Pour le vérifier sur le robot, un petit programme de
  test (`test_axes.urp`) fait 10 cm dans chaque sens, avec un message avant chaque mouvement.
- **Points alignés** : le programme n'a aucun point où le chemin ne tourne pas. Avec ces points,
  le CB3 s'arrêtait en « movep : rayon de raccord trop petit » (zone de lissage trop petite).
- **Orientation de la buse** : au départ, le poignet ne tourne pas ; la buse garde l'orientation
  donnée à la main. Si elle penche de plus de 3°, un message prévient.
- La buse est dans l'axe de la bride : pendant toute l'impression, la surface de la bride reste
  parallèle à la palette (buse verticale). Avant le vrai robot, mesurer la distance entre la
  bride et la pointe de la buse et la reporter dans `config/cellule.toml` (`tcp`, 174,4 mm
  provisoire), avec la masse de la buse.
- Le robot va au-dessus du premier point, descend lentement, puis suit tout le chemin
  **sans arrêt de protection** (*protective stop*) ni message « hors de portée ».
- Le mouvement est régulier (pas d'arrêt à chaque point). Le programme est rangé en blocs de
  500 lignes (`bloc_1`, `bloc_2`…), comme le programme d'Établi qui était fluide sur l'UR5e : le
  robot doit passer d'un bloc au suivant **sans s'arrêter** (regarder la vitesse de la buse
  affichée par PolyScope à ce moment-là).
- Dans les virages, la vitesse de la buse reste celle choisie dans l'aperçu, sauf aux endroits
  signalés par « Vitesse constante dans les virages » dans le bilan du robot.
- Le robot attend « Continuer » au départ, après la ligne de réglage du débit (zigzag de 1 m
  imprimé juste après le départ, à côté du dessin), à chaque pause et à la fin.
- **Tour des pauses** (à vérifier en priorité) : à chaque pause, pendant que le message est
  affiché, le robot continue de bouger et monte une tour en spirale à côté du dessin (le béton
  qui coule s'y empile). C'est voulu. Vérifier :
  - que le message reste affiché pendant que le robot tourne ;
  - qu'après « Continuer », le robot finit le petit arc en cours, remonte de 10 cm (garde en Z)
    au-dessus de la tour, passe au-dessus de son centre, puis repart vers le dessin en redescendant
    en pente une fois sorti de la tour : il arrive à hauteur de couche au début du calque suivant,
    sans descente à la verticale ;
  - qu'une pause laissée sans réponse s'arrête d'elle-même à 20 cm de haut : le robot attend
    alors au-dessus de la tour, puis repart quand on appuie sur « Continuer ».
  Si le robot s'arrête au lieu de tourner pendant le message, ou ne repart pas après
  « Continuer », noter le message exact de PolyScope : la tour se fait alors autrement.
- À la fin, après « Continuer » (pompe coupée), la buse remonte de 10 cm (garde en Z), revient
  au-dessus du coin (0, 0) puis redescend au contact, sur le zéro : le programme suivant peut
  être lancé sans la déplacer.
- Les déplacements à vide (buse levée : montées, trajets des pauses, descentes en pente vers le
  calque suivant) vont à 250 mm/s (`vitesse_deplacement` dans `config/cellule.toml`, `VD` dans le
  programme), plus vite que l'impression. Vérifier que le robot ne s'arrête pas en passant de
  l'un à l'autre, ni au bas de la descente en pente.
- Les trajets buse levée passent à 10 cm au-dessus du béton (`hauteur_approche` dans
  `config/cellule.toml`). Au coin (0, 0), le bras est presque tendu : la buse n'y monte pas
  plus haut que cette garde (15 cm au plus avec la position relevée du robot).
- Note la durée réelle et compare-la à celle annoncée dans l'aperçu.

Si quelque chose se passe mal, copie le message d'erreur exact de PolyScope (ou une photo
de l'écran) dans une issue : c'est ce qui permet de corriger le programme.
