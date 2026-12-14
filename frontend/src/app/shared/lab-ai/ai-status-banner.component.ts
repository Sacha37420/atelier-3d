/**
 * Bandeau d'état de l'IA (contrat « modal-ia » I3 v7) — à placer en tête de chaque écran
 * qui déclenche l'IA : `<app-ai-status-banner />`. Rien si l'IA est prête ou si l'état
 * n'a pas pu être lu ; sinon la phrase du backend et, s'il y en a un, son lien
 * (`manage_label` → `manage_url`, sous `/oauth-hub/` de l'origine courante).
 * Fichier IDENTIQUE dans toutes les apps à IA ; tokens Foyer seulement.
 */
import { Component, OnInit, inject, signal } from '@angular/core';
import { AiStatusService } from './ai-status.service';
import { AiStatus, manageHref } from './lab-ai';

@Component({
  selector: 'app-ai-status-banner',
  standalone: true,
  template: `
    @if (shown(); as s) {
      <div class="lab-ai-banner" role="status">
        <p class="lab-ai-banner__text">{{ s.detail }}</p>
        @if (href(s); as link) {
          <a class="lab-ai-banner__link" [href]="link" target="_blank" rel="noopener noreferrer">{{ s.manage_label }}</a>
        }
      </div>
    }
  `,
  styles: [`
    .lab-ai-banner {
      display: flex; flex-wrap: wrap; align-items: center; gap: var(--space-2) var(--space-4);
      margin: 0 0 var(--space-4); padding: var(--space-3) var(--space-4);
      background: var(--warning-tint); color: var(--text);
      border: 1px solid var(--warning); border-radius: var(--radius-md);
      font-family: var(--font-ui); font-size: var(--text-sm);
    }
    .lab-ai-banner__text { margin: 0; flex: 1 1 16rem; }
    .lab-ai-banner__link {
      display: inline-flex; align-items: center; min-height: 44px; min-width: 44px;
      padding: 0 var(--space-3); color: var(--accent); font-weight: 600;
      text-decoration: underline; text-underline-offset: 2px;
    }
    .lab-ai-banner__link:hover { color: var(--accent-deep); }
  `],
})
export class AiStatusBannerComponent implements OnInit {
  private service = inject(AiStatusService);
  protected shown = signal<AiStatus | null>(null);

  ngOnInit(): void {
    this.service.load().subscribe((s) => this.shown.set(s && !s.ready ? s : null));
  }

  protected href(s: AiStatus): string | null {
    return s.manage_label ? manageHref(s.manage_url, window.location.origin) : null;
  }
}
