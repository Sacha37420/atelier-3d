"""Les deux fichiers communs de l'IA du lab sont-ils la copie exacte du gabarit ?
(contrat « modal-ia » I3 v7) — fichier IDENTIQUE dans toutes les apps.

`api/lab_ai.py` et `api/management/commands/enregistrer_ia.py` ne s'adaptent jamais à une
app : une nouvelle version vient du gabarit (`_templates/django-angular/backend/`), avec ce
test et ses deux constantes. Une app dont les tests tiennent dans un seul `api/tests.py`
y recopie la classe ci-dessous telle quelle.
"""
import hashlib
import importlib
from pathlib import Path

from django.test import SimpleTestCase

LAB_AI_SHA256 = 'e0816306a0c5ee7862a80dbfe989874a5baadc64f3611d98df94c7c22c73e040'
ENREGISTRER_IA_SHA256 = 'e91196550655e9444449521e21be24ae5175da56d7d24c20a2dea1917553354b'


class LabAIIdentiteTests(SimpleTestCase):
    def assertSha256(self, module, expected):
        path = Path(importlib.import_module(module).__file__)
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(
            actual, expected,
            f'{path.name} diffère du gabarit du lab : recopier le fichier du gabarit, '
            'jamais le modifier dans une app.')

    def test_lab_ai_identique_au_gabarit(self):
        self.assertSha256('api.lab_ai', LAB_AI_SHA256)

    def test_enregistrer_ia_identique_au_gabarit(self):
        self.assertSha256('api.management.commands.enregistrer_ia', ENREGISTRER_IA_SHA256)
