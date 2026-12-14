/**
 * Lecture des réponses d'IA et adresse du lien (`lab-ai.ts`). Fichier sans Angular, joué sous Node :
 *   npx esbuild src/app/shared/lab-ai/lab-ai.spec.ts --bundle --platform=node --format=esm \
 *     --outfile=/tmp/lab-ai.spec.mjs && node --test /tmp/lab-ai.spec.mjs
 * Ne dépend d'aucune adresse propre à l'app : à garder tel quel.
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { manageHref, readAiError, readAiStatus, statusFromError } from './lab-ai';

const ORIGIN = 'https://lab.example.org';

test('lien : origine courante + manage_url, sous /oauth-hub/ seulement', () => {
  assert.equal(manageHref('/oauth-hub/ai?app=mon-app', ORIGIN), 'https://lab.example.org/oauth-hub/ai?app=mon-app');
  assert.equal(manageHref('/oauth-hub/keys', ORIGIN), 'https://lab.example.org/oauth-hub/keys');
  for (const bad of [
    null, undefined, '',
    'https://evil.example/oauth-hub/ai',      // absolue
    '//evil.example/oauth-hub/ai',            // sans protocole
    '/oauth-hub',                             // pas sous le préfixe
    '/autre-app/ai',
    '/oauth-hub/../storage/',                 // sort du préfixe après normalisation
    '/oauth-hub/%2e%2e/storage/',
    'oauth-hub/ai',                           // relative au chemin courant
    'javascript:alert(1)',
  ]) assert.equal(manageHref(bad, ORIGIN), null, String(bad));
});

test("le lien ne dépend jamais de la base de l'API", () => {
  assert.equal(manageHref('/oauth-hub/ai?app=x', 'https://lab.example.org'), 'https://lab.example.org/oauth-hub/ai?app=x');
});

test('état prêt', () => {
  assert.deepEqual(readAiStatus({ ready: true, code: null, state: null }), {
    ready: true, code: null, state: null, detail: null, manage_url: null, manage_label: null,
  });
});

test('état pas prêt : phrase, lien et texte du lien viennent du backend', () => {
  const body = {
    ready: false, code: 'not_ready', state: 'building',
    detail: "L'IA de cette application est en cours de construction dans votre compte Modal : réessayez dans quelques minutes.",
    manage_url: '/oauth-hub/ai?app=mon-app', manage_label: 'Suivre la construction',
  };
  assert.deepEqual(readAiStatus(body), body);
  const budget = readAiStatus({
    ready: false, code: 'budget', state: null, detail: 'Crédit…',
    manage_url: '/oauth-hub/keys', manage_label: 'Voir ma consommation Modal',
  });
  assert.equal(budget?.manage_label, 'Voir ma consommation Modal');
});

test('forme inattendue ⇒ rien', () => {
  for (const bad of [null, undefined, 'texte', [], {}, { ready: 'non' }, { ready: false }, { ready: false, detail: '' }]) {
    assert.equal(readAiStatus(bad), null, JSON.stringify(bad));
  }
});

test("corps d'erreur ai_* : direct ou dans une erreur HTTP d'Angular", () => {
  const body = {
    code: 'ai_not_ready', detail: "L'IA de cette application doit être mise à jour.",
    manage_url: '/oauth-hub/ai?app=x', manage_label: "Mettre à jour l'IA", state: 'outdated',
  };
  const expected = {
    code: 'not_ready', detail: body.detail, state: 'outdated',
    manage_url: '/oauth-hub/ai?app=x', manage_label: "Mettre à jour l'IA",
  };
  assert.deepEqual(readAiError(body), expected);
  assert.deepEqual(readAiError({ status: 409, error: body }), expected);
  assert.deepEqual(readAiError({ code: 'ai_timeout', detail: "Le modèle n'a pas répondu à temps." }), {
    code: 'timeout', detail: "Le modèle n'a pas répondu à temps.", state: null, manage_url: null, manage_label: null,
  });
});

test("pas une erreur d'IA ⇒ rien", () => {
  for (const bad of [
    null, 'ai_timeout', { status: 0, error: new Error('réseau') }, { status: 401, error: { detail: 'x' } },
    { code: 'not_ready', detail: 'x' }, { code: 'ai_', detail: 'x' }, { code: 'ai_timeout' },
    { status: 500, error: '<html>' },
  ]) assert.equal(readAiError(bad), null, JSON.stringify(bad));
});

test('libellé sans lien ignoré', () => {
  assert.equal(readAiError({ code: 'ai_warming', detail: 'x', manage_label: 'Activer' })?.manage_label, null);
});

test('erreur ai_* de /api/ai-status/ ⇒ état « pas prête » ; réseau ⇒ rien', () => {
  assert.deepEqual(statusFromError({ status: 403, error: { code: 'ai_not_allowed', detail: "Cette application n'a pas accès à l'IA pour ce compte." } }), {
    ready: false, code: 'not_allowed', state: null,
    detail: "Cette application n'a pas accès à l'IA pour ce compte.", manage_url: null, manage_label: null,
  });
  assert.equal(statusFromError({ status: 0, error: { type: 'error' } }), null);
});
