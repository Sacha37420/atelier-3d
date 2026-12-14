"""Reconstruction calculée sur le Modal de l'utilisateur (chantier atelier-3d-modal, I5).

Le service `recon3d` (contrat I3 v1) et la remise de clé d'oauth-hub sont simulés par
`FauxRecon3d` et `FauxHub` (helpers) : aucun appel réel. Ce qui est vérifié :
- refus AVANT toute création de Job quand l'IA n'est pas prête (corps `LabAIError.as_dict()`) ;
- une seule reconstruction active par utilisateur, hors du verrou global des autres jobs ;
- la tâche : dépôt, lancement, suivi, sorties, même résultat en base qu'avant (Mesh, poses,
  PLY + glTF dans storage) ; le travail distant est TOUJOURS supprimé ; clé redemandée avec
  le `sub` du lanceur à chaque requête ;
- les échecs : distant (message borné), démarrage à froid trop long, sorties manquantes ou
  hors liste, activation retirée en cours de route.
"""
import io
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.db import connections
from django.test import TestCase, TransactionTestCase
from PIL import Image

from api import lab_ai_jobs, storage_backend, tasks
from api.models import CadOperation, Job, Mesh, Photo

from .helpers import (
    ALICE, BOB, CHLOE, DAVID, SUB_ALICE, SUB_BOB, LabMixin, boite_ply,
)


def jpeg(largeur=64, hauteur=48) -> bytes:
    tampon = io.BytesIO()
    Image.new('RGB', (largeur, hauteur), (120, 90, 60)).save(tampon, format='JPEG')
    return tampon.getvalue()


IMAGES_TXT = (
    '# Image list\n'
    '1 0.9 0.1 0.2 0.3 1.5 -2.5 3.5 1 000.jpg\n'
    '10.0 20.0 -1\n'
    '2 1 0 0 0 0 0 0 1 002.jpg\n'
    '\n'
)
CAMERAS_TXT = '# Camera list\n1 SIMPLE_RADIAL 1200 900 1000.5 600 450 0.01\n'


class Horloge:
    """`lab_ai_jobs._clock` / `_sleep` : le temps n'avance que quand on attend."""

    def __init__(self):
        self.t = 1000.0
        self.attentes = []

    def clock(self):
        return self.t

    def sleep(self, s):
        self.attentes.append(s)
        self.t += s


class Base(LabMixin, TestCase):
    def setUp(self):
        self.monter_le_lab()
        self.alice, self.bob = self.client_de(ALICE), self.client_de(BOB)
        self.chloe = self.client_de(CHLOE)
        self.p = self.projet_partage(name='Moulin')
        self.horloge = Horloge()
        for nom, val in (('_clock', self.horloge.clock), ('_sleep', self.horloge.sleep)):
            patcher = mock.patch.object(lab_ai_jobs, nom, val)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.envois = {}
        for nom in ('run_reconstruction', 'run_cad_build'):
            patcher = mock.patch(f'api.views.{nom}.delay')
            self.envois[nom] = patcher.start()
            self.addCleanup(patcher.stop)

    def photos(self, projet=None, n=3, largeur=2400, hauteur=100):
        projet = projet or self.p
        for i in range(n):
            chemin = self.deposer(projet, f'projects/{projet.id}/photos/IMG_{i}.JPG', jpeg(largeur, hauteur))
            Photo.objects.create(project=projet, order=i, file=chemin)

    def lancer(self, client=None, projet=None, **corps):
        projet = projet or self.p
        return (client or self.alice).post(f'/api/projects/{projet.id}/reconstruct/', corps, format='json')


# ── Lancement ─────────────────────────────────────────────────────────────────
class LancementTests(Base):

    def test_ia_pas_prete_refus_avant_toute_creation_de_job(self):
        self.photos()
        cas = [
            (('not_ready', None), 409, 'ai_not_ready', None),
            (('not_ready', 'building'), 409, 'ai_not_ready', 'building'),
            (('not_ready', 'error'), 409, 'ai_not_ready', 'error'),
            (('budget', None), 409, 'ai_budget', None),
            (('not_allowed', None), 403, 'ai_not_allowed', None),
            (('unavailable', None), 502, 'ai_unavailable', None),
        ]
        for erreur, code_http, code, etat in cas:
            with self.subTest(erreur=erreur):
                self.hub.erreurs[SUB_ALICE] = erreur
                with self.captureOnCommitCallbacks(execute=True):
                    resp = self.lancer()
                self.assertEqual(resp.status_code, code_http)
                corps = resp.json()
                self.assertEqual(corps['code'], code)
                self.assertTrue(corps['detail'])
                self.assertEqual(corps.get('state'), etat)
                if code in ('ai_not_ready', 'ai_budget'):
                    self.assertTrue(corps['manage_url'].startswith('/oauth-hub/'))
                    self.assertTrue(corps['manage_label'])
        self.assertEqual(Job.objects.count(), 0)
        self.assertFalse(self.envois['run_reconstruction'].called)
        self.assertEqual(self.recon3d.appels, [])      # rien n'est parti vers Modal

    def test_service_absent_de_l_activation_a_mettre_a_jour(self):
        self.photos()
        self.hub.sans_recon3d = True
        resp = self.lancer()
        self.assertEqual(resp.status_code, 409)
        self.assertEqual((resp.json()['code'], resp.json()['state']), ('ai_not_ready', 'outdated'))
        self.assertEqual(Job.objects.count(), 0)

    def test_la_cle_est_verifiee_pour_le_sub_du_lanceur(self):
        self.photos()
        self.assertEqual(self.lancer(self.bob).status_code, 202)
        self.assertEqual(self.hub.appels, [SUB_BOB])
        self.assertEqual(Job.objects.get().params['sub'], SUB_BOB)

    def test_jeton_sans_sub_refuse(self):
        self.photos()
        sans_sub = self.client_de(ALICE, sub=None)
        resp = self.lancer(sans_sub)
        self.assertEqual((resp.status_code, resp.json()['code']), (403, 'ai_not_allowed'))
        self.assertEqual(Job.objects.count(), 0)

    def test_photos_bornees_comme_le_service(self):
        self.photos(n=2)
        self.assertEqual(self.lancer().status_code, 400)
        Photo.objects.bulk_create([Photo(project=self.p, order=i, file=f'x/{i}.jpg') for i in range(299)])
        resp = self.lancer()
        self.assertEqual(resp.status_code, 400)
        self.assertIn('300', resp.json()['detail'])
        self.assertEqual(Job.objects.count(), 0)

    def test_une_seule_reconstruction_par_utilisateur(self):
        self.photos()
        autre = self.projet(ALICE, name='Autre')
        self.photos(autre)
        self.assertEqual(self.lancer().status_code, 202)
        for statut in (Job.PENDING, Job.RUNNING):
            Job.objects.update(status=statut)
            with self.subTest(statut=statut):
                resp = self.lancer(projet=autre)      # même utilisateur, autre projet
                self.assertEqual(resp.status_code, 409)
                self.assertIn('votre compte', resp.json()['detail'])
        self.assertEqual(Job.objects.count(), 1)
        Job.objects.update(status=Job.DONE)
        self.assertEqual(self.lancer(projet=autre).status_code, 202)

    def test_un_autre_utilisateur_reconstruit_en_parallele(self):
        self.photos()
        self.assertEqual(self.lancer(self.alice).status_code, 202)
        Job.objects.update(status=Job.RUNNING)
        resp = self.lancer(self.bob)                   # Bob paie avec son propre compte
        self.assertEqual(resp.status_code, 202)
        self.assertEqual(sorted(j.params['sub'] for j in Job.objects.all()), [SUB_ALICE, SUB_BOB])

    def test_un_job_cao_se_lance_pendant_une_reconstruction(self):
        self.photos()
        CadOperation.objects.create(project=self.p, order=1, operation_type='PRIMITIVE_BOX')
        Job.objects.create(project=self.projet(DAVID), kind=Job.RECONSTRUCTION, status=Job.RUNNING,
                           params={'sub': 'sub-david'})
        resp = self.alice.post(f'/api/projects/{self.p.id}/cad-build/', {}, format='json')
        self.assertEqual(resp.status_code, 202)

    def test_une_reconstruction_se_lance_pendant_un_job_du_serveur(self):
        self.photos()
        Job.objects.create(project=self.projet(DAVID), kind=Job.CAD_BUILD, status=Job.RUNNING)
        self.assertEqual(self.lancer().status_code, 202)

    def test_le_verrou_global_ignore_les_reconstructions_mais_pas_les_autres(self):
        CadOperation.objects.create(project=self.p, order=1, operation_type='PRIMITIVE_BOX')
        Job.objects.create(project=self.projet(DAVID), kind=Job.REPAIR, status=Job.RUNNING)
        resp = self.alice.post(f'/api/projects/{self.p.id}/cad-build/', {}, format='json')
        self.assertEqual(resp.status_code, 409)

    def test_route_d_etat_de_l_ia(self):
        with mock.patch('api.lab_ai.status', return_value={'ready': True, 'code': None, 'state': None}):
            resp = self.alice.get('/api/ai-status/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['ready'], True)
        self.assertEqual(resp['Cache-Control'], 'no-store')


class CourseMemeUtilisateurTests(LabMixin, TransactionTestCase):
    """Deux lancements simultanés du même utilisateur, sur deux connexions réelles : le
    verrou de transaction par `sub` les sérialise (le second voit le job du premier)."""

    def setUp(self):
        self.monter_le_lab()
        patcher = mock.patch('api.views.run_reconstruction.delay')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_deux_lancements_simultanes_un_seul_job(self):
        projets = []
        for nom in ('Un', 'Deux'):
            projet = self.projet(ALICE, name=nom)
            for i in range(3):
                Photo.objects.create(project=projet, order=i, file=f'x/{nom}{i}.jpg')
            projets.append(projet)
        barriere = threading.Barrier(2, timeout=2)
        verrouiller = __import__('api.views', fromlist=['_lock_user_reconstructions'])._lock_user_reconstructions

        def verrouiller_puis_attendre(sub):
            try:
                barriere.wait()          # les deux requêtes arrivent ensemble au verrou
            except threading.BrokenBarrierError:
                pass
            verrouiller(sub)

        codes = []

        def lancer(projet):
            try:
                resp = self.client_de(ALICE).post(f'/api/projects/{projet.id}/reconstruct/', {}, format='json')
                codes.append(resp.status_code)
            finally:
                connections.close_all()

        with mock.patch('api.views._lock_user_reconstructions', side_effect=verrouiller_puis_attendre):
            fils = [threading.Thread(target=lancer, args=(p,)) for p in projets]
            for fil in fils:
                fil.start()
            for fil in fils:
                fil.join(timeout=30)
        self.assertEqual(sorted(codes), [202, 409])
        self.assertEqual(Job.objects.filter(kind=Job.RECONSTRUCTION).count(), 1)


# ── Tâche ─────────────────────────────────────────────────────────────────────
class TacheTests(Base):

    def setUp(self):
        super().setUp()
        self.recon3d.sorties = {
            'scene_dense_texture.ply': boite_ply(),
            'scene_dense_texture0.png': b'\x89PNG texture',
            'cameras.txt': CAMERAS_TXT.encode(),
            'images.txt': IMAGES_TXT.encode(),
        }

    def job(self, sub=SUB_ALICE, preset='rapide', projet=None):
        params = {'preset': preset}
        if sub is not None:
            params['sub'] = sub
        return Job.objects.create(project=projet or self.p, kind=Job.RECONSTRUCTION, params=params,
                                  owner_email=ALICE)

    def jouer(self, job):
        tasks.run_reconstruction.apply(args=[job.id])
        job.refresh_from_db()
        return job

    def travail(self, job) -> Path:
        return Path(self.scratch) / 'projects' / str(job.project_id) / f'work_{job.id}'

    def test_succes_meme_resultat_qu_avant_et_travail_distant_supprime(self):
        self.photos()
        self.maillage(self.p, version=2)
        job = self.jouer(self.job())
        self.assertEqual((job.status, job.progress), (Job.DONE, 100), job.message)
        self.assertIn('Reconstruction terminée : 2/3 photos utilisées', job.message)
        self.assertIn('8 sommets / 12 faces', job.message)
        self.assertIsNotNone(job.duration_seconds)
        self.assertTrue(job.celery_task_id)
        # Mesh versionné, PLY et glTF dans storage, aux chemins logiques d'avant.
        mesh = Mesh.objects.get(job=job)
        self.assertEqual((mesh.version, mesh.vertex_count, mesh.face_count), (3, 8, 12))
        self.assertEqual(mesh.file.name, f'projects/{self.p.id}/meshes/reconstruction_v3.ply')
        self.assertEqual(mesh.gltf_file.name, f'projects/{self.p.id}/meshes/reconstruction_v3.glb')
        espace = self.espace(self.p)
        self.assertEqual(self.storage.fichiers[(espace, mesh.file.name)], boite_ply())
        self.assertTrue(self.storage.fichiers[(espace, mesh.gltf_file.name)].startswith(b'glTF'))
        # Poses : rattachées par le nom déposé, intrinsèques dénormalisées.
        p0, p1, p2 = Photo.objects.filter(project=self.p).order_by('order')
        self.assertEqual(p0.camera_pose['quaternion_wxyz'], [0.9, 0.1, 0.2, 0.3])
        self.assertEqual(p0.camera_pose['intrinsics']['params'], [1000.5, 600.0, 450.0, 0.01])
        self.assertIsNone(p1.camera_pose)
        self.assertEqual(p2.camera_pose['translation'], [0.0, 0.0, 0.0])
        # Dépôts : nos noms, JPEG redimensionnés au préréglage, puis lancement.
        (travail_id,) = self.recon3d.travaux
        travail = self.recon3d.travaux[travail_id]
        self.assertEqual((travail['photos'], travail['features']), (3, 4096))
        self.assertEqual(sorted(travail['entrees']), ['000.jpg', '001.jpg', '002.jpg'])
        self.assertEqual(Image.open(io.BytesIO(travail['entrees']['000.jpg'])).size, (1200, 50))
        # Toujours supprimé, rien ne reste ici non plus.
        self.assertEqual(self.recon3d.supprimes, [travail_id])
        self.assertNotIn('remote_job_id', job.params)
        self.assertFalse(self.travail(job).exists())
        # Qui paie : toutes les requêtes avec la clé du lanceur, redemandée à chaque fois.
        cles = {a[2] for a in self.recon3d.appels}
        self.assertEqual(cles, {f'wk-{SUB_ALICE}'})
        self.assertEqual(len(self.hub.appels), len(self.recon3d.appels))
        self.assertEqual(set(self.hub.appels), {SUB_ALICE})
        # Sondage toutes les 10 s.
        self.assertTrue(self.horloge.attentes)
        self.assertEqual(set(self.horloge.attentes), {tasks.POLL_INTERVAL_S})

    def test_le_job_paie_avec_le_sub_du_lanceur_meme_s_il_n_est_pas_proprietaire(self):
        self.photos()
        job = self.jouer(self.job(sub=SUB_BOB))
        self.assertEqual(job.status, Job.DONE, job.message)
        self.assertEqual(set(self.hub.appels), {SUB_BOB})

    def test_progression_et_messages_recopies_par_etape(self):
        self.photos()
        vus = []
        original = Job.set_state

        def noter(job, status=None, progress=None, message=None):
            original(job, status, progress, message)
            vus.append((job.progress, job.message))

        with mock.patch.object(Job, 'set_state', noter):
            self.jouer(self.job())
        messages = [m for _, m in vus]
        self.assertIn(tasks.WAITING_MESSAGE, messages)
        self.assertIn("Extraction des points d'intérêt (SIFT)…", messages)
        self.assertIn('Densification du nuage de points…', messages)
        self.assertNotIn('texte distant', ' '.join(messages))     # message distant jamais recopié
        progres = [p for p, _ in vus]
        self.assertEqual(progres, sorted(progres))               # jamais en arrière
        self.assertIn(60, progres)

    def test_echec_distant_message_borne_et_travail_supprime(self):
        self.photos()
        self.recon3d.echec = 'TextureMesh a échoué\n' + 'x' * 5000
        job = self.jouer(self.job())
        self.assertEqual(job.status, Job.ERROR)
        self.assertTrue(job.message.startswith('Échec de la reconstruction : TextureMesh a échoué'))
        self.assertLessEqual(len(job.message), len('Échec de la reconstruction : ') + tasks.REMOTE_ERROR_MAX)
        self.assertEqual(len(self.recon3d.supprimes), 1)
        self.assertEqual(Mesh.objects.count(), 0)
        self.assertFalse(Photo.objects.filter(camera_pose__isnull=False).exists())
        self.assertFalse(self.travail(job).exists())

    def test_demarrage_a_froid_reessaye_avec_attente_croissante(self):
        self.photos()
        self.recon3d.froid = 4
        job = self.jouer(self.job())
        self.assertEqual(job.status, Job.DONE, job.message)
        self.assertEqual(self.horloge.attentes[:4], [2, 4, 8, 16])

    def test_demarrage_a_froid_trop_long_echec_warming_sans_travail_distant(self):
        self.photos()
        self.recon3d.froid = 10 ** 6
        job = self.jouer(self.job())
        self.assertEqual(job.status, Job.ERROR)
        self.assertEqual(job.message, 'Le modèle démarre, réessayez dans une minute.')
        self.assertLessEqual(sum(self.horloge.attentes), lab_ai_jobs.COLD_START_S)
        self.assertEqual(self.recon3d.travaux, {})

    def test_calcul_trop_long_abandonne_et_supprime(self):
        self.photos()
        self.recon3d.etats = [('running', 'mapper', 30)]       # ne finit jamais
        job = self.jouer(self.job())
        self.assertEqual(job.status, Job.ERROR)
        self.assertEqual(job.message, "Le modèle n'a pas répondu à temps.")
        self.assertEqual(len(self.recon3d.supprimes), 1)

    def test_activation_retiree_en_cours_de_route(self):
        self.photos()
        original = self.hub._cle

        def retirer_apres_le_lancement(user_token, on_behalf_of=None):
            if any(a[1].endswith('/start') for a in self.recon3d.appels):
                self.hub.erreurs[SUB_ALICE] = ('not_ready', None)
            return original(user_token, on_behalf_of)

        with mock.patch('api.lab_ai._fetch_key', side_effect=retirer_apres_le_lancement):
            job = self.jouer(self.job())
        self.assertEqual(job.status, Job.ERROR)
        self.assertEqual(job.message, "L'IA de cette application n'est pas activée pour votre compte.")
        # La suppression n'a pas pu se faire (plus de clé) : l'identifiant reste, sans 500.
        self.assertEqual(self.recon3d.supprimes, [])
        self.assertIn('remote_job_id', job.params)

    def test_budget_atteint_pendant_le_suivi(self):
        self.photos()
        self.recon3d.etats = [('running', 'mapper', 30)]
        original = self.hub._cle

        def budget_au_troisieme(user_token, on_behalf_of=None):
            if sum(1 for a in self.recon3d.appels if a[0] == 'GET') >= 2:
                self.hub.erreurs[SUB_ALICE] = ('budget', None)
            return original(user_token, on_behalf_of)

        with mock.patch('api.lab_ai._fetch_key', side_effect=budget_au_troisieme):
            job = self.jouer(self.job())
        self.assertEqual(job.status, Job.ERROR)
        self.assertIn('Crédit Modal', job.message)

    def test_suppression_en_panne_n_empeche_pas_la_fin(self):
        self.photos()
        self.recon3d.panne_suppression = True
        job = self.jouer(self.job())
        self.assertEqual(job.status, Job.DONE, job.message)
        self.assertIn('remote_job_id', job.params)       # gardé pour savoir ce qui reste chez Modal

    def test_sorties_manquantes_erreur_lisible(self):
        self.photos()
        del self.recon3d.sorties['scene_dense_texture.ply']
        job = self.jouer(self.job())
        self.assertEqual(job.status, Job.ERROR)
        self.assertIn('Aucune reconstruction exploitable', job.message)
        self.assertEqual(len(self.recon3d.supprimes), 1)

    def test_sortie_hors_liste_refusee(self):
        self.photos()
        self.recon3d.sorties['../../etc/passwd'] = b'x'
        job = self.jouer(self.job())
        self.assertEqual(job.status, Job.ERROR)
        self.assertEqual(job.message, "Le service d'IA est indisponible pour le moment.")
        self.assertFalse(any('/outputs/' in a[1] for a in self.recon3d.appels))
        self.assertEqual(len(self.recon3d.supprimes), 1)

    def test_texture_du_ply_lue_dans_le_dossier_du_travail_seulement(self):
        # Le PLY rendu par le service nomme sa texture librement (`comment TextureFile …`).
        dossier = Path(self.scratch) / 'dense'
        dossier.mkdir()
        (dossier / 'scene_dense_texture0.png').write_bytes(b'texture')
        secret = Path(self.scratch) / 'secret.png'
        secret.write_bytes(b'secret')
        resolveur = tasks.WorkdirResolver(str(dossier / 'scene_dense_texture.ply'), root=dossier)
        self.assertEqual(resolveur.get('scene_dense_texture0.png'), b'texture')
        for nom in (str(secret), '../secret.png'):
            with self.subTest(nom=nom), self.assertRaises(FileNotFoundError):
                resolveur.get(nom)

    def test_sans_sub_erreur_sans_appel(self):
        self.photos()
        job = self.jouer(self.job(sub=None))
        self.assertEqual(job.status, Job.ERROR)
        self.assertEqual(self.recon3d.appels, [])

    def test_moins_de_trois_photos_erreur_sans_appel(self):
        self.photos(n=2)
        job = self.jouer(self.job())
        self.assertEqual(job.status, Job.ERROR)
        self.assertIn('3 photos', job.message)
        self.assertEqual(self.recon3d.appels, [])

    def test_storage_arrete_pendant_l_export_travail_distant_supprime(self):
        self.photos()
        original = tasks._save_mesh_result

        def couper(*a, **k):
            self.storage.arrete = True
            return original(*a, **k)

        with mock.patch.object(tasks, '_save_mesh_result', couper):
            job = self.jouer(self.job())
        self.assertEqual(job.status, Job.ERROR)
        self.assertIn('storage injoignable', job.message)
        self.assertEqual(len(self.recon3d.supprimes), 1)

    def test_job_deja_libere_n_est_pas_calcule(self):
        self.photos()
        job = self.job()
        job.set_state(status=Job.ERROR, message='Interrompu par le redémarrage du worker : relancez le calcul.')
        job = self.jouer(job)
        self.assertEqual(job.status, Job.ERROR)
        self.assertEqual(self.recon3d.appels, [])


# ── Deux workers, deux files ──────────────────────────────────────────────────
class WorkersTests(LabMixin, TestCase):

    def setUp(self):
        self.monter_le_lab()
        projet = self.projet()
        self.recon = Job.objects.create(project=projet, kind=Job.RECONSTRUCTION, status=Job.RUNNING,
                                        params={'sub': SUB_ALICE, 'remote_job_id': 'a' * 32})
        self.cao = Job.objects.create(project=projet, kind=Job.CAD_BUILD, status=Job.RUNNING)

    @staticmethod
    def worker(*files):
        return SimpleNamespace(app=SimpleNamespace(amqp=SimpleNamespace(
            queues=SimpleNamespace(consume_from={f: object() for f in files}))))

    def statuts(self):
        self.recon.refresh_from_db()
        self.cao.refresh_from_db()
        return self.recon.status, self.cao.status

    def test_routage_des_taches(self):
        from django.conf import settings
        self.assertEqual(settings.CELERY_TASK_ROUTES['api.tasks.run_reconstruction'],
                         {'queue': 'reconstruction'})
        self.assertNotIn('api.tasks.run_cad_build', settings.CELERY_TASK_ROUTES)

    def test_redemarrage_du_worker_principal_ne_touche_pas_les_reconstructions(self):
        with mock.patch.object(tasks.supprimer_travail_distant, 'delay') as supprimer:
            tasks.liberer_jobs_orphelins(sender=self.worker('celery'))
        self.assertEqual(self.statuts(), (Job.RUNNING, Job.ERROR))
        supprimer.assert_not_called()

    def test_redemarrage_du_worker_distant_libere_ses_reconstructions_et_supprime_le_travail(self):
        with mock.patch.object(tasks.supprimer_travail_distant, 'delay') as supprimer:
            tasks.liberer_jobs_orphelins(sender=self.worker('reconstruction'))
        self.assertEqual(self.statuts(), (Job.ERROR, Job.RUNNING))
        supprimer.assert_called_once_with(SUB_ALICE, 'a' * 32)

    def test_tache_de_suppression(self):
        self.recon3d.travaux['a' * 32] = {'state': 'running'}
        tasks.supprimer_travail_distant.apply(args=[SUB_ALICE, 'a' * 32])
        self.assertEqual(self.recon3d.supprimes, ['a' * 32])
