# Feuille de route — atelier-3d

Ce fichier est lu par une machine : `validate-app.sh` refuse de déployer s'il manque ou s'il ne
contient aucun lot au format ci-dessous, et `app-test.sh` lit la commande de test. Garder les titres
tels quels.

App livrée avant l'obligation de feuille de route : le Lot 1 résume l'existant. Les lots suivants
viennent de l'analyse du 2026-10-31 ; la vue d'ensemble est dans `to_do_global.md`, à la racine du
dépôt du lab. Note d'analyse détaillée sur Bâtiments et les trois modes d'initialisation :
`to_do_atelier_3d.md`, à côté de ce fichier (2026-07-31, verdict toujours d'actualité, numéros de
ligne périmés). Légende : [C] constaté, [D] déduit.

## Commande de test
python manage.py test

## Lot 1 — Existant : photogrammétrie, import, CAO, Impression, Mouvements, Bâtiments   ·   statut : livré
**Objectif :** reconstruction COLMAP/OpenMVS (sur Modal depuis le Lot 7), import de maillages produits chez le client, conception
CAO (build123d, FreeCAD), modules Impression, Mouvements et Bâtiments. Fichiers dans `storage`
(`LabStorage`). Accès : `developers,famille,amis`.
**Tâches :**
- [x] Lots 1 à 5 du projet (CAO et assemblage terminés le 2026-07-31)
- [x] Correctifs du chantier tests (`chantiers/tests/rapports/atelier.md`), dont la purge `storage` (`f203b47`)
**Tests à passer avant de clore le lot :**
- [x] 174 tests backend (9 fichiers) ; `cloisonnement.spec.ts` identique au gabarit
**Vérifié le :** 2026-10-31 — relevé par lecture (version en service = `44e0099`), tests non rejoués.

## Lot 2 — Jobs robustes   ·   statut : livré
**Objectif :** un redéploiement ou une entrée mal formée ne bloque plus personne.
**Constat :**
- [C] Aucune libération des jobs orphelins au démarrage du worker (pas de `worker_ready` dans
  `api/`, contrairement à bilan-thermique `tasks.py:282`). [D] Un redéploiement pendant un job laisse
  un Job `RUNNING`, et tout le monde reçoit 409.
- [C] `face_ids` n'est contrôlé que comme liste non vide (`views.py:762,811`) : 500 possible.
- [C] Course du verrou global (`views.py:492,564,627,1159`, `select_for_update` sans ligne à
  verrouiller) : **laissée telle quelle par décision du propriétaire**.
**Tâches :**
- [x] Au signal `worker_ready`, passer en `ERROR` les jobs `RUNNING`/`PENDING` orphelins
- [x] Valider `face_ids` : entiers, dans les bornes du maillage → 400
- [ ] Ⓟ Vrai verrou (`pg_advisory_xact_lock`), si le propriétaire revient sur sa décision
**Tests à passer avant de clore le lot :**
- [x] Test « worker redémarré » : le job orphelin passe en `ERROR`, un nouveau job est accepté
- [x] `face_ids` mal formés → 400
- [ ] Si verrou : `CourseDuVerrouTests` rend `[202, 409]`
**Vérifié le :** 2026-12-06 — validation de `face_ids` déjà présente sur main (`_face_ids_error`, testée
par `test_metier.py`) ; ajout de `liberer_jobs_orphelins` (signal `worker_ready`) et du test
`WorkerRedemarreTests` (plus aucun job PENDING/RUNNING, donc le verrou ne renvoie plus 409). Lancé :
`py_compile` seulement ; `python manage.py test` relancé par l'orchestrateur (pas de base ici). Ⓟ verrou
`pg_advisory_xact_lock` non traité (décision du propriétaire : laissé tel quel). PR du relais
`relais/feuille-atelier-3d-2` — livré à sa fusion.

## Lot 3 — Bâtiments et projets « Photos client »   ·   statut : à faire
**Objectif :** l'utilisateur comprend pourquoi Bâtiments est indisponible, puis peut l'utiliser.
**Constat [C] :** `batiments.component.ts:57` filtre sur `has_resolved_poses`, sans aucune
explication sur la page projet (`to_do_atelier_3d.md`, « correctif immédiat » non fait).
**Tâches :**
- [x] Message explicatif sur la page projet (`project-detail.component.html`) et dans Bâtiments (`batiments.component.html`, `projectsWithoutPoses`)
- [ ] Ⓟ Piste A : importer les poses de Meshroom (`cameras.sfm`), si le besoin se confirme
**Tests à passer avant de clore le lot :**
- [x] Un projet Photos client affiche le message (relecture du code : condition `photo_count > 0 && !has_resolved_poses` ; pas de test automatisé, le front n'a aucun fichier `.spec`)
- [ ] Piste A : un `cameras.sfm` importé produit `has_resolved_poses = true`
**Vérifié le :** 2026-12-08 — relu : le message est déjà en place sur la page projet et dans Bâtiments ; aucun test lancé ni essai construit. Le lot reste « à faire » : la Piste A attend la décision du propriétaire (Ⓟ). PR du relais `relais/feuille-atelier-3d-3` — livré à sa fusion.

## Lot 4 — Jeton hors des URL et gabarit front   ·   statut : livré
**Objectif :** même comportement que le gabarit corrigé (T3), sans JWT dans les URL (T4).
**Tâches :**
- [x] `?token=` vers `storage` (`core/api.service.ts`) → HttpClient + `Blob` (`<img [appAuthSrc]>`, `AuthBlobService.download` pour le STEP, `HttpClient` + `GLTFLoader.parse` dans les deux viewers 3D, `core/gltf-source.ts`) ; docstring `mediaUrl` réécrite
- [x] Repli `?token=` retiré de `api/authentication.py` (il valait pour toutes les vues) ; `MediaView` en en-tête seul
- [x] Polices en chemin relatif (`styles.scss`) ; `tokenBases()` (API de l'app + storage) ; PKCE ; `redirectUri` par `loginRedirectUri` (copie de lab-admin)
- [x] Ports publiés liés à `${LAB_BIND_ADDR:-127.0.0.1}` (`docker-compose.yml`)
**Tests à passer avant de clore le lot :**
- [x] Backend : `?token=` refusé sur `/api/…` et `/media/…` (403, rien n'atteint storage) ; en-tête de la propriétaire → 200 ; étranger → 404 (`test_serrure`, `test_autorisations`)
- [x] Aucune requête porte `token=` ; les WOFF2 répondent 200 ; `code_challenge` est présent à la connexion (navigateur, après déploiement) — vérifié le 2026-11-01 (lab-runner, `e2e_member`)
**Vérifié le :** 2026-10-31 — `chantiers/tests/essai.sh atelier-3d` : 175 tests OK (1 échec attendu) ; image `atelier-3d-frontend:candidat` construite (polices en `./media/…woff2`, `S256` dans le bundle, aucun `token=` hors keycloak-js) ; tests navigateur à faire — non déployé
**Relecture du 2026-11-08 (nuit) :** passé à « livré » : toutes les cases sont cochées et le commit
`3f61d6d` est dans la version en service (`ae2298b`, chantier « failles », 2026-11-01).

## Lot 5 — Ménage et chemin à portes   ·   statut : à faire
**Objectif :** code juste, déploiement par le moteur (T1).
**Tâches :**
- [ ] Renommer le service `worker` en `atelier-3d-worker` (le `container_name` est déjà bon)
- [ ] Corriger le commentaire de `models.py:82` (champ `Photo.calibration_points` inexistant) ; retirer `Department` et `UserRecord` du gabarit s'ils sont morts
- [ ] Ⓟ Rattraper les fichiers et partages `atelier-3d-project-<id>` des projets supprimés avant `f203b47`
- [ ] `README.md` : modes d'initialisation, modules, ressources (scratch, temps de calcul)
**Tests à passer avant de clore le lot :**
- [x] `validate-app.sh atelier-3d --quality-only` vert (après correction du faux positif `[service-account]` côté cadriciel) — code 0 le 2026-11-08 (copie de ce dossier, outil `valq.sh`)
- [x] Cloisonnement `ok` par le moteur — verdict `ok`, origine `moteur`, 2026-11-01 (`<LAB_STATE_DIR>/tests/atelier-3d.json`)
**Vérifié le :**

## Lot 6 — Définition d'IA publiée à oauth-hub (reconstruction sur Modal, étape 1)   ·   statut : livré
**Objectif :** atelier-3d publie sa définition d'IA à chaque démarrage, comme les autres apps à IA
(chantier `atelier-3d-modal`, contrat v1, interface I4). Le calcul sur Modal lui-même est le lot suivant
(worker, interface) — rien n'appelle encore `lab_ai`.
**Tâches :**
- [x] `api/lab_ai.py` et `api/management/commands/enregistrer_ia.py` copiés à l'identique du gabarit
- [x] `backend/lab-ai.json` : service `recon3d`, sorte `recon3d`, modèle `colmap-openmvs-l4`
- [x] Réglages `LAB_AI_*` (`config/settings.py`) : compte de service `atelier-3d-admin` repris de `KEYCLOAK_ADMIN_CLIENT_*`
- [x] `CMD` du backend : `migrate && { enregistrer_ia || true; } && exec gunicorn` (seule ligne changée du Dockerfile)
**Tests à passer avant de clore le lot :**
- [x] `test_lab_ai_identite` (empreintes du gabarit) et `test_enregistrer_ia` (dont définition exactement I4, réglages absents)
- [x] Démarrage réel (image existante, clone monté, faux oauth-hub) : définition acceptée, refusée, compte de service absent — gunicorn démarre dans les trois cas
**Vérifié le :** 2026-12-13 — `chantiers/tests/essai.sh` sur le clone : 217 tests OK (1 échec attendu) ; démarrage réel des trois cas. Non déployé ; oauth-hub doit connaître la sorte `recon3d` et lister atelier-3d dans `OAUTH_HUB_AI_APPS`.

## Lot 7 — Reconstruction sur le Modal de l'utilisateur, image allégée   ·   statut : livré
**Objectif :** la reconstruction (COLMAP + OpenMVS) calcule sur le GPU L4 du compte Modal de celui
qui la lance (service `recon3d` d'oauth-hub), plus sur les 2 vCPU du lab ; l'image ne compile plus
COLMAP ni OpenMVS (chantier `atelier-3d-modal`, contrat v2, interface I5 ; lots 2 et 3 de son étude).
**Constat :**
- [C] Mesure réelle par oauth-hub le 2026-12-14 : 11 photos, calcul 12,8 s sur L4 contre 277 s sur le
  CPU du lab, 82 s du lancement à la fin (dépôt et attente d'un GPU compris).
- [C] Verrou global « un job lourd à la fois » et worker à `--concurrency=1` : une reconstruction qui
  attend Modal aurait bloqué tous les autres jobs.
**Tâches :**
- [x] `api/lab_ai_jobs.py` : client du service `recon3d` (I3 v1) — clé redemandée à chaque requête
  (`on_behalf_of=<sub>`), 503 réessayé 600 s, aucune redirection, retour borné (noms sur liste fermée,
  tailles), erreurs en `LabAIError` ; `lab_ai.py` inchangé (identique au gabarit)
- [x] `run_reconstruction` : redimensionne, dépose, lance, suit toutes les 10 s (progression et message
  français par étape), rapatrie poses (TXT) et PLY texturé, même résultat en base qu'avant ; travail
  distant toujours supprimé, dossier de travail aussi ; texture du PLY lue dans ce dossier seulement
- [x] Lancement : `sub` du lanceur dans `Job.params` (jamais rendu par l'API), refus `LabAIError.as_dict()`
  **avant** toute création de Job si l'IA n'est pas prête ; une reconstruction par utilisateur (verrou
  `pg_advisory_xact_lock` par `sub`) ; hors du verrou global, qui ignore les reconstructions
- [x] File Celery `reconstruction`, service compose `worker-distant` (`--concurrency=2`) ; `worker` sur
  la file par défaut ; au redémarrage, chaque worker ne libère que ses jobs (le distant fait supprimer le
  travail distant)
- [x] `GET /api/ai-status/` ; écran : bandeau d'état, `<app-ai-error>`, phrase sur l'envoi des photos
  (composants `shared/lab-ai/` copiés du gabarit)
- [x] Dockerfile sans COLMAP, OpenMVS, Eigen/CGAL/VCG ni leurs dépendances apt (bibliothèques gardées
  vérifiées par `ldd`/`dpkg -S` sur l'ancienne image) ; estimation de durée recalée sur la mesure GPU
**Tests à passer avant de clore le lot :**
- [x] `test_reconstruction_modal.py` (faux service I3, faux oauth-hub) : succès, échec distant borné,
  IA pas prête / budget / service absent ⇒ refus sans Job, démarrage à froid, calcul trop long,
  activation retirée en cours de route, sorties manquantes ou hors liste, travail distant supprimé dans
  tous les cas, deux lancements simultanés du même utilisateur ⇒ un seul job, un job CAO pendant une
  reconstruction, deux workers
- [x] `ng build` et test Node des composants `lab-ai`
- [ ] En réel, après construction de l'image : une reconstruction de bout en bout avec un compte dont
  l'IA est prête, puis un job CAO lancé pendant une reconstruction
**Vérifié le :** 2026-12-14 — `chantiers/tests/essai.sh` sur le clone : 247 tests OK (1 échec attendu) ;
`ng build` vert, test Node 9/9. Non déployé (image à reconstruire entièrement).

## Lot 8 — Reconstruction sur COLMAP 4 (démarrage et précision, mesure)   ·   statut : livré
**Objectif :** préparer le banc de l'étude v2 du chantier `atelier-3d-modal` (`ETUDE-V2.md`, contrat v3) :
le service `recon3d` passe au modèle `colmap4-openmvs-l4` (COLMAP 4.2.1 + OpenMVS v2.4.0), qui garde le
calcul de v1 par défaut et ajoute des réglages d'essai (points ALIKED, appariement LightGlue, cartographe
global, densification) et la mesure du démarrage. Le choix des réglages par défaut est un lot suivant.
**Tâches :**
- [x] `backend/lab-ai.json` : modèle `colmap4-openmvs-l4` (l'activation passe « à mettre à jour »)
- [x] Banc réel du 2026-12-14 (`chantiers/atelier-3d-modal/lot0/RESULTATS.md`) : préchauffage OK, placement
  global 37/96 photos sur p38, densification processeur bien plus dense ; points ALIKED/LightGlue non mesurés
  (ONNX Runtime 1.30 exige le cudart de CUDA ≥ 12.8)
- [x] `backend/lab-ai.json` : modèle `colmap4-openmvs-cu128-l4` (même calcul, base CUDA 12.8.1)
**Tests à passer avant de clore le lot :**
- [x] `test_enregistrer_ia` (définition I4 avec le nouveau modèle)
- [x] En réel : activation reconstruite, banc sur trois projets (`chantiers/atelier-3d-modal/lot0/`)
- [x] En réel : points ALIKED/LightGlue mesurés sur la base CUDA 12.8.1 (p38 : 81/96 photos placées contre
  31 en SIFT, appariement exhaustif ≈ 22 min)
**Vérifié le :** 2026-12-15

## Lot 9 — Reconstruction : réglages retenus par défaut   ·   statut : livré
**Objectif :** lot C de l'étude v2 (`chantiers/atelier-3d-modal/ETUDE-V2.md`) : le calcul par défaut du
service `recon3d` devient celui que le banc a retenu — points ALIKED, appariement LightGlue sur les paires
choisies par vocabulaire visuel (au lieu de toutes les paires), cartographe incrémental, densification sur
processeur (niveau 1, 8 vues).
**Tâches :**
- [x] `backend/lab-ai.json` : modèle `colmap4-aliked-openmvs-cu128-l4` (l'activation passe « à mettre à jour »)
- [x] Après le banc : 40 photos voisines au lieu de 20 (20 ne plaçait que 46 photos sur 96 pour p38) —
  modèle `colmap4-aliked40-openmvs-cu128-l4`
- [x] Estimation de durée (`api/reconstruction.py`) recalée sur la mesure du nouveau calcul : linéaire en
  photos (20 s de calcul et 4 s de dépôt par photo à 2000 px, 300 s de démarrage à froid, 60 s fixes)
**Tests à passer avant de clore le lot :**
- [x] `test_enregistrer_ia` (définition I4 avec le nouveau modèle)
- [x] `test_geometrie` : estimation linéaire, jamais sous les durées mesurées
- [x] En réel : banc sur p38, p36, p1 avec le calcul par défaut, comparé à l'appariement exhaustif
  (p38, 40 voisines : 80/96 photos placées contre 81, calcul 1 362 s contre 2 005 s)
**Vérifié le :** 2026-12-19

## Mise en service — chantier « failles » (2026-11-01)
Les mentions « non déployé » ci-dessus datent d'avant cette mise en service. Image construite pendant
que l'ancienne tournait, `scripts/app-test.sh` : 175 tests OK, puis `up -d --no-build` ; ports
publiés sur `127.0.0.1` ; client Keycloak passé en PKCE S256 exigé, URI de retour réduites à celles de
l'app (`create-app-client.sh --pkce --prune-uris`) ; cloisonnement `lab-runner` 3/3 avant et après le durcissement du client, puis de nouveau 3/3 sur Keycloak 26.8.1.
Restent les vérifications en navigateur réel notées dans les lots (images, coffres de clés, envois).
