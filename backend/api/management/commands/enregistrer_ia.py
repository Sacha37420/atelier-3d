"""Envoie la définition d'IA de l'app (`lab-ai.json`, à côté de `manage.py`) à oauth-hub
— contrat « modal-ia » I1.4. Fichier IDENTIQUE dans toutes les apps (sha256).

Lancée au démarrage, après `migrate` : `migrate && enregistrer_ia ; exec gunicorn`.
Elle ne fait JAMAIS échouer le démarrage : code de sortie 0 dans tous les cas, une seule
ligne de journal à texte fixe (jamais d'URL, de jeton ni de texte d'exception).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import requests
from django.conf import settings
from django.core.management.base import BaseCommand

from api import lab_ai

_TIMEOUT_S = 15
# Nom de champ rendu par oauth-hub (ex. `services[0].model`) : recopié seulement s'il est sage.
_FIELD_RE = re.compile(r'^[A-Za-z0-9_.\[\]]{1,64}$')


class Command(BaseCommand):
    help = "Enregistre la définition d'IA de l'app (lab-ai.json) auprès d'oauth-hub."

    def handle(self, *args, **options):
        try:
            line = self._register()
        except Exception as exc:   # noqa: BLE001 — le démarrage ne doit jamais échouer
            line = f'IA : enregistrement impossible ({type(exc).__name__}).'
        self.stdout.write(line)

    def _register(self) -> str:
        path = Path(settings.BASE_DIR) / 'lab-ai.json'
        if not path.is_file():
            return 'IA : pas de lab-ai.json, rien à enregistrer.'
        try:
            definition = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return 'IA : lab-ai.json illisible, rien enregistré.'
        if not isinstance(definition, dict):
            return 'IA : lab-ai.json illisible, rien enregistré.'
        app = lab_ai._app()
        if not app:
            return 'IA : LAB_AI_APP non configuré, rien enregistré.'
        try:
            token = lab_ai._service_token()
        except lab_ai.LabAIError:
            return "IA : compte de service indisponible, définition non enregistrée."
        try:
            resp = requests.put(
                f'{lab_ai._hub_url()}/api/ai/apps/{app}/',
                json=definition,
                headers={'Authorization': f'Bearer {token}'},
                timeout=_TIMEOUT_S,
                allow_redirects=False,   # le jeton ne part jamais vers l'hôte d'une redirection
            )
        except requests.RequestException as exc:
            return f'IA : oauth-hub injoignable ({type(exc).__name__}), définition non enregistrée.'
        if resp.status_code == 200:
            try:
                changed = bool(resp.json().get('changed'))
            except (ValueError, AttributeError):
                changed = None
            if changed is None:
                return 'IA : définition enregistrée.'
            return f"IA : définition enregistrée ({'modifiée' if changed else 'inchangée'})."
        if resp.status_code == 400:
            try:
                field = resp.json().get('field')
            except (ValueError, AttributeError):
                field = None
            if isinstance(field, str) and _FIELD_RE.match(field):
                return f'IA : définition refusée par oauth-hub (champ {field}).'
            return 'IA : définition refusée par oauth-hub.'
        if resp.status_code == 401:
            lab_ai._forget_service_token()
        return f'IA : oauth-hub a répondu HTTP {resp.status_code}, définition non enregistrée.'
