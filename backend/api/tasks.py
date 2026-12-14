"""
Tâches Celery d'atelier-3d.

Job RECONSTRUCTION (chantier atelier-3d-modal, I5) : COLMAP (SfM, poses caméra) puis OpenMVS
(densify, mesh, texture) ne tournent plus sur le serveur du lab mais sur le GPU du compte Modal
de l'utilisateur qui lance (service `recon3d`, client `api/lab_ai_jobs.py`). La tâche
redimensionne les photos, les dépose, lance, suit l'état toutes les 10 s, récupère le maillage
texturé et les poses, puis termine ici exactement comme avant (poses → Photo.camera_pose,
PLY + glTF → storage, Mesh versionné). Elle tourne dans la file `reconstruction`, servie par le
worker `worker-distant` : une reconstruction qui attend Modal ne bloque aucun autre job.

Les correctifs du pipeline (drapeaux GPU de COLMAP, `TextureMesh -m`, `_FORTIFY_SOURCE`
d'OpenMVS) vivent désormais dans le gabarit `recon3d` d'oauth-hub, qui les applique.
"""
import os
import shutil
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import trimesh
from celery import shared_task
from celery.signals import worker_ready
from trimesh.resolvers import FilePathResolver
from django.core.files import File
from django.db.models import Max
from PIL import Image, ImageOps

import build123d as bd

from . import cad_assemble as cad_assemble_module
from . import lab_ai, lab_ai_jobs, storage_backend, storage_client
from . import cad_build as cad_build_module
from . import facade as facade_module
from . import repair as repair_module
from .models import Job, Mesh, Photo, PhotoLabel, Project, SemanticClass
from .reconstruction import PRESETS, DEFAULT_PRESET


#: Message d'un job interrompu par storage : l'erreur d'origine (requests) porte
#: l'adresse interne de storage, et `Job.message` est lu par tout membre du projet.
STORAGE_FAILURE_MESSAGE = 'Échec : storage injoignable ou en erreur. Relancez le job dans quelques instants.'

#: File Celery des reconstructions (CELERY_TASK_ROUTES, service compose `worker-distant`).
RECONSTRUCTION_QUEUE = 'reconstruction'


def _failure_message(exc: Exception) -> str:
    if isinstance(exc, storage_client.StorageClientError):
        return STORAGE_FAILURE_MESSAGE
    return str(exc)


class ReconstructionError(Exception):
    """Erreur métier (photos insuffisantes, SfM en échec…) — message affichable tel quel."""


class WorkdirResolver(FilePathResolver):
    """Fichiers compagnons d'un maillage (.mtl, .bin, textures) : lus dans le répertoire de
    travail du job, jamais ailleurs.

    Un glTF ou un OBJ envoyé par l'utilisateur — ou le PLY texturé rendu par le service de
    calcul (`comment TextureFile …`) — désigne ses compagnons par un chemin libre ; le résolveur
    par défaut de trimesh 4.x le suivait tel quel (chemin absolu, `../`) et versait le fichier
    lu dans le maillage rendu. `requirements.txt` admet encore trimesh 4 : la borne est tenue ici."""

    def __init__(self, source, root=None):
        super().__init__(source)
        self.root = Path(root or self.parent).resolve()

    def namespaced(self, namespace):
        return WorkdirResolver(os.path.join(self.parent, namespace), root=self.root)

    def get(self, name):
        name = str(name).strip()
        for candidate in (name, name.lstrip('/'), os.path.split(name)[-1]):
            path = (Path(self.parent) / candidate).resolve()
            if path.is_relative_to(self.root) and path.is_file():
                return path.read_bytes()
        raise FileNotFoundError(f'Fichier compagnon introuvable dans l’envoi : {name}')


def _copy_resized(src, dst: Path, max_size: int) -> None:
    """Écrit dans `dst` (JPEG) une version redimensionnée de `src`.

    `src` est un objet fichier ouvert, plus un chemin : les photos sont lues
    depuis storage (cf. api/storage_backend.py), il n'existe plus de chemin
    local d'où les lire. `dst`, en revanche, reste local — c'est le répertoire
    de travail du job, d'où les photos partent vers le service de calcul.
    """
    img = Image.open(src)
    img = ImageOps.exif_transpose(img)
    if max(img.size) > max_size:
        img.thumbnail((max_size, max_size), Image.LANCZOS)
    img.convert('RGB').save(dst, format='JPEG', quality=95)


def _parse_images_txt(images_txt: Path) -> dict:
    """cameras/images.txt COLMAP alterne 1 ligne de pose / 1 ligne de points2D."""
    lines = [l for l in images_txt.read_text().splitlines() if l.strip() and not l.startswith('#')]
    registered = {}
    i = 0
    while i < len(lines):
        parts = lines[i].split()
        _, qw, qx, qy, qz, tx, ty, tz, camera_id, name = parts[:10]
        registered[name] = {
            'quaternion_wxyz': [float(qw), float(qx), float(qy), float(qz)],
            'translation': [float(tx), float(ty), float(tz)],
            'camera_id': int(camera_id),
        }
        i += 2
    return registered


def _parse_cameras_txt(cameras_txt: Path) -> dict:
    """
    cameras.txt COLMAP : une ligne par caméra, 'CAMERA_ID MODEL WIDTH HEIGHT PARAMS[]'.
    Persisté depuis le Lot 4 (module Bâtiments, cf. facade.py) qui reprojette les
    faces du maillage vers chaque photo — a besoin des intrinsèques, pas
    seulement de la pose, pour ça. Le service `recon3d` appelle `feature_extractor`
    avec `--ImageReader.single_camera 1` et `--ImageReader.camera_model SIMPLE_RADIAL`
    (params = [f, cx, cy, k]), comme le faisait ce fichier avant le passage sur Modal.
    """
    cameras = {}
    for line in cameras_txt.read_text().splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        parts = line.split()
        camera_id, model, width, height = parts[0], parts[1], parts[2], parts[3]
        cameras[int(camera_id)] = {
            'model': model,
            'width': int(width),
            'height': int(height),
            'params': [float(p) for p in parts[4:]],
        }
    return cameras


def _record_camera_poses(txt_dir: Path, photos_by_name: dict) -> None:
    """Poses du modèle SfM retenu par le service (le plus fourni), déjà converti en TXT
    (`cameras.txt`, `images.txt`). `photos_by_name` : nom déposé → Photo. Le fichier vient
    d'un service distant : illisible ⇒ erreur au message fixe."""
    try:
        registered = _parse_images_txt(txt_dir / 'images.txt')
        cameras = _parse_cameras_txt(txt_dir / 'cameras.txt')
    except (ValueError, IndexError, UnicodeDecodeError, OSError):
        raise ReconstructionError('Poses caméra illisibles dans le résultat du calcul.') from None
    photos = list(photos_by_name.values())
    for name, photo in photos_by_name.items():
        pose = registered.get(name)
        if pose is not None:
            # Intrinsèques dénormalisées directement dans le JSON de la pose —
            # module Bâtiments (Lot 4) : la reprojection ne lit ensuite plus que
            # Photo.camera_pose.
            pose['intrinsics'] = cameras.get(pose['camera_id'])
        photo.camera_pose = pose
    Photo.objects.bulk_update(photos, ['camera_pose'])


def _save_mesh_result(project, job, textured_ply: Path, dense_dir: Path) -> Mesh:
    # Textures lues dans `dense_dir` seulement : le PLY vient du service de calcul.
    geom = trimesh.load(str(textured_ply), process=False,
                        resolver=WorkdirResolver(str(textured_ply), root=dense_dir))
    version = (project.meshes.aggregate(v=Max('version'))['v'] or 0) + 1
    mesh = Mesh(project=project, job=job, version=version)

    with open(textured_ply, 'rb') as fh:
        mesh.file.save(f'reconstruction_v{version}.ply', File(fh), save=False)

    # Export glTF pour le viewer three.js (format pivot interne = PLY, cf. to_do_3D.md).
    # Best-effort : le PLY reste exploitable même si cet export échoue.
    try:
        gltf_path = dense_dir / 'scene_dense_texture.glb'
        geom.export(str(gltf_path))
        with open(gltf_path, 'rb') as fh:
            mesh.gltf_file.save(f'reconstruction_v{version}.glb', File(fh), save=False)
    except Exception:
        pass

    mesh.vertex_count = len(geom.vertices) if hasattr(geom, 'vertices') else None
    mesh.face_count = len(geom.faces) if hasattr(geom, 'faces') else None
    mesh.save()
    return mesh


# ── Reconstruction sur le service `recon3d` (Modal de l'utilisateur) ───────────

#: Sondage de l'état du travail distant.
POLL_INTERVAL_S = 10
#: Le calcul distant est borné à 7 200 s (I3) ; au-delà de ce délai depuis le lancement
#: (file d'attente d'un GPU comprise), le job est abandonné et le travail distant supprimé.
REMOTE_DEADLINE_S = 7200 + 900
#: `error` d'I3 : « <étape> a échoué » + au plus 1 500 caractères ; recopié borné.
REMOTE_ERROR_MAX = 1700

STEP_MESSAGES = {
    'feature_extractor': "Extraction des points d'intérêt (SIFT)…",
    'exhaustive_matcher': 'Mise en correspondance des photos…',
    'mapper': 'Reconstruction des poses caméra (SfM)…',
    'image_undistorter': 'Undistortion des images…',
    'InterfaceCOLMAP': 'Conversion vers OpenMVS…',
    'DensifyPointCloud': 'Densification du nuage de points…',
    'ReconstructMesh': 'Reconstruction du maillage…',
    'TextureMesh': 'Texturage du maillage…',
}
WAITING_MESSAGE = "En attente d'une machine de calcul (GPU) sur votre compte Modal…"
STARTING_MESSAGE = 'Démarrage du calcul…'
REQUIRED_OUTPUTS = ('scene_dense_texture.ply', 'cameras.txt', 'images.txt')
NO_RESULT_MESSAGE = (
    "Aucune reconstruction exploitable : trop peu de recouvrement entre les photos, "
    "ou objet/scène insuffisamment texturé pour le SfM. Reprendre des photos avec "
    "davantage de recouvrement entre prises de vue consécutives."
)


def _remote_failure_message(error) -> str:
    if not isinstance(error, str) or not error.strip():
        return 'Échec de la reconstruction sur le service de calcul.'
    return f'Échec de la reconstruction : {error.strip()[:REMOTE_ERROR_MAX]}'


def _forget_remote_job(job: Job) -> None:
    job.params = {k: v for k, v in job.params.items() if k != 'remote_job_id'}
    job.save(update_fields=['params'])


@shared_task(bind=True)
def run_reconstruction(self, job_id: int):
    job = Job.objects.select_related('project').get(pk=job_id)
    if job.status != Job.PENDING:
        # Libéré entre-temps (worker redémarré : liberer_jobs_orphelins) — rien à calculer.
        return
    job.celery_task_id = self.request.id
    job.save(update_fields=['celery_task_id'])

    project = job.project
    preset = PRESETS.get(job.params.get('preset'), PRESETS[DEFAULT_PRESET])
    sub = job.params.get('sub')
    workdir = storage_backend.scratch_dir('projects', str(project.id), f'work_{job.id}')
    images_dir = workdir / 'images'
    dense_dir = workdir / 'dense'

    remote_id = None
    start = time.monotonic()
    try:
        job.set_state(status=Job.RUNNING, progress=2, message="Préparation des photos…")
        if not isinstance(sub, str) or not sub:
            raise ReconstructionError(
                "Reconstruction sans compte Modal associé : relancez-la."
            )
        photos = list(project.photos.order_by('order'))
        if len(photos) < lab_ai_jobs.MIN_PHOTOS:
            raise ReconstructionError(
                "Au moins 3 photos sont nécessaires pour lancer une reconstruction."
            )
        if len(photos) > lab_ai_jobs.MAX_PHOTOS:
            raise ReconstructionError(
                f"Au plus {lab_ai_jobs.MAX_PHOTOS} photos par reconstruction."
            )
        images_dir.mkdir(parents=True, exist_ok=True)
        # Noms de dépôt choisis ici (le nom d'une Photo est libre ; celui d'un dépôt I3 est
        # sur liste fermée) : les poses rendues sont rattachées par ce nom.
        photos_by_name = {}
        for i, photo in enumerate(photos):
            name = f'{i:03d}.jpg'
            with photo.file.open('rb') as source:
                _copy_resized(source, images_dir / name, preset['max_image_size'])
            photos_by_name[name] = photo

        job.set_state(progress=3, message='Envoi des photos à votre compte Modal…')
        remote_id = lab_ai_jobs.create(sub, len(photos_by_name), preset['max_num_features'])
        job.params = {**job.params, 'remote_job_id': remote_id}
        job.save(update_fields=['params'])
        for k, name in enumerate(photos_by_name, start=1):
            lab_ai_jobs.upload(sub, remote_id, name, (images_dir / name).read_bytes())
            job.set_state(message=f'Envoi des photos à votre compte Modal ({k}/{len(photos_by_name)})…')

        lab_ai_jobs.start(sub, remote_id)
        launched = lab_ai_jobs._clock()
        job.set_state(progress=5, message=WAITING_MESSAGE)
        while True:
            st = lab_ai_jobs.state(sub, remote_id)
            if st['state'] == 'done':
                break
            if st['state'] == 'failed':
                raise ReconstructionError(_remote_failure_message(st['error']))
            if st['state'] == 'running':
                message = STEP_MESSAGES.get(st['step'], STARTING_MESSAGE)
            else:
                message = WAITING_MESSAGE
            progress = max(job.progress, min(st['progress'], 95))
            if (progress, message) != (job.progress, job.message):
                job.set_state(progress=progress, message=message)
            if lab_ai_jobs._clock() - launched > REMOTE_DEADLINE_S:
                raise lab_ai.LabAIError('timeout')
            lab_ai_jobs._sleep(POLL_INTERVAL_S)

        job.set_state(progress=96, message='Récupération du résultat…')
        outputs = [o['name'] for o in st['outputs']]
        if not all(name in outputs for name in REQUIRED_OUTPUTS):
            raise ReconstructionError(NO_RESULT_MESSAGE)
        dense_dir.mkdir(parents=True, exist_ok=True)
        for name in outputs:
            lab_ai_jobs.download(sub, remote_id, name, dense_dir)
        _record_camera_poses(dense_dir, photos_by_name)
        n_resolved = sum(1 for p in photos if p.pose_resolved)

        job.set_state(progress=97, message="Export du résultat…")
        textured_ply = dense_dir / 'scene_dense_texture.ply'
        mesh = _save_mesh_result(project, job, textured_ply, dense_dir)

        elapsed = time.monotonic() - start
        job.duration_seconds = elapsed
        job.save(update_fields=['duration_seconds'])
        scale_warning = (
            "" if project.has_scale else
            " Échelle non calibrée : le maillage est à une échelle arbitraire "
            "(bloquant pour l'impression 3D — Lot 2)."
        )
        job.set_state(
            status=Job.DONE, progress=100,
            message=(
                f"Reconstruction terminée : {n_resolved}/{len(photos)} photos utilisées, "
                f"maillage {mesh.vertex_count or '?'} sommets / {mesh.face_count or '?'} faces, "
                f"calculé en {int(elapsed // 60)}m{int(elapsed % 60):02d}s.{scale_warning}"
            ),
        )
    except Exception as exc:
        job.set_state(status=Job.ERROR, message=_failure_message(exc))
    finally:
        # Toujours : le travail distant (photos, maillage) ne reste jamais chez Modal,
        # ni les intermédiaires ici.
        if remote_id is not None and lab_ai_jobs.delete(sub, remote_id):
            _forget_remote_job(job)
        shutil.rmtree(workdir, ignore_errors=True)


@shared_task
def supprimer_travail_distant(sub: str, remote_job_id: str):
    """Suppression d'un travail distant laissé par un job interrompu (worker redémarré)."""
    lab_ai_jobs.delete(sub, remote_job_id)


@shared_task(bind=True)
def run_mesh_import(self, job_id: int):
    """
    Job MESH_IMPORT (mode d'initialisation « Photos client ») : convertit un
    maillage déjà reconstruit par le client avec son propre logiciel de
    photogrammétrie vers le format pivot PLY + glTF, exactement comme les 4
    autres pipelines (cf. _save_mesh_result) — seule l'origine du maillage
    change, pas son traitement une fois obtenu. Le(s) fichier(s) uploadé(s)
    (fichier principal + éventuels compagnons .mtl/texture/.bin) ont déjà été
    écrits dans le répertoire de travail par MeshImportLaunchView (cf.
    api/views.py), avant même la création de ce job Celery — rien à
    télécharger depuis storage ici.

    `trimesh.load()` d'un OBJ multi-groupes ou d'un glTF renvoie une `Scene`
    (plusieurs géométries nommées), pas un `Trimesh` unique — à la différence
    des 4 autres pipelines qui ne manipulent qu'un maillage déjà fusionné.
    Fusionné ici via `Scene.dump(concatenate=True)` : le reste de l'app (Part.
    face_ids, SemanticClass.face_ids, mesh-viewer raycast) suppose partout un
    unique Trimesh dont l'ordre des faces à l'export GLB fait référence (cf.
    api/models.py, commentaire de Part.face_ids) — une Scene à plusieurs noeuds
    casserait cette invariance.
    """
    job = Job.objects.select_related('project').get(pk=job_id)
    job.celery_task_id = self.request.id
    job.save(update_fields=['celery_task_id'])

    project = job.project
    start = time.monotonic()
    try:
        job.set_state(status=Job.RUNNING, progress=10, message="Chargement du maillage importé…")
        workdir = storage_backend.scratch_dir('projects', str(project.id), f'work_{job.id}')
        primary_name = job.params.get('primary_filename')
        primary_path = workdir / primary_name if primary_name else None
        if not primary_path or not primary_path.exists():
            raise ReconstructionError(
                "Fichier principal introuvable dans le répertoire de travail du job."
            )

        job.set_state(progress=30, message="Lecture du maillage (trimesh)…")
        geom = trimesh.load(str(primary_path), process=False, force='mesh',
                            resolver=WorkdirResolver(str(primary_path), root=workdir))
        if isinstance(geom, trimesh.Scene):
            geom = trimesh.util.concatenate(geom.dump())
        if not hasattr(geom, 'vertices') or len(geom.vertices) == 0:
            raise ReconstructionError(
                "Le fichier importé ne contient aucune géométrie exploitable."
            )

        job.set_state(progress=70, message="Export du résultat…")
        version = (project.meshes.aggregate(v=Max('version'))['v'] or 0) + 1
        mesh = Mesh(project=project, job=job, version=version, is_watertight=bool(geom.is_watertight))

        ply_path = workdir / f'import_v{version}.ply'
        geom.export(str(ply_path))
        with open(ply_path, 'rb') as fh:
            mesh.file.save(f'import_v{version}.ply', File(fh), save=False)

        # Export glTF pour le viewer three.js — best-effort comme pour les
        # autres jobs (cf. _save_mesh_result) : le PLY reste exploitable même
        # si cet export échoue (ex. texture référencée introuvable).
        try:
            gltf_path = workdir / f'import_v{version}.glb'
            geom.export(str(gltf_path))
            with open(gltf_path, 'rb') as fh:
                mesh.gltf_file.save(f'import_v{version}.glb', File(fh), save=False)
        except Exception:
            pass

        mesh.vertex_count = len(geom.vertices)
        mesh.face_count = len(geom.faces)
        mesh.save()

        elapsed = time.monotonic() - start
        job.duration_seconds = elapsed
        job.save(update_fields=['duration_seconds'])
        scale_warning = (
            "" if project.has_scale else
            " Échelle non calibrée : le maillage est à une échelle arbitraire "
            "(bloquant pour l'impression 3D — Lot 2)."
        )
        job.set_state(
            status=Job.DONE, progress=100,
            message=(
                f"Import terminé : {mesh.vertex_count or '?'} sommets / {mesh.face_count or '?'} faces, "
                f"calculé en {int(elapsed // 60)}m{int(elapsed % 60):02d}s.{scale_warning}"
            ),
        )
    except Exception as exc:
        job.set_state(status=Job.ERROR, message=_failure_message(exc))


@shared_task(bind=True)
def run_repair(self, job_id: int):
    """
    Job REPAIR (Lot 2, module Impression 3D) : réparation watertight + décimation
    du dernier maillage du projet, via `repair.repair_mesh()`. Verrou global des
    jobs du serveur (posé côté vue, cf. RepairLaunchView).
    """
    job = Job.objects.select_related('project').get(pk=job_id)
    job.celery_task_id = self.request.id
    job.save(update_fields=['celery_task_id'])

    project = job.project
    start = time.monotonic()
    try:
        job.set_state(status=Job.RUNNING, progress=5, message="Chargement du maillage source…")
        source = project.meshes.order_by('-version').first()
        if source is None:
            raise repair_module.RepairError(
                "Aucun maillage à réparer pour ce projet — lancez d'abord une reconstruction."
            )

        workdir = storage_backend.scratch_dir('projects', str(project.id), f'work_{job.id}')
        output_ply = workdir / 'repaired.ply'

        job.set_state(progress=15, message="Réparation watertight (fermeture des trous, non-manifold)…")
        target_faces = job.params.get('target_faces')
        with storage_backend.local_copy(source.file) as source_local:
            report = repair_module.repair_mesh(source_local, output_ply, target_faces)

        job.set_state(progress=80, message="Export du résultat…")
        version = (project.meshes.aggregate(v=Max('version'))['v'] or 0) + 1
        mesh = Mesh(
            project=project, job=job, version=version,
            is_watertight=report['after']['is_watertight'], repair_report=report,
        )
        with open(output_ply, 'rb') as fh:
            mesh.file.save(f'repaired_v{version}.ply', File(fh), save=False)

        # Export glTF pour le viewer three.js — best-effort comme pour la
        # reconstruction (cf. _save_mesh_result) : le PLY réparé reste
        # exploitable même si cet export échoue.
        try:
            import trimesh
            geom = trimesh.load(str(output_ply), process=False)
            gltf_path = workdir / 'repaired.glb'
            geom.export(str(gltf_path))
            with open(gltf_path, 'rb') as fh:
                mesh.gltf_file.save(f'repaired_v{version}.glb', File(fh), save=False)
            mesh.vertex_count = len(geom.vertices)
            mesh.face_count = len(geom.faces)
        except Exception:
            pass
        mesh.save()

        elapsed = time.monotonic() - start
        job.duration_seconds = elapsed
        job.save(update_fields=['duration_seconds'])

        method_label = (
            "reconstruction de Poisson (maillage trop dégradé pour une réparation conventionnelle)"
            if report['method'] == 'poisson' else "fermeture de trous / correction non-manifold"
        )
        job.set_state(
            status=Job.DONE, progress=100,
            message=(
                f"Réparation terminée ({method_label}) : "
                f"{report['before']['number_holes']} trou(s) → {report['after']['number_holes']}, "
                f"{mesh.vertex_count or '?'} sommets / {mesh.face_count or '?'} faces, "
                f"{'watertight' if mesh.is_watertight else 'toujours NON watertight'} — "
                f"calculé en {int(elapsed // 60)}m{int(elapsed % 60):02d}s."
            ),
        )
    except Exception as exc:
        job.set_state(status=Job.ERROR, message=_failure_message(exc))


@shared_task(bind=True)
def run_facade_segmentation(self, job_id: int):
    """
    Job SEGMENTATION_FACADE (Lot 4, module Bâtiments) : segmentation sémantique
    murs/fenêtres/portes/toit du dernier maillage du projet par rétro-projection
    multi-vues (cf. facade.py) à partir des `PhotoLabel` déjà posés. Même verrou
    global que RECONSTRUCTION/REPAIR (posé côté vue, cf. FacadeLaunchView).
    """
    job = Job.objects.select_related('project').get(pk=job_id)
    job.celery_task_id = self.request.id
    job.save(update_fields=['celery_task_id'])

    project = job.project
    start = time.monotonic()
    try:
        job.set_state(status=Job.RUNNING, progress=2, message="Préparation…")
        source = project.meshes.order_by('-version').first()
        if source is None:
            raise facade_module.FacadeError(
                "Aucun maillage pour ce projet — lancez d'abord une reconstruction."
            )
        photos = [p for p in project.photos.all() if p.pose_resolved]
        if not photos:
            raise facade_module.FacadeError(
                "Aucune photo avec une pose caméra résolue — ce module réutilise "
                "obligatoirement les poses du Lot 1 (Reconstruction)."
            )
        photo_ids = [p.id for p in photos]
        labels_by_photo = defaultdict(dict)
        for label in PhotoLabel.objects.filter(photo_id__in=photo_ids):
            labels_by_photo[label.photo_id][label.region_index] = label.semantic_class
        if not labels_by_photo:
            raise facade_module.FacadeError(
                "Aucune région labellisée — clique au moins une région par classe "
                "sur une ou deux photos avant de lancer la segmentation."
            )

        job.set_state(progress=4, message="Chargement du maillage source…")
        with storage_backend.local_copy(source.file) as source_local:
            geom = trimesh.load(str(source_local), process=False)

        def progress_cb(i, n, photo):
            job.set_state(
                progress=5 + int(60 * (i + 1) / max(n, 1)),
                message=f"Segmentation 2D + projection ({i + 1}/{n} photos)…",
            )

        class_id, class_names = facade_module.classify_faces(geom, photos, labels_by_photo, progress_cb)

        job.set_state(progress=70, message="Régularisation des murs (RANSAC)…")
        vertices, walls = facade_module.regularize_walls(geom, class_id, class_names)

        job.set_state(progress=80, message="Régularisation des ouvertures (fenêtres/portes)…")
        class_id = facade_module.regularize_openings(vertices, geom.faces, class_id, class_names, walls)

        job.set_state(progress=90, message="Export du résultat…")
        workdir = storage_backend.scratch_dir('projects', str(project.id), f'work_{job.id}')
        workdir.mkdir(parents=True, exist_ok=True)

        version = (project.meshes.aggregate(v=Max('version'))['v'] or 0) + 1
        mesh = Mesh(project=project, job=job, version=version)

        out_ply = workdir / 'facade.ply'
        facade_module.export_ply_with_class_id(vertices, geom.faces, class_id, out_ply)
        with open(out_ply, 'rb') as fh:
            mesh.file.save(f'facade_v{version}.ply', File(fh), save=False)

        try:
            gltf_path = workdir / 'facade.glb'
            facade_module.export_gltf_by_class(vertices, geom.faces, class_id, class_names, gltf_path)
            with open(gltf_path, 'rb') as fh:
                mesh.gltf_file.save(f'facade_v{version}.glb', File(fh), save=False)
        except Exception:
            pass

        mesh.vertex_count = len(vertices)
        mesh.face_count = len(geom.faces)
        mesh.save()

        for i, name in enumerate(class_names):
            face_ids = np.nonzero(class_id == i)[0].tolist()
            if not face_ids:
                continue
            SemanticClass.objects.create(
                mesh=mesh, name=facade_module.CLASS_LABELS.get(name, name),
                color=facade_module.CLASS_COLORS.get(name, '#888888'), face_ids=face_ids,
            )

        elapsed = time.monotonic() - start
        job.duration_seconds = elapsed
        job.save(update_fields=['duration_seconds'])

        n_classified = int((class_id >= 0).sum())
        classes_summary = ', '.join(
            f"{facade_module.CLASS_LABELS.get(n, n)} ({int((class_id == i).sum())})"
            for i, n in enumerate(class_names)
        )
        job.set_state(
            status=Job.DONE, progress=100,
            message=(
                f"Segmentation terminée : {n_classified}/{len(class_id)} faces classées"
                f"{' — ' + classes_summary if classes_summary else ''}, "
                f"calculé en {int(elapsed // 60)}m{int(elapsed % 60):02d}s."
            ),
        )
    except Exception as exc:
        job.set_state(status=Job.ERROR, message=_failure_message(exc))


@shared_task(bind=True)
def run_cad_build(self, job_id: int):
    """
    Job CAD_BUILD (Lot 5.1, module Conception CAO) : évalue l'historique
    CadOperation du projet en un nouveau Mesh (STEP exact + glTF tessellé),
    via cad_build.py (build123d/cq_gears). Même verrou global que les autres
    jobs lourds (posé côté vue, cf. CadBuildLaunchView) — en pratique un
    calcul de quelques secondes à quelques minutes, pas d'estimation de durée
    exposée contrairement à Reconstruction/Segmentation (pas dans le besoin
    du Lot 5, cf. to_do_3D.md).
    """
    job = Job.objects.select_related('project').get(pk=job_id)
    job.celery_task_id = self.request.id
    job.save(update_fields=['celery_task_id'])

    project = job.project
    start = time.monotonic()
    try:
        job.set_state(status=Job.RUNNING, progress=10, message="Évaluation de l'historique CAO…")
        operations = list(project.cad_operations.order_by('order'))
        if not operations:
            raise cad_build_module.CadBuildError(
                "Aucune opération CAO à évaluer pour ce projet."
            )
        sketches_by_id = {s.id: s for s in project.cad_sketches.all()}
        shape = cad_build_module.evaluate_operations(operations, sketches_by_id)

        job.set_state(progress=50, message="Export STEP…")
        workdir = storage_backend.scratch_dir('projects', str(project.id), f'work_{job.id}')
        workdir.mkdir(parents=True, exist_ok=True)
        version = (project.meshes.aggregate(v=Max('version'))['v'] or 0) + 1
        mesh = Mesh(project=project, job=job, version=version)

        step_path = workdir / f'cad_v{version}.step'
        bd.export_step(shape, str(step_path))
        with open(step_path, 'rb') as fh:
            mesh.step_file.save(f'cad_v{version}.step', File(fh), save=False)

        # Tessellation OCCT (BRepMesh_IncrementalMesh, à déflections réglables,
        # cf. to_do_3D.md) → PLY pivot (mesh.file, lu tel quel par Impression/
        # Mouvements/Bâtiments, cf. to_do_3D.md « Architecture actuelle ») +
        # glTF pour le viewer. OCCT tessellise chaque face indépendamment : les
        # sommets d'une arête partagée par deux faces ne sont PAS fusionnés
        # d'office (constaté : la liste de sommets brute n'est pas watertight
        # même pour un solide valide) — merge_vertices() les ressoude, seul
        # moyen d'obtenir un maillage réellement watertight et des comptes
        # sommets/faces cohérents avec le reste de l'app (qui les lit sur un
        # Trimesh unique, jamais sur une Scene multi-géométries).
        job.set_state(progress=75, message="Tessellation du maillage…")
        linear_deflection = float(job.params.get('linear_deflection', 0.1))
        angular_deflection = float(job.params.get('angular_deflection', 0.3))
        vertices, triangles = shape.tessellate(linear_deflection, angular_deflection)
        vertices_np = [(v.X, v.Y, v.Z) for v in vertices]
        geom = trimesh.Trimesh(vertices=vertices_np, faces=triangles, process=False)
        geom.merge_vertices()

        ply_path = workdir / f'cad_v{version}.ply'
        geom.export(str(ply_path))
        with open(ply_path, 'rb') as fh:
            mesh.file.save(f'cad_v{version}.ply', File(fh), save=False)

        # Export glTF best-effort, comme pour les autres jobs (cf.
        # _save_mesh_result) : le PLY reste exploitable même si celui-ci échoue.
        try:
            gltf_path = workdir / f'cad_v{version}.glb'
            geom.export(str(gltf_path))
            with open(gltf_path, 'rb') as fh:
                mesh.gltf_file.save(f'cad_v{version}.glb', File(fh), save=False)
        except Exception:
            pass

        mesh.vertex_count = len(geom.vertices)
        mesh.face_count = len(geom.faces)
        mesh.is_watertight = bool(geom.is_watertight)
        mesh.linear_deflection = linear_deflection
        mesh.angular_deflection = angular_deflection
        mesh.save()

        elapsed = time.monotonic() - start
        job.duration_seconds = elapsed
        job.save(update_fields=['duration_seconds'])
        job.set_state(
            status=Job.DONE, progress=100,
            message=(
                f"Construction CAO terminée : {mesh.vertex_count or '?'} sommets / "
                f"{mesh.face_count or '?'} faces, calculé en {int(elapsed // 60)}m{int(elapsed % 60):02d}s."
            ),
        )
    except Exception as exc:
        job.set_state(status=Job.ERROR, message=_failure_message(exc))


@shared_task(bind=True)
def run_cad_assemble(self, job_id: int):
    """
    Job CAD_ASSEMBLE (Lot 5.2, module Conception CAO) : résout un
    Project(ASSEMBLY) via cad_assemble.py (FreeCAD headless, workbench
    Assembly/OndselSolver) — même verrou global que les autres jobs lourds
    (posé côté vue, cf. CadAssembleLaunchView). Sauvegarde le placement résolu
    de chaque CadAssemblyInstance, puis exporte le composé replacé en un
    nouveau Mesh du Project(ASSEMBLY) (STEP + glTF), réutilisant exactement le
    même pipeline de tessellation que run_cad_build (round-trip par STEP pour
    ré-importer le composé FreeCAD/OCCT dans build123d/OCP, cf. cad_assemble.py
    — les deux bindings OCCT ne sont pas directement interopérables en mémoire).
    """
    job = Job.objects.select_related('project').get(pk=job_id)
    job.celery_task_id = self.request.id
    job.save(update_fields=['celery_task_id'])

    project = job.project
    start = time.monotonic()
    try:
        workdir = storage_backend.scratch_dir('projects', str(project.id), f'work_{job.id}')
        workdir.mkdir(parents=True, exist_ok=True)

        job.set_state(status=Job.RUNNING, progress=10, message="Résolution de l'assemblage (FreeCAD)…")
        placements = cad_assemble_module.resolve_assembly(project, workdir)

        job.set_state(progress=40, message="Enregistrement des placements résolus…")
        for instance in project.cad_instances.all():
            instance.placement = placements[str(instance.id)]
            instance.save(update_fields=['placement'])

        job.set_state(progress=55, message="Export STEP de l'assemblage…")
        version = (project.meshes.aggregate(v=Max('version'))['v'] or 0) + 1
        mesh = Mesh(project=project, job=job, version=version)

        step_path = workdir / 'assembly_result.step'

        # Round-trip STEP -> build123d/OCP : cf. cad_assemble.py, les deux
        # bindings OCCT (FreeCAD natif côté worker freecadcmd, OCP ici) ne
        # s'échangent pas de forme en mémoire, seulement via fichier — le
        # worker a déjà écrit ce STEP, on le relit tel quel.
        bd_shape = bd.import_step(str(step_path))
        with open(step_path, 'rb') as fh:
            mesh.step_file.save(f'cad_v{version}.step', File(fh), save=False)

        job.set_state(progress=75, message="Tessellation du maillage…")
        linear_deflection = float(job.params.get('linear_deflection', 0.1))
        angular_deflection = float(job.params.get('angular_deflection', 0.3))
        vertices, triangles = bd_shape.tessellate(linear_deflection, angular_deflection)
        vertices_np = [(v.X, v.Y, v.Z) for v in vertices]
        geom = trimesh.Trimesh(vertices=vertices_np, faces=triangles, process=False)
        geom.merge_vertices()

        ply_path = workdir / f'cad_v{version}.ply'
        geom.export(str(ply_path))
        with open(ply_path, 'rb') as fh:
            mesh.file.save(f'cad_v{version}.ply', File(fh), save=False)

        # glTF de l'assemblage : un noeud nommé PAR INSTANCE (pas le composé
        # fusionné ci-dessus, qui perdrait quelle face appartient à quelle
        # pièce) — cf. to_do_3D.md / demande utilisateur : pouvoir
        # afficher/masquer chaque pièce dans le viewer. Chaque instance est
        # tessellée depuis SON PROPRE STEP (pas depuis le composé), puis
        # replacée via le placement résolu (position + quaternion) — plus
        # robuste que d'indexer les solides du composé par position, qui
        # dépendrait de l'ordre de préservation à travers l'aller-retour STEP.
        try:
            scene = trimesh.Scene()
            for instance in project.cad_instances.select_related('source_mesh').all():
                with storage_backend.local_copy(instance.source_mesh.step_file) as step_local:
                    inst_shape = bd.import_step(str(step_local))
                inst_vertices, inst_triangles = inst_shape.tessellate(linear_deflection, angular_deflection)
                inst_vertices_np = [(v.X, v.Y, v.Z) for v in inst_vertices]
                inst_geom = trimesh.Trimesh(vertices=inst_vertices_np, faces=inst_triangles, process=False)
                inst_geom.merge_vertices()

                plc = instance.placement
                qx, qy, qz, qw = plc['quaternion_xyzw']
                transform = trimesh.transformations.quaternion_matrix([qw, qx, qy, qz])
                transform[:3, 3] = plc['position']
                inst_geom.apply_transform(transform)

                node_name = instance.label or f'instance_{instance.id}'
                scene.add_geometry(inst_geom, node_name=node_name, geom_name=node_name)

            gltf_path = workdir / f'cad_v{version}.glb'
            scene.export(str(gltf_path))
            with open(gltf_path, 'rb') as fh:
                mesh.gltf_file.save(f'cad_v{version}.glb', File(fh), save=False)
        except Exception:
            pass

        mesh.vertex_count = len(geom.vertices)
        mesh.face_count = len(geom.faces)
        mesh.is_watertight = bool(geom.is_watertight)
        mesh.linear_deflection = linear_deflection
        mesh.angular_deflection = angular_deflection
        mesh.save()

        project.assembly_status = Project.SOLVED
        project.save(update_fields=['assembly_status'])

        elapsed = time.monotonic() - start
        job.duration_seconds = elapsed
        job.save(update_fields=['duration_seconds'])
        job.set_state(
            status=Job.DONE, progress=100,
            message=(
                f"Assemblage résolu : {len(placements)} instance(s) placée(s), "
                f"{mesh.vertex_count or '?'} sommets / {mesh.face_count or '?'} faces, "
                f"calculé en {int(elapsed // 60)}m{int(elapsed % 60):02d}s."
            ),
        )
    except Exception as exc:
        project.assembly_status = Project.ASSEMBLY_ERROR
        project.save(update_fields=['assembly_status'])
        job.set_state(status=Job.ERROR, message=_failure_message(exc))


def _consumed_queues(sender):
    """Files servies par le worker qui démarre (`-Q`), ou None si on ne sait pas les lire."""
    try:
        return set(sender.app.amqp.queues.consume_from)
    except (AttributeError, TypeError):
        return None


@worker_ready.connect
def liberer_jobs_orphelins(sender=None, **kwargs):
    """Au démarrage d'un worker aucun de SES jobs ne tourne réellement : ceux restés
    PENDING/RUNNING (redéploiement pendant un calcul) passent en ERROR, sinon le verrou
    répond 409 à tout le monde.

    Deux workers (docker-compose.yml) : `worker-distant` (file `reconstruction`) ne libère que
    les reconstructions, `worker` (file par défaut) que les autres jobs — redémarrer l'un ne
    touche jamais un calcul de l'autre. Une reconstruction libérée fait supprimer son travail
    distant (tâche `supprimer_travail_distant`, réessais du démarrage à froid compris)."""
    queues = _consumed_queues(sender)
    orphans = Job.objects.filter(status__in=[Job.PENDING, Job.RUNNING])
    if queues is not None:
        if RECONSTRUCTION_QUEUE not in queues:
            orphans = orphans.exclude(kind=Job.RECONSTRUCTION)
        elif len(queues) == 1:
            orphans = orphans.filter(kind=Job.RECONSTRUCTION)
    remote = [
        (p.get('sub'), p.get('remote_job_id'))
        for p in orphans.filter(kind=Job.RECONSTRUCTION).values_list('params', flat=True)
        if isinstance(p, dict) and p.get('sub') and p.get('remote_job_id')
    ]
    freed = orphans.update(
        status=Job.ERROR,
        message='Interrompu par le redémarrage du worker : relancez le calcul.',
    )
    for sub, remote_id in remote:
        try:
            supprimer_travail_distant.delay(sub, remote_id)
        except Exception:   # courtier injoignable : le service purge après 24 h
            pass
    return freed
