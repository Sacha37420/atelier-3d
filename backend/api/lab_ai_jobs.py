"""Client des travaux longs de l'IA du lab — service `recon3d` (chantier atelier-3d-modal, I3 v1 / I5).

Propre à atelier-3d : `lab_ai.py` reste identique au gabarit (empreinte vérifiée) et ne connaît
que les appels requête → réponse. Ce module en réutilise la remise de clé (`lab_ai._fetch_key`)
et les erreurs (`lab_ai.LabAIError`, codes existants seulement).

Qui paie : toujours le `sub` Keycloak de l'utilisateur qui a lancé le job (`on_behalf_of`),
jamais celui de qui regarde. La clé est redemandée à oauth-hub à CHAQUE requête (création,
chaque dépôt, lancement, chaque sondage, chaque sortie, suppression) : une désactivation ou
un budget atteint prennent effet aussitôt.

Sécurité, comme `lab_ai` :
- aucune redirection suivie (`allow_redirects=False`) : `requests` renverrait `Modal-Key` et
  `Modal-Secret` à l'hôte de la redirection ;
- jamais `str(exc)` d'une exception `requests` (elle porte l'URL), jamais un message distant
  journalisé ou rendu tel quel : le journal ne reçoit que la phase et un code HTTP. Seule
  exception voulue (I5) : le champ `error` d'un travail en échec, qui est la sortie de
  COLMAP/OpenMVS, recopié borné par l'appelant ;
- le retour du service est une donnée non fiable : noms de sortie sur liste fermée, nombre et
  tailles bornés, octets écrits sous un nom que nous choisissons.
"""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path

import requests

from . import lab_ai

logger = logging.getLogger(__name__)

SERVICE = 'recon3d'

#: Démarrage à froid du serveur Modal (0 conteneur au repos) : 503 réessayé pendant 600 s au plus.
COLD_START_S = 600
_RETRY_FIRST_S = 2
_RETRY_CAP_S = 30

#: Délais par requête : courts pour l'état, longs pour les octets.
_SHORT_TIMEOUT_S = 60
_FILE_TIMEOUT_S = 300

#: Bornes du retour (le PLY texturé et ses textures font des dizaines à centaines de Mo).
MAX_OUTPUTS = 64
MAX_OUTPUT_BYTES = 1 << 30            # 1 Gio par fichier
MAX_TOTAL_OUTPUT_BYTES = 2 << 30      # 2 Gio en tout
_CHUNK = 1 << 20

#: Bornes I3 de la création.
MIN_PHOTOS, MAX_PHOTOS = 3, 300
MAX_INPUT_BYTES = 25 * 1024 * 1024

_JOB_ID_RE = re.compile(r'^[0-9a-f]{32}$')
_INPUT_NAME_RE = re.compile(r'^[A-Za-z0-9_.-]{1,80}\.(jpg|jpeg|png)$')
OUTPUT_NAME_RE = re.compile(
    r'^(scene_dense_texture\.ply|scene_dense_texture[0-9]+\.(png|jpg)|cameras\.txt|images\.txt)$'
)
STATES = ('created', 'queued', 'running', 'done', 'failed')
STEPS = ('feature_extractor', 'exhaustive_matcher', 'mapper', 'image_undistorter',
         'InterfaceCOLMAP', 'DensifyPointCloud', 'ReconstructMesh', 'TextureMesh')

# Remplaçables par les tests (aucune attente réelle).
_sleep = time.sleep
_clock = time.monotonic


def _fail(code: str, phase: str, http_status=None, state=None):
    """Journalise la phase et le code HTTP seulement, puis lève l'erreur au message fixe."""
    exc = lab_ai.LabAIError(code, state)
    if http_status is None:
        logger.warning('lab_ai_jobs : %s, échec %s.', phase, code)
    else:
        logger.warning('lab_ai_jobs : %s, HTTP %s, échec %s.', phase, http_status, code)
    exc.__cause__ = None
    raise exc


def _endpoint(sub: str) -> tuple[str, dict]:
    """Adresse du service et en-têtes de la clé, redemandés à oauth-hub."""
    if not sub:
        raise ValueError('lab_ai_jobs : sub manquant.')
    key = lab_ai._fetch_key(None, on_behalf_of=sub)
    base = key['endpoints'].get(SERVICE)
    if not isinstance(base, str) or not base:
        # Service absent de l'activation : environnement à mettre à jour depuis « Mes IA ».
        _fail('not_ready', 'adresse du service', state='outdated')
    if not base.startswith('https://'):
        _fail('unavailable', 'adresse du service hors https')
    return base.rstrip('/'), {'Modal-Key': key['key_id'], 'Modal-Secret': key['key_secret']}


def check_ready(sub: str) -> None:
    """Lève `LabAIError` si l'IA d'atelier-3d n'est pas prête pour ce compte (aucun appel à Modal)."""
    _endpoint(sub)


def _request(sub: str, method: str, path: str, phase: str, *, expect: set, timeout: float,
             cold_start_s: float = COLD_START_S, **kwargs) -> requests.Response:
    """Une requête au service ; 503 (démarrage à froid) réessayé avec attente croissante
    pendant `cold_start_s` au plus. Tout autre code hors `expect` ⇒ `RemoteStatus`."""
    extra_headers = kwargs.pop('headers', {})
    deadline = _clock() + cold_start_s
    delay = _RETRY_FIRST_S
    while True:
        base, headers = _endpoint(sub)
        headers.update(extra_headers)
        try:
            resp = requests.request(method, base + path, headers=headers, timeout=timeout,
                                    allow_redirects=False, **kwargs)
        except requests.Timeout:
            _fail('timeout', phase)
        except requests.RequestException as exc:
            _fail('unavailable', f'{phase} ({type(exc).__name__})')
        if resp.status_code in expect:
            return resp
        resp.close()
        if resp.status_code == 503:
            if _clock() + delay > deadline:
                _fail('warming', phase, 503)
            _sleep(delay)
            delay = min(delay * 2, _RETRY_CAP_S)
            continue
        raise RemoteStatus(phase, resp.status_code)


class RemoteStatus(Exception):
    """Réponse du service hors de ce qu'attend la phase (code HTTP seul, jamais le corps)."""

    def __init__(self, phase: str, status: int):
        super().__init__(phase, status)
        self.phase = phase
        self.status = status

    def as_lab_ai_error(self) -> lab_ai.LabAIError:
        logger.warning('lab_ai_jobs : %s, HTTP %s, échec unavailable.', self.phase, self.status)
        return lab_ai.LabAIError('unavailable')


def _json(resp: requests.Response, phase: str) -> dict:
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        _fail('unavailable', f'{phase} : réponse illisible', resp.status_code)
    return body


# ── API I3 ─────────────────────────────────────────────────────────────────────

def create(sub: str, photos: int, max_num_features: int) -> str:
    """`POST /v1/jobs` ; rend l'identifiant du travail distant."""
    try:
        resp = _request(sub, 'POST', '/v1/jobs', 'création', expect={201}, timeout=_SHORT_TIMEOUT_S,
                        json={'photos': int(photos), 'max_num_features': int(max_num_features)})
    except RemoteStatus as exc:
        raise exc.as_lab_ai_error() from None
    job_id = _json(resp, 'création').get('job_id')
    if not isinstance(job_id, str) or not _JOB_ID_RE.match(job_id):
        _fail('unavailable', 'création : identifiant illisible', 201)
    return job_id


def upload(sub: str, job_id: str, name: str, data: bytes, content_type: str = 'image/jpeg') -> None:
    """`PUT /v1/jobs/<id>/inputs/<nom>` (une photo)."""
    if not _INPUT_NAME_RE.match(name) or content_type not in ('image/jpeg', 'image/png'):
        raise ValueError('lab_ai_jobs : nom ou type de photo refusé.')
    if len(data) > MAX_INPUT_BYTES:
        raise ValueError('lab_ai_jobs : photo trop grosse.')
    try:
        _request(sub, 'PUT', f'/v1/jobs/{job_id}/inputs/{name}', 'dépôt', expect={204},
                 timeout=_FILE_TIMEOUT_S, data=data, headers={'Content-Type': content_type})
    except RemoteStatus as exc:
        raise exc.as_lab_ai_error() from None


def start(sub: str, job_id: str) -> None:
    """`POST /v1/jobs/<id>/start`."""
    try:
        _request(sub, 'POST', f'/v1/jobs/{job_id}/start', 'lancement', expect={202},
                 timeout=_SHORT_TIMEOUT_S)
    except RemoteStatus as exc:
        raise exc.as_lab_ai_error() from None


def state(sub: str, job_id: str) -> dict:
    """`GET /v1/jobs/<id>` ; rend l'objet État, champs vérifiés et normalisés."""
    try:
        resp = _request(sub, 'GET', f'/v1/jobs/{job_id}', 'sondage', expect={200},
                        timeout=_SHORT_TIMEOUT_S)
    except RemoteStatus as exc:
        raise exc.as_lab_ai_error() from None
    body = _json(resp, 'sondage')
    st = body.get('state')
    if st not in STATES:
        _fail('unavailable', 'sondage : état inconnu', 200)
    progress = body.get('progress')
    if not isinstance(progress, (int, float)) or isinstance(progress, bool):
        progress = 0
    step = body.get('step') if body.get('step') in STEPS else None
    registered = body.get('registered')
    if not isinstance(registered, int) or isinstance(registered, bool):
        registered = None
    error = body.get('error')
    outputs = []
    if st == 'done':
        raw = body.get('outputs')
        if not isinstance(raw, list) or len(raw) > MAX_OUTPUTS:
            _fail('unavailable', 'sondage : sorties illisibles', 200)
        for item in raw:
            name = item.get('name') if isinstance(item, dict) else None
            size = item.get('size') if isinstance(item, dict) else None
            if (not isinstance(name, str) or not OUTPUT_NAME_RE.match(name)
                    or not isinstance(size, int) or isinstance(size, bool)
                    or not 0 <= size <= MAX_OUTPUT_BYTES):
                _fail('unavailable', 'sondage : sortie refusée', 200)
            outputs.append({'name': name, 'size': size})
        if sum(o['size'] for o in outputs) > MAX_TOTAL_OUTPUT_BYTES:
            _fail('unavailable', 'sondage : sorties trop lourdes', 200)
    return {
        'state': st,
        'progress': max(0, min(100, int(progress))),
        'step': step,
        'registered': registered,
        'error': error if isinstance(error, str) else None,
        'outputs': outputs,
    }


def download(sub: str, job_id: str, name: str, dest_dir: Path) -> Path:
    """`GET /v1/jobs/<id>/outputs/<nom>`, écrit par morceaux dans `dest_dir/<nom>` (nom vérifié
    sur la liste fermée, taille bornée pendant la lecture)."""
    if not OUTPUT_NAME_RE.match(name):
        raise ValueError('lab_ai_jobs : nom de sortie refusé.')
    try:
        resp = _request(sub, 'GET', f'/v1/jobs/{job_id}/outputs/{name}', 'sortie', expect={200},
                        timeout=_FILE_TIMEOUT_S, stream=True)
    except RemoteStatus as exc:
        raise exc.as_lab_ai_error() from None
    dest = Path(dest_dir) / name
    written = 0
    try:
        with open(dest, 'wb') as fh:
            for chunk in resp.iter_content(_CHUNK):
                written += len(chunk)
                if written > MAX_OUTPUT_BYTES:
                    fh.close()
                    dest.unlink(missing_ok=True)
                    _fail('unavailable', 'sortie trop lourde', 200)
                fh.write(chunk)
    except requests.RequestException as exc:
        dest.unlink(missing_ok=True)
        _fail('unavailable', f'sortie interrompue ({type(exc).__name__})')
    finally:
        resp.close()
    return dest


def delete(sub: str, job_id: str, cold_start_s: float = COLD_START_S) -> bool:
    """`DELETE /v1/jobs/<id>` (annule le calcul s'il tourne, supprime ses fichiers). Ne lève
    jamais : rend `True` si le travail n'existe plus (204 ou 404), `False` sinon (journalisé)."""
    if not isinstance(job_id, str) or not _JOB_ID_RE.match(job_id):
        return False
    try:
        _request(sub, 'DELETE', f'/v1/jobs/{job_id}', 'suppression', expect={204, 404},
                 timeout=_SHORT_TIMEOUT_S, cold_start_s=cold_start_s)
        return True
    except RemoteStatus as exc:
        logger.warning('lab_ai_jobs : suppression, HTTP %s : travail distant laissé '
                       '(purgé par le service après 24 h).', exc.status)
    except (lab_ai.LabAIError, ValueError) as exc:
        logger.warning('lab_ai_jobs : suppression impossible (%s) : travail distant laissé '
                       '(purgé par le service après 24 h).', getattr(exc, 'code', 'sub'))
    return False
