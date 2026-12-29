import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { surveiller, unique } from './outils';
import { creerProjet } from './aides';

/** PNG valide d'un pixel. */
const PIXEL = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64');

test('Des photos se déposent et se revoient, mais sans compte Modal la reconstruction est refusée sans rien lancer', async ({ page }) => {
  // Un essai n'a pas d'IA Modal : le lancement répond 403 ou 502 au lieu de démarrer, et c'est ce refus qu'on lit.
  const erreurs = surveiller(page, [/\/reconstruct\/$/]);
  await creerProjet(page, unique('Statuette'));

  const lancer = page.getByRole('button', { name: 'Lancer la reconstruction' });
  await expect(lancer).toBeDisabled();
  await expect(page.getByText('Au moins 3 photos sont nécessaires.')).toBeVisible();
  await page.getByLabel('Choisir des photos…').setInputFiles(
    ['face.png', 'profil.png', 'dos.png'].map((name) => ({ name, mimeType: 'image/png', buffer: PIXEL })),
  );
  await expect(page.getByText('3 photo(s)')).toBeVisible();
  // Relues depuis storage, et réellement décodées.
  for (const n of [0, 1, 2]) await expect(page.getByRole('img', { name: `Photo ${n}` })).toHaveJSProperty('naturalWidth', 1);

  let question = '';
  page.once('dialog', (d) => { question = d.message(); void d.accept(); });
  await lancer.click();
  await expect(page.getByRole('alert')).toContainText(/accès à l'IA pour ce compte|indisponible pour le moment|n'est pas activée/);
  expect(question).toContain('Les photos sont envoyées à votre compte Modal');

  await page.reload();
  await expect(page.getByText('3 photo(s)')).toBeVisible();
  await expect(lancer).toBeEnabled();
  erreurs.verifier();
});

test('Une pièce dessinée par ses cotes est construite, livrée en STEP exact, puis supprimée sur confirmation', async ({ page }) => {
  const erreurs = surveiller(page);
  const nom = unique('Platine');
  await creerProjet(page, nom);

  await page.getByRole('button', { name: 'Conception CAO' }).click();
  await expect(page.getByRole('button', { name: 'Construire' })).toBeDisabled();
  await page.getByRole('button', { name: '+ Opération' }).click();
  await page.getByLabel('Longueur').fill('40');
  await page.getByLabel('Largeur').fill('25');
  await page.getByLabel('Hauteur').fill('8');
  await page.getByRole('button', { name: 'Ajouter l\'opération' }).click();
  await expect(page.getByRole('heading', { name: 'Historique d\'opérations (1)' })).toBeVisible();
  await page.getByRole('button', { name: 'Construire' }).click();
  await expect(page.getByText('Construction CAO terminée : 8 sommets / 12 faces')).toBeVisible({ timeout: 25_000 });
  await expect(page.getByText('Watertight', { exact: true })).toBeVisible();

  const telechargement = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Télécharger le STEP' }).click();
  const step = (await readFile(await (await telechargement).path(), 'utf-8')).replace(/\s+/g, '');
  expect(step.startsWith('ISO-10303-21;')).toBe(true);
  const points = [...step.matchAll(/CARTESIAN_POINT\('[^']*',\(([^,()]+),([^,()]+),([^,()]+)\)\)/g)].map((p) => p.slice(1).map(Number));
  const etendue = [0, 1, 2].map((axe) => Math.max(...points.map((p) => p[axe])) - Math.min(...points.map((p) => p[axe])));
  [40, 25, 8].forEach((cote, axe) => expect(etendue[axe]).toBeCloseTo(cote, 3));

  await page.getByRole('link', { name: '← Projets' }).click();
  const carte = page.getByRole('link').filter({ has: page.getByRole('heading', { name: nom }) });
  page.once('dialog', (d) => void d.dismiss());
  await carte.getByTitle('Supprimer').click();
  await expect(carte).toBeVisible();
  page.once('dialog', (d) => void d.accept());
  await carte.getByTitle('Supprimer').click();
  await expect(carte).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Projets de reconstruction' })).toBeVisible();
  await expect(page.getByText('Chargement…')).toBeHidden();
  await expect(carte).toHaveCount(0);
  erreurs.verifier();
});
