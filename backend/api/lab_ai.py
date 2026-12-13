"""Client commun de l'IA du lab (Modal, par oauth-hub) — contrat « modal-ia » I3.

Fichier IDENTIQUE dans toutes les apps du lab (comparé par sha256) : ne pas l'adapter
à une app. Un besoin différent passe par le gabarit (`_templates/`) et un amendement.

Qui paie (D1) : chaque appel se fait avec le compte Modal d'un utilisateur.
- `user_token`   : jeton Keycloak de l'utilisateur de la requête (cas d'une vue) ;
- `on_behalf_of` : son `sub` (tâche de fond), via le compte de service de l'app
  (`<app>-admin`, flux client_credentials). Seulement s'il a activé l'IA de l'app.
Exactement l'un des deux, sinon `ValueError`.

La clé de l'environnement Modal est redemandée à oauth-hub à chaque appel (jamais
mise en cache : une désactivation ou un budget atteint prennent effet aussitôt). Seul
le jeton client_credentials du compte de service est gardé, jusqu'à 30 s avant `exp`.

Sécurité : aucune redirection suivie (`allow_redirects=False` partout) — `requests`
renverrait `Modal-Key`/`Modal-Secret`, le secret client ou le jeton à l'hôte de la
redirection ; une réponse 3xx est un échec comme un autre (`unavailable`). Jamais
`str(exc)` d'une exception `requests` (elle porte l'URL) ; le journal ne reçoit que le
type d'erreur et un code HTTP, jamais une clé, une URL ni le contenu des messages.

Dans une vue, une erreur se rend ainsi (forme uniforme, jamais 500) :

    except lab_ai.LabAIError as exc:
        return Response(exc.as_dict(), status=exc.status)

`as_dict()` rend `{"code": "ai_<code>", "detail", "manage_url"?, "manage_label"?, "state"?}` ;
le frontend affiche `detail` et, si `manage_url` commence par `/oauth-hub/`, un lien dont le
texte est `manage_label` (composants `shared/lab-ai/` du gabarit Angular).

État de l'IA pour l'utilisateur de la requête : `status_view`, à brancher à
`GET /api/ai-status/` (`path('ai-status/', lab_ai.status_view)` dans `api/urls.py`).
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import threading
import time
from pathlib import Path

import requests
from django.conf import settings
from rest_framework.decorators import api_view
from rest_framework.response import Response

logger = logging.getLogger(__name__)

_HUB_TIMEOUT_S = 15        # oauth-hub et Keycloak : appels courts, sur le réseau interne
_TOKEN_MARGIN_S = 30       # jeton du compte de service renouvelé 30 s avant son expiration
_RETRY_CAP_S = 10          # attente maximale entre deux essais d'un modèle qui démarre

_IMAGE_SIZES = ('256x256', '512x512', '1024x1024')
_FINISH_REASONS = ('stop', 'tool_calls', 'length')

_ERRORS = {
    'not_ready': (409, "L'IA de cette application n'est pas activée pour votre compte."),
    'budget': (409, "Crédit Modal du mois presque épuisé : l'IA reprend le mois prochain."),
    'not_allowed': (403, "Cette application n'a pas accès à l'IA pour ce compte."),
    'warming': (503, 'Le modèle démarre, réessayez dans une minute.'),
    'timeout': (504, "Le modèle n'a pas répondu à temps."),
    'unavailable': (502, "Le service d'IA est indisponible pour le moment."),
    'bad_response': (502, "Le service d'IA a rendu une réponse illisible."),
}

# `not_ready` selon l'état de l'activation (champ `state` du 409 d'oauth-hub ; `outdated` :
# service absent de l'activation) : phrase et texte du lien vers « Mes IA ».
_NOT_READY = {
    None: (_ERRORS['not_ready'][1], "Activer l'IA de cette application"),
    'building': ("L'IA de cette application est en cours de construction dans votre compte "
                 'Modal : réessayez dans quelques minutes.', 'Suivre la construction'),
    'error': ("La construction de l'IA de cette application a échoué.",
              "Voir l'erreur et relancer"),
    'stopping': ("L'IA de cette application est en cours d'arrêt.", 'Voir « Mes IA »'),
    'outdated': ("L'IA de cette application doit être mise à jour.", "Mettre à jour l'IA"),
}
_BUDGET_LABEL = 'Voir ma consommation Modal'


class LabAIError(Exception):
    """Échec d'un appel à l'IA : `code`, `status` HTTP, `state` (pour `not_ready`), `detail`
    (phrase fixe), `manage_url` et `manage_label` (texte du lien, présent ssi `manage_url`)."""

    def __init__(self, code: str, state: str | None = None):
        status, detail = _ERRORS[code]
        if code != 'not_ready' or not isinstance(state, str) or state not in _NOT_READY:
            state = None
        # args = (code, state) : l'exception se reconstruit (pickle, Celery)
        super().__init__(code, state)
        self.code = code
        self.status = status
        self.state = state
        self.detail = detail
        self.manage_url = None
        self.manage_label = None
        if code == 'not_ready':
            self.detail, self.manage_label = _NOT_READY[state]
            self.manage_url = f'/oauth-hub/ai?app={_app()}'
        elif code == 'budget':
            self.manage_url = '/oauth-hub/keys'
            self.manage_label = _BUDGET_LABEL

    def __str__(self):
        return self.detail

    def as_dict(self) -> dict:
        """Corps uniforme d'une réponse d'erreur : `{"code": "ai_<code>", "detail",
        "manage_url"?, "manage_label"?, "state"?}`."""
        body = {'code': f'ai_{self.code}', 'detail': self.detail}
        if self.manage_url:
            body['manage_url'] = self.manage_url
            body['manage_label'] = self.manage_label
        if self.state is not None:
            body['state'] = self.state
        return body


# ── Réglages (lus à chaque appel : `override_settings` et `.env` sans redémarrage) ──

def _setting(name, default):
    value = getattr(settings, name, None)
    return default if value in (None, '') else value


def _app() -> str:
    return str(_setting('LAB_AI_APP', getattr(settings, 'KEYCLOAK_CLIENT_ID', '') or ''))


def _hub_url() -> str:
    return str(_setting('LAB_AI_OAUTH_HUB_URL', 'http://oauth-hub-backend:8000')).rstrip('/')


# Défauts 55 + 55 : une attente de démarrage suivie d'un appel reste sous le `timeout = 120`
# de gunicorn (sinon le processus est tué et la requête rend une erreur sans corps).
def _wait_s() -> float:
    try:
        return float(_setting('LAB_AI_WAIT_S', 55))
    except (TypeError, ValueError):
        return 55.0


def _timeout_s() -> float:
    try:
        return float(_setting('LAB_AI_TIMEOUT_S', 55))
    except (TypeError, ValueError):
        return 55.0


def _fail(code: str, where: str, http_status=None, state=None):
    """Journalise (type et code seulement) puis lève l'erreur au message fixe."""
    exc = LabAIError(code, state)
    if http_status is None:
        logger.warning('lab_ai : %s, échec %s.', where, code)
    else:
        logger.warning('lab_ai : %s, HTTP %s, échec %s.', where, http_status, code)
    # Équivaut à `raise … from None` : une trace ne montre jamais l'exception `requests`
    # d'origine (elle porte l'URL demandée).
    exc.__cause__ = None
    raise exc


# ── Jeton du compte de service (client_credentials), seul élément mis en cache ──

_token_lock = threading.Lock()
_token_cache = {'token': None, 'exp': 0.0, 'client': None}


def _forget_service_token():
    with _token_lock:
        _token_cache.update(token=None, exp=0.0, client=None)


def _service_token() -> str:
    client_id = _setting('LAB_AI_SERVICE_CLIENT_ID', '')
    secret = _setting('LAB_AI_SERVICE_CLIENT_SECRET', '')
    token_url = _setting('LAB_AI_KEYCLOAK_TOKEN_URL', '')
    if not (client_id and secret and token_url):
        _fail('unavailable', 'compte de service non configuré')
    now = time.time()
    with _token_lock:
        if (_token_cache['token'] and _token_cache['client'] == client_id
                and now < _token_cache['exp'] - _TOKEN_MARGIN_S):
            return _token_cache['token']
    try:
        resp = requests.post(
            token_url,
            data={'grant_type': 'client_credentials', 'client_id': client_id,
                  'client_secret': secret},
            timeout=_HUB_TIMEOUT_S,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        _fail('unavailable', f'Keycloak injoignable ({type(exc).__name__})')
    if resp.status_code != 200:
        _fail('unavailable', 'jeton du compte de service refusé', resp.status_code)
    try:
        body = resp.json()
        token = body['access_token']
        expires_in = float(body.get('expires_in', 60))
    except (ValueError, KeyError, TypeError):
        _fail('unavailable', 'réponse de Keycloak illisible')
    if not isinstance(token, str) or not token:
        _fail('unavailable', 'réponse de Keycloak illisible')
    with _token_lock:
        _token_cache.update(token=token, exp=now + expires_in, client=client_id)
    return token


# ── Clé de l'environnement Modal (I1.5), redemandée à chaque appel ──────────────

def _check_identity(user_token, on_behalf_of):
    if bool(user_token) == bool(on_behalf_of):
        raise ValueError('lab_ai : donner exactement un de user_token ou on_behalf_of.')


def _fetch_key(user_token, on_behalf_of) -> dict:
    _check_identity(user_token, on_behalf_of)
    app = _app()
    if not app:
        _fail('unavailable', 'LAB_AI_APP non configuré')
    url = f'{_hub_url()}/api/ai/{app}/key'
    if user_token:
        kwargs = {'headers': {'Authorization': f'Bearer {user_token}'}}
    else:
        kwargs = {
            'headers': {'Authorization': f'Bearer {_service_token()}'},
            'json': {'on_behalf_of': str(on_behalf_of)},
        }
    try:
        resp = requests.post(url, timeout=_HUB_TIMEOUT_S, allow_redirects=False, **kwargs)
    except requests.RequestException as exc:
        _fail('unavailable', f'oauth-hub injoignable ({type(exc).__name__})')

    if resp.status_code == 200:
        try:
            body = resp.json()
            key = {
                'key_id': body['key_id'],
                'key_secret': body['key_secret'],
                'endpoints': body['endpoints'],
            }
        except (ValueError, KeyError, TypeError):
            _fail('unavailable', 'clé illisible', 200)
        if not (isinstance(key['key_id'], str) and isinstance(key['key_secret'], str)
                and isinstance(key['endpoints'], dict)):
            _fail('unavailable', 'clé illisible', 200)
        return key
    if resp.status_code == 409:
        try:
            body = resp.json()
            code, state = body.get('code'), body.get('state')
        except (ValueError, AttributeError):
            code, state = None, None
        if code == 'not_ready':
            # `state` hors de la liste connue (ou absent) ⇒ None (LabAIError le filtre).
            _fail('not_ready', 'clé', 409, state=state)
        if code == 'budget_reached':
            _fail('budget', 'clé', 409)
        _fail('unavailable', 'clé', 409)
    if resp.status_code == 403:
        _fail('not_allowed', 'clé', 403)
    if resp.status_code == 401 and not user_token:
        _forget_service_token()   # jeton révoqué côté Keycloak : le prochain appel en redemande un
    _fail('unavailable', 'clé', resp.status_code)


# ── Appel au modèle (Modal) ────────────────────────────────────────────────────

def _call_modal(service: str, path: str, payload: dict, user_token, on_behalf_of) -> dict:
    key = _fetch_key(user_token, on_behalf_of)
    base = key['endpoints'].get(service)
    if not isinstance(base, str) or not base:
        # Service absent de l'activation (définition changée, environnement à mettre à
        # jour depuis « Mes IA »).
        _fail('not_ready', f'service {service} absent', state='outdated')
    url = base.rstrip('/') + path
    headers = {'Modal-Key': key['key_id'], 'Modal-Secret': key['key_secret']}
    deadline = time.monotonic() + _wait_s()
    delay = 1.0
    while True:
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=_timeout_s(),
                                 allow_redirects=False)
        except requests.Timeout:
            _fail('timeout', f'service {service}')
        except requests.RequestException as exc:
            _fail('unavailable', f'service {service} injoignable ({type(exc).__name__})')
        if resp.status_code == 503:
            if time.monotonic() + delay > deadline:
                _fail('warming', f'service {service}', 503)
            time.sleep(delay)
            delay = min(delay * 2, _RETRY_CAP_S)
            continue
        if resp.status_code != 200:
            _fail('unavailable', f'service {service}', resp.status_code)
        try:
            body = resp.json()
        except ValueError:
            _fail('bad_response', f'service {service}')
        if not isinstance(body, dict):
            _fail('bad_response', f'service {service}')
        return body


# ── API publique ───────────────────────────────────────────────────────────────

def chat(messages, *, service='chat', tools=None, tool_choice='auto', response_format=None,
         max_tokens=1024, temperature=None, user_token=None, on_behalf_of=None) -> dict:
    """Conversation au format OpenAI. Rend
    `{"content", "tool_calls": [{"id", "name", "arguments": dict}], "finish_reason", "usage"}`."""
    _check_identity(user_token, on_behalf_of)
    payload = {'messages': messages, 'max_tokens': max_tokens}
    if tools:
        payload['tools'] = tools
        payload['tool_choice'] = tool_choice
    if response_format is not None:
        payload['response_format'] = response_format
    if temperature is not None:
        payload['temperature'] = temperature
    body = _call_modal(service, '/v1/chat/completions', payload, user_token, on_behalf_of)
    try:
        choice = body['choices'][0]
        message = choice['message']
        content = message.get('content')
        if content is not None and not isinstance(content, str):
            raise TypeError
        calls = []
        for call in message.get('tool_calls') or []:
            function = call['function']
            arguments = function.get('arguments')
            if isinstance(arguments, str):
                arguments = json.loads(arguments) if arguments.strip() else {}
            if not isinstance(arguments, dict) or not isinstance(function['name'], str):
                raise TypeError
            calls.append({'id': str(call.get('id') or ''), 'name': function['name'],
                          'arguments': arguments})
        finish = choice.get('finish_reason')
        if calls:
            finish = 'tool_calls'
        elif finish not in _FINISH_REASONS:
            finish = 'stop'
        usage = body.get('usage') or {}
        usage = {'prompt_tokens': int(usage.get('prompt_tokens') or 0),
                 'completion_tokens': int(usage.get('completion_tokens') or 0)}
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        _fail('bad_response', f'service {service}')
    return {'content': content, 'tool_calls': calls, 'finish_reason': finish, 'usage': usage}


def ocr(data: bytes, mime: str, *, service='ocr', user_token=None, on_behalf_of=None) -> dict:
    """Texte d'un document (PDF, PNG, JPEG). Rend `{"markdown": str, "pages": int}`."""
    _check_identity(user_token, on_behalf_of)
    payload = {'document': base64.b64encode(data).decode('ascii'), 'mime': mime}
    body = _call_modal(service, '/v1/ocr', payload, user_token, on_behalf_of)
    markdown, pages = body.get('markdown'), body.get('pages')
    if not isinstance(markdown, str) or not isinstance(pages, int) or isinstance(pages, bool):
        _fail('bad_response', f'service {service}')
    return {'markdown': markdown, 'pages': pages}


def image(prompt: str, *, size='512x512', service='image', user_token=None,
          on_behalf_of=None) -> bytes:
    """Image générée (octets de l'image)."""
    _check_identity(user_token, on_behalf_of)
    if size not in _IMAGE_SIZES:
        raise ValueError('lab_ai : taille d’image non prise en charge.')
    payload = {'prompt': prompt, 'size': size, 'response_format': 'b64_json', 'n': 1}
    body = _call_modal(service, '/v1/images/generations', payload, user_token, on_behalf_of)
    try:
        encoded = body['data'][0]['b64_json']
        if not isinstance(encoded, str):
            raise TypeError
        raw = base64.b64decode(encoded, validate=True)
    except (KeyError, IndexError, TypeError, binascii.Error, ValueError):
        _fail('bad_response', f'service {service}')
    if not raw:
        _fail('bad_response', f'service {service}')
    return raw


def status(*, user_token=None, on_behalf_of=None) -> dict:
    """L'IA de l'app est-elle prête pour ce compte ? Rend `{"ready": bool, "code": None|"not_ready"|
    "budget", "state": str|None}` et, si `ready` est faux, `detail`, `manage_url`, `manage_label`.
    Les autres échecs (oauth-hub injoignable, refus) lèvent `LabAIError`."""
    try:
        _fetch_key(user_token, on_behalf_of)
    except LabAIError as exc:
        if exc.code in ('not_ready', 'budget'):
            return {'ready': False, 'code': exc.code, 'state': exc.state, 'detail': exc.detail,
                    'manage_url': exc.manage_url, 'manage_label': exc.manage_label}
        raise
    return {'ready': True, 'code': None, 'state': None}


@api_view(['GET'])
def status_view(request):
    """`GET /api/ai-status/` — état de l'IA de l'app pour l'utilisateur de la requête.

    Authentification et permissions par défaut de l'app ; 200 + `status()`, sinon le corps
    `as_dict()` de l'erreur avec son statut ; jamais 500, jamais mis en cache. Une app sans
    `backend/lab-ai.json` (gabarit, IA non déclarée) répond `ai_not_allowed` sans appeler
    oauth-hub."""
    try:
        if not (Path(settings.BASE_DIR) / 'lab-ai.json').is_file():
            raise LabAIError('not_allowed')
        if not isinstance(request.auth, str) or not request.auth:
            raise LabAIError('not_allowed')   # authentifié autrement que par un jeton Keycloak
        response = Response(status(user_token=request.auth))
    except LabAIError as exc:
        response = Response(exc.as_dict(), status=exc.status)
    response['Cache-Control'] = 'no-store'
    return response
