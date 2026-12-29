/** Gestes communs aux parcours d'atelier-3d : créer un projet, y importer un petit maillage fabriqué ici. */
import { expect, type Page } from '@playwright/test';
import { ouvrir } from './outils';

/** Dimensions du pavé importé, en unités de maillage (x, y, z). */
export const PAVE = [20, 30, 10];

/**
 * Pavé 20 × 30 × 10 au format OBJ : 8 sommets, 12 triangles tournés vers l'extérieur.
 * `ouvert` : sans ses deux triangles du dessus, donc avec un trou et 10 faces.
 */
export function pave(ouvert = false): { name: string; mimeType: string; buffer: Buffer } {
  const [x, y, z] = PAVE;
  const sommets = [[0, 0, 0], [x, 0, 0], [x, y, 0], [0, y, 0], [0, 0, z], [x, 0, z], [x, y, z], [0, y, z]];
  const faces = [
    [1, 3, 2], [1, 4, 3], [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6],
    [3, 4, 8], [3, 8, 7], [4, 1, 5], [4, 5, 8],
    ...(ouvert ? [] : [[5, 6, 7], [5, 7, 8]]),
  ];
  const texte = [...sommets.map((s) => `v ${s.join(' ')}`), ...faces.map((f) => `f ${f.join(' ')}`)].join('\n');
  return { name: 'pave.obj', mimeType: 'text/plain', buffer: Buffer.from(`${texte}\n`, 'utf-8') };
}

/** Crée un projet depuis la liste et l'ouvre. */
export async function creerProjet(page: Page, nom: string): Promise<void> {
  await ouvrir(page, 'projects');
  await page.getByPlaceholder('Nom du projet…').fill(nom);
  await page.getByRole('button', { name: '+ Nouveau projet' }).click();
  await page.getByRole('heading', { level: 3, name: nom }).click();
  await expect(page.getByRole('heading', { level: 2, name: nom })).toBeVisible();
}

/** Dépose un fichier dans « Photos client → Import du résultat », sans juger de la réponse. */
export async function deposerMaillage(page: Page, fichier: { name: string; mimeType: string; buffer: Buffer }): Promise<void> {
  await page.getByRole('button', { name: 'Photos client' }).click();
  await page.getByLabel('Choisir le(s) fichier(s) du résultat…').setInputFiles(fichier);
}

/** Va de la fiche du projet au module Impression, une fois le maillage lu et affiché par le visualiseur. */
export async function allerImpression(page: Page): Promise<void> {
  await page.getByRole('link', { name: 'Aller à l\'impression 3D' }).click();
  await expect(page.getByRole('heading', { level: 2, name: 'Impression 3D' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Étalonner l\'échelle' })).toBeVisible();
}
