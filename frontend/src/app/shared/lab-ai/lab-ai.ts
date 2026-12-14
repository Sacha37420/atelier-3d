/**
 * IA du lab — lecture des réponses de `GET /api/ai-status/` et des erreurs `ai_*`
 * (contrat « modal-ia » I3 v7). Sans Angular : testé sous Node (`lab-ai.spec.ts`).
 *
 * Fichier IDENTIQUE dans toutes les apps à IA (`src/app/shared/lab-ai/`) : ne pas
 * l'adapter à une app. Aucun libellé de lien n'est écrit ici : le texte du lien est
 * `manage_label`, rendu par le backend (`api/lab_ai.py`).
 */

/** État de l'IA de l'app pour l'utilisateur connecté (`lab_ai.status()`). */
export interface AiStatus {
  ready: boolean;
  /** `null` si prête ; `not_ready`, `budget`, ou un autre code (`not_allowed`…) issu d'une erreur. */
  code: string | null;
  state: string | null;
  detail: string | null;
  manage_url: string | null;
  manage_label: string | null;
}

/** Corps d'erreur uniforme d'une vue d'IA (`LabAIError.as_dict()`), `code` sans le préfixe `ai_`. */
export interface AiError {
  code: string;
  detail: string;
  state: string | null;
  manage_url: string | null;
  manage_label: string | null;
}

const PREFIX = '/oauth-hub/';

function str(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null;
}

function record(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/**
 * Corps `ai_*` d'une réponse d'erreur — accepte le corps lui-même ou une erreur HTTP
 * d'Angular (`HttpErrorResponse`, corps dans `.error`). Autre chose ⇒ `null`.
 */
export function readAiError(value: unknown): AiError | null {
  const outer = record(value);
  if (!outer) return null;
  const body = typeof outer['code'] === 'string' ? outer : record(outer['error']);
  if (!body) return null;
  const code = str(body['code']);
  const detail = str(body['detail']);
  if (!code || !code.startsWith('ai_') || code.length === 3 || !detail) return null;
  const manageUrl = str(body['manage_url']);
  return {
    code: code.slice(3),
    detail,
    state: str(body['state']),
    manage_url: manageUrl,
    manage_label: manageUrl ? str(body['manage_label']) : null,
  };
}

/** Corps 200 de `/api/ai-status/`. Forme inattendue ⇒ `null` (rien n'est affiché). */
export function readAiStatus(value: unknown): AiStatus | null {
  const body = record(value);
  if (!body || typeof body['ready'] !== 'boolean') return null;
  if (body['ready']) {
    return { ready: true, code: null, state: null, detail: null, manage_url: null, manage_label: null };
  }
  const detail = str(body['detail']);
  if (!detail) return null;
  const manageUrl = str(body['manage_url']);
  return {
    ready: false,
    code: str(body['code']),
    state: str(body['state']),
    detail,
    manage_url: manageUrl,
    manage_label: manageUrl ? str(body['manage_label']) : null,
  };
}

/** Une erreur `ai_*` (statut HTTP autre que 200) vue comme un état « pas prête ». */
export function statusFromError(value: unknown): AiStatus | null {
  const err = readAiError(value);
  return err ? { ready: false, ...err } : null;
}

/**
 * Adresse du lien : `manage_url` est relatif à l'origine (jamais à la base de l'API).
 * Rendu seulement s'il reste sous `/oauth-hub/` de l'origine courante, après
 * normalisation (`..`, `//hôte`, `\` refusés) ; sinon `null` (pas de lien).
 */
export function manageHref(manageUrl: string | null | undefined, origin: string): string | null {
  if (!manageUrl || !manageUrl.startsWith(PREFIX)) return null;
  let url: URL;
  try {
    url = new URL(manageUrl, origin);
  } catch {
    return null;
  }
  if (url.origin !== new URL(origin).origin || !url.pathname.startsWith(PREFIX)) return null;
  return url.href;
}
