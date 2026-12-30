/**
 * Outils communs des parcours (voir accueil.spec.ts pour le cadre). Fichier identique dans toutes les
 * apps : une aide propre à une app va dans un autre fichier de ce dossier.
 */
import { expect, type Page } from '@playwright/test';

/** Un nom qui ne ressert jamais : les données d'un essai restent d'un passage à l'autre. */
export function unique(prefixe: string): string {
  return `${prefixe} ${Date.now().toString(36)}${Math.floor(Math.random() * 1296).toString(36)}`;
}

/**
 * Relève ce que l'utilisateur ne verrait pas forcément : erreur JavaScript, refus d'accès, panne du
 * serveur. À appeler AVANT le premier `goto`, puis `verifier()` en fin de test.
 * `toleres` : adresses dont l'échec est normal dans un essai (dire pourquoi, à côté).
 */
export function surveiller(page: Page, toleres: RegExp[] = []): { verifier: () => void } {
  const problemes: string[] = [];
  page.on('pageerror', (erreur) => problemes.push(`JavaScript : ${erreur.message}`));
  page.on('response', (reponse) => {
    const code = reponse.status();
    const adresse = reponse.url();
    // Pas d'IA Modal dans un essai : l'app l'affiche, ce n'est pas une panne.
    if (adresse.endsWith('/api/ai-status/') || toleres.some((motif) => motif.test(adresse))) return;
    if (code === 401 || code === 403 || code >= 500) problemes.push(`${code} ${reponse.request().method()} ${adresse}`);
  });
  return { verifier: () => expect(problemes, 'erreurs relevées pendant le parcours').toEqual([]) };
}

/** Ouvre une page de l'app et attend qu'elle soit affichée. `chemin` est relatif : 'clients', jamais '/clients'. */
export async function ouvrir(page: Page, chemin = ''): Promise<void> {
  await page.goto(`./${chemin}`);
  await expect(page).not.toHaveURL(/\/auth\/realms\//);
  await expect(page.locator('app-root')).not.toBeEmpty();
}
