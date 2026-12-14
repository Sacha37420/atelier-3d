"""
Presets qualité/résolution et estimation de durée pour le job RECONSTRUCTION.

Depuis le chantier atelier-3d-modal (lot 2), la reconstruction calcule sur un GPU L4 du compte
Modal de l'utilisateur (service `recon3d`). La forme de l'estimation (matching en O(n²), dense
en O(n × pixels)) reste celle du Lot 0, mesurée sur CPU :
  18 photos, ~2816 px (6.84 MPixels/image), COLMAP 3.11.1 + OpenMVS v2.3.0 CPU, 2 vCPU :
  feature_extractor 266s + exhaustive_matcher 129s + mapper 5s + image_undistorter 8s
  + InterfaceCOLMAP 1s + DensifyPointCloud 488s + ReconstructMesh 38s + TextureMesh 136s
  = 1071s au total.
Recalage GPU sur la mesure réelle par oauth-hub du 2026-12-14 (projet 1, 11 photos, préréglage
« rapide ») : calcul 12,8 s sur L4 contre 277 s sur le CPU du lab (≈ 21 fois plus rapide) ;
82 s du premier appel à la fin, dont ≈ 30 s de dépôt des 11 photos (≈ 2,7 s par photo, clé
redemandée à chaque dépôt) et ≈ 40 s d'attente d'un GPU (démarrage à froid).

L'estimation reste volontairement pessimiste (majore plutôt que minore) : calcul compté
10 fois plus rapide que le CPU seulement (mesuré : 21), dépôt à 4 s par photo de 1200 px,
60 s de démarrage. Mieux vaut surprendre l'utilisateur par une reconstruction plus rapide
que prévu que l'inverse.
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

# ── Calibration (cf. dev/atelier-3d-spike/timings.log, Lot 0) ─────────────────
_CAL_N_PHOTOS = 18
_CAL_LONG_SIDE = 2816
_CAL_FEATURE_MATCH_S = 266 + 129        # feature_extractor + exhaustive_matcher
_CAL_DENSE_S = 488 + 38 + 136           # DensifyPointCloud + ReconstructMesh + TextureMesh
_CAL_FIXED_S = 5 + 8 + 1                # mapper + image_undistorter + InterfaceCOLMAP

# ── Recalage GPU (mesure du 2026-12-14, cf. en tête) ──────────────────────────
_GPU_SPEEDUP = 10                       # pessimiste : 21 mesuré
_GPU_COLD_START_S = 60                  # attente d'un GPU L4 (≈ 40 s mesurées)
_UPLOAD_S_PER_PHOTO_1200 = 4.0          # dépôt d'une photo de 1200 px (≈ 2,7 s mesurées)

# Avertir avant de lancer un job dont l'estimation dépasse ce seuil (cf. Lot 4 —
# scénario drone, centaines de photos — mais utile dès le Lot 1 pour un gros lot
# de photos d'objet).
DURATION_WARNING_THRESHOLD_S = 2 * 3600


def estimate_duration_seconds(n_photos: int, preset: str) -> float:
    """
    Estimation grossière du temps total de reconstruction pour `n_photos` avec
    le preset donné. Le matching exhaustif domine en O(n²) ; la densification et
    le texturage en O(n × pixels).
    """
    cfg = PRESETS[preset]
    pixel_ratio = (cfg['max_image_size'] / _CAL_LONG_SIDE) ** 2
    n = max(n_photos, 1)
    feature_match = _CAL_FEATURE_MATCH_S * (n / _CAL_N_PHOTOS) ** 2 * pixel_ratio
    dense = _CAL_DENSE_S * (n / _CAL_N_PHOTOS) * pixel_ratio
    compute = (feature_match + dense + _CAL_FIXED_S) / _GPU_SPEEDUP
    upload = _UPLOAD_S_PER_PHOTO_1200 * n * (cfg['max_image_size'] / 1200) ** 2
    return _GPU_COLD_START_S + upload + compute
