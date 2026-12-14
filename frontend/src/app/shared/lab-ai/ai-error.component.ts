/**
 * Erreur d'IA rendue par une vue (`{"code": "ai_<code>", "detail", "manage_url"?,
 * "manage_label"?, "state"?}`, contrat « modal-ia » I3 v7) :
 * `<app-ai-error [error]="err" />`, où `err` est le corps ou l'`HttpErrorResponse`.
 * Rien si ce n'est pas une erreur `ai_*` (l'écran garde alors son propre message).
 * Lien seulement si `manage_url` commence par `/oauth-hub/` ; texte = `manage_label`.
 * Fichier IDENTIQUE dans toutes les apps à IA ; tokens Foyer seulement.
 */
import { Component, Input } from '@angular/core';
import { AiError, manageHref, readAiError } from './lab-ai';

@Component({
  selector: 'app-ai-error',
  standalone: true,
  template: `
    @if (parsed; as e) {
      <div class="lab-ai-error" role="alert">
        <p class="lab-ai-error__text">{{ e.detail }}</p>
        @if (href; as link) {
          <a class="lab-ai-error__link" [href]="link" target="_blank" rel="noopener noreferrer">{{ e.manage_label }}</a>
        }
      </div>
    }
  `,
  styles: [`
    .lab-ai-error {
      display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-4);
      margin: var(--space-3) 0; padding: var(--space-3) var(--space-4);
      background: var(--danger-tint); color: var(--text);
      border: 1px solid var(--danger); border-radius: var(--radius-md);
      font-family: var(--font-ui); font-size: var(--text-sm);
    }
    .lab-ai-error__text { margin: 0; flex: 1 1 16rem; }
    .lab-ai-error__link {
      display: inline-flex; align-items: center; min-height: 44px; min-width: 44px;
      padding: 0 var(--space-3); color: var(--accent); font-weight: 600;
      text-decoration: underline; text-underline-offset: 2px;
    }
    .lab-ai-error__link:hover { color: var(--accent-deep); }
  `],
})
export class AiErrorComponent {
  protected parsed: AiError | null = null;
  protected href: string | null = null;

  /** Corps `ai_*` ou `HttpErrorResponse` ; `null`/autre chose ⇒ rien d'affiché. */
  @Input() set error(value: unknown) {
    this.parsed = readAiError(value);
    this.href = this.parsed?.manage_label
      ? manageHref(this.parsed.manage_url, window.location.origin)
      : null;
  }
}
