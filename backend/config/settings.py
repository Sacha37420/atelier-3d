"""
Settings pour Atelier 3d.
Les variables sensibles sont lues depuis le fichier .env via python-decouple.
"""
from decouple import config

# ── Sécurité ──────────────────────────────────────────────────────────────────
SECRET_KEY = config('SECRET_KEY', default='django-insecure-atelier_3d-change-in-production')
DEBUG = config('DEBUG', default=False, cast=bool)
ALLOWED_HOSTS = config('ALLOWED_HOSTS', default='*').split(',')

# ── Reverse proxy (Caddy) ──────────────────────────────────────────────────────
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True
FORCE_SCRIPT_NAME = config('SCRIPT_NAME', default='')

import os
# ── Applications ──────────────────────────────────────────────────────────────
# ── Répertoires de templates ──────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'rest_framework',
    'corsheaders',
    'drf_spectacular_sidecar',
    'drf_spectacular',
    'api',
]

# ── Middleware ─────────────────────────────────────────────────────────────────
MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
]

ROOT_URLCONF = 'config.urls'
WSGI_APPLICATION = 'config.wsgi.application'

# ── Base de données ────────────────────────────────────────────────────────────
_DB_SCHEMA = config('DB_SCHEMA', default='atelier_3d')

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'HOST':     config('DB_HOST',     default='postgres'),
        'PORT':     config('DB_PORT',     default=5432, cast=int),
        'NAME':     config('DB_NAME',     default='devdb'),
        'USER':     config('DB_USER',     default='devuser'),
        'PASSWORD': config('DB_PASSWORD', default='devpassword'),
        'OPTIONS': {
            # Isole les tables dans le schéma dédié à cette application.
            'options': f'-c search_path={_DB_SCHEMA},public',
        },
    }
}

DB_SCHEMA = _DB_SCHEMA
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
USE_TZ = True

# ── Fichiers médias (photos, maillages) ────────────────────────────────────────
# Volontairement PAS préfixé par FORCE_SCRIPT_NAME (contrairement à d'autres apps
# du lab) : le frontend reconstruit l'URL complète en préfixant ce chemin par
# apiUrl (cf. ApiService.mediaUrl()), qui inclut déjà le préfixe Caddy en prod.
# Non préfixé ici, la route 'media/<path:path>' matche identiquement en local
# (accès direct au port backend) et derrière Caddy — un seul comportement à tester.
MEDIA_URL = '/media/'

# Les octets ne sont plus sur un volume propre à l'app : ils vivent dans l'app
# storage, point d'entrée unique du lab pour les fichiers utilisateur (cf.
# CLAUDE.md racine, section « Fichiers rasters / médias »). Les modèles sont
# inchangés — c'est le backend de fichiers Django qui parle à l'API storage,
# voir api/storage_backend.py. Plus de MEDIA_ROOT : il n'existe aucun répertoire
# local d'où ces fichiers pourraient être servis, et le laisser défini inviterait
# à croire le contraire.
STORAGES = {
    'default': {'BACKEND': 'api.storage_backend.LabStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
STORAGE_INTERNAL_URL = config('STORAGE_INTERNAL_URL', default='http://storage-backend:8000')
STORAGE_NAMESPACE = config('STORAGE_NAMESPACE', default='atelier-3d')
# Compte de service (client_credentials) — client compagnon confidentiel créé par
# create-app-client.sh, déclenché par la présence de
# .keycloak-service-account-roles (fichier sans aucun rôle : cette app
# n'administre pas Keycloak, elle n'utilise ce client que pour storage). C'est le
# worker Celery qui en a besoin : il écrit maillages/glTF/STEP longtemps après la
# fin de la requête qui a lancé le job, sans utilisateur connecté.
KEYCLOAK_ADMIN_CLIENT_ID = config('KEYCLOAK_ADMIN_CLIENT_ID', default='atelier-3d-admin')
KEYCLOAK_ADMIN_CLIENT_SECRET = config('KEYCLOAK_ADMIN_CLIENT_SECRET', default='')

# ── IA du lab (Modal, par oauth-hub) — api/lab_ai.py, contrats modal-ia I3 et ──
# atelier-3d-modal I4 : `manage.py enregistrer_ia` publie backend/lab-ai.json au démarrage.
LAB_AI_APP = config('LAB_AI_APP', default='') or 'atelier-3d'
LAB_AI_OAUTH_HUB_URL = config('LAB_AI_OAUTH_HUB_URL', default='http://oauth-hub-backend:8000')
# Compte de service atelier-3d-admin : par défaut celui que create-app-client.sh écrit déjà
# (KEYCLOAK_ADMIN_CLIENT_ID/SECRET, ci-dessus) — jamais un second exemplaire du secret.
# Repli par `or` : une ligne `LAB_AI_SERVICE_CLIENT_ID=` vide dans .env l'emporterait sur `default=`.
LAB_AI_SERVICE_CLIENT_ID = config('LAB_AI_SERVICE_CLIENT_ID', default='') or KEYCLOAK_ADMIN_CLIENT_ID
LAB_AI_SERVICE_CLIENT_SECRET = config('LAB_AI_SERVICE_CLIENT_SECRET', default='') or KEYCLOAK_ADMIN_CLIENT_SECRET
LAB_AI_KEYCLOAK_TOKEN_URL = config('LAB_AI_KEYCLOAK_TOKEN_URL', default='http://keycloak:8080/realms/ssolab/protocol/openid-connect/token')
LAB_AI_WAIT_S = config('LAB_AI_WAIT_S', default=55, cast=int)
LAB_AI_TIMEOUT_S = config('LAB_AI_TIMEOUT_S', default=55, cast=int)

# ── Répertoire de travail des jobs (scratch local, jamais dans storage) ────────
# Intermédiaires de calcul : bases COLMAP, nuages de points denses, images
# redimensionnées — plusieurs Go par job, lus et réécrits en boucle par des
# outils natifs. Les faire transiter par HTTP serait absurde et ils n'ont aucune
# valeur une fois le job terminé (même raisonnement que le volume `downloads` de
# robot-lab). Volume Docker local NON-external : clean2.sh peut le vider sans
# rien perdre. Voir api/storage_backend.scratch_dir() / purge_scratch().
SCRATCH_ROOT = config('SCRATCH_ROOT', default='/app/scratch')

# ── Celery / file de tâches asynchrones ────────────────────────────────────────
CELERY_BROKER_URL = config('CELERY_BROKER_URL', default='redis://redis:6379/0')
CELERY_RESULT_BACKEND = config('CELERY_RESULT_BACKEND', default='redis://redis:6379/1')
CELERY_TASK_TRACK_STARTED = True
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
# Les reconstructions (calcul sur le Modal de l'utilisateur, attente de plusieurs minutes)
# ont leur file, servie par le service compose `worker-distant` (--concurrency=2) ; le worker
# `worker` garde la file par défaut (`celery`, --concurrency=1) pour tous les autres jobs.
CELERY_TASK_DEFAULT_QUEUE = 'celery'
CELERY_TASK_ROUTES = {
    'api.tasks.run_reconstruction': {'queue': 'reconstruction'},
    'api.tasks.supprimer_travail_distant': {'queue': 'reconstruction'},
}

# ── Django REST Framework ──────────────────────────────────────────────────────
REST_FRAMEWORK = {
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'api.authentication.KeycloakJWTAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    # Lot 5.3 (Conception CAO) : scope 'public' utilisé par PublicReadThrottle
    # (api/views.py) sur les seules routes /api/public/assemblies/... — même
    # convention que restauration/backend/config/settings.py.
    # storage injoignable ⇒ 502 lisible plutôt qu'une erreur 500 (api/views.py).
    'EXCEPTION_HANDLER': 'api.views.api_exception_handler',
    'DEFAULT_THROTTLE_RATES': {
        'public': '60/min',
    },
}

# ── Keycloak ───────────────────────────────────────────────────────────────────
KEYCLOAK_ISSUER_URI = config(
    'KEYCLOAK_ISSUER_URI',
    default='http://keycloak:8080/realms/ssolab',
)
KEYCLOAK_CLIENT_ID = config('KEYCLOAK_CLIENT_ID', default='swagger-ui')
# Groupes autorisés à utiliser l'API, séparés par des virgules. Vide ⇒ toute
# personne authentifiée sur ce client passe. Renseigné par create-app-client.sh
# à partir de --require-group.
KEYCLOAK_REQUIRED_GROUPS = config('KEYCLOAK_REQUIRED_GROUPS', default='')
# Prefer building the public issuer from KEYCLOAK_PUBLIC_URL + KEYCLOAK_REALM
# (so we don't introduce a separate KEYCLOAK_PUBLIC_ISSUER_URI variable).
KEYCLOAK_PUBLIC_URL = config('KEYCLOAK_PUBLIC_URL', default=None)
KEYCLOAK_REALM = config('KEYCLOAK_REALM', default=None)

# Construct the issuer URL for the Swagger UI. If both public URL and realm are
# provided, use them to form the WAN-facing issuer (e.g. https://host:port/realms/realm).
# Otherwise fall back to the internal KEYCLOAK_ISSUER_URI value.
if KEYCLOAK_PUBLIC_URL and KEYCLOAK_REALM:
    _KEYCLOAK_ISSUER_FOR_UI = f"{KEYCLOAK_PUBLIC_URL.rstrip('/')}/realms/{KEYCLOAK_REALM}"
else:
    _KEYCLOAK_ISSUER_FOR_UI = KEYCLOAK_ISSUER_URI

SPECTACULAR_SETTINGS = {
    'TITLE': 'Atelier 3d API',
    'DESCRIPTION': 'Documentation interactive OpenAPI/Swagger',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'SECURITY': [{'BearerAuth': []}],
    'COMPONENTS': {
        'securitySchemes': {
            'BearerAuth': {
                'type': 'oauth2',
                'flows': {
                    'authorizationCode': {
                        'authorizationUrl': f'{_KEYCLOAK_ISSUER_FOR_UI}/protocol/openid-connect/auth',
                        'tokenUrl': f'{_KEYCLOAK_ISSUER_FOR_UI}/protocol/openid-connect/token',
                        'scopes': {
                            'openid': 'OpenID Connect scope',
                            'profile': 'Profile scope',
                            'email': 'Email scope',
                        },
                    }
                }
            }
        }
    },
    # Swagger UI servi localement (paquet drf-spectacular-sidecar, route
    # api/docs/sidecar/ de config/urls.py) — jamais un CDN en `@latest`.
    'SWAGGER_UI_DIST': f'{FORCE_SCRIPT_NAME}/api/docs/sidecar',
    'SWAGGER_UI_FAVICON_HREF': f'{FORCE_SCRIPT_NAME}/api/docs/sidecar/favicon-32x32.png',
    'SWAGGER_UI_OAUTH2_CONFIG': {
        'clientId': KEYCLOAK_CLIENT_ID,
        'usePkceWithAuthorizationCodeGrant': True,
        'scope': 'openid profile email',
        'authorizationUrl': f'{_KEYCLOAK_ISSUER_FOR_UI}/protocol/openid-connect/auth',
        'tokenUrl': f'{_KEYCLOAK_ISSUER_FOR_UI}/protocol/openid-connect/token',
        'oauth2RedirectUrl': f'{FORCE_SCRIPT_NAME}/api/docs/oauth2-redirect.html',
    },
    'POSTPROCESSING_HOOKS': [
        'config.spectacular_hooks.add_bearer_security',
    ],
}

# ── CORS ───────────────────────────────────────────────────────────────────────
# En développement (DEBUG=True), toutes les origines sont autorisées.
# En production, les origines sont dérivées automatiquement depuis SERVER_URL_WAN/LAN + PORT_FRONTEND,
# ou surchargées via CORS_ALLOWED_ORIGINS (comma-separated).
CORS_ALLOW_ALL_ORIGINS = DEBUG

if not DEBUG:
    _cors_explicit = config('CORS_ALLOWED_ORIGINS', default='')
    _cors_list = [s for s in _cors_explicit.split(',') if s]
    if not _cors_list:
        _fport = config('PORT_FRONTEND', default='')
        _wan = config('SERVER_URL_WAN', default='')
        _lan = config('SERVER_URL_LAN', default='')
        _local = config('FRONTEND_URL', default='')
        for _o in [_local,
                   f"{_wan}:{_fport}" if _wan and _fport else '',
                   f"{_lan}:{_fport}" if _lan and _fport else '']:
            if _o and _o not in _cors_list:
                _cors_list.append(_o)
    CORS_ALLOWED_ORIGINS = _cors_list
else:
    CORS_ALLOWED_ORIGINS = []

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]
