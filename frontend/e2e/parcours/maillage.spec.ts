import { readFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import { surveiller, unique } from './outils';
import { PAVE, allerImpression, creerProjet, deposerMaillage, pave } from './aides';

test('Un maillage troué importé dans un projet est refermé et devient imprimable', async ({ page }) => {
  const erreurs = surveiller(page);
  await creerProjet(page, unique('Boîtier'));

  await deposerMaillage(page, { name: 'plan.txt', mimeType: 'text/plain', buffer: Buffer.from('ceci n’est pas un maillage') });
  await expect(page.getByText('Format(s) non pris en charge : plan.txt')).toBeVisible();

  await deposerMaillage(page, pave(true));
  await expect(page.getByText('Import terminé : 8 sommets / 10 faces')).toBeVisible({ timeout: 25_000 });
  await expect(page.getByText('Non watertight', { exact: true })).toBeVisible();

  await allerImpression(page);
  await expect(page.getByRole('button', { name: 'Exporter' })).toBeDisabled();
  await page.getByRole('button', { name: 'Réparer (watertight + décimation)' }).click();
  const bilan = page.getByText('Réparation terminée');
  await expect(bilan).toContainText('1 trou(s) → 0', { timeout: 25_000 });
  await expect(bilan).toContainText('8 sommets / 12 faces, watertight');

  await page.reload();
  await expect(page.getByRole('heading', { name: 'Maillage (v2)' })).toBeVisible();
  await expect(page.getByText('Watertight', { exact: true })).toBeVisible();
  await expect(page.getByText('Impossible de charger le maillage')).toBeHidden();
  erreurs.verifier();
});

test('Une fois l’échelle étalonnée sur la pièce, le STL exporté a les bonnes cotes en millimètres', async ({ page }) => {
  const erreurs = surveiller(page);
  const nom = unique('Cale');
  await creerProjet(page, nom);
  await deposerMaillage(page, pave());
  await expect(page.getByText('Import terminé : 8 sommets / 12 faces')).toBeVisible({ timeout: 25_000 });

  await allerImpression(page);
  await expect(page.getByText('Étalonner l\'échelle ci-dessus avant de pouvoir exporter.')).toBeVisible();
  await page.getByRole('button', { name: 'Étalonner l\'échelle' }).click();
  const vue = page.locator('.canvas-host canvas');
  // Le centre de la vue tombe toujours sur la pièce, mais seulement quand elle est chargée : on reclique jusque-là.
  await expect(async () => {
    await vue.click();
    await expect(page.getByText('Cliquer un second point')).toBeVisible({ timeout: 1_000 });
  }).toPass({ timeout: 15_000 });
  const cadre = (await vue.boundingBox())!;
  await vue.click({ position: { x: cadre.width / 2 - 40, y: cadre.height / 2 } });

  // On déclare qu'une unité du fichier vaut 1 cm : la distance réelle est le centième de celle que l'écran mesure.
  const mesure = await page.getByText('Distance mesurée :').textContent();
  const unites = Number(/([\d.]+) unités/.exec(mesure ?? '')?.[1]);
  expect(unites).toBeGreaterThan(1);
  await page.getByLabel('Distance réelle (mètres)').fill((unites / 100).toFixed(6));
  await page.getByRole('button', { name: 'Enregistrer l\'échelle' }).click();
  await expect(page.getByText('Échelle calibrée')).toBeVisible();

  await page.reload();
  await expect(page.getByText('Échelle calibrée')).toBeVisible();
  const telechargement = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Exporter' }).click();
  const fichier = await telechargement;
  expect(fichier.suggestedFilename()).toBe(`${nom}_v1.stl`);

  // STL binaire : 80 octets d'en-tête, le nombre de triangles, puis 50 octets par triangle (normale, 3 sommets).
  const stl = await readFile(await fichier.path());
  expect(stl.readUInt32LE(80)).toBe(12);
  for (const axe of [0, 1, 2]) {
    const cotes = Array.from({ length: 36 }, (_, i) => stl.readFloatLE(84 + Math.floor(i / 3) * 50 + 12 + (i % 3) * 12 + axe * 4));
    expect(Math.max(...cotes) - Math.min(...cotes)).toBeCloseTo(PAVE[axe] * 10, 1);
  }
  erreurs.verifier();
});
