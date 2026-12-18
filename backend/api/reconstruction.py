"""
Presets qualité/résolution et estimation de durée pour le job RECONSTRUCTION.

La reconstruction calcule sur un GPU L4 du compte Modal de l'utilisateur (service `recon3d`,
chantier atelier-3d-modal). Calcul par défaut depuis le Lot 9 : points ALIKED, appariement
LightGlue limité aux 40 photos voisines (vocabulaire visuel), densification sur processeur.
L'appariement ne croît donc plus en n² : la durée est linéaire en nombre de photos.

Mesures du 2026-12-15 (préréglage « équilibré », 2000 px, chantiers/atelier-3d-modal/lot0/RESULTATS.md) :
  11 photos : calcul 72 s, dépôt 40 s ;
  60 photos : calcul 935 s (20 voisins) à 1 226 s (toutes les paires), dépôt 160 s ;
  96 photos : calcul 1 362 s (40 voisins), dépôt 253 s ;
  démarrage à froid d'un GPU (image CUDA devel) : ≈ 270 s.
Soit au plus ≈ 20 s de calcul par photo à 2000 px, ≈ 2,6 à 3,6 s de dépôt par photo.

L'estimation reste volontairement pessimiste (majore plutôt que minore) : 20 s de calcul par
photo à 2000 px (proportionnel aux pixels), 4 s de dépôt par photo (plus au-delà de 2000 px),
300 s de démarrage et 60 s fixes. Mieux vaut surprendre l'utilisateur par une reconstruction
plus rapide que prévu que l'inverse.
"""

PRESETS = {
    'rapide': {
        'label': 'Rapide',
        'max_image_size': 1200,
        'max_num_features': 4096,
    },
    'equilibre': {
        'label': 'Équilibré',
        'max_image_size': 2000,
        'max_num_features': 8192,
    },
    'precis': {
        'label': 'Précis',
        'max_image_size': 3200,
        'max_num_features': 8192,
    },
}

DEFAULT_PRESET = 'equilibre'

# ── Calibration (mesures du 2026-12-15, cf. en tête) ──────────────────────────
_CAL_LONG_SIDE = 2000                   # préréglage « équilibré » du banc
_COMPUTE_S_PER_PHOTO = 20.0             # pessimiste : 14 à 20 mesurées
_UPLOAD_S_PER_PHOTO = 4.0               # pessimiste : 2,6 à 3,6 mesurées
_GPU_COLD_START_S = 300                 # ≈ 270 s mesurées
_FIXED_S = 60                           # rapatriement du maillage, marges

# Avertir avant de lancer un job dont l'estimation dépasse ce seuil (cf. Lot 4 —
# scénario drone, centaines de photos — mais utile dès le Lot 1 pour un gros lot
# de photos d'objet).
DURATION_WARNING_THRESHOLD_S = 2 * 3600


def estimate_duration_seconds(n_photos: int, preset: str) -> float:
    """
    Estimation grossière du temps total de reconstruction pour `n_photos` avec le preset
    donné : linéaire en nombre de photos (appariement limité aux voisines), calcul
    proportionnel aux pixels, dépôt plus long au-delà de 2000 px.
    """
    cfg = PRESETS[preset]
    pixel_ratio = (cfg['max_image_size'] / _CAL_LONG_SIDE) ** 2
    n = max(n_photos, 1)
    compute = _COMPUTE_S_PER_PHOTO * n * pixel_ratio
    upload = _UPLOAD_S_PER_PHOTO * n * max(1.0, pixel_ratio)
    return _GPU_COLD_START_S + _FIXED_S + upload + compute
