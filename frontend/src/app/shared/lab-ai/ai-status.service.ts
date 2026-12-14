/**
 * État de l'IA de l'app pour l'utilisateur connecté : `GET <apiUrl>/api/ai-status/`
 * (contrat « modal-ia » I3 v7). Fichier IDENTIQUE dans toutes les apps à IA.
 *
 * Un appel par page (le bandeau le fait à son affichage) ; rien n'est gardé d'une page
 * à l'autre : l'état change quand l'utilisateur active l'IA dans oauth-hub.
 * Échec réseau ou réponse sans corps `ai_*` ⇒ `null` : rien n'est affiché.
 */
import { Injectable, InjectionToken, inject } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, catchError, map, of } from 'rxjs';
import { apiUrl } from '../../core/env';
import { AiStatus, readAiStatus, statusFromError } from './lab-ai';

/**
 * Adresse de la route d'état. Défaut : `${apiUrl()}/api/ai-status/` (API de l'app, donc
 * dans `tokenBases()` : le jeton de l'utilisateur part avec). À fournir seulement si
 * l'app expose la route ailleurs.
 */
export const LAB_AI_STATUS_URL = new InjectionToken<string>('LAB_AI_STATUS_URL', {
  providedIn: 'root',
  factory: () => `${apiUrl()}/api/ai-status/`,
});

@Injectable({ providedIn: 'root' })
export class AiStatusService {
  private http = inject(HttpClient);
  private url = inject(LAB_AI_STATUS_URL);

  load(): Observable<AiStatus | null> {
    return this.http.get<unknown>(this.url).pipe(
      map(readAiStatus),
      catchError((err: unknown) => of(statusFromError(err))),
    );
  }
}
